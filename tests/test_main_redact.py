"""Tests for redaction wiring in the main orchestrator.

Covers the write path (redact before caching), the read path
(idempotent re-application on cache hits), the R/N collision
sequences from PLAN_REDACTION.md, and the auto-threading of the
job's _HIDE_SECRETS_REGEX setting as extra_key_regex.
All credentials are invented.
"""

import logging
from unittest.mock import MagicMock, patch

import pytest

from openqa_log_local.main import openQA_log_local

RAW_DETAILS = {
    "id": "123",
    "state": "done",
    "settings": {
        "SCC_REGCODE": "INTERNAL-USE-ONLY-ABC123",
        "_HANA_MASTER_PW": "hunter2secret",
        "DESKTOP": "Tumbleweed",
    },
}

INSTANCE_DETAILS = {
    "id": "123",
    "state": "done",
    "settings": {
        "_HIDE_SECRETS_REGEX": r"MY_CUSTOM_CODE_\d+",
        "MY_CUSTOM_CODE_1": "custom-value-123",
    },
}

RAW_LOG = (
    "JOBTOKEN=abcdef1234567890\n"
    "SUSEConnect -r INTERNAL-CODE-XYZ\n"
    "plain line\n"
)


@pytest.fixture
def oll(app_logger, tmp_path):
    """An openQA_log_local instance (redact=True) with mocked client/cache."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    with (
        patch("openqa_log_local.main.openQAClientWrapper"),
        patch("openqa_log_local.main.openQACache"),
    ):
        yield openQA_log_local(
            host="WOPR", logger=app_logger, cache_location=str(cache_dir)
        ), cache_dir


@pytest.fixture
def oll_no_redact(app_logger, tmp_path):
    """An openQA_log_local instance (redact=False) with mocked client/cache."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    with (
        patch("openqa_log_local.main.openQAClientWrapper"),
        patch("openqa_log_local.main.openQACache"),
    ):
        yield openQA_log_local(
            host="WOPR",
            logger=app_logger,
            cache_location=str(cache_dir),
            redact=False,
        ), cache_dir


def test_redact_defaults_to_true(app_logger):
    """The constructor defaults to redaction enabled."""
    with (
        patch("openqa_log_local.main.openQAClientWrapper"),
        patch("openqa_log_local.main.openQACache"),
    ):
        oll_instance = openQA_log_local(host="example.com", logger=app_logger)
    assert oll_instance.redact is True


# --- get_details -----------------------------------------------------------


def test_get_details_write_path_redacts(oll):
    """Cache miss: details are redacted before being cached and returned."""
    oll_instance, _ = oll
    job_id = "123"
    oll_instance.cache.get_job_details.return_value = None
    oll_instance.client.get_job_details.return_value = RAW_DETAILS

    result = oll_instance.get_details(job_id)

    assert result["settings"]["SCC_REGCODE"] == "[REDACTED:keyed-assignment]"
    assert result["settings"]["_HANA_MASTER_PW"] == "[REDACTED:keyed-assignment]"
    assert result["settings"]["DESKTOP"] == "Tumbleweed"
    # what gets cached is the redacted copy
    written = oll_instance.cache.write_details.call_args.args[1]
    assert written["settings"]["SCC_REGCODE"] == "[REDACTED:keyed-assignment]"
    # the fetched raw data is not mutated
    assert RAW_DETAILS["settings"]["SCC_REGCODE"] == "INTERNAL-USE-ONLY-ABC123"


def test_get_details_write_path_no_redact(oll_no_redact):
    """Cache miss with redact=False: raw details are cached and returned."""
    oll_instance, _ = oll_no_redact
    job_id = "123"
    oll_instance.cache.get_job_details.return_value = None
    oll_instance.client.get_job_details.return_value = RAW_DETAILS

    result = oll_instance.get_details(job_id)

    assert result["settings"]["SCC_REGCODE"] == "INTERNAL-USE-ONLY-ABC123"
    written = oll_instance.cache.write_details.call_args.args[1]
    assert written["settings"]["SCC_REGCODE"] == "INTERNAL-USE-ONLY-ABC123"


def test_get_details_cache_hit_raw_healed_in_memory_and_cache(oll, caplog):
    """N->R: a raw cached entry is redacted before being returned AND the
    cache file itself is healed, so raw bytes do not persist past a
    default-mode touch."""
    oll_instance, _ = oll
    oll_instance.cache.get_job_details.return_value = RAW_DETAILS

    with caplog.at_level(logging.INFO, logger="test logger"):
        result = oll_instance.get_details("123")

    assert result["settings"]["SCC_REGCODE"] == "[REDACTED:keyed-assignment]"
    assert result["settings"]["DESKTOP"] == "Tumbleweed"
    # the redacted copy is written back to the cache
    oll_instance.cache.write_details.assert_called_once()
    written_job_id, written_data = oll_instance.cache.write_details.call_args.args
    assert written_job_id == "123"
    assert written_data["settings"]["SCC_REGCODE"] == "[REDACTED:keyed-assignment]"
    assert written_data["settings"]["_HANA_MASTER_PW"] == "[REDACTED:keyed-assignment]"
    assert written_data["settings"]["DESKTOP"] == "Tumbleweed"
    assert any("Healed" in m for m in caplog.messages)


def test_get_details_cache_hit_already_redacted_no_rewrite(oll):
    """R->R: an already-redacted cached entry is returned as-is without
    rewriting the cache file (idempotent, no needless disk I/O)."""
    oll_instance, _ = oll
    redacted = {
        "id": "123",
        "state": "done",
        "settings": {"SCC_REGCODE": "[REDACTED:keyed-assignment]"},
    }
    oll_instance.cache.get_job_details.return_value = redacted

    result = oll_instance.get_details("123")

    assert result == redacted
    oll_instance.cache.write_details.assert_not_called()


def test_get_details_cache_hit_redacted_no_redact_warns(oll_no_redact, caplog):
    """R->N: --no-redact hitting an already-redacted entry warns."""
    oll_instance, _ = oll_no_redact
    redacted = {
        "id": "123",
        "state": "done",
        "settings": {"SCC_REGCODE": "[REDACTED:keyed-assignment]"},
    }
    oll_instance.cache.get_job_details.return_value = redacted

    with caplog.at_level(logging.WARNING, logger="test logger"):
        result = oll_instance.get_details("123")

    assert result == redacted
    assert any("already redacted" in m for m in caplog.messages)


def test_get_details_write_path_threads_hide_secrets_regex(oll):
    """The instance regex from the raw data redacts its named variables;
    the _HIDE_SECRETS_REGEX setting itself survives."""
    oll_instance, _ = oll
    oll_instance.cache.get_job_details.return_value = None
    oll_instance.client.get_job_details.return_value = INSTANCE_DETAILS

    result = oll_instance.get_details("123")

    assert result["settings"]["MY_CUSTOM_CODE_1"] == "[REDACTED:keyed-assignment]"
    assert result["settings"]["_HIDE_SECRETS_REGEX"] == r"MY_CUSTOM_CODE_\d+"


# --- get_log_filename ------------------------------------------------------


def _mock_download(raw_content: str):
    def fake_download(job_id, filename, destination_path):
        with open(destination_path, "w", encoding="utf-8") as fh:
            fh.write(raw_content)

    return fake_download


def test_get_log_filename_download_redacts(oll):
    """Write path: a downloaded text log is redacted before it is used."""
    oll_instance, cache_dir = oll
    job_id = "123"
    filename = "vars.json"
    dest = cache_dir / job_id / filename
    dest.parent.mkdir(parents=True)

    oll_instance.get_log_list = MagicMock(return_value=[filename])
    oll_instance.cache.get_log_filename.side_effect = [None, str(dest), str(dest)]
    oll_instance.cache.get_job_details.return_value = None
    oll_instance.client.get_job_details.return_value = {"state": "done"}
    oll_instance.client.download_log_to_file.side_effect = _mock_download(RAW_LOG)

    result = oll_instance.get_log_filename(job_id, filename)

    assert result == str(dest)
    content = dest.read_text(encoding="utf-8")
    assert "JOBTOKEN=[REDACTED:job-token]" in content
    assert "SUSEConnect -r [REDACTED:regcode]" in content
    assert "plain line" in content


def test_get_log_filename_download_no_redact(oll_no_redact):
    """Write path with redact=False: the file is stored raw."""
    oll_instance, cache_dir = oll_no_redact
    job_id = "123"
    filename = "vars.json"
    dest = cache_dir / job_id / filename
    dest.parent.mkdir(parents=True)

    oll_instance.get_log_list = MagicMock(return_value=[filename])
    oll_instance.cache.get_log_filename.side_effect = [None, str(dest), str(dest)]
    oll_instance.cache.get_job_details.return_value = None
    oll_instance.client.get_job_details.return_value = {"state": "done"}
    oll_instance.client.download_log_to_file.side_effect = _mock_download(RAW_LOG)

    result = oll_instance.get_log_filename(job_id, filename)

    assert result == str(dest)
    assert dest.read_text(encoding="utf-8") == RAW_LOG


def test_get_log_filename_cache_hit_raw_healed_in_place(oll, caplog):
    """N->R: a raw cached file is healed in place on a default-mode hit,
    without any network call."""
    oll_instance, cache_dir = oll
    job_id = "123"
    filename = "serial0.txt"
    path = cache_dir / job_id / filename
    path.parent.mkdir(parents=True)
    path.write_text(RAW_LOG, encoding="utf-8")

    oll_instance.get_log_list = MagicMock(return_value=[filename])
    oll_instance.cache.get_log_filename.return_value = str(path)
    oll_instance.cache.get_job_details.return_value = None

    with caplog.at_level(logging.INFO, logger="test logger"):
        result = oll_instance.get_log_filename(job_id, filename)

    assert result == str(path)
    content = path.read_text(encoding="utf-8")
    assert "JOBTOKEN=[REDACTED:job-token]" in content
    assert "SUSEConnect -r [REDACTED:regcode]" in content
    assert any("Healed" in m for m in caplog.messages)
    oll_instance.client.get_job_details.assert_not_called()
    oll_instance.client.download_log_to_file.assert_not_called()


def test_get_log_filename_cache_hit_redacted_no_redact_warns(oll_no_redact, caplog):
    """R->N: --no-redact hitting an already-redacted file warns."""
    oll_instance, cache_dir = oll_no_redact
    job_id = "123"
    filename = "serial0.txt"
    path = cache_dir / job_id / filename
    path.parent.mkdir(parents=True)
    path.write_text("JOBTOKEN=[REDACTED:job-token]\n", encoding="utf-8")

    oll_instance.get_log_list = MagicMock(return_value=[filename])
    oll_instance.cache.get_log_filename.return_value = str(path)

    with caplog.at_level(logging.WARNING, logger="test logger"):
        result = oll_instance.get_log_filename(job_id, filename)

    assert result == str(path)
    assert any("already redacted" in m for m in caplog.messages)


def test_get_log_filename_download_uses_cached_instance_regex(oll):
    """Write path: the instance regex from cached details also applies to
    downloaded files."""
    oll_instance, cache_dir = oll
    job_id = "123"
    filename = "worker-log.txt"
    dest = cache_dir / job_id / filename
    dest.parent.mkdir(parents=True)

    oll_instance.get_log_list = MagicMock(return_value=[filename])
    oll_instance.cache.get_log_filename.side_effect = [None, str(dest), str(dest)]
    oll_instance.cache.get_job_details.return_value = INSTANCE_DETAILS
    oll_instance.client.download_log_to_file.side_effect = _mock_download(
        "MY_CUSTOM_CODE_1=custom-value-123\n"
    )

    oll_instance.get_log_filename(job_id, filename)

    assert (
        "MY_CUSTOM_CODE_1=[REDACTED:keyed-assignment]"
        in dest.read_text(encoding="utf-8")
    )


def test_get_log_filename_cache_hit_uses_cached_instance_regex(oll):
    """Read path with details in cache: the instance regex applies to the
    heal-on-touch re-redaction."""
    oll_instance, cache_dir = oll
    job_id = "123"
    filename = "worker-log.txt"
    path = cache_dir / job_id / filename
    path.parent.mkdir(parents=True)
    path.write_text("MY_CUSTOM_CODE_1=custom-value-123\n", encoding="utf-8")

    oll_instance.get_log_list = MagicMock(return_value=[filename])
    oll_instance.cache.get_log_filename.return_value = str(path)
    oll_instance.cache.get_job_details.return_value = INSTANCE_DETAILS

    oll_instance.get_log_filename(job_id, filename)

    assert (
        "MY_CUSTOM_CODE_1=[REDACTED:keyed-assignment]"
        in path.read_text(encoding="utf-8")
    )


def test_get_log_filename_cache_hit_no_details_falls_back_builtins(oll, caplog):
    """Read path without details in cache: built-in rules only, no network
    call, debug log emitted."""
    oll_instance, cache_dir = oll
    job_id = "123"
    filename = "worker-log.txt"
    path = cache_dir / job_id / filename
    path.parent.mkdir(parents=True)
    path.write_text(
        "MY_CUSTOM_CODE_1=custom-value-123\nJOBTOKEN=abcdef1234567890\n",
        encoding="utf-8",
    )

    oll_instance.get_log_list = MagicMock(return_value=[filename])
    oll_instance.cache.get_log_filename.return_value = str(path)
    oll_instance.cache.get_job_details.return_value = None

    with caplog.at_level(logging.DEBUG, logger="test logger"):
        oll_instance.get_log_filename(job_id, filename)

    content = path.read_text(encoding="utf-8")
    # built-in rules do not know MY_CUSTOM_CODE_1: left untouched
    assert "MY_CUSTOM_CODE_1=custom-value-123" in content
    # built-in rules still catch the job token
    assert "JOBTOKEN=[REDACTED:job-token]" in content
    assert any("built-in" in m for m in caplog.messages)
    oll_instance.client.get_job_details.assert_not_called()
    oll_instance.client.download_log_to_file.assert_not_called()

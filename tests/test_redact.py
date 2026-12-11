"""Contract tests for the redaction engine, driven by fixture pairs.

Each pair lives in ``tests/fixtures/redact/``:

    <name>.orig.<ext>      simulated raw file as downloaded from openQA
    <name>.redacted.<ext>  expected content once the file sits on disk

Review the pairs before implementing or changing rules, e.g.::

    diff tests/fixtures/redact/serial0.orig.txt tests/fixtures/redact/serial0.redacted.txt

All credentials in the fixtures are invented. The pairs intentionally
include negative cases that must stay untouched:

- a secret value echoed without its key (``echo $SCC_REGCODE`` output):
  documented limitation, shapeless values cannot be recognized;
- shell variable references (``-r $regcode``): left untouched, a variable
  name is not a credential;
- placeholder values (``changeme``, ``dummy``): left untouched;
- endpoints without userinfo (``PUBLIC_CLOUD_CREDENTIALS_URL``): not a credential.

Routing mirrors main.py: job details arrive as a dict (``redact_job_details``),
everything else arrives as a file (``redact_text`` / ``redact_file``).
``vars.json`` is therefore tested as text (``.txt``), not as a dict.
"""

import json
import pathlib

import pytest

from openqa_log_local.redact import redact_file, redact_job_details, redact_text

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "redact"


def _pairs():
    return sorted(FIXTURES.glob("*.orig.*"))


def _redacted_path(orig: pathlib.Path) -> pathlib.Path:
    return orig.with_name(orig.name.replace(".orig.", ".redacted."))


@pytest.mark.parametrize("orig_path", _pairs(), ids=lambda p: p.name)
def test_redact_matches_expected_on_disk(orig_path):
    """Redacting the raw fixture must yield exactly the reviewed expected file."""
    original = orig_path.read_text(encoding="utf-8")
    expected = _redacted_path(orig_path).read_text(encoding="utf-8")
    if orig_path.suffix == ".json":
        assert redact_job_details(json.loads(original)) == json.loads(expected)
    else:
        result, _ = redact_text(original)
        assert result == expected


@pytest.mark.parametrize("orig_path", _pairs(), ids=lambda p: p.name)
def test_line_count_preserved(orig_path):
    """Redaction must never add or drop lines (log diffs, line-numbered analysis)."""
    if orig_path.suffix == ".json":
        return
    original = orig_path.read_text(encoding="utf-8")
    result, _ = redact_text(original)
    assert len(result.splitlines()) == len(original.splitlines())


@pytest.mark.parametrize("orig_path", _pairs(), ids=lambda p: p.name)
def test_idempotent(orig_path):
    """Re-redacting an already-redacted file changes nothing.

    This is what makes heal-on-touch cache re-redaction safe.
    """
    expected = _redacted_path(orig_path).read_text(encoding="utf-8")
    if orig_path.suffix == ".json":
        assert redact_job_details(json.loads(expected)) == json.loads(expected)
    else:
        result, _ = redact_text(expected)
        assert result == expected


def test_redact_file_rewrites_text_in_place(tmp_path):
    src = FIXTURES / "serial0.orig.txt"
    dst = tmp_path / "serial0.txt"
    dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    assert redact_file(str(dst)) is True
    expected = (FIXTURES / "serial0.redacted.txt").read_text(encoding="utf-8")
    assert dst.read_text(encoding="utf-8") == expected


def test_redact_file_skips_binary(tmp_path):
    data = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
    dst = tmp_path / "screenshot.png"
    dst.write_bytes(data)
    assert redact_file(str(dst)) is False
    assert dst.read_bytes() == data


def test_extra_key_regex_job_details():
    """_HIDE_SECRETS_REGEX-style extra patterns extend the dict path."""
    data = {
        "settings": {
            "ACME_LICENSE": "lic-12345",
            "_HIDE_SECRETS_REGEX": "ACME_LICENSE",
            "VERSION": "Tumbleweed",
        }
    }
    result = redact_job_details(data, extra_key_regex="ACME_LICENSE")
    assert result["settings"]["ACME_LICENSE"] == "[REDACTED:keyed-assignment]"
    # the declaration itself names variables, it is not a secret value
    assert result["settings"]["_HIDE_SECRETS_REGEX"] == "ACME_LICENSE"
    assert result["settings"]["VERSION"] == "Tumbleweed"


def test_extra_key_regex_text():
    """Extra patterns also act as a per-line trigger on the text path."""
    text = "ACME_LICENSE=lic-12345\nOTHER=value\n"
    result, _ = redact_text(text, extra_key_regex="ACME_LICENSE")
    assert result == "ACME_LICENSE=[REDACTED:keyed-assignment]\nOTHER=value\n"


def test_invalid_extra_key_regex_ignored():
    """Server-provided patterns must never crash the engine."""
    text = "ACME_LICENSE=lic-12345\n"
    result, _ = redact_text(text, extra_key_regex="([unclosed")
    assert result == text
    assert redact_job_details({"settings": {"A_B": "1"}}, extra_key_regex="([") == {
        "settings": {"A_B": "1"}
    }

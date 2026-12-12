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

from openqa_log_local.redact import (
    extract_hide_secrets_regex,
    file_contains_redaction_markers,
    redact_file,
    redact_job_details,
    redact_text,
)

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


# --- keyed-assignment suffix behavior ---------------------------------------
#
# The general-case rule redacts a value when any *suffix* of the matched key is
# a secret name, not only when the full key is one. That is what catches
# ``xJOBTOKEN=``, ``myapisecret=`` and ``APW=`` although their full keys are not
# secret names.


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # full key not a secret, but the PW suffix is
        ("APW=hunter2x token", "APW=[REDACTED:keyed-assignment] token"),
        # INI exact-key suffix (apisecret) inside a longer key
        ("myapisecret=abc123", "myapisecret=[REDACTED:keyed-assignment]"),
        # nested assignment in the value: JOBTOKEN caught regardless of prefix
        ("INFO=xJOBTOKEN=abc123x", "INFO=xJOBTOKEN=[REDACTED:job-token]"),
        # digit inside the outer key does not block the inner match
        ("ID9=xJOBTOKEN=abc123x", "ID9=xJOBTOKEN=[REDACTED:job-token]"),
        # one-character outer key
        ("A=xJOBTOKEN=abc123x", "A=xJOBTOKEN=[REDACTED:job-token]"),
        # two boundary stems in one key: the whole value is redacted once
        ("PPW_PWD=x", "PPW_PWD=[REDACTED:keyed-assignment]"),
        # full-key redaction, then an independent later match on the same line
        (
            "MY_PASSWORD_MANAGER=x PASSWORD=y",
            "MY_PASSWORD_MANAGER=[REDACTED:keyed-assignment]"
            " PASSWORD=[REDACTED:keyed-assignment]",
        ),
    ],
)
def test_keyed_assignment_suffix_redaction(line, expected):
    result, _ = redact_text(line)
    assert result == expected


def test_keyed_assignment_no_trigger_word_is_untouched():
    """A line with no trigger word is never routed to the rules, even if a
    suffix would be a secret key: routing is unchanged by the optimization."""
    assert redact_text("APWXPW=hunter2x")[0] == "APWXPW=hunter2x"


def test_keyed_assignment_same_line_with_trigger_redacts():
    """The identical assignment IS redacted once a trigger word is present, so
    the difference above is routing, not the suffix logic."""
    assert (
        redact_text("APWXPW=hunter2x token")[0]
        == "APWXPW=[REDACTED:keyed-assignment] token"
    )


def test_keyed_assignment_marker_value_idempotent():
    """An existing marker is a known non-secret value under every suffix, so it
    is left alone (idempotence of heal-on-touch re-redaction)."""
    line = "XPASSWORD=[REDACTED:keyed-assignment]"
    assert redact_text(line)[0] == line


def test_keyed_assignment_path_value_vetoed_under_suffix():
    """A path-shaped value is a known non-secret even when the key's suffix is
    a secret name: the value veto wins over the suffix hit."""
    assert redact_text("YPASSWORD=/etc/passwd")[0] == "YPASSWORD=/etc/passwd"


# --- extract_hide_secrets_regex ---------------------------------------------


def test_extract_hide_secrets_regex_found():
    """The setting is extracted from a well-formed details dict."""
    details = {"settings": {"_HIDE_SECRETS_REGEX": r"MY_CODE_\d+", "OTHER": "x"}}
    assert extract_hide_secrets_regex(details) == r"MY_CODE_\d+"


def test_extract_hide_secrets_regex_absent_or_malformed():
    """Missing or malformed shapes yield None, never raise."""
    assert extract_hide_secrets_regex(None) is None
    assert extract_hide_secrets_regex({}) is None
    assert extract_hide_secrets_regex({"settings": {}}) is None
    assert extract_hide_secrets_regex({"settings": "not-a-dict"}) is None
    assert extract_hide_secrets_regex(
        {"settings": {"_HIDE_SECRETS_REGEX": ""}}
    ) is None
    assert extract_hide_secrets_regex(
        {"settings": {"_HIDE_SECRETS_REGEX": 42}}
    ) is None


def test_extract_hide_secrets_regex_works_on_redacted_copy():
    """The setting key is exempt from redaction, so it can be re-extracted
    from an already-redacted details dict (read path relies on this)."""
    raw = {"settings": {"_HIDE_SECRETS_REGEX": "ACME", "SCC_REGCODE": "secret-1"}}
    redacted = redact_job_details(raw, extract_hide_secrets_regex(raw))
    assert redacted["settings"]["SCC_REGCODE"] == "[REDACTED:keyed-assignment]"
    assert extract_hide_secrets_regex(redacted) == "ACME"


# --- file_contains_redaction_markers -----------------------------------------


def test_file_contains_redaction_markers_true(tmp_path):
    """A file with markers reports True."""
    p = tmp_path / "serial0.txt"
    p.write_text("JOBTOKEN=[REDACTED:job-token]\n", encoding="utf-8")
    assert file_contains_redaction_markers(str(p)) is True


def test_file_contains_redaction_markers_false(tmp_path):
    """A clean text file reports False."""
    p = tmp_path / "clean.txt"
    p.write_text("nothing to see\n", encoding="utf-8")
    assert file_contains_redaction_markers(str(p)) is False


def test_file_contains_redaction_markers_never_raises(tmp_path):
    """Missing files and binary files report False: the check feeds
    warning messages and must not crash the caller."""
    assert file_contains_redaction_markers(str(tmp_path / "missing.txt")) is False
    binary = tmp_path / "shot.png"
    binary.write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")
    assert file_contains_redaction_markers(str(binary)) is False

"""Secret redaction engine for openQA job details and text logs.

This is a mitigation, not a boundary: it catches credentials with a
recognizable shape (keyed assignments, registration commands, token
prefixes, structural formats). It cannot catch a password that looks
like a word or a value echoed without its key. A log known to have held
a live credential needs that credential rotated, not redacted.

The rule set is scoped to what appears in openQA caches:
``SCC_REGCODE*`` / ``_HANA_MASTER_PW`` style settings, ``JOBTOKEN``,
``SUSEConnect``/``registercloudguest -r <regcode>`` serial output,
``curl -u/-p`` and ``ipmitool -P`` flags, URL userinfo and bare URL
tokens, auth headers, and service tokens with a fixed public prefix.

Redaction is idempotent: existing ``[REDACTED:<name>]`` markers are
recognized and never modified, so redaction can be re-applied to
cached entries without damage: a raw entry left by an earlier run is
sanitized the next time it is read.

This module is written fresh; the credential-shape inventory and some
individual regex ideas were inspired by the openQA skill's secret
scanner (``_secrets.py`` in os-autoinst/openQA-skill,
https://github.com/os-autoinst/openQA-skill/blob/main/skills/openqa/scripts/_secrets.py),
which is not ported or copied here.

openQA-native shapes come from the official openQA documentation
(https://open.qa/docs/): openQA masks ``^_SECRET_`` /
``_PASSWORD`` settings only in its own logs and web UI, not in the
downloaded result assets this tool caches. The optional
``extra_key_regex`` argument mirrors the instance-side
``_HIDE_SECRETS_REGEX`` job setting and is strictly additive.
"""

import functools
import re
from collections import Counter
from typing import Any, Callable, Optional

MARKER_RE = re.compile(r"\[REDACTED:[a-z0-9-]+\]")

# Placeholder words that are never secrets.
PLACEHOLDERS = frozenset(
    {
        "changeme",
        "changeit",
        "dummy",
        "test",
        "testing",
        "true",
        "false",
        "none",
        "null",
        "example",
        "placeholder",
        "todo",
        "xxx",
        "redacted",
    }
)

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I
)
_URL_NO_USERINFO_RE = re.compile(r"^https?://[^@\s]+")


def _is_known_non_secret(value: str) -> bool:
    """Return True if the value is known not to be a secret.

    Such values (shell variable references, placeholder words, UUIDs,
    filesystem paths, endpoint URLs without embedded credentials) are
    left untouched even when their key name matches.
    """
    if value.startswith("$"):  # shell variable reference
        return True
    low = value.lower()
    if low in PLACEHOLDERS:
        return True
    if _UUID_RE.match(value):
        return True
    if value.startswith("/"):  # filesystem path
        return True
    if _URL_NO_USERINFO_RE.match(value) and "@" not in value:
        # endpoint URL without embedded credentials, not a secret
        return True
    return False


# Keyed assignments (general-case rule)
_SECRET_KEY_RE = re.compile(
    r"(?:REG[A-Z0-9_]*CODE|PASSWORD|PASSWD|PWD|(?<![A-Za-z])PW(?![A-Za-z])|SECRET|TOKEN|CREDENTIAL|API[_-]?KEY)",
    re.I,
)

_KEY_ASSIGN_RE = re.compile(
    r"""(?P<key>[A-Za-z_][A-Za-z0-9_]*)"""
    r"""(?P<mid>["']?\s*(?:=>|[=:])\s*)"""
    r"""(?P<val>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s"',};]+)"""
)


# Exact INI keys from client.conf-style files:
# the shared secret half of an API key/secret pair. The ``key`` identifier
# half is deliberately kept, like usernames in URL userinfo.
_INI_SECRET_KEYS = frozenset({"secret", "apisecret", "api_secret"})

# The instance-side declaration of extra secret variables:
# it names variables, it is not itself a secret value.
_HIDE_SECRETS_REGEX_KEY = "_HIDE_SECRETS_REGEX"


def is_secret_key(name: str) -> bool:
    """Return True if a setting/env var name denotes a secret.

    Only env-style names (UPPER_SNAKE or snake_case) match, so prose
    words like ``token:`` in ``Job token: JOBTOKEN=...`` are rejected.

    Args:
        name: The setting or environment variable name to classify
            (e.g. ``SCC_REGCODE``, ``JOBTOKEN``).

    Returns:
        bool: True if the name denotes a secret, False otherwise.
    """
    env_style = "_" in name or name.isupper()
    return env_style and bool(_SECRET_KEY_RE.search(name))


def extract_hide_secrets_regex(details: Optional[dict[str, Any]]) -> Optional[str]:
    """Extract the job's _HIDE_SECRETS_REGEX setting from details data.

    The instance-side declaration of extra secret variables lives in the
    job's ``settings`` dict; it names variables, it is not itself a
    secret value, so it survives redaction and can be re-extracted from
    a redacted copy.

    Args:
        details: Parsed job details as returned by the openQA API, or
            None.

    Returns:
        Optional[str]: The regex string, or None if absent, empty, or
        not a string.
    """
    if not isinstance(details, dict):
        return None
    settings = details.get("settings")
    if not isinstance(settings, dict):
        return None
    regex = settings.get(_HIDE_SECRETS_REGEX_KEY)
    return regex if isinstance(regex, str) and regex else None


def _compile_extra(pattern: Optional[str]) -> Optional[re.Pattern]:
    """Compile the caller-supplied extra key regex, defensively.

    The pattern is server-provided (``_HIDE_SECRETS_REGEX``); invalid or
    over-long patterns are ignored rather than raised on.
    """
    if not pattern or len(pattern) > 200:
        return None
    try:
        return re.compile(pattern)
    except re.error:
        return None


@functools.lru_cache(maxsize=4096)
def _key_is_secret(key: str, extra: Optional[re.Pattern]) -> bool:
    """Decide whether a key name from downloaded data denotes a secret.

    Key names are openQA job setting names (from the job details API
    response, e.g. ``SCC_REGCODE``) or environment variable names
    exported to the test (as echoed in worker/serial logs, e.g.
    ``JOBTOKEN=...``). Checked in order: the ``_HIDE_SECRETS_REGEX``
    setting is always exempt (its value names variables, it is not
    one); then the built-ins, the :func:`is_secret_key` stems plus the
    client.conf INI words ``secret``/``apisecret``/``api_secret``;
    then ``extra_key_regex``, strictly additive. Deciding whether a
    matched value is safe to keep
    (:func:`_is_known_non_secret`) is the caller's job, not this
    function's.

    Results are memoized per (key, extra) via functools.lru_cache.
    """
    if key == _HIDE_SECRETS_REGEX_KEY:
        return False
    if is_secret_key(key) or key.lower() in _INI_SECRET_KEYS:
        return True
    return extra is not None and bool(extra.search(key))


def _marker_for_key(key: str) -> str:
    """Marker name recorded when a key's value is redacted.

    The name says what kind of secret was removed, keeping redacted
    logs informative: the openQA per-job token (``JOBTOKEN``, used to
    download job assets via ``api_token=...`` URLs) gets the dedicated
    ``job-token`` marker; every other secret key gets the generic
    ``keyed-assignment``.
    """
    return "job-token" if key.upper() == "JOBTOKEN" else "keyed-assignment"


def _rule_keyed_assignment(
    line: str, counts: Counter, extra: Optional[re.Pattern] = None
) -> str:
    """General-case rule, runs last: redact secret values in key assignments.

    The other stages each target one fixed shape (service token
    prefixes, URLs, auth headers, CLI flags, XML tags); this one
    catches any remaining ``key=value`` / ``key: value`` /
    ``key => value`` whose key name denotes a secret (JSON, shell
    env, Perl hashes, INI).

    Key suffixes are tested longest first (the full key is suffix 0);
    the first suffix that is a secret key is redacted with its own
    marker. That is why ``xJOBTOKEN=...`` and ``APW=...`` are caught
    although their full keys are not secret names. Digits cannot start
    a key, so suffixes starting with one are skipped.
    """
    parts: list[str] = []
    pos = 0
    while (m := _KEY_ASSIGN_RE.search(line, pos)) is not None:
        key, mid, val = m.group("key"), m.group("mid"), m.group("val")
        quoted = len(val) > 1 and val[0] == val[-1] and val[0] in "\"'"
        inner = val[1:-1] if quoted else val
        # A marker or known non-secret value cannot be redacted under
        # any suffix either, so no suffix test is needed.
        val_safe = MARKER_RE.fullmatch(inner) or _is_known_non_secret(inner)
        hit = None
        if not val_safe:
            for i, c in enumerate(key):
                if (c == "_" or c.isalpha()) and _key_is_secret(key[i:], extra):
                    hit = i
                    break
        if hit is None:
            parts.append(line[pos : m.start("val")])
            pos = m.start("val")
            continue
        skey = key[hit:]
        quote = val[0] if quoted else ""
        marker = f"[REDACTED:{_marker_for_key(skey)}]"
        counts[f"redacted:{_marker_for_key(skey)}"] += 1
        parts.append(line[pos : m.start("key") + hit])
        parts.append(f"{skey}{mid}{quote}{marker}{quote}")
        pos = m.end()
    parts.append(line[pos:])
    return "".join(parts)


# Line rules, applied by redact_text in this order: service tokens,
# the _SECRET_VALUE_RULES table, openQA API flags, XML tags, and finally
# keyed assignments (the general case).

# Service tokens with a fixed public prefix: the prefix alone
# identifies the token, so the whole token is replaced. Runs before
# the URL rules so a prefixed token in a URL keeps its specific marker.
_PREFIX_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"ghp_[A-Za-z0-9]{16,}"), "github-token"),
    (re.compile(r"glpat-[A-Za-z0-9\-]{8,}"), "gitlab-token"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "aws-key-id"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"), "slack-token"),
    (re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/]+"), "slack-webhook"),
    # Dots included: legacy JWT-style tokens are multi-segment, and a
    # half-redacted live token is worse than an unredacted one.
    (re.compile(r"ya29\.[A-Za-z0-9_.\-]+"), "google-oauth-token"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{35}"), "google-api-key"),
]


def _rule_service_tokens(line: str, counts: Counter) -> str:
    """Service tokens with a fixed public prefix (ghp_, glpat-, AKIA,
    xox*, ya29., AIza)."""
    for pattern, name in _PREFIX_RULES:
        if pattern.search(line):
            counts[f"redacted:{name}"] += len(pattern.findall(line))
            line = pattern.sub(f"[REDACTED:{name}]", line)
    return line


_REGCMD_RE = re.compile(
    r"(\b(?:SUSEConnect|registercloudguest)\b[^\n]*?\s(?:-r|--regcode)(?:\s+|=))(\S+)"
)
_URL_USERINFO_RE = re.compile(r"(\bhttps?://[^/\s:@\[]+:)([^@\s]+)@")
# Bare URL token without userinfo colon (https://token@host).
_URL_TOKEN_RE = re.compile(r"(\bhttps?://)([^@/\s:]+)@")
_JOB_TOKEN_URL_RE = re.compile(r"(api_token=)(\S+)")
_BEARER_RE = re.compile(r"(Authorization\s*:\s*Bearer\s+)([^\s\"']+)", re.I)
_API_KEY_HEADER_RE = re.compile(r"(X-Api-Key\s*:\s*)([^\s\"']+)", re.I)
_CURL_U_RE = re.compile(r"(\bcurl\b[^\n]*?\s-u\s+[^:\s]+:)([^\s\"']+)")
# Only tools whose -p flag takes a password: wget -p means
# "page requisites" and psql -p means "port number".
_P_FLAG_RE = re.compile(r"(\b(?:curl|mysql|sshpass)\b[^\n]*?\s-p\s+)(\S+)")
_IPMI_P_RE = re.compile(r"(\bipmitool\b[^\n]*?\s-P\s+)(\S+)")

# Structural rule table, in application order: (precheck, pattern,
# marker, literal suffix after the marker). Group 1 of every pattern
# is the text kept before the secret, group 2 is the secret itself.
# The precheck is a necessary condition for the pattern to match,
# tested against the lowercased line; it skips the lazy patterns
# on lines that cannot match.
_SECRET_VALUE_RULES: tuple[tuple[Callable[[str], bool], re.Pattern, str, str], ...] = (
    # SUSEConnect / registercloudguest -r|--regcode <regcode>
    (
        lambda low: "suseconnect" in low or "registercloudguest" in low,
        _REGCMD_RE,
        "regcode",
        "",
    ),
    # https://user:pass@host: username kept (identity, not a secret)
    (lambda low: "://" in low and "@" in low, _URL_USERINFO_RE, "url-userinfo", "@"),
    # https://token@host: bare token, no userinfo colon
    (lambda low: "://" in low and "@" in low, _URL_TOKEN_RE, "url-token", "@"),
    # openQA asset URLs: ?api_token=<job token>
    (lambda low: "api_token=" in low, _JOB_TOKEN_URL_RE, "job-token", ""),
    # HTTP auth headers
    (
        lambda low: "authorization" in low and "bearer" in low,
        _BEARER_RE,
        "auth-header",
        "",
    ),
    (lambda low: "x-api-key" in low, _API_KEY_HEADER_RE, "api-key-header", ""),
    # Command-line credentials: curl -u user:pass, -p/-P <password>
    (lambda low: "curl" in low and "-u" in low, _CURL_U_RE, "curl-user", ""),
    (
        lambda low: (
            ("curl" in low or "mysql" in low or "sshpass" in low) and "-p" in low
        ),
        _P_FLAG_RE,
        "password-flag",
        "",
    ),
    (lambda low: "ipmitool" in low and "-p" in low, _IPMI_P_RE, "password-flag", ""),
)


def _apply_secret_value_rules(
    line: str,
    counts: Counter,
    rules: tuple[tuple[Callable[[str], bool], re.Pattern, str, str], ...],
) -> str:
    """Apply the rule table: replace group 2 with [REDACTED:<marker>].

    Each rule's precheck (a necessary condition for its pattern,
    checked once per line against the lowercased text) runs first, so
    the lazy patterns are only evaluated on lines that can match.
    Shell variable values ($...) and existing markers are skipped,
    which keeps re-redaction idempotent.
    """
    low = line.lower()
    for precheck, pattern, marker, suffix in rules:
        if not precheck(low):
            continue

        def sub(m: re.Match, marker: str = marker, suffix: str = suffix) -> str:
            value = m.group(2)
            if value.startswith("$") or value.startswith("[REDACTED:"):
                return m.group(0)
            counts[f"redacted:{marker}"] += 1
            return m.group(1) + f"[REDACTED:{marker}]" + suffix

        line = pattern.sub(sub, line)
    return line


# openQA worker/client API credentials passed on the command line:
# --apikey / --apisecret, literal values only. Marker depends on the
# matched flag, hence outside the table.
_OPENQA_API_FLAG_RE = re.compile(r"((?:--api[-_]?key|--api[-_]?secret)(?:\s+|=))(\S+)")


def _rule_openqa_api_flags(line: str, counts: Counter) -> str:
    """--apikey / --apisecret literal values; $var values stay untouched."""

    def sub(m: re.Match) -> str:
        if m.group(2).startswith("$") or m.group(2).startswith("[REDACTED:"):
            return m.group(0)
        name = "openqa-api-secret" if "secret" in m.group(1) else "openqa-api-key"
        counts[f"redacted:{name}"] += 1
        return m.group(1) + f"[REDACTED:{name}]"

    return _OPENQA_API_FLAG_RE.sub(sub, line)


_XML_TAG_RE = re.compile(
    r"(<(?:password|passwd|pwd|secret|token|reg[_-]?code|api[_-]?key|credential)s?>)"
    r"([^<]+)"
    r"(</)",
    re.I,
)


def _rule_xml_tags(line: str, counts: Counter) -> str:
    """Secret values in same-line XML tags (<password>, <reg_code>, ...)."""

    def sub(m: re.Match) -> str:
        if m.group(2).strip().startswith("[REDACTED:"):
            return m.group(0)
        counts["redacted:keyed-assignment"] += 1
        return m.group(1) + "[REDACTED:keyed-assignment]" + m.group(3)

    return _XML_TAG_RE.sub(sub, line)


# Fast substring pre-filter: lines without any trigger skip regex work.
# Must list every literal prefix from _PREFIX_RULES, else silent miss.
TRIGGERS = (
    "regcode",
    "reg_exts",
    "code",
    "password",
    "passwd",
    "secret",
    "token",
    "credential",
    "api_key",
    "apikey",
    "pwd",
    "suseconnect",
    "registercloudguest",
    "--regcode",
    "-r ",
    "ghp_",
    "glpat-",
    "akia",
    "xoxb-",
    "ya29.",
    "aiza",
    "hooks.slack.com",
    "authorization",
    "bearer",
    "x-api-key",
    "curl",
    "ipmitool",
    "private key",
    "://",
)

_PEM_BEGIN_RE = re.compile(r"^\s*-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PEM_END_RE = re.compile(r"^\s*-----END [A-Z ]*PRIVATE KEY-----")
_LINE_TERMINATOR_RE = re.compile(r"(\r?\n)$")


def redact_text(
    text: str, extra_key_regex: Optional[str] = None
) -> tuple[str, Counter]:
    """Redact secrets in a block of text.

    Args:
        text: Raw text content (e.g. a downloaded log file).
        extra_key_regex: Optional regex naming additional secret variables,
            mirroring the instance's ``_HIDE_SECRETS_REGEX`` job setting.
            Invalid or over-long patterns are ignored. When set, it also acts
            as an extra per-line trigger.

    Returns:
        Tuple of (redacted text, Counter of redactions by marker name).
        Line count is always preserved.
    """
    extra = _compile_extra(extra_key_regex)
    counts: Counter = Counter()
    out: list[str] = []
    in_pem = False

    for line in text.splitlines(keepends=True):
        # PEM private key blocks: blank body lines, keep header/footer so
        # line numbering of surrounding log context is preserved.
        if in_pem:
            if _PEM_END_RE.match(line):
                in_pem = False
                out.append(line)
            else:
                term = _LINE_TERMINATOR_RE.search(line)
                out.append(term.group(1) if term else "")
                counts["redacted:pem-private-key"] += 1
            continue
        if _PEM_BEGIN_RE.match(line):
            in_pem = True
            out.append(line)
            continue

        low = line.lower()
        triggered = any(trigger in low for trigger in TRIGGERS)
        if extra is not None:
            triggered = triggered or bool(extra.search(line))
        if not triggered:
            out.append(line)
            continue

        line = _rule_service_tokens(line, counts)
        line = _apply_secret_value_rules(line, counts, _SECRET_VALUE_RULES)
        line = _rule_openqa_api_flags(line, counts)
        line = _rule_xml_tags(line, counts)
        line = _rule_keyed_assignment(line, counts, extra)
        out.append(line)

    return "".join(out), counts


def redact_job_details(
    data: dict[str, Any], extra_key_regex: Optional[str] = None
) -> dict[str, Any]:
    """Redact secret-looking values in an openQA job details dict.

    Walks the structure recursively; string values whose key name denotes
    a secret are replaced with a ``[REDACTED:...]`` marker. Idempotent.

    Args:
        data: Parsed job details as returned by the openQA API.
        extra_key_regex: Optional regex naming additional secret variables,
            mirroring the instance's ``_HIDE_SECRETS_REGEX`` job setting.
            Invalid or over-long patterns are ignored. The
            ``_HIDE_SECRETS_REGEX`` setting itself is never redacted.

    Returns:
        New dict with secret values replaced (input is not mutated).
    """
    extra = _compile_extra(extra_key_regex)
    counts: Counter = Counter()

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            result: dict[str, Any] = {}
            for key, value in node.items():
                if (
                    isinstance(key, str)
                    and isinstance(value, str)
                    and _key_is_secret(key, extra)
                    and not MARKER_RE.fullmatch(value)
                    and not _is_known_non_secret(value)
                ):
                    marker = f"[REDACTED:{_marker_for_key(key)}]"
                    counts[f"redacted:{_marker_for_key(key)}"] += 1
                    result[key] = marker
                else:
                    result[key] = walk(value)
            return result
        if isinstance(node, list):
            return [walk(item) for item in node]
        return node

    return walk(data)


def redact_file(path: str, extra_key_regex: Optional[str] = None) -> bool:
    """Redact secrets in a file in place, if it is UTF-8 text.

    Binary files (screenshots, videos, dumps) are detected via
    ``UnicodeDecodeError`` and left untouched.

    Args:
        path: Path to the file to sanitize.
        extra_key_regex: Optional regex naming additional secret variables,
            see :func:`redact_text`.

    Returns:
        bool: True if the file was modified, False otherwise (binary
        or clean).

    Raises:
        OSError: If the file cannot be read or written (missing file,
            permission denied, disk full). A file that is not valid
            UTF-8 is not an error: it is treated as binary, left
            untouched, and yields False.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            original = fh.read()
    except UnicodeDecodeError:
        return False

    redacted, _ = redact_text(original, extra_key_regex)
    if redacted != original:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(redacted)
        return True
    return False


def contains_redaction_markers(text: str) -> bool:
    """Return True if the text already contains [REDACTED:...] markers.

    Args:
        text: Content to inspect (e.g. a cached log file or job
            details serialized to text).

    Returns:
        bool: True if at least one redaction marker is present.
    """
    return bool(MARKER_RE.search(text))


def file_contains_redaction_markers(path: str) -> bool:
    """Return True if a file already contains [REDACTED:...] markers.

    Read-only variant of :func:`contains_redaction_markers` for files.
    A file that cannot be read or is not valid UTF-8 (binary) reports
    False: this check feeds warning messages, so it must never raise.

    Args:
        path: Path to the file to inspect (e.g. a cached log).

    Returns:
        bool: True if at least one redaction marker is present.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            return contains_redaction_markers(fh.read())
    except (OSError, UnicodeDecodeError):
        return False

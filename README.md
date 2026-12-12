# openQA log local

Library and cli to locally collect and inspect logs from openQA

File will be locally cached on disk, downloaded and read transparently.

## Dependency

This package internally depend on [openQA-python-client](https://github.com/os-autoinst/openQA-python-client): please refer to
documentation about openQA autentication.


## Installation

```bash
pip install openqa_log_local
```

To install the package from the source code you can use `uv`:

```bash
uv pip install -e .
```

## Usage

### Library

To use the library in your Python project, you first need to import the `openQA_log_local` class:

```python
from openqa_log_local import openQA_log_local
```

Then, you can create an instance of the class, providing the openQA host as either a bare hostname or a full URL with scheme:

```python
oll = openQA_log_local(host='openqa.opensuse.org')

# Or with an explicit scheme (skips HTTPS/HTTP auto-detection):
oll = openQA_log_local(host='http://openqa.opensuse.org')

# Get job details
log_details = oll.get_details(job_id=1234)

# Get a list of log files associated to an openQA job.
# No download any log file yet.
log_list = oll.get_log_list(job_id=1234)
log_txt_list = oll.get_log_list(job_id=4567, name_pattern=r".*\\.txt")

# Get absolute path with filename of a single log file from the cache.
# The file is downloaded to the cache if not already available locally.
log_filename = oll.get_log_filename(job_id=1234, filename=log_list[3])
```

Cache can be configured:

```python
oll = openQA_log_local(
    host='openqa.opensuse.org',
    cache_location='/home/user/.openqa_cache',
    max_size=100000,
    time_to_live=3600)
```

... but also ignored and always refreshed :

```python
oll = openQA_log_local(host='openqa.opensuse.org', time_to_live=0)
```


### CLI

The package also provides a command-line interface (CLI) for interacting with openQA logs.

To see INFO and DEBUG messages, you can use the `--log-level` option:
```bash
uv run openqa-log-local --host openqa.opensuse.org --log-level INFO get-log-list --job-id 1234
```

This will show messages indicating whether there was a cache hit or miss.

#### Get Job Details

```bash
openqa-log-local --host openqa.opensuse.org get-details --job-id 1234
```

Run via `uv` if you have used `uv` to install it

```bash
uv run openqa-log-local --host openqa.opensuse.org get-details --job-id 1234
```

#### Get Log List

```bash
openqa-log-local --host openqa.opensuse.org get-log-list --job-id 1234
```

To filter log files by name pattern:

```bash
openqa-log-local --host openqa.opensuse.org get-log-list --job-id 1234 --name-pattern ".*txt"
```

#### Get Log Filename

```bash
openqa-log-local --host openqa.opensuse.org get-log-filename --job-id 1234 --filename autoinst-log.txt
```

## Secret redaction

By default, secrets are redacted from job details and from downloaded text log files (including `vars.json`). Each secret is replaced by a marker such as `[REDACTED:job-token]` or `[REDACTED:regcode]`. Binary files such as screenshots and videos are not changed.

To disable redaction:

- CLI: `--redact/--no-redact` is a global option, so it goes before the subcommand:

  ```bash
  openqa-log-local --host openqa.opensuse.org --no-redact get-details --job-id 1234
  ```

- Library:

  ```python
  oll = openQA_log_local(host='openqa.opensuse.org', redact=False)
  ```

A job's `_HIDE_SECRETS_REGEX` setting is respected: it can add rules, never remove them.

Cache entries that were stored unredacted are redacted in place the next time they are read (`get-details` / `get_details()` for job details, `get-log-filename` / `get_log_filename()` for log files) with redaction enabled. Redacted entries cannot be restored; delete the cache entry to download it again (see [Cache location](#cache-location)).

Redaction is best effort: it catches credentials with a recognizable shape. A credential that leaked still needs rotating.

## Cache location

The CLI always caches in `./.cache`, relative to the current working directory. The library defaults to the same location; `cache_location` changes it.

Layout:

- `.cache/<host>/<job_id>.json`: job details and log list.
- `.cache/<host>/<job_id>/<filename>`: each log file.

To refresh a job, delete both paths for that job.



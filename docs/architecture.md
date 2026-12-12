# Architecture

Five modules in `src/openqa_log_local/`:

- `main.py`: `openQA_log_local`, the public API; the only module that calls the others.
- `client.py`: `openQAClientWrapper` around `openqa-client`. HTTPS→HTTP auto-detection,
  request timeouts, short retries; raises `openQAClient*Error`.
- `cache.py`: `openQACache`. Reads and writes **Job Metadata**; gives the **Cached Log Path**.
  Never reads or writes **Log File** content.
- `redact.py`: **Redaction** of **Job Details** and text **Log Files**.
- `cli.py`: `click` CLI over `openQA_log_local`.

## Data flow

The library offers three operations. The CLI has one command for each.

|                     | Job Details                    | Log List                                | Log File                          |
|---------------------|--------------------------------|-----------------------------------------|-----------------------------------|
| Library             | `get_details(job_id)`          | `get_log_list(job_id, name_pattern)`    | `get_log_filename(job_id, name)`  |
| CLI                 | `get-details`                  | `get-log-list`                          | `get-log-filename`                |
| Returns / prints    | the **Job Details** (JSON)     | the **Log File Names**                  | the **Cached Log Path**           |
| Fetched from        | `/api/v1/jobs/<job_id>`        | `/tests/<job_id>/downloads_ajax`        | `/tests/<job_id>/file/<name>`     |
| Stored at           | `.cache/<host>/<job_id>.json`  | `.cache/<host>/<job_id>.json`           | `.cache/<host>/<job_id>/<name>`   |

All three follow one rule: **look on disk first; contact the openQA Instance only for
what is missing; store what was fetched; then answer from the cache.**

The operations build on each other. To get a Log File you need its job's Log List,
and to get a Log List you need the job's Job Details. On an empty cache, one
`get-log-filename` therefore makes three requests. After that it makes none.

### Job Details

- On disk: returned. No server contact.
- Missing: fetched, stored, returned. Only **Done Jobs** are stored. For any other job,
  nothing is stored and nothing is returned.

### Log List

- On disk: returned. No server contact.
- Missing: get the Job Details first (this validates the job), then fetch the Log List,
  store it and return it.

### Log File

- Get the Log List first. If the name is not in it, nothing is returned.
- On disk: its path is returned. No server contact.
- Missing: downloaded into the cache, then its path is returned.

### Redaction

With Redaction on (the default):
- Everything stored in the cache is redacted.
- Everything read back from the cache is redacted again if it is **Unredacted** (**Healing**).

With `--no-redact` / `redact=False`, nothing is redacted. A warning says when a cached entry
already contains **Redaction Markers**.

## Log File content never reaches the terminal

- No operation returns **Log File** content, only a **Cached Log Path**.
- The CLI prints **Job Details**, **Log File Names** and paths. It never prints a **Log File**.

Users open the file with their own tools (`less`, `grep`, an agent). So what is on disk is
what gets read, and this is why **Redaction** happens when data enters the cache,
not when it is shown.

Note: `time_to_live=0` skips the cache: every operation fetches again and overwrites.

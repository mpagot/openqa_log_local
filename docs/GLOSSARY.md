# openqa-log-local

Collects the data and log files of openQA jobs into a local on-disk cache, so they can be inspected repeatedly without downloading them again.

## Language

**openQA Instance**:
One openQA deployment that runs jobs and publishes their results, identified by its host (a hostname, optionally with a scheme).
_Avoid_: server, openQA server, hostname, openQA host

**Done Job**:
A job whose openQA state is `done`, whatever its result (passed, failed, incomplete); only **Done Jobs** are collected, because their data no longer changes.
_Avoid_: completed job, finished job

**Job Details**:
The record an **openQA Instance** holds for one job: its identity, state, result, timing, parent and child jobs, the openQA assets it used, and its **Job Settings**.
_Avoid_: log details, job info, metadata

**Job Setting**:
A named value that configures a job. It has a value fixed at job creation, held in the **Job Details**, and a value actually used at runtime, recorded in the `vars.json` **Log File**; the two can differ.
_Avoid_: variable, test variable, test setting, env var

**`_HIDE_SECRETS_REGEX`**:
A **Job Setting** whose value is a regular expression naming further **Secret Settings**; it can be set per job or instance-wide. It names secrets but is not one itself.
_Avoid_: extra key regex, instance regex

**Job Token**:
The per-job credential (`JOBTOKEN`) a worker uses to talk to its **openQA Instance**; a **Secret** that commonly appears in `vars.json` and `worker-log.txt`.

**Job Metadata**:
Everything cached about one job except the content of its **Log Files**: its **Job Details** and, once known, its **Log List**.
_Avoid_: using "metadata" as a synonym for **Job Details**

**Log File**:
Any file an **openQA Instance** offers for download from a job's result page, whatever its format: text logs, `vars.json`, screenshots, videos, archives.
_Avoid_: asset, artifact, result file

**Log File Name**:
The name under which an **openQA Instance** lists a **Log File**, for example `autoinst-log.txt`.
_Avoid_: log filename (when a local path is meant)

**Log List**:
The **Log File Names** an **openQA Instance** offers for one job. Having a **Log List** says which **Log Files** exist; it does not mean any of them is cached.

**Cache Entry**:
One cached item: either the **Job Metadata** of a job, or one **Log File**. A **Log File** entry always depends on the **Job Metadata** entry of its job, whose **Log List** must name it; **Job Metadata** can exist without any **Log File** entries.

**Cached Log Path**:
The absolute local location of a cached **Log File**.
_Avoid_: log filename

**Secret**:
A credential-shaped value, such as a password, registration code, token or private key.
_Avoid_: credential, password (too narrow)

**Secret Setting**:
A **Job Setting** whose name marks its value as a **Secret**, either through the **Built-in Rules** or through the job's **`_HIDE_SECRETS_REGEX`**. **`_HIDE_SECRETS_REGEX`** itself is never a **Secret Setting**.
_Avoid_: secret key, secret variable, sensitive setting

**Redaction**:
Replacing each recognized **Secret** in **Job Details** and text **Log Files** with a **Redaction Marker**. It is a mitigation, not a security boundary: a leaked **Secret** still needs rotating.
_Avoid_: masking, hiding; and calling **openQA Secret Hiding** "redaction"

**Redaction Marker**:
The placeholder `[REDACTED:<kind>]` that replaces a **Secret**, where `<kind>` names what sort of **Secret** was removed (for example `job-token`, `regcode`).

**Built-in Rules**:
The **Secret** shapes this tool recognizes on its own, without any help from the **openQA Instance**. **`_HIDE_SECRETS_REGEX`** can only add to them, never weaken them.

**Unredacted**:
Content that has not gone through **Redaction**, either on purpose or because it was cached before **Redaction** existed.
_Avoid_: raw, plaintext

**Healing**:
Applying **Redaction** to an **Unredacted** **Cache Entry** the next time it is read with **Redaction** enabled.

**openQA Secret Hiding**:
The **openQA Instance**'s own suppression of **Secret Settings** (names matching `^_SECRET_`, `_PASSWORD`, or **`_HIDE_SECRETS_REGEX`**) in its own logs, web UI and `vars.json`. It does not cover everything this tool downloads, which is why **Redaction** exists.
_Avoid_: redaction

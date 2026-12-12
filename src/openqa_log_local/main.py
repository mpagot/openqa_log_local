"""Main module orchestrating client and cache for openQA log management."""

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from .client import openQAClientWrapper, openQAClientLogDownloadError
from .cache import openQACache
from .redact import (
    contains_redaction_markers,
    extract_hide_secrets_regex,
    file_contains_redaction_markers,
    redact_file,
    redact_job_details,
)


class openQA_log_local:
    """Main class for the openqa_log_local library.

    This class provides the main interface for interacting with the library.
    It orchestrates the client and cache to provide a seamless experience.
    """

    def __init__(
        self,
        host: str,
        cache_location: Optional[str] = ".cache",
        max_size: Optional[int] = 1024 * 1024 * 100,  # 100 MB
        time_to_live: Optional[int] = -1,
        logger: Optional[logging.Logger] = None,
        redact: bool = True,
    ):
        """Initializes the openQA_log_local library.

        Args:
            host (str): The openQA host, either a bare hostname
                (e.g. 'openqa.opensuse.org') or a full URL with scheme
                (e.g. 'http://openqa.opensuse.org').  When a scheme is
                provided, HTTPS/HTTP auto-detection is skipped.
            cache_location (Optional[str]): The directory to store cached logs.
                                        Defaults to ".cache".
            max_size (Optional[int]): The maximum size of the cache in bytes.
                                  Cannot be negative. Defaults to 100MB.
            time_to_live (Optional[int]): The time in seconds after which cached
                                        data is considered stale. -1 means
                                        data never expires, 0 means data is
                                        always refreshed. Cannot be smaller
                                        than -1. Defaults to -1.
            logger (Optional[logging.Logger]): A logger instance. If None, a
                                             new one is created.
            redact (bool): Whether to redact secrets from downloaded logs
                and job details. Defaults to True.

        Raises:
            ValueError: If any of the arguments have invalid values.
        """
        if logger is None:
            self.logger = logging.getLogger(__name__)
        else:
            self.logger = logger

        self.redact = redact

        # Parse host: accept both bare hostnames and full URLs with scheme.
        scheme: Optional[str] = None
        if not host or not host.strip():
            raise ValueError(f"Invalid host value: '{host}'")

        if "://" in host:
            parsed = urlparse(host)
            if parsed.scheme not in ("http", "https"):
                raise ValueError(f"Invalid host value: '{host}'")
            if not parsed.hostname:
                raise ValueError(f"Invalid host value: '{host}'")
            if parsed.path and parsed.path != "/":
                raise ValueError(f"Invalid host value: '{host}'")
            hostname = parsed.hostname
            if parsed.port:
                hostname = f"{hostname}:{parsed.port}"
            scheme = parsed.scheme
        else:
            if "/" in host or "\\" in host:
                raise ValueError(f"Invalid host value: '{host}'")
            hostname = host

        self.hostname = hostname
        self.client = openQAClientWrapper(self.hostname, self.logger, scheme=scheme)

        cl = (
            cache_location
            if cache_location is not None and len(cache_location) > 0
            else ".cache"
        )

        ms = max_size if max_size is not None else 1024 * 1024 * 100
        if ms < 0:
            raise ValueError("max_size cannot be negative")

        tl = time_to_live if time_to_live is not None else -1
        if tl < -1:
            raise ValueError("time_to_live cannot be smaller than -1")

        self.cache = openQACache(
            cl,
            self.hostname,  # Pass clean hostname to cache
            ms,
            tl,
            self.logger,
        )

    def _job_hide_secrets_regex(self, job_id: str) -> Optional[str]:
        """Return the job's _HIDE_SECRETS_REGEX from the cached details,
        or None if they are not cached (built-in rules only then).

        Cache-only lookup: never contacts the server.
        """
        cached = self.cache.get_job_details(job_id)
        if not cached:
            self.logger.debug(
                "Job %s details not in cache; applying built-in redaction rules only.",
                job_id,
            )
            return None
        return extract_hide_secrets_regex(cached)

    def _redact_cached_file(self, job_id: str, filename: str, path: str) -> None:
        """Redact a cached log file in place (idempotent).

        On the write path the file was just downloaded; on the read path
        this heals raw entries left behind by an earlier --no-redact run
        or a pre-upgrade cache.
        """
        if not os.path.exists(path):
            return
        if redact_file(path, self._job_hide_secrets_regex(job_id)):
            self.logger.info(
                "Healed cached log '%s' for job %s: file was not fully redacted.",
                filename,
                job_id,
            )

    def get_details(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Get job details for a specific openQA job.

        Start looking for in the cache and eventually fall back to fetch from openQA.
        If sucesfully fetched from opnQA, the data is saved in the cache.

        Redaction (when enabled) is applied before caching and again,
        idempotently, on cache hits, so a raw entry left by an earlier
        --no-redact run is sanitized the next time it is read.

        Args:
            job_id (str): The job ID.

        Returns:
            Optional[Dict[str, Any]]: A dictionary containing job details,
            or None if the job is not found.
        """
        data: Optional[Dict[str, Any]] = None
        data = self.cache.get_job_details(job_id)
        if data:
            self.logger.info("Cache hit for job %s details", job_id)
            if self.redact:
                # Idempotent re-application; the _HIDE_SECRETS_REGEX
                # setting survives redaction, so it can be re-extracted
                # from the cached copy. If the re-redaction changed
                # anything, the cached entry was raw (earlier --no-redact
                # run or pre-upgrade cache): heal the cache file too, so
                # raw bytes do not persist past a default-mode touch.
                # Extract from the data already loaded above; the setting
                # key is exempt, so it works on raw and redacted copies.
                redacted = redact_job_details(data, extract_hide_secrets_regex(data))
                if redacted != data:
                    self.cache.write_details(job_id, redacted)
                    self.logger.info(
                        "Healed cached details for job %s: entry was not fully redacted.",
                        job_id,
                    )
                data = redacted
            elif contains_redaction_markers(json.dumps(data)):
                self.logger.warning(
                    "Cached details for job %s are already redacted; "
                    "delete the cache entry to fetch the unredacted data.",
                    job_id,
                )
            return data
        self.logger.info("Cache miss for job %s details", job_id)
        data = self.client.get_job_details(job_id)
        if not data or data.get("state", "UNKNOWN") != "done":
            self.logger.error(
                "Data missing or invalid (job has not to be running) on openQA %s too for job %s details",
                self.hostname,
                job_id,
            )
            return None
        if self.redact:
            # Extract the instance regex from the raw data before
            # redacting; the setting key is exempt, so it survives.
            data = redact_job_details(data, extract_hide_secrets_regex(data))
        self.logger.info("Write details to cache")
        self.cache.write_details(job_id, data)
        return data

    def get_log_list(
        self, job_id: str, name_pattern: Optional[str] = None
    ) -> List[str]:
        """Get a list of log files associated to an openQA job.

        This method does not download any log files.

        Side effects:
            On cache miss, job details are fetched and cached as part of
            validating the job before retrieving the log list.

        Args:
            job_id (str): The job ID.
            name_pattern (Optional[str]): A regex pattern to filter log files by name.

        Returns:
            List[str]: A list of log file names. List can be empty.
        """
        log_list: Optional[List[str]] = self.cache.get_log_list(job_id)
        if not log_list:
            self.logger.info("Cache miss for job %s log list.", job_id)
            # As we are going to fetch the list from the server,
            # first check if cache already knows anything (details)
            # about the job_id. Doing that via main.py get_details
            # ensure that both cache and openQA sever are inspected;
            # this can have details to be saved in cache as side effect.
            details = self.get_details(job_id)
            if details is None:
                return []
            # Now that we know that there's a job with job_id,
            # and it is in the right state...
            log_list = self.client.get_log_list(job_id)
            if not log_list:
                self.logger.info(
                    "Cache miss and data missing on openQA too for job %s log list",
                    job_id,
                )
                return []
            # we can save the log_list in cache as we already know,
            # by the previous get_details call, that
            # list is about a valid job in proper state "done"
            self.cache.write_log_list(job_id, log_list)
        if name_pattern:
            regex = re.compile(name_pattern)
            log_list = [item for item in log_list if regex.match(item)]
        return log_list

    def get_log_filename(self, job_id: str, filename: str) -> Optional[str]:
        """Get absolute path with filename of a single log file from the cache.

        The file is downloaded to the cache if not already available locally.
        It first checks if the file exists before attempting to download.

        Side effects:
            On cache miss, job details and the log list are fetched and cached
            as part of validating the job and the log file name.

        Args:
            job_id (str): The job ID.
            filename (str): The name of the log file.

        Returns:
            Optional[str]: The absolute path to the cached log file, or None if not found.
        """
        # Check if the log file exists before attempting to download
        if not self.get_log_list(job_id, name_pattern=f"^{re.escape(filename)}$"):
            self.logger.warning(
                "Log file '%s' not found in the list of available logs for job %s.",
                filename,
                job_id,
            )
            return None

        # Proceed with checking cache and downloading if necessary
        cached_path = self.cache.get_log_filename(job_id, filename)
        if cached_path:
            if self.redact:
                self._redact_cached_file(job_id, filename, cached_path)
            elif file_contains_redaction_markers(cached_path):
                self.logger.warning(
                    "Cached log '%s' for job %s is already redacted; "
                    "delete the cache entry to fetch the unredacted data.",
                    filename,
                    job_id,
                )
            return cached_path

        # If not in cache, download it
        self.logger.info("Log file '%s' not in cache. Downloading.", filename)
        details = self.get_details(job_id)
        if not details or details.get("state") != "done":
            self.logger.warning(
                "Job %s is not in 'done' state. Log file '%s' will not be downloaded. details:%s",
                job_id,
                filename,
                details,
            )
            return None

        # False means "gimme the path even if the file does not exist in the cache folder yet"
        destination_path = self.cache.get_log_filename(job_id, filename, False)
        if destination_path is None:
            self.logger.error(
                "Could not determine destination path for log '%s' in job %s",
                filename,
                job_id,
            )
            return None
        try:
            self.client.download_log_to_file(job_id, filename, destination_path)
        except openQAClientLogDownloadError as e:
            self.logger.error(e)
            return None
        if self.redact:
            # Details are in cache at this point (fetched above), so the
            # instance regex is always available on the write path.
            self._redact_cached_file(job_id, filename, destination_path)
        return self.cache.get_log_filename(job_id, filename)

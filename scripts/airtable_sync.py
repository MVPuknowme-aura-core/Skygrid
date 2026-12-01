#!/usr/bin/env python3
"""Fetch the documented SKYGRID Airtable dataset without publishing partial data."""

import argparse
import http.client
import json
import math
import os
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


EXPECTED_BASE_ID = "appg4cfKNcNqOtOdd"
TABLE_IDS = {
    "Projects": "tblqpwPkbnNPFx2js",
    "Tasks": "tblMOg5MmjSN5JFxv",
    "Team Members": "tblHpP3nnaXfwVxMk",
    "Milestones": "tblM2FiIZA7qfTOjC",
    "Phenomena Log": "tblvLH5Oq0PuxTlnd",
}
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class AirtableSyncError(RuntimeError):
    """An actionable error whose message contains no credentials or response data."""


@dataclass(frozen=True)
class SyncConfig:
    token: str = field(repr=False)
    base_id: str
    table_id: str
    request_timeout: float = 30.0
    total_timeout: float = 240.0
    min_interval: float = 0.25
    max_retries: int = 3
    max_pages: int = 1000
    max_records: int = 100000
    max_response_bytes: int = 8 * 1024 * 1024
    max_total_bytes: int = 64 * 1024 * 1024


def _validate_config(config):
    if not isinstance(config.token, str) or not config.token or any(
        ord(character) < 33 or ord(character) > 126 for character in config.token
    ):
        raise AirtableSyncError("AIRTABLE_API_KEY has an invalid format.")
    if config.base_id != EXPECTED_BASE_ID:
        raise AirtableSyncError("AIRTABLE_BASE_ID does not match the documented SKYGRID base.")
    if config.table_id not in TABLE_IDS.values():
        raise AirtableSyncError("AIRTABLE_TABLE must identify a documented SKYGRID table.")
    for value in (config.request_timeout, config.total_timeout, config.min_interval):
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise AirtableSyncError("Request timing limits must be finite positive numbers.")
    if config.min_interval < 0.25:
        raise AirtableSyncError("Requests must be spaced by at least 0.25 seconds.")
    for value in (
        config.max_pages, config.max_records, config.max_response_bytes, config.max_total_bytes
    ):
        if type(value) is not int or value <= 0:
            raise AirtableSyncError("Response limits must be positive integers.")
    if type(config.max_retries) is not int or config.max_retries < 0:
        raise AirtableSyncError("The retry limit must be a nonnegative integer.")


def load_config(environ=None):
    environ = os.environ if environ is None else environ
    names = ("AIRTABLE_API_KEY", "AIRTABLE_BASE_ID", "AIRTABLE_TABLE")
    values = {name: environ.get(name, "") for name in names}
    missing = [name for name, value in values.items() if not isinstance(value, str) or not value.strip()]
    if missing:
        raise AirtableSyncError("Missing required configuration: " + ", ".join(missing))
    token, base_id, table = (values[name].strip() for name in names)
    config = SyncConfig(token, base_id, TABLE_IDS.get(table, table))
    _validate_config(config)
    return config


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        # urllib otherwise retains custom Authorization headers on redirects.
        return None


def _reject_json_constant(_value):
    raise ValueError("Nonstandard JSON number")


class _Fetcher:
    def __init__(self, config, opener, monotonic, sleep, wall_time):
        self.config = config
        self.open = opener or urllib.request.build_opener(NoRedirect()).open
        self.monotonic, self.sleep, self.wall_time = monotonic, sleep, wall_time
        self.deadline = monotonic() + config.total_timeout
        self.last_request = None
        self.total_bytes = 0

    def remaining(self):
        remaining = self.deadline - self.monotonic()
        if remaining <= 0:
            raise AirtableSyncError("Airtable sync exceeded its time budget.")
        return remaining

    def pause(self, delay):
        if delay >= self.remaining():
            raise AirtableSyncError("Airtable retry or pacing wait exceeds the remaining time budget.")
        if delay > 0:
            self.sleep(delay)
        self.remaining()

    def retry_delay(self, attempt, status, retry_after):
        delay = max(30.0 if status == 429 else 1.0, min(2.0 ** attempt, 30.0))
        if isinstance(retry_after, str):
            try:
                requested = float(retry_after)
            except ValueError:
                try:
                    date = parsedate_to_datetime(retry_after)
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=timezone.utc)
                    requested = date.timestamp() - self.wall_time()
                except (TypeError, ValueError, OverflowError):
                    requested = 0.0
            if math.isfinite(requested) and requested > 0:
                delay = max(delay, requested)
        return delay

    def page(self, url):
        for attempt in range(self.config.max_retries + 1):
            if self.last_request is not None:
                wait = self.last_request + self.config.min_interval - self.monotonic()
                if wait > 0:
                    self.pause(wait)
            timeout = min(self.config.request_timeout, self.remaining())
            request = urllib.request.Request(url, headers={
                "Authorization": "Bearer " + self.config.token,
                "Accept": "application/json",
            })
            self.last_request = self.monotonic()
            status, retry_after = None, None
            try:
                with self.open(request, timeout=timeout) as response:
                    response_url = getattr(response, "geturl", lambda: url)()
                    if response_url != url:
                        raise AirtableSyncError("Airtable redirects are not permitted.")
                    status = getattr(response, "status", 200)
                    if status != 200:
                        raise urllib.error.HTTPError(
                            url, status, "", getattr(response, "headers", None), None
                        )
                    raw = response.read(self.config.max_response_bytes + 1)
                self.remaining()
                if len(raw) > self.config.max_response_bytes:
                    raise AirtableSyncError("Airtable response exceeds the page size limit.")
                self.total_bytes += len(raw)
                if self.total_bytes > self.config.max_total_bytes:
                    raise AirtableSyncError("Airtable responses exceed the total size limit.")
                try:
                    data = json.loads(raw, parse_constant=_reject_json_constant)
                except (ValueError, UnicodeDecodeError, RecursionError):
                    raise AirtableSyncError("Airtable returned invalid JSON.") from None
                self.remaining()
                return data
            except urllib.error.HTTPError as error:
                status = error.code
                if error.headers is not None:
                    retry_after = error.headers.get("Retry-After")
                error.close()
                if 300 <= status < 400:
                    raise AirtableSyncError("Airtable redirects are not permitted.") from None
                if status not in RETRYABLE_STATUS:
                    guidance = {
                        401: "Check the Airtable personal access token.",
                        403: "Check token read scope and access to the documented base.",
                        404: "Check the documented base, table, and token access.",
                    }.get(status, "Check Airtable configuration and service status.")
                    raise AirtableSyncError(f"Airtable request failed (HTTP {status}). {guidance}") from None
            except ssl.SSLCertVerificationError:
                raise AirtableSyncError("Airtable TLS certificate validation failed.") from None
            except urllib.error.URLError as error:
                if isinstance(error.reason, ssl.SSLCertVerificationError):
                    raise AirtableSyncError("Airtable TLS certificate validation failed.") from None
                status = None
            except (TimeoutError, ConnectionError, OSError, http.client.HTTPException):
                # Exception text can include URLs, response data, or credentials.
                status = None
            if attempt == self.config.max_retries:
                detail = f"HTTP {status}" if status is not None else "connection failure"
                raise AirtableSyncError(f"Airtable retry limit reached ({detail}).") from None
            self.pause(self.retry_delay(attempt, status, retry_after))


def fetch_records(config, *, opener=None, monotonic=time.monotonic,
                  sleep=time.sleep, wall_time=time.time):
    _validate_config(config)
    fetcher = _Fetcher(config, opener, monotonic, sleep, wall_time)
    base_url = f"https://api.airtable.com/v0/{config.base_id}/{config.table_id}"
    records, record_ids, offsets = [], set(), set()
    offset = None
    for _ in range(config.max_pages):
        parameters = {"pageSize": 100}
        if offset is not None:
            parameters["offset"] = offset
        data = fetcher.page(base_url + "?" + urllib.parse.urlencode(parameters))
        if not isinstance(data, dict) or not isinstance(data.get("records"), list):
            raise AirtableSyncError("Airtable response must contain a records list.")
        page = data["records"]
        if len(records) + len(page) > config.max_records:
            raise AirtableSyncError("Airtable response exceeds the record limit.")
        for record in page:
            if not isinstance(record, dict):
                raise AirtableSyncError("Airtable returned an invalid record.")
            record_id = record.get("id")
            if not isinstance(record_id, str) or not record_id.strip() or not isinstance(record.get("fields"), dict):
                raise AirtableSyncError("Airtable records require a nonempty ID and a fields object.")
            if record_id in record_ids:
                raise AirtableSyncError("Airtable returned duplicate record IDs.")
            record_ids.add(record_id)
            records.append(record)
        fetcher.remaining()
        if "offset" not in data:
            return records
        offset = data["offset"]
        if not isinstance(offset, str) or not offset.strip() or len(offset) > 2048 or any(
            ord(character) < 32 or ord(character) == 127 for character in offset
        ):
            raise AirtableSyncError("Airtable returned an invalid pagination offset.")
        if offset in offsets:
            raise AirtableSyncError("Airtable repeated a pagination offset.")
        offsets.add(offset)
    raise AirtableSyncError("Airtable response exceeds the page limit.")


def write_records(records, output="airtable.json"):
    """Replace the destination only after a complete, flushed local JSON write."""
    output = Path(output)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent,
            prefix="." + output.name + ".", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump({"records": records}, stream, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
        temporary = None
    except (OSError, ValueError, TypeError):
        raise AirtableSyncError("Could not safely write the Airtable output file.") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                raise AirtableSyncError("Could not remove the temporary Airtable output file.") from None


def run_sync(config, output="airtable.json", **fetch_kwargs):
    records = fetch_records(config, **fetch_kwargs)
    write_records(records, output)
    return len(records)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="airtable.json")
    args = parser.parse_args(argv)
    try:
        count = run_sync(load_config(), args.output)
    except AirtableSyncError as error:
        print(f"Airtable sync failed: {error}", file=sys.stderr)
        return 1
    print(f"Fetched {count} Airtable records")
    return 0


if __name__ == "__main__":
    sys.exit(main())

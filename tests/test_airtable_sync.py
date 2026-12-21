"""Offline behavioral tests for the Airtable export boundary.

All HTTP responses and elapsed time are synthetic. No test needs credentials,
network access, an Airtable account, or real sleeps.
"""

from __future__ import annotations

from dataclasses import replace
from email.utils import formatdate
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import airtable_sync as sync  # noqa: E402


TOKEN = "patOffline.test-token-never-valid"
BASE = "appg4cfKNcNqOtOdd"
TABLE = "tblqpwPkbnNPFx2js"
API_URL = f"https://api.airtable.com/v0/{BASE}/{TABLE}"


def record(number: int, fields=None):
    return {
        "id": f"rec{number:014d}",
        "createdTime": "2026-11-30T00:00:00.000Z",
        "fields": {"Name": f"Fixture {number}"} if fields is None else fields,
    }


def http_error(code: int, headers=None):
    return HTTPError(
        API_URL,
        code,
        "Synthetic HTTP failure",
        {} if headers is None else headers,
        io.BytesIO(b'{"error":{"type":"SYNTHETIC"}}'),
    )


class Clock:
    def __init__(self):
        self.elapsed = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.elapsed

    def wall_time(self):
        return 1_800_000_000.0 + self.elapsed

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError("Negative sleep")
        self.sleeps.append(seconds)
        self.elapsed += seconds


class Response:
    def __init__(self, payload=None, *, raw=None, url=None, status=200):
        self.body = io.BytesIO(
            json.dumps(payload).encode("utf-8") if raw is None else raw
        )
        self.url = url
        self.status = status
        self.headers = {"Content-Type": "application/json"}
        self.closed = False

    def read(self, size=-1):
        return self.body.read(size)

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True
        self.body.close()


class Opener:
    def __init__(self, responses, clock):
        self.responses = list(responses)
        self.clock = clock
        self.calls = []

    def __call__(self, request, *, timeout):
        self.calls.append((request, timeout, self.clock.monotonic()))
        if not self.responses:
            raise AssertionError("Unexpected extra HTTP request")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        if response.url is None:
            response.url = request.full_url
        return response


class AirtableSyncTests(unittest.TestCase):
    def setUp(self):
        self.config = sync.SyncConfig(TOKEN, BASE, TABLE)
        self.environment = {
            "AIRTABLE_API_KEY": TOKEN,
            "AIRTABLE_BASE_ID": BASE,
            "AIRTABLE_TABLE": "Projects",
        }
        self.clock = Clock()

    def fetch(self, responses, *, config=None):
        self.opener = Opener(responses, self.clock)
        return sync.fetch_records(
            config or self.config,
            opener=self.opener,
            monotonic=self.clock.monotonic,
            sleep=self.clock.sleep,
            wall_time=self.clock.wall_time,
        )

    def run_sync(self, responses, output, *, config=None):
        self.opener = Opener(responses, self.clock)
        return sync.run_sync(
            config or self.config,
            output=output,
            opener=self.opener,
            monotonic=self.clock.monotonic,
            sleep=self.clock.sleep,
            wall_time=self.clock.wall_time,
        )

    def test_configuration_resolves_all_documented_table_names_and_ids(self):
        for name, table_id in sync.TABLE_IDS.items():
            for supplied in (name, table_id):
                with self.subTest(table=supplied):
                    environment = {
                        **self.environment,
                        "AIRTABLE_API_KEY": f"  {TOKEN}\n",
                        "AIRTABLE_BASE_ID": f" {BASE} ",
                        "AIRTABLE_TABLE": f" {supplied} ",
                    }
                    configured = sync.load_config(environment)
                    self.assertEqual(configured.token, TOKEN)
                    self.assertEqual(configured.base_id, BASE)
                    self.assertEqual(configured.table_id, table_id)

    def test_missing_and_blank_configuration_fail_without_network(self):
        with mock.patch("urllib.request.build_opener") as build_opener:
            for name in self.environment:
                for value in (None, "", " \t\r\n"):
                    with self.subTest(name=name, value=value):
                        environment = dict(self.environment)
                        if value is None:
                            environment.pop(name)
                        else:
                            environment[name] = value
                        with self.assertRaises(sync.AirtableSyncError) as failure:
                            sync.load_config(environment)
                        self.assertNotIn(TOKEN, str(failure.exception))
            build_opener.assert_not_called()

    def test_embedded_token_whitespace_and_controls_are_rejected_safely(self):
        for bad_token in ("patPrivate token", "patPrivate\ntoken", "patPrivate\rtoken", "patPrivate\x00token"):
            with self.subTest(token_shape=repr(bad_token.replace("patPrivate", "REDACTED"))):
                environment = {**self.environment, "AIRTABLE_API_KEY": bad_token}
                with self.assertRaises(sync.AirtableSyncError) as failure:
                    sync.load_config(environment)
                self.assertNotIn("patPrivate", str(failure.exception))
                self.assertNotIn(bad_token, str(failure.exception))

    def test_wrong_base_or_table_cannot_reach_network_even_via_direct_config(self):
        for configuration in (
            replace(self.config, base_id="app00000000000000"),
            replace(self.config, base_id=BASE + "/extra"),
            replace(self.config, table_id="Table 1"),
            replace(self.config, table_id="tbl00000000000000"),
            replace(self.config, token="patPrivate\nInjected"),
        ):
            with self.subTest(configuration=configuration.table_id):
                with self.assertRaises(sync.AirtableSyncError):
                    self.fetch([], config=configuration)
                self.assertEqual(self.opener.calls, [])

    def test_pagination_encodes_cursor_and_preserves_all_records(self):
        cursor = "itr/one+two=three &four?"
        first, second = record(1), record(2)
        result = self.fetch([
            Response({"records": [first], "offset": cursor}),
            Response({"records": [second]}),
        ])
        self.assertEqual(result, [first, second])
        self.assertEqual(len(self.opener.calls), 2)
        first_request, _, first_time = self.opener.calls[0]
        next_request, _, next_time = self.opener.calls[1]
        self.assertEqual(first_request.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(urlsplit(next_request.full_url).path, f"/v0/{BASE}/{TABLE}")
        self.assertEqual(parse_qs(urlsplit(next_request.full_url).query)["offset"], [cursor])
        self.assertGreaterEqual(next_time - first_time, self.config.min_interval)

    def test_malformed_json_and_invalid_page_shapes_fail(self):
        bad_pages = (
            b'{"records":',
            b"null",
            b"[]",
            b"{}",
            b'{"records":{}}',
            b'{"records":"not an array"}',
            b'{"records":null}',
        )
        for raw in bad_pages:
            with self.subTest(raw=raw):
                with self.assertRaises(sync.AirtableSyncError):
                    self.fetch([Response(raw=raw)])
                self.assertEqual(len(self.opener.calls), 1)

    def test_invalid_records_and_fields_fail(self):
        bad_records = (
            None,
            "a record",
            {"fields": {}},
            {**record(1), "id": ""},
            {"id": record(1)["id"], "createdTime": record(1)["createdTime"]},
            {**record(1), "fields": []},
            {**record(1), "fields": None},
        )
        for bad_record in bad_records:
            with self.subTest(record=bad_record):
                with self.assertRaises(sync.AirtableSyncError):
                    self.fetch([Response({"records": [bad_record]})])

    def test_empty_table_and_legitimate_empty_field_dictionary_succeed(self):
        self.assertEqual(self.fetch([Response({"records": []})]), [])
        empty_fields = record(1, fields={})
        self.assertEqual(self.fetch([Response({"records": [empty_fields]})]), [empty_fields])

    def test_duplicate_record_ids_across_pages_are_rejected(self):
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch([
                Response({"records": [record(1)], "offset": "next"}),
                Response({"records": [{**record(1), "fields": {"Changed": True}}]}),
            ])
        self.assertEqual(len(self.opener.calls), 2)

    def test_repeated_and_non_string_cursors_are_rejected(self):
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch([
                Response({"records": [record(1)], "offset": "again"}),
                Response({"records": [record(2)], "offset": "again"}),
            ])
        self.assertEqual(len(self.opener.calls), 2)
        for cursor in (42, ["next"], {"next": True}):
            with self.subTest(cursor=cursor):
                with self.assertRaises(sync.AirtableSyncError):
                    self.fetch([Response({"records": [], "offset": cursor})])

    def test_page_and_record_limits_reject_truncated_exports(self):
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch(
                [Response({"records": [record(1)], "offset": "more"})],
                config=replace(self.config, max_pages=1),
            )
        self.assertEqual(len(self.opener.calls), 1)
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch(
                [Response({"records": [record(1), record(2)]})],
                config=replace(self.config, max_records=1),
            )
        self.assertEqual(len(self.opener.calls), 1)

    def test_response_size_limit_rejects_oversized_body(self):
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch(
                [Response({"records": [record(1)]})],
                config=replace(self.config, max_response_bytes=20),
            )
        self.assertEqual(len(self.opener.calls), 1)

    def test_rate_limit_retries_wait_at_least_thirty_seconds(self):
        for retry_after, minimum in ((None, 30), ("45", 45), ("1", 30), ("not-a-date", 30)):
            with self.subTest(retry_after=retry_after):
                self.clock = Clock()
                headers = {} if retry_after is None else {"Retry-After": retry_after}
                self.assertEqual(self.fetch([
                    http_error(429, headers),
                    Response({"records": [record(1)]}),
                ]), [record(1)])
                self.assertGreaterEqual(self.opener.calls[1][2] - self.opener.calls[0][2], minimum)
                self.assertEqual(len(self.opener.calls), 2)

    def test_http_date_retry_after_is_respected(self):
        retry_date = formatdate(self.clock.wall_time() + 45, usegmt=True)
        self.fetch([
            http_error(429, {"Retry-After": retry_date}),
            Response({"records": []}),
        ])
        self.assertGreaterEqual(self.opener.calls[1][2], 45)

    def test_transient_server_and_connection_failures_recover(self):
        result = self.fetch([
            http_error(503),
            URLError("Synthetic connection failure"),
            Response({"records": [record(1)]}),
        ])
        self.assertEqual(result, [record(1)])
        self.assertEqual(len(self.opener.calls), 3)
        self.assertGreater(self.opener.calls[1][2], self.opener.calls[0][2])
        self.assertGreater(self.opener.calls[2][2], self.opener.calls[1][2])

    def test_retry_exhaustion_is_bounded_and_does_not_expose_credentials(self):
        with self.assertRaises(sync.AirtableSyncError) as failure:
            self.fetch(
                [URLError(TOKEN)] * 3,
                config=replace(self.config, max_retries=2),
            )
        self.assertEqual(len(self.opener.calls), 3)
        self.assertNotIn(TOKEN, str(failure.exception))

    def test_authentication_permission_and_not_found_errors_are_not_retried(self):
        for code in (401, 403, 404):
            with self.subTest(code=code):
                with self.assertRaises(sync.AirtableSyncError):
                    self.fetch([http_error(code)])
                self.assertEqual(len(self.opener.calls), 1)

    def test_overall_deadline_limits_request_timeout_and_refuses_early_retry(self):
        configuration = replace(self.config, request_timeout=30, total_timeout=10)
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch([http_error(429)], config=configuration)
        self.assertEqual(len(self.opener.calls), 1)
        self.assertLessEqual(self.opener.calls[0][1], 10)
        self.assertLessEqual(self.clock.elapsed, 10)

    def test_socket_timeout_can_recover_within_retry_budget(self):
        self.assertEqual(self.fetch([
            TimeoutError("Synthetic timed out read"),
            Response({"records": []}),
        ]), [])
        self.assertEqual(len(self.opener.calls), 2)

    def test_redirects_are_rejected_without_following_them(self):
        request = Request(API_URL, headers={"Authorization": "Bearer " + TOKEN})
        redirected = sync.NoRedirect().redirect_request(
            request, None, 302, "Found", {}, "https://untrusted.invalid/capture"
        )
        self.assertIsNone(redirected)
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch([http_error(302)])
        self.assertEqual(len(self.opener.calls), 1)
        with self.assertRaises(sync.AirtableSyncError):
            self.fetch([Response({"records": []}, url="https://untrusted.invalid/capture")])

    def test_success_writes_complete_json_and_reports_retrieved_count(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "airtable.json"
            count = self.run_sync([
                Response({"records": [record(1)], "offset": "next"}),
                Response({"records": [record(2)]}),
            ], output)
            self.assertEqual(count, 2)
            self.assertEqual(json.loads(output.read_text()), {"records": [record(1), record(2)]})
            self.assertEqual(sorted(path.name for path in Path(directory).iterdir()), ["airtable.json"])

    def test_later_page_failure_preserves_previous_output_without_partial_file(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "airtable.json"
            original = b'{"records": [], "old": true}\n'
            output.write_bytes(original)
            with self.assertRaises(sync.AirtableSyncError):
                self.run_sync([
                    Response({"records": [record(1)], "offset": "next"}),
                    Response(raw=b'{"records":'),
                ], output)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(sorted(path.name for path in Path(directory).iterdir()), ["airtable.json"])

    def test_failed_atomic_replace_preserves_destination_and_cleans_temporary_file(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "airtable.json"
            original = b'{"records": []}\n'
            output.write_bytes(original)
            with mock.patch.object(sync.os, "replace", side_effect=OSError("Synthetic disk failure")):
                with self.assertRaises((sync.AirtableSyncError, OSError)):
                    sync.write_records([record(1)], output)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(sorted(path.name for path in Path(directory).iterdir()), ["airtable.json"])


if __name__ == "__main__":
    unittest.main()

"""Paper sessions must close their public connection on every exit path."""

import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from inverse_fragility import hyperliquid_paper
from inverse_fragility.recovery import reconcile
from inverse_fragility.file_ownership import acquire_file_ownership
from inverse_fragility.hyperliquid_paper import HyperliquidPublicClient, StopRequest
from tests.test_hardening import _FakeClock, _SummaryClient


class TrackingClient(_SummaryClient):
    def __init__(self):
        super().__init__()
        self.closed = False
        self.fail_status = False
        self.fail_context = False

    def close(self):
        self.closed = True

    def fetch_status(self):
        if self.fail_status:
            raise ConnectionError("scripted startup outage")
        return super().fetch_status()

    def fetch_context(self, coin):
        if self.fail_context:
            raise ConnectionError("scripted context outage")
        return super().fetch_context(coin)


class PaperClientLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "run"
        self.args = argparse.Namespace(
            coin="BTC", strategy_id="A", equity=10000.0,
            duration=0.1, poll_sec=0.05, context_sec=100.0,
            lookback_sec=1.0, max_hold_sec=100.0, fee_bps=5.0,
            horizon_days=1.0, seed_days=30, timeout_sec=1.0,
            stale_action_sec=10.0, book_freshness_sec=5.0,
            context_stale_sec=60.0, max_retries=0,
            backoff_base_sec=0.01, backoff_max_sec=0.02,
            out_dir=str(self.root), clean=False,
        )

    def run_with(self, client):
        with patch.object(hyperliquid_paper, "HyperliquidPublicClient", return_value=client):
            return hyperliquid_paper.run_paper_session(self.args)

    def assert_locks_released(self):
        with acquire_file_ownership([self.root / "state.json", self.root / "audit.jsonl"]):
            pass

    def test_session_error_closes_disk_stores_before_propagating(self):
        retained = []

        def fail_with_session(session):
            retained.append(session)
            raise RuntimeError("scripted session failure")

        with patch.object(hyperliquid_paper.PaperSession, "run", fail_with_session):
            with self.assertRaisesRegex(RuntimeError, "scripted session failure"):
                self.run_with(TrackingClient())
        for store in (retained[0].ticks, retained[0].trades, retained[0].equity_curve):
            with self.assertRaises(sqlite3.ProgrammingError):
                store._database.execute("SELECT 1")

    def test_reporting_error_closes_disk_stores_before_propagating(self):
        retained = []
        original = hyperliquid_paper.PaperSession.run

        def retain_session(session):
            retained.append(session)
            return original(session)

        with patch.object(hyperliquid_paper.PaperSession, "run", retain_session), \
             patch.object(hyperliquid_paper, "analyze_audit_log", side_effect=RuntimeError("report failure")):
            with self.assertRaisesRegex(RuntimeError, "report failure"):
                self.run_with(TrackingClient())
        for store in (retained[0].ticks, retained[0].trades, retained[0].equity_curve):
            with self.assertRaises(sqlite3.ProgrammingError):
                store._database.execute("SELECT 1")

    def test_reconcile_rejects_stale_or_interrupted_session(self):
        self.run_with(TrackingClient())
        self.assertFalse(reconcile(self.root)["resume_allowed"])
        with (self.root / "execution.jsonl").open("a") as journal:
            journal.write("{}\n")
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            reconcile(self.root)
        path = self.root / "broker.json"
        checkpoint = json.loads(path.read_bytes())
        checkpoint["phase"] = "running"
        path.write_text(json.dumps(checkpoint))
        with self.assertRaisesRegex(ValueError, "interrupted"):
            reconcile(self.root)

    def test_successful_session_closes_client_and_releases_locks(self):
        client = TrackingClient()
        summary = self.run_with(client)
        self.assertIsNone(summary["run"]["error"])
        self.assertTrue(client.closed)
        assumptions = summary["paper_assumptions"]
        self.assertNotIn("spread_vs_normal", assumptions["stress_neutral_fields"])
        self.assertIn("accepted spreads", assumptions["stress_spread_model"])
        self.assertIn("funding", assumptions["broker_ledger"])
        self.assert_locks_released()

    def test_initial_volatility_summary_does_not_drift_after_live_shock(self):
        clock = _FakeClock(1_800_000_100.0)

        class ShockClient(TrackingClient):
            def __init__(self):
                super().__init__()
                self.books = 0

            def fetch_book(self, coin):
                book = super().fetch_book(coin)
                book = replace(book, received_at=clock(), exchange_time_ms=int(clock() * 1000))
                self.books += 1
                if self.books == 1:
                    return book
                return replace(book, bid=109.95, ask=110.05, mid=110.0,
                               spread_bps=0.1 / 110.0 * 10000.0,
                               bids=((109.95, 10.0),), asks=((110.05, 10.0),))

            def fetch_context(self, coin):
                return replace(super().fetch_context(coin), received_at=clock())

        self.args.duration = 3.0
        self.args.poll_sec = 1.0
        self.args.lookback_sec = 100.0
        with patch.object(hyperliquid_paper, "LocalMonotonicClock", return_value=clock), \
             patch.object(hyperliquid_paper.PaperSession, "_wait_for_next_tick",
                          lambda session, delay: clock.sleep(delay)):
            summary = self.run_with(ShockClient())
        audit = [json.loads(line) for line in (self.root / "audit.jsonl").read_text().splitlines()]
        seed = next(event for event in audit if event["event"] == "seed_returns")
        state = json.loads((self.root / "state.json").read_text())
        final_vol = state["vols"]["BTC"]
        for name in ("sigma_fast", "sigma_slow"):
            self.assertNotEqual(round(final_vol[name], 10), round(seed[name], 10))
            self.assertEqual(summary["initialization"][name], round(seed[name], 10))

    def test_startup_status_requires_an_observed_empty_shape(self):
        for index, value in enumerate(({}, {"specialStatuses": False}, {"specialStatuses": 0},
                                       {"specialStatuses": ""}, {"specialStatuses": {}})):
            with self.subTest(value=value):
                self.args.out_dir = str(self.root / str(index))
                client = TrackingClient()
                with patch.object(client, "fetch_status", return_value=value):
                    with self.assertRaisesRegex(ValueError, "exchangeStatus"):
                        self.run_with(client)
                self.assertTrue(client.closed)
                self.assertFalse((Path(self.args.out_dir) / "ticks.jsonl").exists())

        self.args.out_dir = str(self.root / "nonempty")
        client = TrackingClient()
        with patch.object(client, "fetch_status", return_value={"specialStatuses": ["test"]}):
            with self.assertRaisesRegex(RuntimeError, "special exchange status"):
                self.run_with(client)
        self.assertFalse((Path(self.args.out_dir) / "ticks.jsonl").exists())

        for index, value in enumerate((None, [])):
            with self.subTest(value=value):
                self.args.out_dir = str(self.root / f"accepted-{index}")
                client = TrackingClient()
                with patch.object(client, "fetch_status", return_value={"specialStatuses": value}):
                    summary = self.run_with(client)
                self.assertIsNone(summary["run"]["error"])

    def test_summary_only_collision_preserves_evidence_without_request(self):
        self.root.mkdir()
        summary = self.root / "live_run_summary.json"
        summary.write_bytes(b"previous run evidence\n")
        client = TrackingClient()
        with patch.object(client, "fetch_status", wraps=client.fetch_status) as status:
            with self.assertRaises(FileExistsError):
                self.run_with(client)
        status.assert_not_called()
        self.assertEqual(summary.read_bytes(), b"previous run evidence\n")

    def test_explicit_clean_replaces_existing_summary(self):
        self.root.mkdir()
        summary = self.root / "live_run_summary.json"
        summary.write_text("previous run evidence\n")
        self.args.clean = True
        self.run_with(TrackingClient())
        self.assertIsNone(json.loads(summary.read_text())["run"]["error"])

    def test_failure_provenance_is_retained_in_ticks_and_summary(self):
        client = TrackingClient()
        client.http_failure_counts = {"http_status": 1, "invalid_json": 0, "transport": 0, "response_size": 0}
        client.last_http_failure = {"kind": "http_status", "status": 503}
        summary = self.run_with(client)
        ticks = [json.loads(line) for line in (self.root / "ticks.jsonl").read_text().splitlines()]
        self.assertEqual(ticks[0]["http_last_failure"], client.last_http_failure)
        self.assertEqual(ticks[0]["http_failure_counts"], client.http_failure_counts)
        self.assertTrue(all("http_last_failure" not in tick for tick in ticks[1:]))
        self.assertEqual(summary["http"]["failure_counts"], client.http_failure_counts)
        self.assertEqual(summary["http"]["last_failure"], client.last_http_failure)

    def test_startup_failure_closes_client_and_releases_locks(self):
        client = TrackingClient()
        client.fail_status = True
        with self.assertRaisesRegex(ConnectionError, "startup outage"):
            self.run_with(client)
        self.assertTrue(client.closed)
        self.assert_locks_released()

    def test_stop_during_startup_does_not_start_session(self):
        client = TrackingClient()
        request = StopRequest()

        def stop_during_status():
            request.handle(signal.SIGTERM, None)
            return {"specialStatuses": []}

        with patch.object(client, "fetch_status", side_effect=stop_during_status), \
             patch.object(hyperliquid_paper, "HyperliquidPublicClient", return_value=client):
            with self.assertRaisesRegex(InterruptedError, "stop requested during startup"):
                hyperliquid_paper.run_paper_session(self.args, stop_request=request)
        self.assertTrue(client.closed)
        self.assertFalse((self.root / "state.json").exists())
        self.assert_locks_released()

    def test_cli_sigterm_interrupts_poll_wait_and_writes_summary(self):
        script = (
            "from inverse_fragility import hyperliquid_paper as paper; "
            "from tests.test_hardening import _SummaryClient; "
            "paper.HyperliquidPublicClient = _SummaryClient; paper.main()"
        )
        process = subprocess.Popen([
            sys.executable, "-c", script, "--out-dir", str(self.root), "--duration", "100",
            "--poll-sec", "30", "--seed-days", "30",
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 10.0
            ticks = self.root / "ticks.jsonl"
            while time.monotonic() < deadline and process.poll() is None:
                if ticks.exists() and ticks.stat().st_size:
                    break
                time.sleep(0.05)
            self.assertTrue(ticks.exists() and ticks.stat().st_size, "first tick was not written")
            os.kill(process.pid, signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=10.0)
            self.assertEqual(process.returncode, 0, stdout + stderr)
            summary = json.loads((self.root / "live_run_summary.json").read_text())
            self.assertEqual(summary["run"]["stop_signal"], signal.SIGTERM)
            self.assertIsNone(summary["run"]["error"])
            self.assertLess(summary["run"]["actual_duration_sec"], 10.0)
            self.assertIsNone(summary["trades"]["open_position"])
            self.assertTrue(summary["forensics"]["chain_valid"])
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()

    def test_feed_gap_configuration_rejects_invalid_values(self):
        for value in (0.0, -1.0, float("nan"), float("inf"), True):
            with self.subTest(value=value):
                self.args.max_feed_gap_sec = value
                with self.assertRaisesRegex(ValueError, "max_feed_gap_sec"):
                    hyperliquid_paper.run_paper_session(self.args)

    def test_session_failure_closes_client_and_preserves_error(self):
        client = TrackingClient()
        client.fail_context = True
        with self.assertRaisesRegex(RuntimeError, "initial market context failed"):
            self.run_with(client)
        self.assertTrue(client.closed)
        self.assert_locks_released()

    def test_public_close_releases_connection_without_counting_reconnect(self):
        class Connection:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        client = HyperliquidPublicClient()
        connection = Connection()
        client._conn = connection
        client.close()
        self.assertTrue(connection.closed)
        self.assertIsNone(client._conn)
        self.assertEqual(client.reconnect_count, 0)
        client.close()


if __name__ == "__main__":
    unittest.main()

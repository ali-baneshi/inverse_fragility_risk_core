import json
import os
import unittest
from decimal import Decimal
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from inverse_fragility.risk_core import RiskConfig
from research.archive import classify, digest, experiment, verify, write
from research.boundaries import capture as capture_boundaries
from research.boundaries import OFFSETS, STUDY, progress
from research.boundary_depth import analyze, round_trip
from research.verify import check
from research.carry_legs import settle as settle_carry
from research.evidence import validate_run
from research.historical_verify import check_curve
from research import (clock_rehearsal, matched, matched_latency, matched_v2, matched_v3,
                      matched_v4, matched_v4_24h, matched_v4_audit)
from research.observe import spot_symbol, summarize
from research.settlements import HOUR, MINUTE, coverage
from research.economics import allocation, events
from research.strategy_research import START_EQUITY, DailyBar, Trade, _run_single
from research.stress import SCENARIOS, Shock, settle


class ResearchInfrastructure(unittest.TestCase):
    MATCHED_METADATA = {"tokens": [{"name": "USDC", "index": 0}, {"name": "UBTC", "index": 7}],
                        "universe": [{"tokens": [7, 0], "name": "@2", "index": 2}]}

    def test_clock_rehearsal_full_day(self):
        with TemporaryDirectory() as root, patch.object(clock_rehearsal, "time") as timer:
            directory = Path(root) / "clock"
            timer.clock_gettime_ns.return_value = 0
            timer.monotonic_ns.return_value = 0
            timer.time_ns.return_value = 0

            def advance(seconds):
                elapsed = round(seconds * clock_rehearsal.SECOND)
                timer.clock_gettime_ns.return_value += elapsed
                timer.monotonic_ns.return_value += elapsed
                timer.time_ns.return_value += elapsed

            timer.sleep.side_effect = advance
            clock_rehearsal.capture(directory)
            result = check(directory)
            self.assertEqual(clock_rehearsal.progress(directory), result)
            self.assertTrue(result["passed"])
            self.assertEqual(result["recorded"], 1440)
            self.assertEqual(timer.time_ns.return_value, 86400 * clock_rehearsal.SECOND)
            with self.assertRaises(FileExistsError):
                clock_rehearsal.capture(directory)
            with (directory / "ticks.jsonl").open("ab") as stream:
                stream.write(b"{}\n")
            with self.assertRaisesRegex(ValueError, "artifact mismatch"):
                clock_rehearsal.progress(directory)

    def test_clock_rehearsal_stops_at_first_violation(self):
        start = {"boot": 0, "monotonic": 0, "wall": 0}
        for boot, monotonic, wall, reason in (
                (60, 59, 60, "boot_monotonic_divergence"),
                (66, 66, 66, "late_tick"),
                (60, 60, 54, "wall_clock_error"),
                (60, 60, 66, "wall_clock_error")):
            reading = {"boot": boot * 10**9, "monotonic": monotonic * 10**9, "wall": wall * 10**9}
            with self.subTest(reason=reason), TemporaryDirectory() as root, \
                    patch.object(clock_rehearsal, "clocks", side_effect=[start, reading]), \
                    patch.object(clock_rehearsal, "time") as timer:
                timer.clock_gettime_ns.return_value = reading["boot"]
                directory = Path(root) / "clock"
                clock_rehearsal.capture(directory)
                result = check(directory)
                self.assertFalse(result["passed"])
                self.assertEqual((result["reason"], result["recorded"]), (reason, 1))
        self.assertIsNone(clock_rehearsal.violation((5_000_000_000, 5_000_000_000, 100_000_000)))

    def test_clock_rehearsal_incomplete_and_truncated(self):
        spec = clock_rehearsal.specification({"boot": 0, "monotonic": 0, "wall": 0})
        with TemporaryDirectory() as root:
            directory = Path(root) / "clock"
            with experiment(directory, spec):
                with (directory / "ticks.jsonl").open("xb") as stream:
                    stream.write(b'{"boot":60000000000,"monotonic":60000000000,"wall":60000000000}\n')
                    stream.flush()
                    with patch.object(clock_rehearsal.time, "time_ns", return_value=126_000_000_000):
                        pending = clock_rehearsal.progress(directory)
                    self.assertTrue(pending["overdue"])
                    self.assertEqual(pending["recorded_unverified"], 1)
                    self.assertNotIn("passed", pending)
            with self.assertRaisesRegex(ValueError, "truncated"):
                check(directory)
            (directory / "status.json").unlink()
            with (directory / "ticks.jsonl").open("ab") as stream:
                stream.write(b'{"boot":')
            self.assertEqual(clock_rehearsal.progress(directory)["recorded_unverified"], 1)
            write(directory / "failed.json", {"error": "KeyboardInterrupt"})
            self.assertEqual(clock_rehearsal.progress(directory)["status"], "failed")
            (directory / "failed.json").write_bytes(b"not-json")
            self.assertEqual(clock_rehearsal.progress(directory), {
                "status": "failed", "error": "invalid failure manifest",
            })
            (directory / "failed.json").write_bytes(b"\xff")
            self.assertEqual(clock_rehearsal.progress(directory), {
                "status": "failed", "error": "invalid failure manifest",
            })

    def test_archive_classifies_missing_completion_manifest(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "interrupted"
            directory.mkdir()
            write(directory / "specification.json", {"study": "test"})
            self.assertEqual(classify(directory)["status"], "incomplete")
            with self.assertRaisesRegex(ValueError, "completion manifest missing"):
                verify(directory)
            not_directory = Path(root) / "archive.json"
            write(not_directory, {"study": "test"})
            self.assertEqual(classify(not_directory), {
                "status": "missing", "reason": "path is not a directory",
            })
            with self.assertRaisesRegex(ValueError, "path is not a directory"):
                verify(not_directory)
            linked_directory = Path(root) / "linked-directory"
            linked_directory.symlink_to(directory, target_is_directory=True)
            self.assertEqual(classify(linked_directory), {
                "status": "missing", "reason": "path is a symbolic link",
            })
            broken_link = Path(root) / "broken-link"
            broken_link.symlink_to(directory / "missing")
            self.assertEqual(classify(broken_link), {
                "status": "missing", "reason": "path is a symbolic link",
            })
            symlinked = Path(root) / "symlinked-artifact"
            with experiment(symlinked, {"study": "test"}):
                write(symlinked / "payload.json", {"value": 1})
                (symlinked / "payload-link.json").symlink_to(symlinked / "payload.json")
            self.assertEqual(classify(symlinked), {
                "status": "incomplete", "reason": "symbolic links are not supported",
            })
            with self.assertRaisesRegex(ValueError, "symbolic links are not supported"):
                verify(symlinked)
            special = Path(root) / "special-entry"
            with experiment(special, {"study": "test"}):
                write(special / "payload.json", {"value": 1})
            os.mkfifo(special / "events.pipe")
            self.assertEqual(classify(special), {
                "status": "incomplete", "reason": "non-regular archive entry",
            })
            with self.assertRaisesRegex(ValueError, "non-regular archive entry"):
                verify(special)
            malformed = Path(root) / "malformed"
            malformed.mkdir()
            write(malformed / "status.json", {"status": "complete"})
            self.assertEqual(classify(malformed), {"status": "incomplete", "manifest": "status.json"})
            with self.assertRaisesRegex(ValueError, "incomplete experiment"):
                verify(malformed)
            (malformed / "status.json").write_bytes(b"\xff")
            self.assertEqual(classify(malformed), {
                "status": "incomplete", "reason": "invalid status manifest",
            })
            with self.assertRaisesRegex(ValueError, "invalid status manifest"):
                verify(malformed)

    def test_matched_status_handles_invalid_failure_manifest(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "interrupted"
            directory.mkdir()
            (directory / "failed.json").write_bytes(b"not-json")
            self.assertEqual(
                matched_v2.incomplete_status(directory, [1]),
                {"status": "failed", "error": "invalid failure manifest"},
            )
            (directory / "failed.json").write_bytes(b"\xff")
            self.assertEqual(
                matched_v2.incomplete_status(directory, [1]),
                {"status": "failed", "error": "invalid failure manifest"},
            )
            write(directory / "specification.json", matched.specification(2 * HOUR - 16 * MINUTE))
            self.assertEqual(
                matched.progress(directory),
                {"status": "failed", "error": "invalid failure manifest"},
            )

    def test_matched_status_does_not_follow_symlinked_slots(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "interrupted"
            directory.mkdir()
            target = Path(root) / "outside-slot.json"
            target.write_bytes(b"{}")
            (directory / "slot-1.json").symlink_to(target)
            status = matched_v2.incomplete_status(directory, [1])
            self.assertEqual(status, {
                "status": "incomplete", "reason": "symbolic links are not supported",
            })

    def test_progress_readers_reject_symlinked_archive_entries(self):
        with TemporaryDirectory() as root:
            root_path = Path(root)
            outside = root_path / "outside.json"
            outside.write_bytes(b"{}")

            matched_directory = root_path / "matched"
            matched_directory.mkdir()
            write(matched_directory / "specification.json", matched.specification(2 * HOUR - 16 * MINUTE))
            (matched_directory / "slot-1.json").symlink_to(outside)
            self.assertEqual(matched.progress(matched_directory), {
                "status": "incomplete", "reason": "symbolic links are not supported",
            })

            clock_directory = root_path / "clock"
            clock_directory.mkdir()
            clock_spec = clock_rehearsal.specification({"boot": 0, "monotonic": 0, "wall": 0})
            write(clock_directory / "specification.json", clock_spec)
            (clock_directory / "ticks.jsonl").symlink_to(outside)
            self.assertEqual(clock_rehearsal.progress(clock_directory), {
                "status": "incomplete", "reason": "symbolic links are not supported",
            })

            boundary_directory = root_path / "boundaries"
            boundary_directory.mkdir()
            write(boundary_directory / "specification.json", {
                "study": STUDY, "first_hour": HOUR, "hours": 1, "offsets": list(OFFSETS),
            })
            (boundary_directory / f"{HOUR}_{OFFSETS[0]}.json").symlink_to(outside)
            self.assertEqual(progress(boundary_directory), {
                "status": "incomplete", "reason": "symbolic links are not supported",
            })

    @staticmethod
    def matched_sample(target, symbol):
        def record(response):
            return {"sent": target, "received": target, "response": response}

        levels = [[{"px": "99", "sz": "1"}], [{"px": "101", "sz": "1"}]]
        sample = {
            "spot": record({"coin": symbol, "time": target, "levels": levels}),
            "perp": record({"coin": "BTC", "time": target, "levels": levels}),
            "context": record([{"universe": [{"name": "BTC"}]}, [{"markPx": 100, "funding": 0.001}]]),
            "funding": record([{"coin": "BTC", "time": target // HOUR * HOUR + 5, "fundingRate": 0.001}]),
        }
        return {"started": target, "sample": sample}

    def test_matched_capture_and_coverage(self):
        launch = 2 * HOUR - 16 * MINUTE
        spec = matched.specification(launch)
        self.assertEqual(spec["first_hour"], 3 * HOUR)
        with self.assertRaises(ValueError):
            matched.schedule(dict(spec, hours=7))
        for missing in (0, 1, 2, 6):
            skipped = set(matched.endpoints((3 + index) * HOUR, 10)[0] for index in range(missing))

            def attempt(target, symbol):
                if target in skipped:
                    return {"started": target, "error": "TimeoutError"}
                return self.matched_sample(target, symbol)

            with self.subTest(missing=missing), TemporaryDirectory() as root, \
                    patch.object(matched, "_Client") as client, patch.object(matched, "now_ms", return_value=launch), \
                    patch.object(matched, "attempt", side_effect=attempt) as calls:
                client.return_value.post.return_value = self.MATCHED_METADATA
                directory = Path(root) / "matched"
                matched.capture(directory)
                self.assertEqual(calls.call_count, 61)
                result = check(directory)
                self.assertEqual(matched.progress(directory), result)
                self.assertEqual(result["feasible"], missing <= 1)
                self.assertEqual(result["by_minutes"]["10"]["pairs"], 6 - missing)
                self.assertEqual(result["by_minutes"]["10"]["mean_delta_bps"], None if missing == 6 else 0)
                if missing == 0:
                    report = json.loads((directory / "matched.json").read_bytes())
                    report["rows"][0]["event"]["fees_quote"] += 0.01
                    with self.assertRaisesRegex(ValueError, "audit mismatch: fees"):
                        matched.reconcile(directory, spec, report)
                    write(directory / "slot-0.json", {})
                    with self.assertRaisesRegex(ValueError, "unexpected matched slot"):
                        matched.reconcile(directory, spec, matched.analyze(directory, spec))

    def test_matched_exclusions_and_delta_direction(self):
        hour = 3 * HOUR
        targets = matched.endpoints(hour, 10)
        records = {target: self.matched_sample(target, "@2") for target in targets}
        exit_sample = records[targets[1]]["sample"]
        exit_sample["spot"]["response"]["levels"] = [[{"px": "100", "sz": "1"}], [{"px": "101", "sz": "1"}]]
        self.assertGreater(matched.compare(hour, 10, records, "@2")["delta_bps"], 0)
        exit_sample["spot"]["response"]["levels"][0][0]["sz"] = "0.001"
        self.assertEqual(matched.compare(hour, 10, records, "@2")["excluded"], "insufficient_depth")
        exit_sample["funding"]["response"][0]["fundingRate"] = 0.002
        self.assertEqual(matched.compare(hour, 10, records, "@2")["excluded"], "inconsistent_settlement")

    def test_matched_latency_counts_unique_slots_and_preserves_pair_exclusions(self):
        launch = 2 * HOUR
        shared = matched.endpoints(3 * HOUR, 30)[3]
        timeout, slow, limit, invalid = matched.endpoints(3 * HOUR, 10)
        shallow = matched.endpoints(5 * HOUR, 1)[0]

        def attempt(target, symbol):
            if target == timeout:
                return {"started": target, "error": "TimeoutError"}
            record = self.matched_sample(target, symbol)
            sample = record["sample"]
            if target in (shared, slow, limit):
                sample["funding"]["sent"] += 20
                sample["funding"]["received"] += 10000 if target == limit else 10001
            if target == invalid:
                sample["context"]["received"] -= 1
            if target == shallow:
                sample["spot"]["response"]["levels"][1][0]["sz"] = "0.001"
            return record

        with TemporaryDirectory() as root, patch.object(matched, "_Client") as client, \
                patch.object(matched, "now_ms", return_value=launch), \
                patch.object(matched, "attempt", side_effect=attempt):
            client.return_value.post.return_value = self.MATCHED_METADATA
            directory = Path(root) / "matched"
            matched.capture(directory)
            report = matched_latency.analyze(directory)
            self.assertEqual(report["source_sha256"], digest((directory / "status.json").read_bytes()))
            self.assertEqual(report["slot_counts"], {"accepted": 57, "invalid_sample": 3, "request_failed": 1})
            self.assertEqual(report["request_errors"], {"TimeoutError": 1})
            self.assertEqual((report["timed_slots"], report["over_limit"]), (59, 2))
            self.assertEqual(report["summary_ms"]["span"], {"median": 0, "max": 10001})
            self.assertEqual(report["summary_ms"]["funding"]["max"], 9981)
            slots = {slot["target"]: slot for slot in report["slots"]}
            self.assertEqual(len(slots), 61)
            self.assertIsNone(slots[timeout]["duration_ms"])
            self.assertIsNone(slots[invalid]["duration_ms"])
            self.assertEqual(slots[limit]["reason"], "accepted")
            self.assertEqual(len(report["comparisons"]), 18)
            self.assertEqual(report["excluded_pairs"], 4)
            self.assertEqual(report["comparisons"][6]["excluded"], "insufficient_depth")
            self.assertTrue(report["feasible"])
            self.assertEqual(report["by_minutes"]["10"]["pairs"], 5)
            (directory / f"slot-{shared}.json").unlink()
            with self.assertRaisesRegex(ValueError, "artifact mismatch"):
                matched_latency.analyze(directory)

    def test_matched_latency_no_samples_and_invalid_archives(self):
        def missed(target, symbol):
            return {"started": target + 5001, "error": "missed_slot"}

        with TemporaryDirectory() as root, patch.object(matched, "_Client") as client, \
                patch.object(matched, "now_ms", return_value=2 * HOUR), \
                patch.object(matched, "attempt", side_effect=missed):
            client.return_value.post.return_value = self.MATCHED_METADATA
            directory = Path(root) / "matched"
            matched.capture(directory)
            report = matched_latency.analyze(directory)
            self.assertFalse(report["feasible"])
            self.assertEqual(report["timed_slots"], 0)
            self.assertEqual(report["summary_ms"]["spot"], {"median": None, "max": None})
            self.assertEqual(report["slot_counts"], {"missed_slot": 61})
            self.assertEqual(report["request_errors"], {})
            self.assertEqual(report["excluded_pairs"], 18)
            (directory / "matched.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "artifact mismatch"):
                matched_latency.analyze(directory)
            (directory / "status.json").unlink()
            with self.assertRaisesRegex(ValueError, "completion manifest missing"):
                matched_latency.analyze(directory)
            other = Path(root) / "other"
            with experiment(other, {"study": "other"}):
                pass
            with self.assertRaisesRegex(ValueError, "matched V1"):
                matched_latency.analyze(other)

    def test_matched_v2_stages_use_monotonic_time_without_changing_sample(self):
        target = 3 * HOUR
        expected = self.matched_sample(target, "@2")["sample"]
        responses = [expected[stage]["response"] for stage in matched_v2.STAGES]
        with patch.object(matched_v2, "now_ms", return_value=target), \
                patch("research.observe.time.time_ns", return_value=target * 1000000), \
                patch("research.matched_v2.time.monotonic_ns", side_effect=range(10)), \
                patch.object(matched_v2._Client, "post", side_effect=responses) as post:
            record = matched_v2.capture_slot(target, "@2")
        self.assertEqual(record["sample"], expected)
        self.assertEqual(record["elapsed_ns"], 9)
        self.assertEqual(record["trace"], [{"stage": stage, "elapsed_ns": 1}
                                           for stage in ("spot", "perp", "context", "funding")])
        self.assertEqual([(call.args[0]["type"], call.args[0].get("coin")) for call in post.call_args_list],
                         [("l2Book", "@2"), ("l2Book", "BTC"), ("metaAndAssetCtxs", None), ("fundingHistory", "BTC")])
        for changes in ({"elapsed_ns": 3}, {"trace": record["trace"][:-1]},
                        {"trace": record["trace"][::-1]}, {"trace": [{"stage": "spot", "elapsed_ns": False},
                                                                   *record["trace"][1:]]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                matched_v2.validate_trace({**record, **changes})

    def test_matched_v2_failure_keeps_only_attempted_stages(self):
        target = 3 * HOUR
        for index, stage in enumerate(matched_v2.STAGES):
            with self.subTest(stage=stage), patch.object(matched_v2, "now_ms", return_value=target + 5000), \
                    patch("research.matched_v2.time.monotonic_ns", side_effect=range(10)), \
                    patch.object(matched_v2._Client, "post", side_effect=[{}] * index + [TimeoutError("private")]), \
                    patch.object(matched_v2._Client, "_close") as close:
                record = matched_v2.capture_slot(target, "@2")
                close.assert_called_once()
                self.assertEqual(record["elapsed_ns"], 2 * index + 3)
                self.assertEqual(record["error"], "TimeoutError")
                self.assertNotIn("sample", record)
                self.assertNotIn("private", json.dumps(record))
                self.assertEqual(len(record["trace"]), index + 1)
                self.assertEqual(record["trace"][-1], {"stage": stage, "elapsed_ns": 1, "error": "TimeoutError"})
                with self.assertRaisesRegex(ValueError, "inconsistent request error"):
                    matched_v2.validate_trace(dict(record, error="OSError"))

    def test_matched_v2_does_not_send_early_or_missed_requests(self):
        target = 3 * HOUR
        with patch.object(matched_v2, "now_ms", side_effect=[target - 1, target + 5001]), \
                patch.object(matched_v2, "_TimedClient") as client:
            with self.assertRaisesRegex(ValueError, "not due"):
                matched_v2.capture_slot(target, "@2")
            record = matched_v2.capture_slot(target, "@2")
            client.assert_not_called()
            matched_v2.validate_trace(record)
            self.assertEqual(record, {"started": target + 5001, "error": "missed_slot",
                                      "trace": [], "elapsed_ns": None})

    def capture_v2_fixture(self, directory, overrides=None):
        clock = 2 * HOUR - 16 * MINUTE
        targets = matched_v2.schedule(matched_v2.specification(clock))

        def advance(seconds):
            nonlocal clock
            self.assertTrue(0 < seconds <= 30)
            clock += round(seconds * 1000)

        def slot(target, symbol, *, stages):
            self.assertEqual(stages, ("spot", "perp", "context", "funding"))
            self.assertEqual(target, clock)
            if overrides and target in overrides:
                return overrides[target]
            trace = [{"stage": stage, "elapsed_ns": 5} for stage in matched_v2.STAGES]
            return {**self.matched_sample(target, symbol), "trace": trace, "elapsed_ns": 30}

        with patch.object(matched_v2, "_Client") as client, patch.object(matched_v2, "now_ms", side_effect=lambda: clock), \
                patch.object(matched_v2.time, "sleep", side_effect=advance), \
                patch.object(matched_v2, "capture_slot", side_effect=slot) as capture:
            client.return_value.post.return_value = self.MATCHED_METADATA
            matched_v2.capture(directory)
            client.assert_called_once_with(retries=0)
            self.assertEqual([call.args[0] for call in capture.call_args_list], targets)

    def test_matched_v2_scheduler_and_unique_timing_counts(self):
        launch = 2 * HOUR - 16 * MINUTE
        spec = matched_v2.specification(launch)
        self.assertEqual(spec["study"], "matched_timing_v2")
        self.assertEqual(spec["first_hour"], 3 * HOUR)
        self.assertEqual(len(matched_v2.schedule(spec)), 61)
        for changed in ({"hours": 7}, {"study": matched.STUDY}, {"v2_protocol_sha256": "other"}):
            with self.assertRaisesRegex(ValueError, "specification mismatch"):
                matched_v2.schedule({**spec, **changed})
        shared = matched.endpoints(3 * HOUR, 30)[3]
        missed = matched.endpoints(3 * HOUR, 10)[0]
        overrides = {
            shared: {"started": shared, "error": "TimeoutError", "elapsed_ns": 23,
                     "trace": [{"stage": "spot", "elapsed_ns": 7},
                               {"stage": "perp", "elapsed_ns": 12, "error": "TimeoutError"}]},
            missed: {"started": missed + 5001, "error": "missed_slot", "trace": [], "elapsed_ns": None},
        }
        with TemporaryDirectory() as root:
            directory = Path(root) / "matched"
            self.capture_v2_fixture(directory, overrides)
            verify(directory)
            result = check(directory)
            self.assertEqual(result["status"], "verified matched V2 windows")
            self.assertEqual(result, matched_v2.progress(directory))
            report = json.loads((directory / "matched.json").read_bytes())
            self.assertEqual(len(report["rows"]), 18)
            self.assertEqual(report["by_minutes"]["10"]["pairs"], 5)
            self.assertEqual(report["by_minutes"]["30"]["pairs"], 4)
            self.assertTrue(report["feasible"])
            timing = report["timing"]
            self.assertEqual(timing["missed_slots"], 1)
            self.assertEqual(timing["complete"], {"count": 59, "median_ns": 30, "max_ns": 30})
            self.assertEqual(timing["interrupted"], {"count": 1, "median_ns": 23, "max_ns": 23})
            stages = timing["stages"]
            self.assertEqual(stages["spot"]["successful"], {"count": 60, "median_ns": 5, "max_ns": 7})
            self.assertEqual(stages["perp"]["attempted"], 60)
            self.assertEqual(stages["perp"]["failed"], {"count": 1, "median_ns": 12, "max_ns": 12})
            self.assertEqual(stages["perp"]["errors"], {"TimeoutError": 1})
            self.assertEqual(stages["funding"]["attempted"], 59)
            self.assertIsNone(stages["context"]["failed"]["median_ns"])
            with self.assertRaises(FileExistsError):
                matched_v2.capture(directory)

    def test_matched_v2_rejects_rehashed_inconsistent_archives(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "matched"
            self.capture_v2_fixture(directory)
            status = directory / "status.json"
            manifest = json.loads(status.read_bytes())
            slot = f"slot-{3 * HOUR - 15 * MINUTE}.json"
            for filename, keys, value, message in (
                ("matched.json", ["timing", "stages", "spot", "attempted"], 60, "stage coverage"),
                ("matched.json", ["timing", "complete", "median_ns"], 31, "timing distribution"),
                ("matched.json", ["rows", 0, "delta_bps"], 1, "comparison mismatch"),
                ("matched.json", ["feasible"], 1, "comparison mismatch"),
                ("provenance.json", ["source_sha256", "research/observe.py"], "bad", "source mismatch"),
                ("specification.json", ["quantity"], 0.02, "specification mismatch"),
                (slot, ["trace", 0, "stage"], "perp", "request timing"),
                (slot, ["started"], 3 * HOUR, "slot start"),
            ):
                with self.subTest(keys=keys):
                    path = directory / filename
                    original = path.read_bytes()
                    payload = json.loads(original)
                    parent = payload
                    for key in keys[:-1]:
                        parent = parent[key]
                    parent[keys[-1]] = value
                    path.write_text(json.dumps(payload))
                    manifest["sha256"][filename] = digest(path.read_bytes())
                    status.write_text(json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError, message):
                        check(directory)
                    path.write_bytes(original)
                    manifest["sha256"][filename] = digest(original)
            status.write_text(json.dumps(manifest))
            (directory / slot).unlink()
            with self.assertRaisesRegex(ValueError, "artifact mismatch"):
                matched_v2.progress(directory)
            status.unlink()
            pending = matched_v2.progress(directory)
            self.assertEqual(pending, {"status": "incomplete", "scheduled": 61, "recorded_unverified": 60,
                                       "next_missing_utc": "1970-01-01T02:45:00+00:00"})

    def test_matched_v2_interruption_and_inadequate_coverage(self):
        with TemporaryDirectory() as root:
            failed = Path(root) / "failed"
            with patch.object(matched_v2, "_Client") as client:
                client.return_value.post.side_effect = TimeoutError("metadata")
                with self.assertRaises(TimeoutError):
                    matched_v2.capture(failed)
            self.assertEqual(matched_v2.progress(failed), {"status": "failed", "error": "TimeoutError"})
            self.assertFalse((failed / "status.json").exists())
            directory = Path(root) / "matched"
            targets = matched_v2.schedule(matched_v2.specification(2 * HOUR - 16 * MINUTE))
            missed = {target: {"started": target + 5001, "error": "missed_slot", "trace": [], "elapsed_ns": None}
                      for target in targets}
            self.capture_v2_fixture(directory, missed)
            result = check(directory)
            self.assertFalse(result["feasible"])
            self.assertEqual(result["by_minutes"]["10"], {"pairs": 0, "mean_delta_bps": None})
            self.assertEqual(result["timing"]["missed_slots"], 61)
            self.assertEqual(result["timing"]["complete"], {"count": 0, "median_ns": None, "max_ns": None})

    def capture_v3_fixture(self, directory, failures=None, *, study=matched_v3, stale=None):
        clock = 2 * HOUR - 16 * MINUTE
        targets = study.schedule(study.specification(clock))
        requests = {}

        def sleep(seconds):
            nonlocal clock
            self.assertTrue(0 < seconds <= 30)
            clock += round(seconds * 1000)

        def respond(client, payload):
            self.assertEqual(client.retries, 0)
            if payload == {"type": "spotMeta"}:
                return self.MATCHED_METADATA
            stage = {("l2Book", "@2"): "spot", ("l2Book", "BTC"): "perp",
                     ("fundingHistory", "BTC"): "funding"}[payload["type"], payload["coin"]]
            requests.setdefault(clock, []).append(stage)
            if stage == "funding":
                self.assertEqual((payload["startTime"], payload["endTime"]), (clock - 2 * HOUR, clock))
            if failures and failures.get(clock) == stage:
                raise TimeoutError("private")
            response = self.matched_sample(clock, "@2")["sample"][stage]["response"]
            if stage == "spot" and clock == stale:
                response["time"] -= 5001
            return response

        with patch.object(matched_v2.time, "time_ns", side_effect=lambda: clock * 1000000), \
                patch.object(matched_v2.time, "sleep", side_effect=sleep), \
                patch.object(matched_v2._Client, "post", autospec=True, side_effect=respond):
            study.capture(directory)
        self.assertEqual(list(requests), targets)
        for target, calls in requests.items():
            expected = ["spot", "perp", "funding"]
            if failures and target in failures:
                expected = expected[:expected.index(failures[target]) + 1]
            self.assertEqual(calls, expected)

    def test_matched_v4_continuous_schedule(self):
        launch = 2 * HOUR - 16 * MINUTE
        spec = matched_v4.specification(launch)
        targets = matched_v4.schedule(spec)
        self.assertEqual(spec["first_hour"], 3 * HOUR)
        self.assertEqual(matched_v4.specification(launch - 1)["first_hour"], 2 * HOUR)
        self.assertEqual(len(targets), 721)
        self.assertEqual(targets, sorted(set(targets)))
        self.assertEqual(targets[0], 3 * HOUR - 15 * MINUTE)
        self.assertEqual(targets[-1] - targets[0], 72 * HOUR)
        for changed in ({"blocks": 11}, {"hours": 71}, {"min_primary_pairs_per_block": 4},
                        {"v4_protocol_sha256": "other"}, {"stages": list(matched_v2.STAGES)}):
            with self.assertRaisesRegex(ValueError, "specification mismatch"):
                matched_v4.schedule({**spec, **changed})
        with TemporaryDirectory() as root:
            directory = Path(root) / "v4"
            self.capture_v3_fixture(directory, study=matched_v4)
            result = check(directory)
            self.assertEqual(result["status"], "verified matched V4 windows")
            self.assertEqual(matched_v4.progress(directory), result)
            report = json.loads((directory / "matched.json").read_bytes())
            self.assertEqual(len(report["rows"]), 216)
            self.assertEqual(report["passing_blocks"], 12)
            self.assertTrue(report["feasible"])
            self.assertEqual(report["timing"]["complete"]["count"], 721)
            self.assertEqual(report["by_minutes"]["10"]["pairs"], 72)
            for index, block in enumerate(report["blocks"]):
                self.assertEqual(block["first_hour"], (3 + 6 * index) * HOUR)
                self.assertEqual(block["timing"]["complete"]["count"], 61)
                self.assertEqual(block["by_minutes"]["10"]["pairs"], 6)
            with self.assertRaises(FileExistsError):
                matched_v4.capture(directory)

    def test_matched_v4_minimum_coverage_and_shared_failure(self):
        failures = {(3 + 6 * index) * HOUR - 5 * MINUTE: "funding" for index in range(12)}
        failures[9 * HOUR - 15 * MINUTE] = "spot"
        with TemporaryDirectory() as root:
            directory = Path(root) / "v4"
            self.capture_v3_fixture(directory, failures, study=matched_v4)
            result = check(directory)
            self.assertTrue(result["feasible"])
            self.assertEqual(result["passing_blocks"], 12)
            self.assertEqual(result["by_minutes"]["10"]["pairs"], 60)
            self.assertEqual(result["exclusions"], {"invalid_endpoint": 14})
            self.assertEqual(result["timing"]["interrupted"]["count"], 13)
            for index, block in enumerate(result["blocks"]):
                self.assertEqual(block["by_minutes"]["10"]["pairs"], 5)
                self.assertEqual(block["by_minutes"]["30"]["pairs"], 5 if index < 2 else 6)
                self.assertEqual(block["timing"]["interrupted"]["count"], 2 if index < 2 else 1)

    def test_matched_v4_two_losses_in_one_block_fail_despite_high_total(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "v4"
            self.capture_v3_fixture(directory, {69 * HOUR - 5 * MINUTE: "perp"},
                                    study=matched_v4, stale=70 * HOUR - 5 * MINUTE)
            result = check(directory)
            self.assertEqual(result["by_minutes"]["10"]["pairs"], 70)
            self.assertEqual(result["passing_blocks"], 11)
            self.assertEqual(result["blocks"][-1]["by_minutes"]["10"]["pairs"], 4)
            self.assertFalse(result["feasible"])
            spec = json.loads((directory / "specification.json").read_bytes())
            report = json.loads((directory / "matched.json").read_bytes())
            for keys, value, message in (
                (["feasible"], True, "all-block decision"),
                (["blocks", 11, "feasible"], True, "block decision"),
                (["blocks", 1, "first_hour"], 0, "bounds mismatch"),
                (["blocks", 0, "timing", "complete", "count"], 60, "distribution mismatch"),
                (["rows", 18, "targets", 0], 0, "window mismatch"),
                (["rows", 0, "event", "fees_quote"], 999, "fees"),
                (["by_minutes", "10", "mean_delta_bps"], 1, "paired mean"),
            ):
                with self.subTest(keys=keys):
                    parent = report
                    for key in keys[:-1]:
                        parent = parent[key]
                    original = parent[keys[-1]]
                    parent[keys[-1]] = value
                    with self.assertRaisesRegex(ValueError, message):
                        matched_v4_audit.reconcile(directory, spec, report)
                    parent[keys[-1]] = original

    def test_matched_v4_invalid_trace_and_interruption(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "v4"
            self.capture_v3_fixture(directory, study=matched_v4)
            slot = directory / f"slot-{3 * HOUR - 15 * MINUTE}.json"
            record = json.loads(slot.read_bytes())
            record["trace"][0]["stage"] = "funding"
            slot.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "artifact mismatch"):
                check(directory)
            status = directory / "status.json"
            manifest = json.loads(status.read_bytes())
            manifest["sha256"][slot.name] = digest(slot.read_bytes())
            status.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "request timing"):
                check(directory)
            status.unlink()
            slot.unlink()
            pending = matched_v4.progress(directory)
            self.assertEqual(pending, {"status": "incomplete", "scheduled": 721, "recorded_unverified": 720,
                                       "next_missing_utc": "1970-01-01T02:45:00+00:00"})
            failed = Path(root) / "failed"
            with patch.object(matched_v2, "capture_targets", side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    matched_v4.capture(failed)
            self.assertEqual(matched_v4.progress(failed), {"status": "failed", "error": "InterruptedError"})
            self.assertFalse((failed / "status.json").exists())

    def test_matched_v4_24h_schedule_and_capture(self):
        launch = 2 * HOUR - 16 * MINUTE
        spec = matched_v4_24h.specification(launch)
        targets = matched_v4_24h.schedule(spec)
        self.assertEqual(spec["study"], "matched_timing_v4_24h")
        self.assertEqual(spec["first_hour"], 3 * HOUR)
        self.assertEqual(spec["hours"], 24)
        self.assertEqual(spec["blocks"], 4)
        self.assertEqual(len(targets), 241)
        self.assertEqual(targets, sorted(set(targets)))
        self.assertEqual(targets[0], 3 * HOUR - 15 * MINUTE)
        self.assertEqual(targets[-1] - targets[0], 24 * HOUR)
        for changed in ({"blocks": 3}, {"hours": 23}, {"block_hours": 4},
                        {"min_primary_pairs_per_block": 4},
                        {"v4_protocol_sha256": "other"},
                        {"v4_24h_protocol_sha256": "other"},
                        {"stages": list(matched_v2.STAGES)}):
            with self.assertRaisesRegex(ValueError, "specification mismatch"):
                matched_v4_24h.schedule({**spec, **changed})
        with TemporaryDirectory() as root:
            directory = Path(root) / "v4-24h"
            self.capture_v3_fixture(directory, study=matched_v4_24h)
            result = check(directory)
            self.assertEqual(result["status"], "verified matched V4-24h windows")
            self.assertEqual(matched_v4_24h.progress(directory), result)
            report = json.loads((directory / "matched.json").read_bytes())
            self.assertEqual(len(report["rows"]), 72)
            self.assertEqual(report["passing_blocks"], 4)
            self.assertTrue(report["feasible"])
            self.assertEqual(report["timing"]["complete"]["count"], 241)
            self.assertEqual(report["by_minutes"]["10"]["pairs"], 24)
            for index, block in enumerate(report["blocks"]):
                self.assertEqual(block["first_hour"], (3 + 6 * index) * HOUR)
                self.assertEqual(block["timing"]["complete"]["count"], 61)
                self.assertEqual(block["by_minutes"]["10"]["pairs"], 6)
            with self.assertRaises(FileExistsError):
                matched_v4_24h.capture(directory)

    def test_matched_v4_24h_block_threshold_and_interruption(self):
        failures = {(3 + 6 * index) * HOUR - 5 * MINUTE: "funding" for index in range(4)}
        with TemporaryDirectory() as root:
            directory = Path(root) / "v4-24h"
            self.capture_v3_fixture(directory, failures, study=matched_v4_24h)
            result = check(directory)
            self.assertTrue(result["feasible"])
            self.assertEqual(result["passing_blocks"], 4)
            self.assertEqual(result["by_minutes"]["10"]["pairs"], 20)
            failed = Path(root) / "failed"
            with patch.object(matched_v2, "capture_targets", side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    matched_v4_24h.capture(failed)
            self.assertEqual(matched_v4_24h.progress(failed),
                             {"status": "failed", "error": "InterruptedError"})
            self.assertFalse((failed / "status.json").exists())

    def test_matched_v4_24h_two_losses_in_one_block_fail(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "v4-24h"
            self.capture_v3_fixture(directory, {21 * HOUR - 5 * MINUTE: "perp"},
                                    study=matched_v4_24h, stale=22 * HOUR - 5 * MINUTE)
            result = check(directory)
            self.assertEqual(result["by_minutes"]["10"]["pairs"], 22)
            self.assertEqual(result["passing_blocks"], 3)
            self.assertEqual(result["blocks"][-1]["by_minutes"]["10"]["pairs"], 4)
            self.assertFalse(result["feasible"])

    def test_matched_v3_schedule_and_three_request_capture(self):
        spec = matched_v3.specification(2 * HOUR - 16 * MINUTE)
        self.assertEqual(spec["first_hour"], 3 * HOUR)
        self.assertEqual(len(matched_v3.schedule(spec)), 61)
        for changed in ({"stages": list(matched_v2.STAGES)}, {"study": matched_v2.STUDY},
                        {"v3_protocol_sha256": "other"}, {"hours": 7}):
            with self.assertRaisesRegex(ValueError, "specification mismatch"):
                matched_v3.schedule({**spec, **changed})
        with TemporaryDirectory() as root:
            directory = Path(root) / "matched"
            self.capture_v3_fixture(directory)
            verify(directory)
            self.assertEqual(matched_v3.progress(directory), check(directory))
            report = json.loads((directory / "matched.json").read_bytes())
            self.assertEqual(len(report["rows"]), 18)
            self.assertTrue(all(row["delta_bps"] == 0 for row in report["rows"]))
            self.assertEqual(set(report["timing"]["stages"]), {"spot", "perp", "funding"})
            self.assertEqual(report["timing"]["complete"]["count"], 61)
            for path in directory.glob("slot-*.json"):
                sample = json.loads(path.read_bytes())["sample"]
                self.assertEqual(set(sample), {"spot", "perp", "funding"})
                row = summarize(sample, "@2", include_context=False)
                self.assertFalse({"mark", "indicative_rate", "mark_sent", "mark_received"} & row.keys())
                with self.assertRaises(KeyError):
                    summarize(sample, "@2")
            with self.assertRaises(FileExistsError):
                matched_v3.capture(directory)

    def test_matched_v3_failure_prefixes_and_primary_threshold(self):
        for missing in (1, 2):
            failures = {matched.endpoints((3 + index) * HOUR, 10)[0]: stage
                        for index, stage in enumerate(("spot", "perp")[:missing])}
            failures[matched.endpoints(3 * HOUR, 30)[3]] = "funding"
            with self.subTest(missing=missing), TemporaryDirectory() as root:
                directory = Path(root) / "matched"
                self.capture_v3_fixture(directory, failures)
                result = check(directory)
                self.assertEqual(result["status"], "verified matched V3 windows")
                self.assertEqual(result["feasible"], missing == 1)
                self.assertEqual(result["by_minutes"]["10"]["pairs"], 6 - missing)
                self.assertEqual(result["by_minutes"]["30"]["pairs"], 4)
                self.assertEqual(result["timing"]["interrupted"]["count"], missing + 1)
                for target, stage in failures.items():
                    record = json.loads((directory / f"slot-{target}.json").read_bytes())
                    self.assertEqual(record["trace"][-1]["stage"], stage)
                    self.assertNotIn("sample", record)
                    self.assertNotIn("private", json.dumps(record))
                    self.assertEqual(result["timing"]["stages"][stage]["errors"], {"TimeoutError": 1})

    def test_matched_v3_preserves_wall_clock_book_and_settlement_limits(self):
        hour = 3 * HOUR
        targets = matched.endpoints(hour, 10)

        def comparison(change):
            records = {target: self.matched_sample(target, "@2") for target in targets}
            for record in records.values():
                del record["sample"]["context"]
            change(records[targets[1]]["sample"])
            return matched.compare(hour, 10, records, "@2", include_context=False)

        for key, field, sign, bound in (("funding", "received", 1, 10000), ("perp", "time", -1, 2000),
                                        ("spot", "time", -1, 5000)):
            for extra in (0, 1):
                def change(sample):
                    if field == "received":
                        sample[key][field] += sign * (bound + extra)
                    else:
                        sample[key]["response"][field] += sign * (bound + extra)
                        if key == "spot":
                            sample["perp"]["response"]["time"] -= 5000

                with self.subTest(key=key, extra=extra):
                    self.assertEqual(comparison(change)["reasons"][1], "invalid_sample" if extra else "accepted")
        invalid = comparison(lambda sample: sample["funding"].update(response=[]))
        self.assertEqual(invalid["reasons"][1], "invalid_sample")
        changed = comparison(lambda sample: sample["funding"]["response"][0].update(fundingRate=0.02))
        self.assertEqual(changed["excluded"], "inconsistent_settlement")
        shallow = comparison(lambda sample: sample["spot"]["response"]["levels"][0][0].update(sz="0.001"))
        self.assertEqual(shallow["excluded"], "insufficient_depth")
        with patch.object(matched_v2, "now_ms", return_value=hour + 5001), \
                patch.object(matched_v2, "_TimedClient") as client:
            missed = matched_v2.capture_slot(hour, "@2", stages=matched_v3.STAGES)
            client.assert_not_called()
            self.assertEqual(missed["error"], "missed_slot")
            self.assertEqual(matched_v2.timing_summary([missed], matched_v3.STAGES)["missed_slots"], 1)

    def test_matched_v3_verifier_rejects_changed_evidence(self):
        with TemporaryDirectory() as root:
            directory = Path(root) / "matched"
            self.capture_v3_fixture(directory)
            status = directory / "status.json"
            manifest = json.loads(status.read_bytes())
            slot = f"slot-{3 * HOUR - 15 * MINUTE}.json"
            for filename, keys, value, message in (
                ("specification.json", ["study"], "unknown", "specification mismatch"),
                ("specification.json", ["v3_protocol_sha256"], "wrong", "specification mismatch"),
                ("provenance.json", ["source_sha256", "research/matched_v3.py"], "bad", "source mismatch"),
                ("matched.json", ["timing", "stages", "funding", "attempted"], 60, "stage coverage"),
                ("matched.json", ["timing", "complete", "median_ns"], -1, "distribution mismatch"),
                ("matched.json", ["rows", 0, "event", "fees_quote"], 999, "comparison mismatch"),
                (slot, ["trace", 2, "stage"], "context", "request timing"),
                (slot, ["sample", "context"], {}, "response set"),
            ):
                with self.subTest(keys=keys):
                    path = directory / filename
                    original = path.read_bytes()
                    payload = json.loads(original)
                    parent = payload
                    for key in keys[:-1]:
                        parent = parent[key]
                    parent[keys[-1]] = value
                    path.write_text(json.dumps(payload))
                    manifest["sha256"][filename] = digest(path.read_bytes())
                    status.write_text(json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError, message):
                        check(directory)
                    path.write_bytes(original)
                    manifest["sha256"][filename] = digest(original)
            status.write_text(json.dumps(manifest))
            (directory / slot).unlink()
            with self.assertRaisesRegex(ValueError, "artifact mismatch"):
                matched_v3.progress(directory)
            status.unlink()
            pending = matched_v3.progress(directory)
            self.assertEqual((pending["status"], pending["recorded_unverified"]), ("incomplete", 60))

    def test_published_boundary_costs_from_displayed_depth(self):
        path = Path(__file__).resolve().parents[1] / "reports" / "boundaries-v1.json"
        report = json.loads(path.read_bytes())
        self.assertEqual((report["scheduled"], report["paired"], report["bracketed"]), (2, 2, 2))
        self.assertEqual(report["fee_bps_per_leg"], 5)
        self.assertEqual(len(report["boundaries"]), 2)
        for pair in report["boundaries"]:
            self.assertLess(max(pair["book_offsets_ms"][:2]), 0)
            self.assertGreater(min(pair["book_offsets_ms"][2:]), 0)
            self.assertEqual([row["quantity"] for row in pair["scenarios"]], [0.001, 0.01, 0.1, 1.0])
            for row in pair["scenarios"]:
                flows = {}
                for name in ("spot_buy", "perp_sell", "spot_sell", "perp_buy"):
                    remaining = Decimal(str(row["quantity"]))
                    amount = Decimal(0)
                    for price, size in pair["displayed_depth"][name]:
                        taken = min(remaining, Decimal(size))
                        remaining -= taken
                        amount += taken * Decimal(price)
                    self.assertEqual(remaining, 0)
                    self.assertAlmostEqual(float(amount), row["legs"][name]["notional"])
                    flows[name] = -amount if name.endswith("_buy") else amount
                fees = sum(map(abs, flows.values())) * Decimal("0.0005")
                net = sum(flows.values()) - fees
                self.assertAlmostEqual(float(-net), row["break_even_credit_quote"])
                self.assertAlmostEqual(float(-10000 * net / flows["spot_buy"]), row["net_before_funding_bps"])

    def test_paired_depth_requires_full_matched_quantity(self):
        book = {"response": {"levels": [
            [{"px": "99", "sz": "1"}],
            [{"px": "101", "sz": "0.5"}, {"px": "103", "sz": "0.5"}],
        ]}}
        sample = {"spot": book, "perp": book}
        filled = round_trip(sample, sample, 1)
        self.assertEqual(filled["legs"]["spot_buy"]["vwap"], 102)
        self.assertEqual(filled["gross_quote"], -6)
        self.assertAlmostEqual(filled["break_even_credit_quote"], 6.201)
        partial = round_trip(sample, sample, 1.01)
        self.assertEqual(len(partial["insufficient_depth"]), 4)
        self.assertNotIn("gross_quote", partial)

    def test_depth_excludes_quotes_before_delayed_event(self):
        with TemporaryDirectory() as root, patch("research.boundary_depth.progress",
                return_value={"status": "verified boundary records", "scheduled": 1, "paired": 1}):
            directory = Path(root)
            write(directory / "status.json", {})
            before = {"spot": {"time": HOUR - 50}, "perp": {"time": HOUR - 10}}
            after = {"spot": {"time": HOUR + 5}, "perp": {"time": HOUR + 15},
                     "settlement_time": HOUR + 10, "settled_rate": 0.001}
            write(directory / "coverage.json", {"boundaries": [{
                "hour": HOUR, "complete": True,
                "before": {"reason": "accepted", "observation": before},
                "after": {"reason": "accepted", "observation": after},
            }]})
            self.assertEqual(analyze(directory)["bracketed"], 0)

    def test_provisional_status_never_accepts_partial_records(self):
        with TemporaryDirectory() as root:
            directory = Path(root)
            write(directory / "specification.json", {"study": STUDY, "first_hour": HOUR,
                                                     "hours": 1, "offsets": list(OFFSETS)})
            with patch("research.boundaries.now_ms", return_value=HOUR):
                self.assertEqual([slot["state"] for slot in progress(directory)["slots"]],
                                 ["overdue", "pending"])
            write(directory / f"{HOUR}_-30000.json", {})
            with patch("research.boundaries.now_ms", return_value=HOUR + 30000):
                result = progress(directory)
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual([slot["state"] for slot in result["slots"]], ["recorded_unverified", "due"])
            write(directory / "failed.json", {"status": "failed"})
            self.assertEqual(progress(directory)["status"], "failed")
            (directory / "failed.json").write_bytes(b"not-json")
            self.assertEqual(progress(directory), {
                "status": "failed",
                "failure": {"status": "failed", "error": "invalid failure manifest"},
            })

    def test_scheduled_failures_remain_in_denominator(self):
        metadata = {"tokens": [{"name": "USDC", "index": 0}, {"name": "UBTC", "index": 7}],
                    "universe": [{"tokens": [7, 0], "name": "@2", "index": 2}]}
        attempts = [{"started": HOUR - 30000, "error": "TimeoutError"},
                    {"started": HOUR + 40000, "error": "missed_slot"}]
        with TemporaryDirectory() as root, patch("research.boundaries._Client") as client, \
                patch("research.boundaries.now_ms", return_value=1000), \
                patch("research.boundaries.attempt", side_effect=attempts):
            client.return_value.post.return_value = metadata
            directory = Path(root) / "boundary"
            capture_boundaries(directory, 1)
            result = check(directory)
            self.assertEqual(result["scheduled"], 1)
            self.assertEqual(result["paired"], 0)
            self.assertEqual(result["attempts"], {"request_failed": 1, "missed_slot": 1})
            self.assertEqual(progress(directory), result)
            (directory / "coverage.json").unlink()
            with self.assertRaisesRegex(ValueError, "artifact mismatch"):
                progress(directory)

    def test_boundary_requires_visible_settlement(self):
        from research.boundaries import evaluate

        sample = {"spot": {"sent": HOUR + 30000}}
        record = {"started": HOUR + 30000, "sample": sample}
        row = {"spot": {"time": HOUR + 29000}, "perp": {"time": HOUR + 29500},
               "settlement_time": 15}
        with patch("research.boundaries.summarize", return_value=row):
            self.assertEqual(evaluate(record, "@2", HOUR, 30000)["reason"], "settlement_not_visible")
            row["settlement_time"] = HOUR + 15
            self.assertEqual(evaluate(record, "@2", HOUR, 30000)["reason"], "accepted")

    def test_settlement_coverage_keeps_every_expected_hour(self):
        def candle(symbol, offset, active=1):
            start = HOUR + offset * MINUTE
            return dict(t=start, T=start + MINUTE - 1, s=symbol, i="1m", n=active, v=active, c=100)

        spec = {"first_hour": HOUR, "hours": 3}
        payment = {"time": HOUR + 1, "coin": "BTC", "fundingRate": "0.001"}
        data = {"metadata": {"tokens": [{"name": "USDC", "index": 0}, {"name": "UBTC", "index": 7}],
                             "universe": [{"tokens": [7, 0], "name": "@2", "index": 2}]},
                "spot": [candle("@2", -1), candle("@2", 1)],
                "perp": [candle("BTC", -1), candle("BTC", 1)],
                "funding": [payment, dict(payment, time=2 * HOUR + MINUTE)]}
        result = coverage(spec, data)
        self.assertEqual(result["accepted"], 1)
        self.assertEqual(result["failures"], {"late_settlement": 1, "missing_settlement": 1})
        data["spot"] = [candle("@2", -1, 0), candle("@2", 0)]
        result = coverage(spec, data)
        self.assertEqual(result["rejected"], 3)
        self.assertEqual(result["rows"][0]["reasons"], ["before_spot_inactive", "after_spot_missing"])
        with self.assertRaisesRegex(ValueError, "multiple settlements"):
            coverage(spec, dict(data, funding=[payment, payment]))

    def test_observation_identity_time_and_settlement(self):
        metadata = {"tokens": [{"name": "USDC", "index": 0}, {"name": "UBTC", "index": 7}],
                    "universe": [{"tokens": [7, 0], "name": "@2", "index": 2}]}
        self.assertEqual(spot_symbol(metadata), "@2")

        def record(response):
            return {"sent": 9000000, "received": 9000000, "response": response}

        levels = [[{"px": "99", "sz": "2"}], [{"px": "101", "sz": "3"}]]
        payment = {"time": 8999000, "coin": "BTC", "fundingRate": "-0.001"}
        sample = {
            "spot": record({"coin": "@2", "time": 8999900, "levels": levels}),
            "perp": record({"coin": "BTC", "time": 8999999, "levels": levels}),
            "context": record([{"universe": [{"name": "BTC"}]}, [{"markPx": 100, "funding": 0.002}]]),
            "funding": record([payment]),
        }
        result = summarize(sample, "@2")
        self.assertEqual(result["skew_ms"], 99)
        self.assertLess(result["entry_basis_bps"], 0)
        self.assertEqual(result["settled_rate"], -0.001)
        self.assertEqual(result["indicative_rate"], 0.002)
        with self.assertRaisesRegex(ValueError, "funding history"):
            summarize(dict(sample, funding=record([payment, payment])), "@2")
        for stamp in (9000001, 8997000, 8994000):
            sample["spot"]["response"]["time"] = stamp
            with self.assertRaises(ValueError):
                summarize(sample, "@2")

    def test_carry_open_exit_excludes_exit_day_funding_and_high(self):
        bars = [DailyBar("d0", 100, 102, 100, 102, 10, 0.01),
                DailyBar("d1", 103, 150, 100, 110, 10, None)]
        trade = Trade(0, 1, "d0", "d1", 0)
        result = settle_carry(bars, trade, 0.25, 0)
        self.assertFalse(result["forced"])
        self.assertAlmostEqual(result["funding"], 0.0102)
        self.assertAlmostEqual(result["fees"], 0.0007 * 4.06)
        self.assertAlmostEqual(result["spot_pnl"], -result["perp_pnl"])
        forced = settle_carry(bars, Trade(0, 1, "d0", "d1", 0, True), 0.25, 0)
        self.assertTrue(forced["forced"])
        self.assertAlmostEqual(forced["penalty"], 0.03)
        self.assertLess(forced["short_balance"], 0)

    def test_carry_close_requires_funding(self):
        trade = Trade(0, 0, "d0", "d0", 0, True)
        with self.assertRaisesRegex(ValueError, "funding"):
            settle_carry([DailyBar("d0", 100, 100, 100, 100, 10, None)], trade, 0.25, 0)

    def test_independent_drawdown_and_blocked_wealth(self):
        record = dict(valuation="daily_close", equity_curve=[4000, 5000, 4500, 4200],
                      final_equity=4200, max_drawdown=0.2, total_return=-0.16,
                      longest_drawdown_steps=2, unrecovered_steps=2, ruined=False,
                      trades=1, trade_returns=[-0.16])
        check_curve(record, 4)
        with self.assertRaisesRegex(ValueError, "blocked"):
            check_curve(record, 4, blocked=True)
        with self.assertRaisesRegex(ValueError, "metrics"):
            check_curve(dict(record, max_drawdown=0.16), 4)

    def test_publication_pins_status_even_if_local_manifest_is_replaced(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "run"
            with experiment(target, {}):
                write(target / "metrics.json", {"value": 1.0})
            status = target / "status.json"
            summary = {"metrics": {"value": 1}, "status_sha256": digest(status.read_bytes())}
            validate_run(target, summary)
            status.write_bytes(status.read_bytes() + b"\n")
            verify(target)
            with self.assertRaisesRegex(ValueError, "unregistered"):
                validate_run(target, summary)

    def test_gap_scenarios(self):
        for shock in SCENARIOS.values():
            self.assertEqual(settle(shock, 0)["final_equity"], 10000)
        self.assertEqual(settle(Shock(btc=0.2), 1)["final_equity"], 10000)
        self.assertEqual(settle(Shock(basis=0.1), 1)["final_equity"], 9600)
        self.assertTrue(settle(SCENARIOS["combined"], 1)["forced_exit"])

    def test_daily_dip_and_final_close(self):
        bars = [DailyBar("d0", 100, 100, 80, 80, 10, 0),
                DailyBar("d1", 80, 100, 80, 100, 10, 0),
                DailyBar("d2", 100, 100, 100, 100, 10, 0)]
        for end in (0, 2):
            with self.subTest(end=end), TemporaryDirectory() as directory:
                trade = Trade(0, end, "d0", bars[end].day, 0, end == 0)
                result = _run_single(Path(directory), "dip", bars[:end + 1], [trade], "trend",
                                     0, [0.01] * 30, [0.01, -0.2, 0.25][:end + 1],
                                     RiskConfig(max_s_struct=1.0, min_s_price=4.0))
                for policy in ("raw", "protected"):
                    metrics = result[policy]
                    self.assertEqual(metrics["trades"], 1)
                    self.assertEqual(metrics["equity_curve"], [START_EQUITY * 0.8] + [START_EQUITY] * end)
                    self.assertAlmostEqual(metrics["max_drawdown"], 0.2)

    def test_global_order_and_shared_capacity(self):
        plans = {"alpha": {0: [{"action": "enter", "kind": "trend"},
                               {"action": "exit", "kind": "trend", "exit_at_close": True}]},
                 "omega": {0: [{"action": "exit", "kind": "carry"}]}}
        self.assertEqual([item.phase for item in events(plans, 0)], [0, 1, 2])
        self.assertEqual(events(plans, 0), events(dict(reversed(plans.items())), 0))
        kinds = {"alpha": "trend", "omega": "carry"}
        for names in (kinds, reversed(kinds)):
            requests = dict.fromkeys(names, 100)
            self.assertEqual(allocation(requests, 100, 0.01, 1, kinds), dict.fromkeys(kinds, 49.26))

    def test_archive_exclusive_failure_and_tampering(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "trial"
            with experiment(target, {}):
                write(target / "result.json", {"answer": 42})
            verify(target)
            with self.assertRaises(FileExistsError), experiment(target, {}):
                self.fail("reused evidence")
            (target / "result.json").unlink()
            with self.assertRaises(ValueError):
                verify(target)
            failed = target.parent / "aborted"
            with self.assertRaises(InterruptedError), experiment(failed, {}):
                raise InterruptedError()
            self.assertTrue((failed / "failed.json").is_file())
            self.assertFalse((failed / "status.json").exists())

"""Exercise live reconnects and manifest replacement without a GPU."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpucheck.report import monitor, report


class MonitorTest(unittest.TestCase):
    def test_reject_changed_capture_before_publishing_completion(self):
        for change in ("replace", "truncate", "device", "delete", "manifest"):
            with self.subTest(change=change):
                self._check_changed_capture(change)

    def _check_changed_capture(self, change):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            manifest = root / "manifest.json"
            trace = root / "events.jsonl"
            meta = dict(
                v=1,
                clock="CLOCK_MONOTONIC",
                origin_ns=1,
                simulated=False,
                samples=0,
                incomplete=True,
                dropped=0,
                threshold_mib=512,
                stop="unfinished",
                gpu_uuid="GPU-a",
            )
            manifest.write_text(json.dumps(meta))
            sample = dict(
                v=1,
                seq=0,
                t_ns=1,
                end_ns=2,
                kind="sample",
                source="nvml",
                free_bytes=1,
                error=None,
            )
            trace.write_text(json.dumps(sample) + "\n")

            def finish(_):
                if change == "replace":
                    replacement = root / "new"
                    replacement.write_text(
                        json.dumps(dict(sample, free_bytes=2)) + "\n"
                    )
                    replacement.replace(trace)
                elif change == "delete":
                    trace.unlink()
                elif change == "manifest":
                    manifest.unlink()
                    return
                elif change == "truncate":
                    trace.write_bytes(b"")
                else:
                    meta["gpu_uuid"] = "GPU-b"
                meta.update(samples=1, incomplete=False, stop="duration")
                manifest.write_text(json.dumps(meta))

            with (
                patch("time.sleep", finish),
                patch("sys.stdout", new_callable=io.StringIO) as out,
                self.assertRaisesRegex(ValueError, "capture changed"),
            ):
                monitor(root)
            self.assertFalse(json.loads(out.getvalue())["complete"])

    def test_revalidate_after_partial_line(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.json"
            meta = dict(
                v=1,
                clock="CLOCK_MONOTONIC",
                origin_ns=1,
                simulated=False,
                samples=0,
                incomplete=True,
                dropped=0,
                threshold_mib=512,
                stop="unfinished",
            )
            manifest.write_text(json.dumps(meta))
            trace = root / "events.jsonl"
            trace.write_text("{")

            def finish(_):
                trace.write_text(
                    json.dumps(
                        dict(
                            v=1,
                            t_ns=1,
                            end_ns=2,
                            seq=0,
                            source="nvml",
                            kind="sample",
                            free_bytes=None,
                            error="lost",
                            available_bytes=123,
                        )
                    )
                    + "\n"
                )
                meta.update(samples=True, incomplete=False, stop="duration")
                manifest.write_text(json.dumps(meta))

            with (
                patch("time.sleep", finish),
                patch("sys.stdout", new_callable=io.StringIO) as out,
            ):
                with self.assertRaisesRegex(
                    ValueError, "invalid capture manifest"
                ):
                    monitor(root)
                self.assertEqual(
                    json.loads(out.getvalue())["status"], "unknown"
                )
            with self.assertRaisesRegex(ValueError, "invalid capture manifest"):
                report(root)
            meta["samples"] = 1
            manifest.write_text(json.dumps(meta))
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                monitor(root)
                snapshot = json.loads(out.getvalue())
                self.assertEqual(snapshot["status"], "stale")
                self.assertIsNone(snapshot["available_bytes"])

    def test_snapshot_redacts_and_preserves_unknown(self):
        from gpucheck.report import processes

        with (
            patch("subprocess.run") as run,
            patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            run.return_value.stdout = (
                "GPU-private, 34, [N/A]\nGPU-private, 35, 44\n"
            )
            processes()
            self.assertNotIn("private", out.getvalue())
            self.assertEqual(
                [r["used_mib"] for r in json.loads(out.getvalue())["rows"]],
                [None, 44],
            )

    def test_lost_prefix_and_combined_gap_match_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            meta = dict(
                v=1,
                clock="CLOCK_MONOTONIC",
                origin_ns=1,
                simulated=True,
                samples=2,
                incomplete=True,
                dropped=2,
                threshold_mib=512,
                stop="overflow",
            )
            (root / "synthetic-manifest.json").write_text(json.dumps(meta))
            with (root / "synthetic-events.jsonl").open("w") as trace:
                for seq, t in [(1, 100_000_000), (3, 1_200_000_000)]:
                    row = dict(
                        v=1,
                        seq=seq,
                        t_ns=t,
                        end_ns=t,
                        kind="sample",
                        source="fake",
                        error=None,
                        free_bytes=0,
                    )
                    print(json.dumps(row), file=trace)
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                with self.assertRaisesRegex(ValueError, "incomplete capture"):
                    monitor(root)
                snapshot = json.loads(out.getvalue())
                report(root)
            summary = json.loads((root / "synthetic-summary.json").read_text())
            for result in (snapshot, summary):
                self.assertEqual(result["gaps"], 2)
                self.assertEqual(result["incidents"], [])

    def test_slow_reader_catches_up_and_reconnects_with_bounded_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "synthetic-manifest.json"
            trace = root / "synthetic-events.jsonl"
            meta = dict(
                v=1,
                clock="CLOCK_MONOTONIC",
                origin_ns=1,
                simulated=True,
                samples=0,
                incomplete=True,
                dropped=0,
                threshold_mib=512,
                stop="unfinished",
            )
            manifest.write_text(json.dumps(meta))
            trace.touch()

            def finish(_):
                with trace.open("a") as stream:
                    for seq in range(320):
                        t = seq * 100_000_000
                        row = dict(
                            v=1,
                            seq=seq,
                            t_ns=t,
                            end_ns=t + 1,
                            kind="sample",
                            source="fake",
                            error=None,
                            free_bytes=0 if seq % 32 < 11 else 1024**3,
                        )
                        print(json.dumps(row), file=stream)
                meta.update(
                    samples=320, incomplete=False, stop="duration", skipped=1
                )
                manifest.write_text(json.dumps(meta))

            with (
                patch("time.sleep", finish),
                patch("sys.stdout", new_callable=io.StringIO) as out,
            ):
                monitor(root)
                monitor(root)
            initial, final, replay = map(
                json.loads, out.getvalue().splitlines()
            )
            self.assertFalse(initial["complete"])
            self.assertEqual(final, replay)
            with patch("sys.stdout", new_callable=io.StringIO):
                report(root)
            summary = json.loads((root / "synthetic-summary.json").read_text())
            self.assertEqual(final["incidents"], summary["incidents"][-8:])
            self.assertIsNone(initial["skipped"])
            self.assertEqual(final["skipped"], 1)
            self.assertEqual(summary["skipped"], 1)
            self.assertEqual(summary["gaps"], 0)
            self.assertEqual(final["seq"], 319)
            self.assertEqual(len(final["incidents"]), 8)
            self.assertEqual(final["incidents"][-1]["end_ns"], 31_900_000_000)

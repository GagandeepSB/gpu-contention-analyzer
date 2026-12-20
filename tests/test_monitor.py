"""Exercise live reconnects and manifest replacement without a GPU."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpucheck.report import monitor


class MonitorTest(unittest.TestCase):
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
            meta["samples"] = 1
            manifest.write_text(json.dumps(meta))
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                monitor(root)
                self.assertEqual(json.loads(out.getvalue())["status"], "stale")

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

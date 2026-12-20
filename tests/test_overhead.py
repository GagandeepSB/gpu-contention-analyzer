"""Check local recorder budget boundaries without starting a device run."""

import json
import tempfile
import unittest
from pathlib import Path

from tests import bench_recorder


class OverheadTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.meta = dict(
            v=1,
            origin_ns=1,
            threshold_mib=512,
            samples=600,
            dropped=0,
            skipped=0,
            simulated=False,
            incomplete=False,
            stop="duration",
            clock="CLOCK_MONOTONIC",
            gpu_uuid="private",
        )
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text(json.dumps(self.meta))
        self.path = self.root / "events.jsonl"
        with self.path.open("w") as stream:
            for seq in range(600):
                t = seq * 100_000_000 + seq % 2 * 5000
                print(
                    json.dumps(
                        dict(
                            v=1,
                            seq=seq,
                            t_ns=t,
                            end_ns=t + 1,
                            kind="sample",
                            source="nvml",
                            free_bytes=1,
                            error=None,
                        )
                    ),
                    file=stream,
                )

    def test_limits_and_jitter(self):
        result = bench_recorder.summarize(self.root, 0.2, 40960)
        self.assertEqual(result["over_budget"], [])
        self.assertEqual(result["absolute_jitter_us"]["p99"], 5)
        self.assertNotIn("private", json.dumps(result))
        result = bench_recorder.summarize(self.root, 0.21, 40961)
        self.assertEqual(result["over_budget"], ["cpu_s", "rss_kib"])

    def test_disk_regression(self):
        data = self.path.read_text().replace("\n", " " * 512 + "\n")
        self.path.write_text(data)
        result = bench_recorder.summarize(self.root, 0.1, 20000)
        self.assertEqual(result["over_budget"], ["event_bytes"])

    def test_invalid_runs(self):
        for key, value in (
            ("skipped", 1),
            ("skipped", False),
            ("dropped", 1),
            ("incomplete", True),
            ("simulated", True),
            ("gpu_uuid", None),
        ):
            self.manifest.write_text(
                json.dumps(dict(self.meta, **{key: value}))
            )
            with self.assertRaises(ValueError):
                bench_recorder.summarize(self.root, 0.1, 20000)
        self.manifest.write_text(json.dumps(self.meta))
        self.path.write_text("")
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            bench_recorder.summarize(self.root, 0.1, 20000)

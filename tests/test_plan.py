import json
import tempfile
import unittest
from pathlib import Path

from gpucheck.plan import dry_run


class PlanTests(unittest.TestCase):
    def test_golden_abba_expands_per_workload(self):
        result = dry_run(Path(__file__).parents[1] / "plans" / "example.json")
        self.assertEqual(
            [
                (trial["workload"], trial["configuration"])
                for trial in result["trials"]
            ],
            [
                (workload, config)
                for workload in ("short", "coding")
                for config in ("A", "B", "B", "A")
            ],
        )
        self.assertEqual(result["estimated_wall_s"], 8 * (60 + 30 + 120 + 60))
        self.assertEqual(result["requests_allowed"], 8 * 120)
        self.assertEqual(result["disk_limit_mib"], 8 * 128)
        self.assertTrue(result["stop_conditions"])

    def test_reverse_baab_expands_with_unique_ids(self):
        source = json.loads(
            (Path(__file__).parents[1] / "plans" / "example.json").read_text()
        )
        source["order"] = ["B", "A", "A", "B"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps(source))
            result = dry_run(path)
        self.assertEqual(
            [trial["configuration"] for trial in result["trials"]],
            ["B", "A", "A", "B"] * len(source["workloads"]),
        )
        ids = [trial["id"] for trial in result["trials"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_rejects_invalid_plans(self):
        source = json.loads(
            (Path(__file__).parents[1] / "plans" / "example.json").read_text()
        )
        cases = [
            {**source, "extra": True},
            {**source, "version": 2},
            {**source, "idle_s": 0},
            {**source, "measure_s": 119},
            {**source, "workloads": ["unknown"]},
            {**source, "concurrency": True},
            {**source, "order": ["A", "B", "A"]},
            {**source, "endpoint": "https://example.com"},
        ]
        for case in cases:
            with self.subTest(case=case):
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "plan.json"
                    path.write_text(json.dumps(case))
                    with self.assertRaises(ValueError):
                        dry_run(path)


if __name__ == "__main__":
    unittest.main()

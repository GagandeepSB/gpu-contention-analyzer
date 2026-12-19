import unittest

from compare import decide, requests


class Comparison(unittest.TestCase):
    def block(self, rates):
        return [
            dict(
                start=i,
                end=i + 1,
                issues=[],
                environment=["desktop"],
                settings=["short"],
                model_config=["q4", 4096],
                reserve=r,
                aggregate=v,
                reasons=[],
                gap_ms={"p99": 16},
                long_fraction=0,
            )
            for i, (r, v) in enumerate(
                zip([None, None, 480, 640, 640, 480], [None, None, *rates])
            )
        ]

    def test_reverse_block(self):
        rows = self.block([13, 10, 10, 12])
        for row, reserve in zip(rows[2:], [640, 480, 480, 640]):
            row["reserve"] = reserve
        self.assertIn("Median B − A +2.50", decide(rows))

    def test_pairs(self):
        rows = self.block([10, 12, 13, 10])
        self.assertIn("descriptive only", decide(rows))
        rows[-1]["start"] = 0
        self.assertIn("unordered", decide(rows))
        self.assertIn("descriptive only", decide(self.block([10, 11, 12, 12])))
        self.assertIn("inconsistent", decide(self.block([10, 12, 9, 10])))
        rows = self.block([10, 12, 13, 10])
        rows[-1]["gap_ms"]["p99"] = 20
        self.assertIn("desktop limits", decide(rows))
        rows = self.block([10, 12, 13, 10])
        rows[3]["model_config"] = ["q8", 4096]
        self.assertIn("unmatched", decide(rows))

    def test_usage(self):
        issues = []
        x = dict(
            phase="inference",
            sent=0,
            first=1000000,
            end=1000000000,
            tokens=6,
            decode=None,
            correct=True,
        )
        result = requests([dict(phase="cold", end=0), x], 0, 2000000000, issues)
        self.assertFalse(issues)
        self.assertEqual(result["first_ms"]["p95"], 1)
        self.assertEqual(result["aggregate"], 3)
        self.assertEqual(result["e2e"], 6)
        self.assertEqual(result["matched"], 1)
        clipped = requests(
            [dict(phase="warmup", end=0), dict(x, truncated=True)],
            0,
            2000000000,
            issues,
        )
        self.assertEqual(clipped["matched"], 0)
        self.assertEqual(clipped["truncated"], 1)
        self.assertEqual(issues, ["output token limit"])
        issues.clear()
        x["tokens"] = None
        self.assertIsNone(requests([x], 0, 2000000000, issues)["aggregate"])
        self.assertTrue(issues)


if __name__ == "__main__":
    unittest.main()

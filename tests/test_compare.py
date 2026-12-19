import unittest

from gpucheck.compare import blocks, decide, requests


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

    def test_blocks(self):
        rows = self.block([10, 12, 13, 10])
        for i, r in enumerate(rows):
            r.update(name=str(i), settings=["short", "hash", "warm"])
        for i, r in enumerate(self.block([10, 10, 10, 10])[2:], 6):
            rows.append(
                dict(
                    r,
                    name=str(i),
                    start=i,
                    end=i + 1,
                    settings=["coding", "hash", "cold"],
                )
            )
        reports = blocks(rows)
        self.assertEqual([r["fixture"] for r in reports], ["short", "coding"])
        self.assertEqual(reports[0]["delta_tokens_s"], [2, 3])
        self.assertEqual(reports[1]["median_tokens_s"], 0)
        self.assertEqual(reports[1]["cache"], "cold")
        for n in (1, 2, 3):
            self.assertIn(
                "insufficient evidence", blocks(rows[:-n])[1]["result"]
            )
        rows[-1]["settings"][2] = "warm"
        self.assertNotIn("delta_tokens_s", blocks(rows)[1])

    def test_trial_idle(self):
        rows = self.block([10, 12, 13, 10])
        rows[2].update(idle=dict(rows[0], gap_ms={"p99": 21}), recovery=rows[1])
        self.assertIn("desktop limits", decide(rows))
        self.assertIn("degraded trial idle", rows[2]["issues"])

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


class Qualification(unittest.TestCase):
    def test_missing_references_and_short_tolerance(self):
        from gpucheck.compare import compare, rank

        self.assertIn(
            "insufficient", rank([], [dict(issues=[])] * 8, {}, 0.1, 0.01)
        )
        with self.assertRaisesRegex(ValueError, "two fractions"):
            compare([], None, [0.2])

    def test_short_settings(self):
        from gpucheck.compare import qualify

        for settings in ([], ["short"], ["short", "hash"], "abc", {}):
            rows = [{}, {}, dict(name="partial", settings=settings)]
            self.assertIn("insufficient", qualify(rows, 0.2, 0.01)[0]["result"])
            self.assertIn("insufficient", blocks(rows)[0]["result"])

    def test_interleaved_blocks(self):
        from gpucheck.compare import qualify

        trials = [
            dict(name=str(i), settings=[fixture, "hash", "warm"])
            for i, fixture in enumerate(["short", "coding"] * 8)
        ]
        self.assertIn(
            "mixed block", qualify([{}, {}, *trials], 0.2, 0.01)[0]["result"]
        )

    def test_calibration(self):
        from gpucheck.compare import qualify

        def result(b=13, reverse=13, degraded=False, mismatch=False):
            rows = Comparison().block([10, b, b, 11])
            for i, (reserve, rate) in enumerate(
                zip([640, 480, 480, 640], [reverse, 10, 11, reverse]), 6
            ):
                rows.append(
                    dict(
                        rows[2],
                        reserve=reserve,
                        aggregate=rate,
                        start=i,
                        end=i + 1,
                        issues=[],
                    )
                )
            for i, t in enumerate(rows):
                t.update(
                    name=str(i),
                    settings=["short", "hash", "warm"],
                    binding="demo",
                    truncated=0,
                )
                if i >= 2:
                    t.update(idle=rows[0], recovery=rows[1])
            if degraded:
                rows[3]["gap_ms"] = {"p99": 30}
            if mismatch:
                rows[5]["binding"] = "changed"
            decision = qualify(rows, 0.2, 0.01)[0]
            if "delta_tokens_s" in decision:
                self.assertEqual(
                    decision["delta_tokens_s"],
                    [b - 10, b - 11, reverse - 10, reverse - 11],
                )
            return decision["result"]

        self.assertIn("B faster", result())
        self.assertIn("tie", result(11, 11))
        self.assertIn("insufficient", result(13, 8))
        self.assertIn("sole qualifying", result(degraded=True))
        self.assertIn("insufficient", result(mismatch=True))


if __name__ == "__main__":
    unittest.main()

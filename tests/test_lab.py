import unittest

from gpucheck.frames import effect, frames, index_frames, measure


class Presentation(unittest.TestCase):
    def test_reused_index_accepts_reordered_rows_and_rejects_missing_ids(self):
        rows = [
            dict(id=1, present_ns=105, received_ns=106, output=1, refresh_ns=1),
            dict(id=1, commit_ns=100),
            dict(id=0, commit_ns=10),
        ]
        index = index_frames(rows)
        self.assertEqual(measure(index, 0, 100, 60)["unresolved"], 1)
        self.assertEqual(measure(index, 100, 110, 60)["latency_ms"]["n"], 1)
        for invalid in (rows[1:2], rows[:2], rows[::2], rows + rows[:1]):
            with self.assertRaises(ValueError):
                index_frames(invalid)

    def test_phase_crossing_is_late_and_not_a_gap(self):
        rows = []
        for i, (commit, present) in enumerate(
            [(10, 20), (30, 110), (40, 0), (50, None)]
        ):
            rows.append(dict(id=i, commit_ns=commit))
            if present is not None:
                rows.append(
                    dict(
                        id=i,
                        present_ns=present,
                        refresh_ns=16_666_667,
                        received_ns=max(present, commit) + 1,
                        output=1,
                    )
                )
        data = frames(rows, 0, 100, 60)
        self.assertEqual(data["late"], 1)
        self.assertEqual(data["discarded"], 1)
        self.assertEqual(data["unresolved"], 1)
        self.assertEqual(data["latency_ms"]["n"], 1)
        self.assertEqual(data["gap_ms"]["n"], 0)
        self.assertEqual(data["discard_fraction"], 0.5)
        self.assertIsNone(frames([], 0, 100, 60)["discard_fraction"])

    def test_discontinuities_split_gaps(self):
        rows = []
        presentations = [
            (1, 1, 16666667),
            (16666668, 2, 16666667),
            (33333335, 2, 20000000),
        ]
        for i, (at, output, refresh) in enumerate(presentations):
            rows.extend(
                [
                    dict(id=i, commit_ns=at - 1),
                    dict(
                        id=i,
                        present_ns=at,
                        refresh_ns=refresh,
                        received_ns=at + 1,
                        output=output,
                    ),
                ]
            )
        data = frames(rows, 0, 100000000, 60)
        self.assertEqual(data["gap_ms"]["n"], 0)
        self.assertEqual(data["latency_ms"]["n"], 3)
        self.assertEqual(data["reasons"].count("output changed or unknown"), 1)
        self.assertEqual(data["reasons"].count("refresh mismatch"), 1)

    def test_60hz_gap_golden(self):
        rows = []
        for i, at in enumerate([1, 16_667_001, 33_334_001, 83_334_001]):
            rows.extend(
                [
                    dict(id=i, commit_ns=at - 1),
                    dict(
                        id=i,
                        present_ns=at,
                        refresh_ns=16_666_667,
                        received_ns=at + 1,
                        output=1,
                    ),
                ]
            )
        data = frames(rows, 0, 100_000_000, 60)
        self.assertEqual(data["gap_ms"]["p99"], 50)
        self.assertEqual(data["long_fraction"], 1 / 3)

    def test_order(self):
        rows = []
        for i, n in enumerate([1, 2, 3, 7, 8]):
            t = n * 16666667
            rows.extend(
                [
                    dict(id=i, commit_ns=t - 10),
                    dict(
                        id=i,
                        present_ns=t if i != 2 else 0,
                        refresh_ns=16666667,
                        received_ns=t + 100,
                        output=1,
                    ),
                ]
            )
        data = frames(rows[::-1], 0, 150000000, 60)
        self.assertEqual(data["discarded"], 1)
        self.assertEqual(data["gap_ms"]["p99"], 83.333335)
        self.assertEqual(data["long_fraction"], 1 / 3)
        self.assertEqual(effect(data, data), "within exploratory limits")
        self.assertIsNone(frames(rows, 0, 150000000, 0)["long_fraction"])
        self.assertRaises(ValueError, frames, rows + rows, 0, 150000000, 60)
        rows[1]["present_ns"] = 5
        self.assertRaises(ValueError, frames, rows, 0, 150000000, 60)


if __name__ == "__main__":
    unittest.main()

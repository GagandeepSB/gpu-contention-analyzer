import unittest

from frames import effect, frames


class Presentation(unittest.TestCase):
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

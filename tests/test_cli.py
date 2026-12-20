import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

exe = Path(sys.argv.pop(1)).resolve() if __name__ == "__main__" else None


def run(*args, ok=True):
    p = subprocess.run([exe, *args], capture_output=True, text=True)
    if (p.returncode == 0) != ok:
        raise AssertionError((p.returncode, p.stdout, p.stderr))
    return p.stdout + p.stderr


@unittest.skipIf(exe is None, "CTest supplies the compiled recorder")
class Replay(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.events = self.root / "synthetic-events.jsonl"

    def trace(self, values):
        rows = [
            dict(
                v=1,
                seq=i,
                t_ns=i * 100000000,
                end_ns=i * 100000000,
                source="fake",
                kind="sample",
                free_bytes=None if x is None else x * 1048576,
                error="missing" if x is None else None,
            )
            for i, x in enumerate(values)
        ]
        self.events.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def report(self):
        run("report", self.root)
        return json.loads((self.root / "synthetic-summary.json").read_text())

    def test_ambiguous_evidence(self):
        self.trace([900])
        trace = self.events.read_text()
        self.events.write_text('{"free_bytes":0,' + trace[1:])
        self.assertIn("line 1", run("report", self.root, ok=False))
        self.events.write_text(trace)
        (self.root / "synthetic-manifest.json").write_text(
            '{"incomplete":false,"incomplete":true}'
        )
        self.assertIn("duplicate", run("report", self.root, ok=False))

    def test_clips(self):
        self.trace([900] * 350 + [500] * 11 + [900] * 600)
        rows = self.events.read_text().splitlines()
        for i in (380, 900):
            rows[i] = json.dumps(dict(json.loads(rows[i]), marker=True))
        self.events.write_text("\n".join(rows) + "\n")
        a, b = self.report()["clips"]
        self.assertEqual((a["first"], a["last"]), (60, 480))
        self.assertEqual(len(a["triggers"]), 2)
        self.assertTrue(a["post_complete"])
        self.assertEqual((b["first"], b["last"]), (600, 960))
        self.assertFalse(b["post_complete"])

    def test_clip_includes_first_sample_confirming_deadline(self):
        self.trace([900] * 104)
        rows = list(map(json.loads, self.events.read_text().splitlines()))
        rows[0]["marker"] = True
        for row in rows[1:]:
            row["t_ns"] -= 1
            row["end_ns"] = row["t_ns"]
        self.events.write_text("".join(json.dumps(x) + "\n" for x in rows))
        (clip,) = self.report()["clips"]
        self.assertTrue(clip["post_complete"])
        self.assertEqual(clip["last"], 101)

    def test_missing_post_trigger_evidence(self):
        self.trace([500] * 11 + [900] * 5)
        rows = list(map(json.loads, self.events.read_text().splitlines()))
        for row in rows[11:]:
            row["t_ns"] += 11_000_000_000
            row["end_ns"] = row["t_ns"]
        self.events.write_text("".join(json.dumps(x) + "\n" for x in rows))
        self.assertFalse(self.report()["clips"][0]["post_complete"])

    def test_marker_after_sequence_gap(self):
        self.trace([900] * 6)
        rows = list(map(json.loads, self.events.read_text().splitlines()))
        del rows[2]
        (self.root / "synthetic-manifest.json").write_text(
            json.dumps(dict(dropped=1, samples=5))
        )
        rows[1]["marker"] = rows[2]["marker"] = True
        self.events.write_text("".join(json.dumps(x) + "\n" for x in rows))
        summary = self.report()
        self.assertEqual(summary["gaps"], 1)
        first, second = summary["clips"]
        self.assertEqual((first["last"], second["first"]), (1, 3))
        self.assertFalse(first["post_complete"])

    def test_schema(self):
        self.trace([500, None])
        self.assertEqual(self.report()["missing"], 1)
        for key, value in [
            ("end_ns", -1),
            ("gpu_busy_pct", 101),
            ("v", 2),
            ("free_bytes", -1),
            ("seq", True),
        ]:
            self.trace([500])
            row = json.loads(self.events.read_text())
            row[key] = value
            self.events.write_text(json.dumps(row) + "\n")
            self.assertIn("line 1", run("report", self.root, ok=False))

    def test_record(self):
        for name in ["one", "two"]:
            folder = self.root / name
            args = (
                "record",
                "--backend",
                "fake",
                "--duration",
                "4",
                "--out",
                folder,
            )
            run(*args)
            run(*args, ok=False)
            data = (folder / self.events.name).read_bytes()
            self.assertEqual(
                [json.loads(r)["t_ns"] for r in data.splitlines()],
                list(range(0, 4000000000, 100000000)),
            )
            if name == "one":
                first = data
            else:
                self.assertEqual(first, data)
        self.trace([500])
        with self.events.open("ab") as f:
            f.write(b"{")
        self.assertTrue(self.report()["incomplete"])
        self.events.write_bytes(b"{}\n{")
        self.assertIn("line 1", run("report", self.root, ok=False))

    def test_dropped(self):
        self.trace([500] * 12)
        lines = self.events.read_text().splitlines(keepends=True)
        self.events.write_text("".join(lines[:5] + lines[6:]))
        (self.root / "synthetic-manifest.json").write_text(
            json.dumps({"dropped": 1, "samples": 11})
        )
        result = self.report()
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["dropped"], 1)
        self.assertEqual(result["incidents"], [])
        (self.root / "synthetic-manifest.json").write_text(
            json.dumps({"dropped": 2, "samples": 11})
        )
        self.assertIn("drop count mismatch", run("report", self.root, ok=False))

    def test_pressure(self):
        for v in [
            [900] * 11,
            [500] * 10,
            [512] * 11,
            [500] * 6 + [None] + [500] * 10,
        ]:
            self.trace(v)
            self.assertFalse(self.report()["incidents"])
        self.trace([500] * 11 + [769] * 21)
        self.assertEqual(
            self.report()["incidents"],
            [dict(start_ns=0, alert_ns=10**9, end_ns=3100000000)],
        )
        self.trace([500] * 11 + [768] * 21 + [None] + [900] * 20)
        self.assertIsNone(self.report()["incidents"][0]["end_ns"])
        self.trace([500] * 11 + [769] * 15 + [None] + [769] * 21)
        self.assertEqual(self.report()["incidents"][0]["end_ns"], 4700000000)
        self.trace([500] * 14)
        rows = list(map(json.loads, self.events.read_text().splitlines()))
        for r in rows[3:]:
            r["end_ns"] += 300000000
            r["t_ns"] += 300000000
        self.events.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(self.report()["incidents"][0]["start_ns"], 600000000)

    def test_privacy(self):
        self.trace([None])
        self.events.write_text(
            self.events.read_text().replace('"missing"', '"DUMMY_SECRET"')
        )
        self.report()
        for name in ["synthetic-report.md", "synthetic-summary.json"]:
            text = (self.root / name).read_text()
            self.assertNotIn("DUMMY_SECRET", text)
        self.assertIn(
            "SYNTHETIC", (self.root / "synthetic-report.md").read_text()
        )

    def test_limit(self):
        run(
            "record",
            "--backend",
            "fake",
            "--out",
            self.root / "cap",
            "--max-bytes",
            "450",
            ok=False,
        )
        self.root /= "cap"
        self.assertTrue(self.report()["incomplete"])
        self.assertGreater(self.report()["samples"], 0)
        self.assertLessEqual((self.root / self.events.name).stat().st_size, 450)

    def test_interrupt(self):
        import signal
        import time

        folder = self.root / "stop"
        with subprocess.Popen(
            [
                exe,
                "record",
                "--backend",
                "fake",
                "--duration",
                "86400",
                "--out",
                folder,
            ],
            stdout=subprocess.DEVNULL,
        ) as p:
            for _ in range(500):
                if (folder / self.events.name).exists() and (
                    folder / self.events.name
                ).stat().st_size:
                    break
                time.sleep(0.002)
            p.send_signal(signal.SIGINT)
            self.assertEqual(p.wait(timeout=5), 130)
        self.root = folder
        self.assertTrue(self.report()["incomplete"])

    def test_write_failure(self):
        import resource
        import signal

        def limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024))

        p = subprocess.run(
            [
                exe,
                "record",
                "--backend",
                "fake",
                "--out",
                self.root / "limited",
            ],
            preexec_fn=limit,
            capture_output=True,
        )
        self.assertEqual(p.returncode, 1)
        self.root /= "limited"
        manifest = json.loads(
            (self.root / "synthetic-manifest.json").read_text()
        )
        self.assertEqual(manifest["stop"], "write failure")
        self.assertEqual(
            manifest["samples"],
            (self.root / "synthetic-events.jsonl").read_bytes().count(b"\n"),
        )
        self.assertTrue(self.report()["incomplete"])


if __name__ == "__main__":
    unittest.main()

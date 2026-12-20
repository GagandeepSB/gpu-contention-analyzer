import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from gpucheck.compare import compare, read
from gpucheck.evidence import summarize
from gpucheck.report import trial_manifest
from gpucheck.storage import save

NS = 10**9


def create(root, offset, reserve):
    folder = root / "telemetry"
    folder.mkdir(parents=True)
    start = offset * NS
    duration = 60 if reserve is None else 270
    stop = start + duration * NS
    m = dict(
        v=1,
        synthetic=True,
        incomplete=False,
        clock="CLOCK_MONOTONIC",
        start=start,
        end=stop,
        hz=10,
        session="mock-boot",
        graphics="no match",
        profile="performance",
    )
    if reserve is not None:
        m.update(
            phase_start=start + 90 * NS,
            phase_end=stop - 60 * NS,
            idle=start,
            recovery=stop - 60 * NS,
            recovery_end=stop,
            binding="fixture",
            warmup=start + 60 * NS,
            model="test",
            revision="v1",
            cache="warm",
            scene="desk",
            fixture="short",
            reserve=reserve,
            precision="q4",
            context=4096,
            restart=False,
            workload_hash="fixture",
        )
        x = dict(
            phase="inference",
            sent=start + 91 * NS,
            first=start + 92 * NS,
            end=start + 93 * NS,
            tokens=reserve // 10,
            decode=None,
            correct=True,
            truncated=False,
        )
        with (root / "requests.jsonl").open("w") as stream:
            print(
                json.dumps(dict(phase="warmup", end=start + 89 * NS)),
                file=stream,
            )
            for offset in range(0, 118, 3):
                print(
                    json.dumps(
                        {
                            k: v + offset * NS
                            if k in ("sent", "first", "end")
                            else v
                            for k, v in x.items()
                        }
                    ),
                    file=stream,
                )
    save(root / "trial.json", m)
    save(
        folder / "manifest.json",
        dict(
            v=1,
            clock=m["clock"],
            simulated=False,
            incomplete=False,
            skipped=0,
            dropped=0,
            stop="duration",
            threshold_mib=512,
            origin_ns=start,
            samples=duration * 10,
            gpu_model="mock",
            gpu_uuid="GPU-00000000-0000-0000-0000-000000000001",
            driver="mock",
        ),
    )
    with (
        (root / "frames.jsonl").open("w") as frames,
        (folder / "events.jsonl").open("w") as log,
    ):
        for i in range(duration * 10):
            t = i * 100000000
            print(json.dumps(dict(id=i, commit_ns=start + t)), file=frames)
            print(
                json.dumps(
                    dict(
                        id=i,
                        present_ns=start + t + 1,
                        received_ns=start + t + 2,
                        output=1,
                        refresh_ns=100000000,
                    )
                ),
                file=frames,
            )
            print(
                json.dumps(
                    dict(
                        v=1,
                        seq=i,
                        t_ns=t,
                        end_ns=t + 1,
                        source="nvml",
                        kind="sample",
                        error=None,
                        free_bytes=NS,
                    )
                ),
                file=log,
            )


def demo(base):
    base.mkdir(mode=0o700)
    for i, reserve in enumerate(
        [None, None, 100, 200, 200, 100, 200, 100, 100, 200]
    ):
        create(base / f"demo-{i}", 300 * i + 1, reserve)


class Evidence(unittest.TestCase):
    def test_dispatch_requires_live_recorder(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            create(root, 1, 100)
            path = root / "telemetry/manifest.json"
            with self.assertRaises(ValueError):
                trial_manifest(path, active=True)
            active = dict(
                read(path), incomplete=True, stop="unfinished", samples=0
            )
            save(path, active)
            self.assertEqual(trial_manifest(path, active=True), active)
            for change in (
                dict(simulated=True),
                dict(stop="signal"),
                dict(skipped=1),
                dict(dropped=1),
                dict(threshold_mib=100),
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    save(path, dict(active, **change))
                    trial_manifest(path, active=True)

    def test_invalid_manifest_excludes_trial(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            base = Path(folder)
            demo(base / "runs")
            roots = sorted((base / "runs").iterdir())
            cases = [
                dict(v=True),
                dict(incomplete=None),
                dict(dropped=0.0),
                dict(skipped=False),
                dict(simulated=0),
                dict(padding="x" * 65536),
            ]
            for root, change in zip(roots, cases):
                path = root / "telemetry/manifest.json"
                save(path, dict(read(path), **change))
            compare(roots, base / "out", (0.1, 0.1))
            report = read(base / "out/summary.json")
            self.assertEqual(
                [r["status"] for r in report["rows"][: len(cases)]],
                ["invalid"] * len(cases),
            )
            self.assertIn("insufficient evidence", report["result"])

    def test_device_and_phase_coverage(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            base = Path(folder)
            demo(base / "runs")
            roots = sorted((base / "runs").iterdir())
            path = roots[0] / "telemetry/manifest.json"
            save(path, dict(read(path), gpu_uuid=None))
            compare(roots, base / "missing", (0.1, 0.1))
            missing = read(base / "missing/summary.json")
            self.assertIn(
                "unverified GPU identity", missing["rows"][0]["issues"]
            )
            self.assertIn("insufficient evidence", missing["result"])
            path = roots[8] / "telemetry/manifest.json"
            save(path, dict(read(path), origin_ns=read(path)["origin_ns"] + NS))
            for i, device in [
                (2, "GPU-00000000-0000-0000-0000-000000000002"),
                (3, None),
                (4, "unknown"),
            ]:
                path = roots[i] / "telemetry/manifest.json"
                save(path, dict(read(path), gpu_uuid=device))
            for i, index in [(5, 0), (6, 700), (7, -1)]:
                path = roots[i] / "telemetry/events.jsonl"
                lines = path.read_text().splitlines()
                lines[index] = json.dumps(
                    dict(
                        json.loads(lines[index]), free_bytes=None, error="lost"
                    )
                )
                path.write_text("\n".join(lines) + "\n")
            compare(roots, base / "report")
            report = base / "report/summary.json"
            rows = read(report)["rows"]
            self.assertIn("different GPU device", rows[2]["issues"])
            for row in rows[3:5]:
                self.assertIn("unverified GPU identity", row["issues"])
            for row in rows[5:9]:
                self.assertIn("telemetry gap", row["issues"])
            self.assertNotIn("GPU-0000", report.read_text())

    def test_block(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            base = Path(folder)
            roots = [base / str(i) for i in range(6)]
            for i, reserve in enumerate([None, None, 100, 200, 200, 100]):
                create(roots[i], 300 * i + 1, reserve)
            compare(roots, base / "report")
            self.assertIn(
                "descriptive only", read(base / "report/summary.json")["result"]
            )
            self.assertIn(
                "request_first", (base / "report/timeline.csv").read_text()
            )
            path = roots[2] / "trial.json"
            save(path, dict(read(path), session="other-boot"))
            compare(roots, base / "reboot")
            self.assertIn(
                "unmatched conditions",
                read(base / "reboot/summary.json")["result"],
            )
            save(path, dict(read(path), model=None, graphics="fault"))
            path = roots[1] / "telemetry/manifest.json"
            save(path, dict(read(path), origin_ns=read(path)["origin_ns"] + NS))
            compare(roots, base / "bad")
            rows = read(base / "bad/summary.json")["rows"]
            self.assertIn("telemetry gap", rows[1]["issues"])
            self.assertIn("unverified workload settings", rows[2]["issues"])
            self.assertIn(
                "graphics monitoring incomplete or fault detected",
                rows[2]["issues"],
            )


class ShareableEvidence(unittest.TestCase):
    def test_export_excludes_local_strings(self):
        from unittest.mock import patch

        row = dict(
            settings=["private"],
            synthetic=False,
            binding="private",
            issues=["private"],
            gap_ms={"p99": 6, "note": "private"},
            first_ms=None,
            matched=1,
            completed=1,
            failed=0,
            cutoffs=0,
            truncated=None,
            aggregate=2,
            minimum_mib=0,
            pressure_s=0,
            discarded=0,
            max_gap_ms="private",
        )
        with (
            patch("gpucheck.evidence.terminal", return_value="complete"),
            patch("gpucheck.evidence.inspect", return_value=row),
        ):
            result = summarize("private")
        self.assertNotIn("private", str(result))
        self.assertEqual(result["gap_ms"]["p99"], 6)
        self.assertEqual(result["minimum_mib"], 0)
        self.assertIsNone(result["first_ms"]["p99"])
        self.assertEqual(result["verdict"], "insufficient evidence")

    def test_manifest_simulation_and_abort(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(summarize(root)["state"], "incomplete")
            create(root, 1, 100)
            trial = root / "trial.json"
            save(trial, dict(read(trial), synthetic=False))
            manifest = root / "telemetry/manifest.json"
            save(manifest, dict(read(manifest), simulated=True))
            derived = root / "frames.json"
            derived.write_text("preserve")
            result = summarize(root)
            self.assertEqual(derived.read_text(), "preserve")
            self.assertTrue(result["has_phase_controls"])
            self.assertTrue(result["synthetic"])
            self.assertEqual(result["matched"], 40)
            save(trial, dict(read(trial), abort="private"))
            self.assertEqual(
                summarize(root),
                dict(state="aborted", verdict="insufficient evidence"),
            )


if __name__ == "__main__":
    unittest.main()

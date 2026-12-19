import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from gpucheck.compare import compare, read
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
            stop="duration",
            threshold_mib=512,
            origin_ns=start,
            samples=duration * 10,
            gpu_model="mock",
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


if __name__ == "__main__":
    unittest.main()

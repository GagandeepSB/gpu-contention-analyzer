"""Run a one-minute, recorder-only NVML overhead check on Linux."""

import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

from gpucheck import report

LIMITS = {"cpu_s": 0.2, "rss_kib": 40960, "event_bytes": 262144}


def summarize(root: Path, cpu_s: float, rss_kib: int) -> dict:
    """Check the 10 Hz trace before comparing with local provisional budgets."""
    meta = report._validate_manifest(
        report._read_manifest(root / "manifest.json"), False
    )
    if (
        meta["incomplete"]
        or meta.get("skipped") != 0
        or meta["samples"] != 600
        or not meta.get("gpu_uuid")
        or meta.get("gpu_error")
    ):
        raise ValueError("expected a complete 600-sample device recording")
    path = root / "events.jsonl"
    # The schema caps each line. Valid traces can still exceed the disk budget.
    if path.stat().st_size > 600 * 65536:
        raise ValueError("oversized recording")
    timestamps = []
    for row in report.samples(path, True):
        if row["free_bytes"] is None or len(timestamps) == 600:
            raise ValueError("missing or excess GPU readings")
        timestamps.append(row["t_ns"])
    if len(timestamps) != 600:
        raise ValueError("sample count mismatch")
    jitter = sorted(
        abs(b - a - 100_000_000) for a, b in zip(timestamps, timestamps[1:])
    )
    result = dict(cpu_s=cpu_s, rss_kib=rss_kib, event_bytes=path.stat().st_size)
    result["over_budget"] = [
        key for key, limit in LIMITS.items() if result[key] > limit
    ]
    result["absolute_jitter_us"] = {
        f"p{p}": jitter[math.ceil(len(jitter) * p / 100) - 1] / 1000
        for p in (50, 95, 99)
    }
    result["samples"] = len(timestamps)
    return result


def main(binary: str, root: Path) -> int:
    """Measure only the recorder child and leave raw data in a new directory."""
    command = [
        binary,
        "record",
        "--backend",
        "nvml",
        "--duration",
        "60",
        "--out",
        str(root),
    ]
    with subprocess.Popen(command, stdout=subprocess.DEVNULL) as child:
        deadline = time.monotonic() + 75
        try:
            while True:
                pid, status, usage = os.wait4(child.pid, os.WNOHANG)
                if pid:
                    child.returncode = os.waitstatus_to_exitcode(status)
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("recorder deadline exceeded")
                time.sleep(0.25)
        finally:
            if child.returncode is None:
                child.kill()
                child.wait()
        if child.returncode:
            raise RuntimeError("recorder failed")
    result = summarize(root, usage.ru_utime + usage.ru_stime, usage.ru_maxrss)
    print(json.dumps(result))
    return int(bool(result["over_budget"]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], Path(sys.argv[2])))

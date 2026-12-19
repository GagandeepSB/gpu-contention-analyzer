"""Replay a recorder trace without importing live capture dependencies."""

import json
import sys
import tempfile
from collections import deque
from pathlib import Path


def integer(value):
    """Check the trace integer range without accepting booleans."""
    return type(value) is int and 0 <= value < 2**63


def samples(path, complete, dropped=0, *, with_size=False):
    """Validate and yield recorded telemetry samples."""
    previous = -1
    last = -1
    with path.open("rb") as stream:
        for seq, line in enumerate(stream):
            try:
                if not line.endswith(b"\n") and not complete:
                    break
                row = json.loads(line)
                if not isinstance(row, dict) or not all(
                    integer(row[k]) for k in ("seq", "v", "t_ns")
                ):
                    raise ValueError("invalid header")
                if (
                    row["v"] != 1
                    or not previous < row["seq"] <= seq + dropped
                    or row["t_ns"] <= last
                ):
                    raise ValueError("version, sequence or clock mismatch")
                if row["kind"] != "sample" or row["source"] != (
                    "fake" if path.name.startswith("synthetic-") else "nvml"
                ):
                    raise ValueError("wrong sample source")
                if row["free_bytes"] is None:
                    if not isinstance(row["error"], str) or not row["error"]:
                        raise ValueError("missing reason")
                elif not integer(row["free_bytes"]) or row["error"] is not None:
                    raise ValueError("invalid memory reading")
                for key in (
                    "available_bytes",
                    "temperature_c",
                    "gpu_busy_pct",
                    "memory_busy_pct",
                    "power_mw",
                    "total_bytes",
                    "used_bytes",
                    "swap_in_pages",
                    "swap_out_pages",
                ):
                    if row.get(key) is not None and not integer(row[key]):
                        raise ValueError(f"line {seq + 1}: invalid {key}")
                if not integer(row["end_ns"]) or row["end_ns"] < row["t_ns"]:
                    raise ValueError("invalid sample interval")
                if any(
                    (row.get(k) or 0) > 100
                    for k in ("gpu_busy_pct", "memory_busy_pct")
                ):
                    raise ValueError("invalid utilization")
                previous = row["seq"]
                last = row["t_ns"]
                yield (row, len(line)) if with_size else row
            except (ValueError, KeyError) as exc:
                raise ValueError(f"line {seq + 1}: invalid sample") from exc


class Pressure:
    """Track low-memory intervals and recovery."""

    def __init__(self, threshold):
        self.threshold = threshold
        self.incidents = []
        self.since = None
        self.last = None

    def update(self, t, free):
        """Advance pressure state with one memory observation."""
        active = bool(self.incidents and self.incidents[-1]["end_ns"] is None)
        if self.last is not None and t - self.last > 300_000_000:
            self.since = None
        self.last = t
        if free is None or not (
            free > 768 * 1048576 if active else free < self.threshold
        ):
            self.since = None
            return
        if self.since is None:
            self.since = t
        duration = t - self.since
        if active and duration >= 2_000_000_000:
            self.incidents[-1]["end_ns"] = t
            self.since = None
        elif not active and duration >= 1_000_000_000:
            self.incidents.append(
                dict(start_ns=self.since, alert_ns=t, end_ns=None)
            )
            self.since = None


class Clips:
    """Index existing samples so incident windows consume no extra trace space."""

    def __init__(self):
        self.history = deque()
        self.size = 0
        self.windows = []
        self.until = -1

    def add(self, row, trigger, size):
        """Extend incident evidence with the next sample."""
        t, seq = row["t_ns"], row["seq"]
        if self.history:
            prev, previous_seq, _ = self.history[-1]
            if t - prev > 300_000_000 or seq != previous_seq + 1:
                self.history.clear()
                self.size = 0
                self.until = -1
        self.history.append((t, seq, size))
        self.size += size
        while self.history and (
            t - self.history[0][0] > 30_000_000_000 or self.size > 16 * 1024**2
        ):
            self.size -= self.history.popleft()[2]
        if trigger:
            start, first, _ = (
                self.history[0] if self.history else (t, seq, size)
            )
            if start > self.until:
                self.windows.append(dict(first=first, triggers=[]))
            self.windows[-1]["triggers"].append(dict(seq=seq, reason=trigger))
            self.until = t + 10_000_000_000
        if t <= self.until:
            self.windows[-1].update(last=seq, post_complete=t == self.until)
        elif self.until >= 0:
            self.windows[-1]["post_complete"] = True


def publish(path, text):
    """Publish the completed report atomically."""
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, delete=False
    ) as out:
        out.write(text)
    Path(out.name).replace(path)


def report(root):
    """Summarize a trace and extract incident clips."""
    fake = (root / "synthetic-events.jsonl").exists()
    prefix = "synthetic-" if fake else ""
    manifest = root / (prefix + "manifest.json")
    meta = json.loads(manifest.read_text()) if manifest.exists() else {}
    complete = (
        meta.get("incomplete") is False
        and meta.get("simulated") is fake
        and meta.get("v") == 1
        and meta.get("clock") == "CLOCK_MONOTONIC"
    )
    dropped = meta.get("dropped", 0)
    if not integer(dropped):
        raise ValueError("invalid drop count")
    complete = complete and not dropped
    threshold = meta.get("threshold_mib", 512)
    if not integer(threshold) or not 0 < threshold < 768:
        raise ValueError("bad threshold")
    pressure = Pressure(threshold * 1048576)
    count = missing = 0
    minimum = None
    host_min = None
    missing_power = 0
    gaps = 0
    last = None
    previous = -1
    clips = Clips()
    for row, size in samples(
        root / (prefix + "events.jsonl"), complete, dropped, with_size=True
    ):
        if row["seq"] != previous + 1:
            pressure.since = None
        previous = row["seq"]
        if last is not None and row["t_ns"] - last > 300_000_000:
            gaps += 1
        last = row["t_ns"]
        if not fake and row.get("power_mw") is None:
            missing_power += 1
        available = row.get("available_bytes")
        if available is not None:
            host_min = (
                available if host_min is None else min(host_min, available)
            )
        before = len(pressure.incidents)
        pressure.update(row["t_ns"], row["free_bytes"])
        reasons = []
        if row.get("marker") is True:
            reasons.append("manual")
        if len(pressure.incidents) > before:
            reasons.append("pressure")
        clips.add(row, reasons, size)
        if row["free_bytes"] is not None:
            minimum = (
                row["free_bytes"]
                if minimum is None
                else min(minimum, row["free_bytes"])
            )
        count += 1
        missing += row["free_bytes"] is None
    if dropped and (
        previous + 1 - count != dropped or count != meta.get("samples")
    ):
        raise ValueError("drop count mismatch")
    complete = complete and count > 0 and count == meta.get("samples")
    summary = dict(
        incidents=pressure.incidents,
        clips=clips.windows,
        dropped=dropped,
        gaps=gaps,
        min_available_bytes=host_min,
        missing_power=None if fake else missing_power,
        threshold_mib=threshold,
        min_free_bytes=minimum,
        simulated=fake,
        incomplete=not complete,
        samples=count,
        missing=missing,
    )
    label = "SYNTHETIC" if fake else "DEVICE"
    status = "complete" if complete else "INCOMPLETE"

    def mib(value):
        return "unavailable" if value is None else f"{value / 1048576:.1f} MiB"

    lines = [
        f"# {label} recording ({status})",
        "",
        f"{count} samples, {dropped} dropped, {missing} missing GPU memory readings, {gaps} gaps over 300 ms.",
        f"Minimum free GPU memory was {mib(minimum)}.",
        f"Minimum available host memory was {mib(host_min)}.",
        f"Incident count below {threshold} MiB for at least one second = {len(pressure.incidents)}.",
    ]
    if not fake:
        lines.append(f"Missing power readings = {missing_power}.")
    for incident in pressure.incidents:
        end = incident["end_ns"]
        recovery = (
            "recovery unconfirmed"
            if end is None
            else f"recovered at {end / 1e9:.3f} s"
        )
        lines.append(
            f"- Low at {incident['start_ns'] / 1e9:.3f} s, alert at {incident['alert_ns'] / 1e9:.3f} s, {recovery}."
        )
    lines.extend(
        [
            "",
            "Observation only. This recording cannot establish the cause of a stutter.",
        ]
    )
    text = "\n".join(lines) + "\n"
    publish(
        root / (prefix + "summary.json"), json.dumps(summary, indent=2) + "\n"
    )
    publish(root / (prefix + "report.md"), text)
    print(text, end="")


if __name__ == "__main__":
    try:
        report(Path(sys.argv[1]))
    except (OSError, ValueError, AttributeError) as e:
        sys.exit(str(e))

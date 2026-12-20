"""Replay a recorder trace without importing live capture dependencies."""

import json
import os
import subprocess
import sys
import tempfile
import time
from collections import deque
from collections.abc import Iterator
from pathlib import Path


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate JSON field")
    return record


_RECORD_DECODER = json.JSONDecoder(object_pairs_hook=_unique_fields)


def decode_record(data: str | bytes) -> dict:
    """Reject ambiguous fields even inside nested evidence objects."""
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    record = _RECORD_DECODER.decode(data)
    if not isinstance(record, dict):
        raise ValueError("expected JSON object")
    return record


def integer(value: object) -> bool:
    """Check the trace integer range without accepting booleans."""
    return type(value) is int and 0 <= value < 2**63


def samples(
    path: Path,
    complete: bool,
    dropped: int = 0,
    *,
    with_size: bool = False,
    follow: bool = False,
) -> Iterator[dict | tuple[dict, int] | tuple[int, os.stat_result]]:
    """Validate and yield recorded telemetry samples."""
    previous = -1
    last = -1
    with path.open("rb") as stream:
        seq = -1
        while True:
            offset = stream.tell()
            line = stream.readline(65537)
            if len(line) > 65536:
                raise ValueError(f"line {seq + 2}: oversized sample")
            if follow and not line.endswith(b"\n"):
                stream.seek(offset)
                yield offset, os.fstat(stream.fileno())
                continue
            if not line:
                break
            seq += 1
            try:
                if not line.endswith(b"\n") and not complete:
                    break
                row = decode_record(line)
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

    def __init__(self, threshold: int) -> None:
        self.threshold = threshold
        self.incidents = []
        self.since = None
        self.last = None

        self.sequence = -1
        self.gaps = 0

    def observe(self, row: dict) -> None:
        """Count a discontinuity once even if both clocks and sequence jump."""
        t = row["t_ns"]
        if row["seq"] != self.sequence + 1 or (
            self.last is not None and t - self.last > 300_000_000
        ):
            self.gaps += 1
            self.since = None
        self.sequence = row["seq"]
        self.update(t, row["free_bytes"])

    def update(self, t: int, free: int | None) -> None:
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

    def __init__(self) -> None:
        self.history = deque()
        self.size = 0
        self.windows = []
        self.until = -1

    def add(self, row: dict, trigger: list[str], size: int) -> None:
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
        elif self.until >= 0 and not self.windows[-1]["post_complete"]:
            self.windows[-1].update(last=seq, post_complete=True)


def publish(path: Path, text: str) -> None:
    """Publish the completed report atomically."""
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, delete=False
    ) as out:
        out.write(text)
    Path(out.name).replace(path)


def report(root: Path) -> None:
    """Summarize a trace and extract incident clips."""
    fake = (root / "synthetic-events.jsonl").exists()
    prefix = "synthetic-" if fake else ""
    manifest = root / (prefix + "manifest.json")
    meta = _read_manifest(manifest) if manifest.exists() else {}
    complete = meta.get("incomplete") is False
    if complete:
        _validate_manifest(meta, fake)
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
    clips = Clips()
    for row, size in samples(
        root / (prefix + "events.jsonl"), complete, dropped, with_size=True
    ):
        if not fake and row.get("power_mw") is None:
            missing_power += 1
        available = row.get("available_bytes")
        if available is not None:
            host_min = (
                available if host_min is None else min(host_min, available)
            )
        before = len(pressure.incidents)
        pressure.observe(row)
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
        pressure.sequence + 1 - count != dropped or count != meta.get("samples")
    ):
        raise ValueError("drop count mismatch")
    complete = complete and count > 0 and count == meta.get("samples")
    summary = dict(
        incidents=pressure.incidents,
        clips=clips.windows,
        dropped=dropped,
        skipped=meta.get("skipped") if complete else None,
        gaps=pressure.gaps,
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

    def mib(value: int | None) -> str:
        return "unavailable" if value is None else f"{value / 1048576:.1f} MiB"

    lines = [
        f"# {label} recording ({status})",
        "",
        f"{count} samples, {dropped} dropped, {missing} missing GPU memory readings, {pressure.gaps} sequence or time gaps (>300 ms).",
        f"Skipped sampling deadlines = {summary['skipped'] if summary['skipped'] is not None else 'unknown'}.",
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


def _read_manifest(path: Path) -> dict:
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("oversized manifest")
    meta = decode_record(data)
    if "skipped" in meta and not integer(meta["skipped"]):
        raise ValueError("invalid skipped count")
    return meta


def _validate_manifest(m: dict, simulated: bool | None) -> dict:
    if (
        not all(
            integer(m.get(k))
            for k in ("v", "origin_ns", "threshold_mib", "samples", "dropped")
        )
        or m["v"] != 1
        or m.get("clock") != "CLOCK_MONOTONIC"
        or not 0 < m["threshold_mib"] < 768
        or type(m.get("simulated")) is not bool
        or (simulated is not None and m["simulated"] is not simulated)
        or type(m.get("incomplete")) is not bool
        or not isinstance(m.get("stop"), str)
        or (
            not m["incomplete"]
            and (m["stop"] != "duration" or m["dropped"] or not m["samples"])
        )
    ):
        raise ValueError("invalid capture manifest")
    return m


def trial_manifest(path: Path, *, active: bool = False) -> dict:
    """Validate the telemetry schema and require a running recorder for dispatch."""
    meta = _validate_manifest(_read_manifest(path), None)
    if "skipped" not in meta:
        raise ValueError("invalid skipped count")
    if active and (
        meta["simulated"]
        or not meta["incomplete"]
        or meta["stop"] != "unfinished"
        or meta["dropped"]
        or meta["skipped"]
        or meta["threshold_mib"] != 512
    ):
        raise ValueError("expected active live recorder")
    return meta


def monitor(root: Path) -> None:
    """Follow a single capture until completion or interruption."""
    prefix = "synthetic-" if (root / "synthetic-manifest.json").exists() else ""
    manifest = root / (prefix + "manifest.json")
    path = root / (prefix + "events.jsonl")
    meta = _validate_manifest(_read_manifest(manifest), bool(prefix))
    threshold = meta["threshold_mib"]
    origin = meta["origin_ns"]
    pressure = Pressure(threshold * 1048576)
    pressure.incidents = deque(maxlen=8)
    lost = False
    final_seq = None
    latest = None
    host = None
    for row in samples(path, False, 2**63 - 1, follow=True):
        if isinstance(row, dict):
            lost |= row["seq"] != pressure.sequence + 1
            pressure.observe(row)
            if "available_bytes" in row:
                host = row
            latest = row
            continue
        previous = pressure.sequence
        offset, opened = row
        try:
            state = _validate_manifest(_read_manifest(manifest), bool(prefix))
            current = path.stat()
        except FileNotFoundError as exc:
            raise ValueError("capture changed; reconnect") from exc
        if (
            not os.path.samestat(opened, current)
            or current.st_size < offset
            or state["origin_ns"] != origin
            or state["threshold_mib"] != threshold
            or state.get("gpu_uuid") != meta.get("gpu_uuid")
        ):
            raise ValueError("capture changed; reconnect")
        done = not state["incomplete"]
        if done and (
            offset != current.st_size
            or previous + 1 != state["samples"]
            or lost
        ):
            # The writer can finalize between EOF and reading the manifest.
            if final_seq == previous:
                raise ValueError("inconsistent completed capture")
            final_seq = previous
            continue
        age = (
            None
            if prefix or not latest
            else time.monotonic_ns() - origin - latest["t_ns"]
        )
        host_age = None
        if host:
            host_age = latest["t_ns"] - host["t_ns"] + (age or 0)
        free = latest["free_bytes"] if latest else None
        active = bool(
            pressure.incidents and pressure.incidents[-1]["end_ns"] is None
        )
        status = "unknown"
        if age is not None and not 0 <= age <= 300_000_000:
            status = "stale"
        elif free is not None:
            status = (
                "warning"
                if active
                else ("low" if free < pressure.threshold else "observed")
            )
        print(
            json.dumps(
                dict(
                    simulated=bool(prefix),
                    complete=done,
                    seq=previous,
                    age_ns=age,
                    free_bytes=free,
                    gaps=pressure.gaps,
                    skipped=state.get("skipped") if done else None,
                    status=status,
                    available_bytes=host.get("available_bytes")
                    if host_age is not None and 0 <= host_age <= 1_500_000_000
                    else None,
                    threshold_mib=threshold,
                    incidents=list(pressure.incidents),
                    advice="Compare a lower concurrency run if you control the workload. Cause uncertain."
                    if status == "warning" and not prefix
                    else None,
                )
            ),
            flush=True,
        )
        if done:
            return
        if state["stop"] != "unfinished":
            raise ValueError("incomplete capture")
        time.sleep(0.25)


def processes() -> None:
    """Print a local compute snapshot without process names or raw UUIDs."""
    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=gpu_uuid,pid,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            timeout=4,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(
            "compute snapshot unavailable; check driver and permissions"
        ) from exc
    devices = {}
    rows = []
    for line in output.splitlines():
        uuid, pid, memory = map(str.strip, line.split(","))
        if not uuid.startswith("GPU-") or not pid.isdecimal():
            raise ValueError("unsupported compute snapshot")
        rows.append(
            dict(
                device=devices.setdefault(uuid, len(devices)),
                pid=int(pid),
                used_mib=int(memory) if memory.isdecimal() else None,
            )
        )
    print(json.dumps(dict(scope="visible compute processes only", rows=rows)))


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--compute-snapshot", "local"]:
            processes()
        elif len(sys.argv) == 3 and sys.argv[1] == "watch":
            monitor(Path(sys.argv[2]))
        else:
            report(Path(sys.argv[1]))
    except KeyboardInterrupt:
        sys.exit(130)
    except (
        OSError,
        ValueError,
        AttributeError,
        KeyError,
        TypeError,
        RecursionError,
    ) as e:
        sys.exit(str(e))

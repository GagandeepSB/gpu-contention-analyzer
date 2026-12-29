"""Enforce telemetry, presentation and lead heartbeat deadlines."""

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from time import monotonic_ns as now
from typing import BinaryIO

from gpucheck.report import decode_record


def rows(file: BinaryIO) -> Iterator[dict]:
    """Yield complete records and leave partial lines for the next check."""
    while True:
        pos = file.tell()
        line = file.readline(65537)
        if len(line) > 65536:
            raise RuntimeError("oversized observation")
        if not line.endswith(b"\n"):
            file.seek(pos)
            return
        try:
            record = decode_record(line)
        except json.JSONDecodeError:
            raise
        except ValueError as exc:
            raise RuntimeError("invalid observation") from exc
        yield record


def limits() -> tuple[int, int, int, int]:
    """Require explicit operator thresholds before starting load."""
    keys = ("MIN_FREE_MIB", "PRESSURE_MS", "HEARTBEAT_MS", "SILENCE_MS")
    values = tuple(int(os.getenv("GPUCHECK_" + k, "0")) for k in keys)
    if min(values) <= 0:
        raise ValueError(
            "positive GPUCHECK limits required: " + ", ".join(keys)
        )
    return values


def lease_path(root: Path) -> Path:
    """Locate the heartbeat alongside the trial directory."""
    return root.with_name("." + root.name + ".lease")


def binding(root: Path) -> str:
    """Bind a heartbeat to this boot and trial path."""
    return hashlib.sha256(
        Path("/proc/sys/kernel/random/boot_id").read_bytes()
        + os.fsencode(root.resolve())
    ).hexdigest()


def renew(root: Path, usage: Sequence[int], issued: int) -> None:
    """One heartbeat per lead action. Never renew from a timer."""
    path = lease_path(root)
    if len(usage) != 2 or any(
        type(x) is not int or not 0 <= x < 100 for x in usage
    ):
        path.unlink(missing_ok=True)
        raise RuntimeError("quota exhausted or unknown")
    with tempfile.NamedTemporaryFile(
        mode="w", dir=root.parent, delete=False
    ) as stream:
        json.dump(dict(binding=binding(root), issued=issued), stream)
    os.replace(stream.name, path)


def lead_deadline(root: Path, age_ms: int) -> int:
    """Validate the heartbeat and return its monotonic expiry."""
    try:
        lease = decode_record(lease_path(root).read_text())
        issued = lease["issued"]
        if (
            lease["binding"] == binding(root)
            and type(issued) is int
            and 0 < age_ms <= 60000
            and 0 <= now() - issued < age_ms * 10**6
        ):
            return issued + age_ms * 10**6
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise RuntimeError("missing or expired lead heartbeat")


class Watchdog:
    """Track the most recent complete observations before allowing dispatch."""

    def __init__(
        self,
        check_graphics: Callable[[], None] = lambda: None,
        policy: tuple[int, int, int, int] = (512, 1000, 300, 500),
        *,
        hz: float = 0,
    ) -> None:
        self.hz = hz
        self.output = None
        self.minimum, self.pressure, self.heartbeat, self.silence = policy
        self.check_graphics = check_graphics
        self.lead = None
        self.expires = 2**63 - 1
        self.last_received = 0
        self.last_frame = self.last_sample = self.low = None

    def check(self) -> None:
        """Read pending evidence and raise if a safety limit was crossed."""
        self.check_graphics()
        self.expires = lead_deadline(*self.lead) if self.lead else 2**63 - 1
        for x in rows(self.frames):
            if "present_ns" not in x:
                continue  # Commit records do not confirm presentation.
            presented = x["present_ns"]
            received = x.get("received_ns")
            if (
                type(presented) is not int
                or type(received) is not int
                or not 0 <= presented <= received <= now()
                or received < self.last_received
            ):
                raise RuntimeError("invalid presentation time")
            self.last_received = received
            if presented:
                output = x.get("output")
                if (
                    type(output) is not int
                    or output <= 0
                    or (self.output is not None and output != self.output)
                ):
                    raise RuntimeError("output changed or unknown")
                self.output = output
                period = x.get("refresh_ns")
                if self.hz and (
                    type(period) is not int
                    or period <= 0
                    or abs(period * self.hz / 1e9 - 1) > 0.02
                ):
                    raise RuntimeError("refresh mismatch")
                self.last_frame = max(self.last_frame or 0, presented)
        for x in rows(self.events):
            offset = x.get("t_ns")
            if type(offset) is not int or offset < 0:
                raise RuntimeError("invalid telemetry time")
            sample = self.origin + offset
            if sample > now() or (
                self.last_sample is not None and sample <= self.last_sample
            ):
                raise RuntimeError("invalid telemetry time")
            self.last_sample = sample
            free = x.get("free_bytes")
            if type(free) is not int or free < 0:
                raise RuntimeError("GPU unavailable")
            if free < self.minimum * 1048576:
                if self.low is None:
                    self.low = self.last_sample
                if self.last_sample - self.low >= self.pressure * 10**6:
                    raise RuntimeError("sustained pressure")
            else:
                self.low = None
        t = now()
        if (
            self.last_frame is None
            or t - self.last_frame >= self.silence * 10**6
        ):
            raise RuntimeError("probe stalled")
        if (
            self.last_sample is None
            or t - self.last_sample >= self.heartbeat * 10**6
        ):
            raise RuntimeError("telemetry stalled")
        if self.low is not None:
            deadline = self.low + self.pressure * 10**6
            if t >= deadline:
                raise RuntimeError("sustained pressure")
            self.expires = min(self.expires, deadline)

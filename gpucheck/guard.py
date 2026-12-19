"""Enforce telemetry, presentation and lead heartbeat deadlines."""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from time import monotonic_ns as now


def rows(file):
    """Yield complete records and leave partial lines for the next check."""
    while True:
        pos = file.tell()
        line = file.readline()
        if not line.endswith(b"\n"):
            file.seek(pos)
            return
        yield json.loads(line)


def limits():
    """Require explicit operator thresholds before starting load."""
    keys = ("MIN_FREE_MIB", "PRESSURE_MS", "HEARTBEAT_MS", "SILENCE_MS")
    values = tuple(int(os.getenv("GPUCHECK_" + k, "0")) for k in keys)
    if min(values) <= 0:
        raise ValueError(
            "positive GPUCHECK limits required: " + ", ".join(keys)
        )
    return values


def lease_path(root):
    """Locate the heartbeat alongside the trial directory."""
    return root.with_name("." + root.name + ".lease")


def binding(root):
    """Bind a heartbeat to this boot and trial path."""
    return hashlib.sha256(
        Path("/proc/sys/kernel/random/boot_id").read_bytes()
        + os.fsencode(root.resolve())
    ).hexdigest()


def renew(root, usage, issued):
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


def lead_deadline(root, age_ms):
    """Validate the heartbeat and return its monotonic expiry."""
    try:
        lease = json.loads(lease_path(root).read_text())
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
        self, check_graphics=lambda: None, policy=(512, 1000, 300, 500)
    ):
        self.minimum, self.pressure, self.heartbeat, self.silence = policy
        self.check_graphics = check_graphics
        self.lead = None
        self.expires = 2**63 - 1
        self.last_frame = self.last_sample = self.low = None

    def check(self):
        """Read pending evidence and raise if a safety limit was crossed."""
        self.check_graphics()
        if self.lead:
            self.expires = lead_deadline(*self.lead)
        for x in rows(self.frames):
            if x.get("present_ns"):
                self.last_frame = x["present_ns"]
        for x in rows(self.events):
            self.last_sample = self.origin + x["t_ns"]
            if x["free_bytes"] is None:
                raise RuntimeError("GPU unavailable")
            if x["free_bytes"] < self.minimum * 1048576:
                if self.low is None:
                    self.low = self.last_sample
                if self.last_sample - self.low >= self.pressure * 10**6:
                    raise RuntimeError("sustained pressure")
            else:
                self.low = None
        t = now()
        if (
            self.last_frame is None
            or t - self.last_frame > self.silence * 10**6
        ):
            raise RuntimeError("probe stalled")
        if (
            self.last_sample is None
            or t - self.last_sample > self.heartbeat * 10**6
        ):
            raise RuntimeError("telemetry stalled")

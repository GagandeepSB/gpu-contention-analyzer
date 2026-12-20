"""Observe kernel graphics faults without saving journal messages."""

import select
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

FAULT = r"NVRM: Xid|GPU has fallen off the bus|GPU HANG|amdgpu.*GPU reset|drm.*\*ERROR\*"


@contextmanager
def graphics(meta: dict) -> Iterator[Callable[[], None]]:
    """Monitor kernel graphics faults during capture."""
    meta["graphics"] = "unavailable"
    args = [
        "journalctl",
        "--quiet",
        "-k",
        "-b",
        "--since",
        f"@{time.time():.6f}",
        "--grep",
        FAULT,
        "--output=json",
        "--output-fields=PRIORITY",
    ]
    try:
        process = subprocess.Popen(
            [*args, "--follow", "--no-tail"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        yield lambda: None
        return

    def check() -> None:
        if select.select([process.stdout], [], [], 0)[0]:
            if process.stdout.read(1):
                meta["graphics"] = "fault"
                raise RuntimeError("kernel graphics fault")
            meta["graphics"] = "unavailable"
            return
        meta["graphics"] = (
            "watching" if process.poll() is None else "unavailable"
        )

    try:
        yield check
        check()
        if meta["graphics"] == "watching":
            # Recheck the capture interval for messages still buffered by the follower.
            try:
                result = subprocess.run(
                    [*args, "--lines=1"], capture_output=True, timeout=2
                )
            except (OSError, subprocess.TimeoutExpired):
                meta["graphics"] = "unavailable"
                return
            if result.stdout:
                meta["graphics"] = "fault"
                raise RuntimeError("kernel graphics fault")
            meta["graphics"] = (
                "no match"
                if result.returncode == 1 and not result.stderr
                else "unavailable"
            )
    finally:
        process.kill()
        process.wait()
        process.stdout.close()

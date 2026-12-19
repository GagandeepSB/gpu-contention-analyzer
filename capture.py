import contextlib
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from graphics import graphics

now = time.monotonic_ns


class DisplayError(RuntimeError):
    pass


def hypr_state(name):
    try:
        return json.loads(
            subprocess.check_output(
                ["hyprctl", "-j", name], stderr=subprocess.DEVNULL, timeout=2
            )
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise DisplayError(
            "Cannot verify Hyprland display state. Check hyprctl in the active session."
        ) from exc


def check_display():
    if not os.getenv("HYPRLAND_INSTANCE_SIGNATURE"):
        return
    state = hypr_state("locked")
    if not isinstance(state, dict) or state.get("locked") is not False:
        raise DisplayError(
            "Hyprland session locked or unverifiable. Unlock the desktop before capture."
        )
    monitors = hypr_state("monitors")
    if not isinstance(monitors, list) or not any(
        isinstance(m, dict) and m.get("focused") is True and m.get("dpmsStatus") is True
        for m in monitors
    ):
        raise DisplayError("Wake and focus the display before capture.")


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)


def profile():
    try:
        return subprocess.check_output(
            ["powerprofilesctl", "get"], text=True, stderr=subprocess.DEVNULL, timeout=2
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


@contextlib.contextmanager
def capture(root, build, seconds, hz, telemetry=True):
    check_display()
    root.mkdir(parents=True, mode=0o700)
    meta = dict(
        v=1,
        session=hashlib.sha256(
            Path("/proc/sys/kernel/random/boot_id").read_bytes()
            + b":"
            + os.fsencode(os.getenv("GPUCHECK_GPU_UUID", "index-0"))
        ).hexdigest(),
        incomplete=True,
        hz=hz,
        profile=profile(),
        load=os.getloadavg()[0],
        clock="CLOCK_MONOTONIC",
        start=now(),
        seconds=seconds,
    )
    path = root / "trial.json"
    save(path, meta)
    children = {}
    with (root / "frames.jsonl").open("w") as out:
        try:
            with graphics(meta) as check_graphics:
                children["probe"] = subprocess.Popen(
                    [build / "gpucheck-probe", str(seconds)], stdout=out
                )
                if telemetry:
                    children["recorder"] = subprocess.Popen(
                        [
                            build / "gpucheck",
                            "record",
                            "--backend",
                            "nvml",
                            "--out",
                            root / "telemetry",
                            "--duration",
                            str(seconds),
                        ]
                    )

                def live_check():
                    check_graphics()
                    if meta["graphics"] != "watching":
                        raise RuntimeError("graphics unavailable")
                    for name, child in children.items():
                        if child.poll() is not None:
                            raise RuntimeError(name + " exited")
                    if (
                        sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
                        >= 128 * 1024**2
                    ):
                        raise RuntimeError("trace budget reached")
                    disk = os.statvfs(root)
                    if disk.f_bavail * disk.f_frsize < 64 * 1024**2:
                        raise RuntimeError("disk reserve reached")

                yield meta, live_check
                for name, p in children.items():
                    while True:
                        check_graphics()
                        pid, status, r = os.wait4(p.pid, os.WNOHANG)
                        if pid:
                            break
                        if now() - meta["start"] > (seconds + 4) * 1e9:
                            raise TimeoutError(name)
                        time.sleep(0.05)
                    p.returncode = os.waitstatus_to_exitcode(status)
                    if p.returncode:
                        raise RuntimeError(name + " failed")
                    meta[name] = dict(
                        cpu_s=r.ru_utime + r.ru_stime, rss_kib=r.ru_maxrss
                    )
            meta["end"] = now()
            check_display()
            meta["incomplete"] = False
        except DisplayError as exc:
            meta["abort"] = str(exc)
            raise
        finally:
            for p in children.values():
                if p.poll() is None:
                    p.kill()
                    p.wait()
            meta.setdefault("end", now())
            save(path, meta)

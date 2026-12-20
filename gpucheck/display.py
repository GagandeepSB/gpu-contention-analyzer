"""Verify display readiness and keep the owned probe on screen."""

import json
import os
import subprocess
import time


class DisplayError(RuntimeError):
    """The compositor cannot confirm a usable probe window."""

    pass


def hypr_state(name: str) -> object:
    """Read compositor state through hyprctl."""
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


def check_display() -> None:
    """Verify display readiness and probe visibility when supplied."""
    if not os.getenv("HYPRLAND_INSTANCE_SIGNATURE"):
        return
    state = hypr_state("locked")
    if not isinstance(state, dict) or state.get("locked") is not False:
        raise DisplayError(
            "Hyprland session locked or unverifiable. Unlock the desktop before capture."
        )
    monitors = hypr_state("monitors")
    if not isinstance(monitors, list) or not any(
        isinstance(m, dict)
        and m.get("focused") is True
        and m.get("dpmsStatus") is True
        for m in monitors
    ):
        raise DisplayError("Wake and focus the display before capture.")


def pin_probe(child: subprocess.Popen) -> bool:
    """Pin only a mapped floating probe. Its window dies with the child."""
    if not os.getenv("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    deadline = time.monotonic() + 2
    requested = False
    while child.poll() is None and time.monotonic() < deadline:
        clients = hypr_state("clients")
        if not isinstance(clients, list):
            break
        for client in clients:
            if not isinstance(client, dict) or (
                client.get("pid") != child.pid
                or client.get("class") != "gpucheck"
                or client.get("mapped") is not True
                or client.get("hidden") is not False
            ):
                continue
            if client.get("pinned") is True:
                return True
            if client.get("floating") is not True:
                raise DisplayError("Float the probe window before measuring.")
            if not requested and client.get("pinned") is False:
                try:
                    subprocess.check_output(
                        [
                            "hyprctl",
                            "dispatch",
                            f'hl.dsp.window.pin({{ window = "pid:{child.pid}" }})',
                        ],
                        stderr=subprocess.DEVNULL,
                        timeout=2,
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    raise DisplayError("Cannot pin the probe window.") from exc
                requested = True
        time.sleep(0.02)
    raise DisplayError("Could not verify a visible pinned probe.")

"""Plan, run and analyze GPU contention experiments."""

import argparse
import json
from pathlib import Path

from gpucheck.capture import capture
from gpucheck.compare import compare
from gpucheck.display import DisplayError
from gpucheck.evidence import summarize
from gpucheck.frames import analyze, effect
from gpucheck.plan import dry_run
from gpucheck.workload import run


def main() -> None:
    """Parse lab arguments and dispatch the selected command."""
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(required=True, dest="command")
    for name in ("idle", "run", "analyze", "overhead"):
        s = sub.add_parser(name)
        s.add_argument("root", type=Path)
        if name in ("idle", "run"):
            s.add_argument("--build", type=Path, default=Path("build"))
            s.add_argument(
                "--seconds", type=int, default=120 if name == "run" else 60
            )
            s.add_argument("--hz", type=float, default=0)
            if name == "idle":
                s.add_argument("--probe-only", action="store_true")
            else:
                for key in ("model", "revision", "scene"):
                    s.add_argument("--" + key, required=True)
                s.add_argument("--settings", required=True, type=Path)
                s.add_argument(
                    "--lead-ms",
                    type=int,
                    help="require a fresh quota heartbeat for unattended trials",
                )
                s.add_argument("--reserve", required=True, type=int)
                s.add_argument("--precision", required=True)
                s.add_argument("--context", required=True, type=int)
                s.add_argument(
                    "--fixture", choices=["short", "coding"], required=True
                )
                s.add_argument(
                    "--cache", choices=["warm", "cold"], default="warm"
                )
                s.add_argument(
                    "--confirm-manual-restart",
                    dest="restart",
                    action="store_true",
                    help="confirm you restarted the server before this run",
                )
        if name == "overhead":
            s.add_argument("recorded", type=Path)
    s = sub.add_parser("compare")
    s.add_argument("idle", type=Path, nargs=2)
    s.add_argument("trials", type=Path, nargs="+")
    s.add_argument(
        "--tolerance",
        nargs=2,
        type=float,
        metavar=("GAP_FRACTION", "LONG_INCREASE"),
    )
    s.add_argument("--out", type=Path, required=True)
    sub.add_parser("plan").add_argument("path", type=Path)
    sub.add_parser("evidence").add_argument("root", type=Path)
    a = parser.parse_args()
    if a.command == "evidence":
        return print(json.dumps(summarize(a.root), indent=2, allow_nan=False))
    if a.command == "plan":
        try:
            return print(json.dumps(dry_run(a.path), indent=2))
        except ValueError as exc:
            parser.error(str(exc))
    if a.command == "compare":
        return compare(a.idle + a.trials, a.out, a.tolerance)
    if a.command == "idle":
        with capture(a.root, a.build, a.seconds, a.hz, not a.probe_only):
            pass
    if a.command == "run":
        run(a)
    stats = analyze(a.root)
    print(stats)
    if a.command == "overhead":
        other = analyze(a.recorded)
        print(other, effect(stats, other))


if __name__ == "__main__":
    try:
        main()
    except DisplayError as exc:
        raise SystemExit(str(exc)) from None

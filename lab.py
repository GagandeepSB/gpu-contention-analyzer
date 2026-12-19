import argparse
from pathlib import Path

from capture import capture
from frames import analyze, effect
from workload import run


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(required=True, dest="command")
    for name in ("idle", "run", "analyze", "overhead"):
        s = sub.add_parser(name)
        s.add_argument("root", type=Path)
        if name in ("idle", "run"):
            s.add_argument("--build", type=Path, default=Path("build"))
            s.add_argument("--seconds", type=int, default=120 if name == "run" else 60)
            s.add_argument("--hz", type=float, default=0)
            if name == "idle":
                s.add_argument("--probe-only", action="store_true")
            else:
                for key in ("model", "revision", "scene"):
                    s.add_argument("--" + key, required=True)
                s.add_argument("--reserve", type=int)
                s.add_argument("--fixture", choices=["short", "coding"], required=True)
                s.add_argument("--cache", choices=["warm", "cold"], default="warm")
                s.add_argument(
                    "--confirm-manual-restart",
                    dest="restart",
                    action="store_true",
                    help="confirm you restarted the server before this run",
                )
        if name == "overhead":
            s.add_argument("recorded", type=Path)
    if (a := parser.parse_args()).command == "idle":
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
    main()

#!/bin/bash
# Exercise a private, disposable installation and compare both incident paths.
set -euo pipefail
prefix=$(mktemp -d)
trap 'rm -rf "$prefix"' EXIT
cmake --install "$1" --prefix "$prefix"
cmp "$(dirname "$0")/../LICENSE" "$prefix/share/licenses/gpucheck/LICENSE"
tool=$prefix/bin/gpucheck
"$tool" --help
"$tool" --version | grep 'trace v1'
"$tool" record --backend fake --duration 4 --out "$prefix/demo"
"$tool" report "$prefix/demo"
"$tool" watch "$prefix/demo" > "$prefix/live"
python3 - "$prefix" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
live = json.loads((root / "live").read_text())
offline = json.loads((root / "demo/synthetic-summary.json").read_text())
assert live["incidents"] == offline["incidents"] and live["incidents"]
assert live["complete"] and live["seq"] == 39 and live["advice"] is None
PY
printf 'x%065536d\n' 0 > "$prefix/demo/synthetic-events.jsonl"
if "$tool" watch "$prefix/demo" 2>"$prefix/error"; then exit 1; fi
grep 'line 1: oversized sample' "$prefix/error"
rm "$tool" "$prefix/bin/gpucheck-report.py"
rm "$prefix/share/licenses/gpucheck/LICENSE"
rmdir "$prefix/share/licenses/gpucheck" "$prefix/share/licenses" "$prefix/share"
rmdir "$prefix/bin"

# Validate the optional unit against the isolated prefix without starting it.
if command -v systemd-analyze >/dev/null && systemctl --user show >/dev/null 2>&1; then
  cmake --install "$1" --prefix "$prefix"
  sed "s|%h/.local/opt/gpucheck-dev|$prefix|" \
    "$(dirname "$0")/../packaging/gpucheck.service" > "$prefix/gpucheck.service"
  systemd-analyze --user verify "$prefix/gpucheck.service"
fi

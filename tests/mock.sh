#!/bin/bash
# Exercise NVML error handling with the mock shared library.
set -euo pipefail
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
export LD_LIBRARY_PATH="$2"
unset GPUCHECK_GPU_UUID
GPUCHECK_GPU_UUID=GPU-invalid "$1" doctor | grep "permission denied"
GPUCHECK_GPU_UUID=GPU-test DENIED=1 "$1" doctor | grep "1 visible GPU"
DENIED=1 "$1" doctor | grep 'permission denied'
"$1" record --backend nvml --duration 1 --out "$dir/run"
grep -q '"free_bytes":null' "$dir/run/events.jsonl"
grep -q 'GPU lost' "$dir/run/events.jsonl"

# Restrict only the recorder child. The manifest fits but the event stream
# reaches the file limit while the asynchronous writer is active.
if (
  trap '' XFSZ
  ulimit -f 2
  exec "$1" record --backend nvml --duration 5 --out "$dir/limited"
) 2>"$dir/error"; then
  exit 1
fi
grep -q 'event write failed' "$dir/error"
"$1" report "$dir/limited"
python3 - "$dir/limited" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
manifest = json.loads((root / "manifest.json").read_text())
summary = json.loads((root / "summary.json").read_text())
assert manifest["incomplete"] and manifest["stop"] == "write failure"
assert summary["incomplete"]
assert 0 < manifest["samples"] == summary["samples"]
PY

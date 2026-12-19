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

#!/bin/bash
# Verify diagnostics without Wayland or NVML.
set -euo pipefail
result=$(env -u WAYLAND_DISPLAY "$1" doctor)
echo "$result" | grep 'Wayland: unavailable'
echo "$result" | grep 'NVML: disabled'

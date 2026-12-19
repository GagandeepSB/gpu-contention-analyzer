#!/bin/sh
set -eu
result=$(env -u WAYLAND_DISPLAY "$1" doctor)
echo "$result" | grep 'Wayland: unavailable'
echo "$result" | grep 'NVML: disabled'

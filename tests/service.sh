#!/bin/bash
# Opt-in transient user service test. No installed unit or physical GPU needed.
set -euo pipefail

build=$(realpath "${1:-build-native}")
test -x "$build/gpucheck"
test -f "$build/mock/libnvidia-ml.so.1"
name="gpucheck-test-$(cat /proc/sys/kernel/random/uuid)"
dir="${XDG_RUNTIME_DIR:?}/$name"
unit="$name.service"
properties=()
while IFS= read -r line; do
  case "$line" in
    RuntimeDirectory=*) properties+=("--property=RuntimeDirectory=$name") ;;
    RestartSec=*) properties+=("--property=RestartSec=1") ;;
    ExecStart=*) command=${line#ExecStart=} ;;
    *=*) properties+=("--property=$line") ;;
  esac
done < <(sed -n '/^\[Service\]/,/^\[/p' packaging/gpucheck.service)
[[ $command == '%h/.local/opt/gpucheck-dev/bin/gpucheck record --backend nvml --duration 3600 --out %t/gpucheck-recorder-v1/session' ]]

cleanup() {
  systemctl --user stop "$unit" 2>/dev/null || true
  systemctl --user reset-failed "$unit" 2>/dev/null || true
}
trap cleanup EXIT
start() {
  systemd-run --user --unit="$unit" "${properties[@]}" \
    --setenv="LD_LIBRARY_PATH=$build/mock" --setenv=GPUCHECK_GPU_UUID=GPU-test \
    "$build/gpucheck" record --backend nvml --duration "$1" --out "$dir/session"
}
status_value() {
  systemctl --user show "$unit" --value --property="$1"
}

start 2
first=$(status_value MainPID)
[[ $first != 0 ]]
for ((attempt = 0; attempt < 80; attempt++)); do
  if [[ $(status_value NRestarts) == 1 && $(status_value ActiveState) == active ]] &&
    grep -qs 'GPU lost' "$dir/session/events.jsonl"; then
    break
  fi
  sleep 0.1
done
[[ $attempt -lt 80 && $(status_value MainPID) != "$first" ]]
[[ $(stat -c %a "$dir") == 700 ]]
systemctl --user stop "$unit"
if systemctl --user is-failed --quiet "$unit"; then exit 1; fi
[[ ! -e $dir ]]

# Invalid arguments must fail once without starting a restart loop.
cleanup
unit="$name-failure.service"
start invalid
for ((attempt = 0; attempt < 50; attempt++)); do
  [[ $(status_value ActiveState) == failed ]] && break
  sleep 0.1
done
[[ $(status_value ExecMainStatus) == 1 ]]
[[ $(status_value ActiveState) == failed && $(status_value NRestarts) == 0 ]]
[[ ! -e $dir ]]
echo 'Mock rotation, stop, and failure checks passed'

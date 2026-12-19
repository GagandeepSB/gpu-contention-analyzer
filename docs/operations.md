# Local monitoring

After the native build, choose an empty private prefix. Run the recorder
in one terminal and attach the viewer in another once the manifest exists.
Use a fresh output directory for each run.

```sh
prefix="$HOME/.local/opt/gpucheck-dev"
cmake --install build-native --prefix "$prefix"
"$prefix/bin/gpucheck" record --backend nvml --duration 60 --out runs/session1
```

```sh
tool="$HOME/.local/opt/gpucheck-dev/bin/gpucheck"
"$tool" watch runs/session1
"$tool" report runs/session1
"$tool" processes
```

Watch emits JSON about four times per second and exits on verified completion.
Ctrl-C stops the viewer independently. If the recorder crashes, stop the
viewer manually and keep the incomplete manifest with the trace. Reattaching
reads from the start. A completed capture can show stale readings because
freshness measures time since sampling. Only compare monotonic timestamps
within one boot.

The viewer keeps eight recent incidents. Free GPU memory below 512 MiB
for one second triggers a warning. Recovery requires two seconds above
768 MiB. Sequence gaps and pauses over 300 ms interrupt sustained readings.
Advice is informational. No application settings change and no service starts.

Processes queries NVIDIA compute clients separately. Permissions can limit the
list and graphics clients may be absent. Keep PIDs and raw GPU identifiers
private. Retain the original v1 manifest and events together for replay,
review derived reports before sharing, and delete the run directory when
finished. Unknown manifest versions require a compatible reader.

## Comparing runs

Start with two idle references on a visible, unlocked desktop. Hold display,
model, prompt, cache state and request limits fixed. Compare one change at a
time in ABBA then BAAB order. Keep competing workloads in a separate series.
Exclude interrupted trials and unstable baselines. Memory pressure alone
cannot identify which application caused a stall.

## Remove the private install

Stop any active capture and viewer first. These commands preserve recordings.

```sh
prefix="$HOME/.local/opt/gpucheck-dev"
rm "$prefix/bin/gpucheck" "$prefix/bin/gpucheck-report.py"
rmdir "$prefix/bin" "$prefix"
```

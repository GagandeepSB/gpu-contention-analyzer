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
reads from the start. If the event file is replaced, shrinks below the read
position or the manifest GPU UUID changes, watch stops. Verify the new
capture before reconnecting. A completed capture can show stale readings because
freshness measures time since sampling. Only compare monotonic timestamps
within one boot.

The final `skipped` count measures missed 100 ms sampling deadlines. A
missed deadline can occur without a sequence break or a gap over 300 ms.
Dropped samples instead indicate queue loss. Watch and replay show
`skipped` as null until completion or when an older trace omits the
counter. The recorder writes the final count at shutdown.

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
rm "$prefix/share/licenses/gpucheck/LICENSE"
rmdir "$prefix/share/licenses/gpucheck" "$prefix/share/licenses" "$prefix/share"
rmdir "$prefix/bin" "$prefix"
```

## Optional continuous recording

Install the native build at the private prefix above first. The example
user unit records one hour at a time. It reserves the runtime directory
`gpucheck-recorder-v1` exclusively. Check that it is unused before starting.
Stopping or rotating the unit removes that directory and all its contents.
Copy a trace elsewhere before rotation if you need to retain it.
A failed recorder stays stopped. Inspect the user journal for errors.

```sh
unit="$HOME/.config/systemd/user/gpucheck.service"
mkdir -p "$(dirname "$unit")"
install -m 644 packaging/gpucheck.service "$unit"
systemctl --user daemon-reload
systemctl --user start gpucheck.service
"$HOME/.local/opt/gpucheck-dev/bin/gpucheck" watch "$XDG_RUNTIME_DIR/gpucheck-recorder-v1/session"
```

Reattach after each rotation. To opt into startup at login, run
`systemctl --user enable gpucheck.service`. To stop and remove the unit
before uninstalling the binary, run

```sh
systemctl --user disable --now gpucheck.service
rm "$HOME/.config/systemd/user/gpucheck.service"
systemctl --user daemon-reload
```

## Recommendation safety

A warning suggests testing lower concurrency only in a workload you own.
Record the original setting, verify the warning is current, and obtain the
operator's approval before a separate trial. Restore the original value
afterward, including on interruption. Verify restoration before continuing.
The analyzer has no application control adapter. It cannot apply or undo
changes. Treat an unverified improvement as inconclusive.

## Measured scope

On one RTX 5060 with driver 620.85.02 and Hyprland at 164.956 Hz, a
60-second idle run recorded 600 samples with zero skipped or dropped,
a 100.000 ms median interval (rounded) and 195,790 event bytes. The probe
reported 9,898 intervals, median 6.062 ms, p95 6.100 ms and p99 6.156 ms,
with no discarded frames. Reproduce on a matching visible display with

```sh
python3 lab.py idle runs/reference-new --build build-native --seconds 60 --hz 164.956
```

Two earlier 60-second probe-only and monitored pairs showed p99 increases
of 0.356% and 0.113%. Recorder CPU time was 0.1300–0.1335 seconds per minute
and peak RSS was 31,812–32,032 KiB. Investigate repeatable increases above
0.2 CPU seconds per minute, 40 MiB RSS or 256 KiB of events per minute
on this setup at 10 Hz. These provisional budgets include headroom above
the observed values. Two pairs cannot establish a general overhead bound.
The measurements cover the probe window without project inference.

### Check the recorder budgets

From the repository root on Linux with NVML, use a fresh output directory.
This runs only the recorder. The trace contains a private GPU identifier.

```sh
cmake -S . -B build-speed -DCMAKE_BUILD_TYPE=Release
cmake --build build-speed --target gpucheck
python3 -m tests.bench_recorder build-speed/gpucheck runs/overhead-new
```

The command exits nonzero on invalid evidence or a budget overrun.
Repeat an overrun under matching conditions before diagnosing a regression.
The event budget measures disk growth. The separate schema limit of
65,536 bytes per line bounds validation even for oversized recordings.

One Release run on the RTX 5060 above recorded all 600 samples in 60 seconds
with no skips or drops. The recorder used 0.097542 CPU seconds including
startup, peaked at 31,768 KiB RSS and wrote 195,595 event bytes. Absolute
deviation from the 100 ms target across 599 intervals was 43.534 µs at p50,
137.985 µs at p95 and 159.984 µs at p99 (nearest rank). A single run checks
the budgets without establishing a speedup.

## Measuring host counter parsing

Use the same two snapshots for both builds. The benchmark rewinds the inputs
5,000 times and reports process CPU time per parse. Compare checksums before
comparing timings. Keep snapshots private.

```sh
snapshots=$(mktemp -d)
cat /proc/meminfo > "$snapshots/meminfo"
cat /proc/vmstat > "$snapshots/vmstat"
cmake -S . -B build-speed -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
cmake --build build-speed --target host_benchmark
build-speed/host_benchmark "$snapshots/meminfo" "$snapshots/vmstat"
```

On the RTX 5060 host above, GCC 16.2 at -O3 compiled this benchmark
against the original header from 13b55ee (A) and the early-exit parser
(B). Four runs each in ABBA BAAB order gave median CPU times of 13.29
and 3.66 microseconds per iteration including stream reset and parsing.
Checksums matched. The snapshots contained
each counter once. Parsing stops at the first valid memory reading and
once both swap counters are available.
This saves about 10 microseconds once per second and excludes procfs I/O.

For the full recorder, run each Release binary in that same order with
`record --backend nvml --duration 10 --out NEW_DIR` and a fresh directory
each time. Measure child user plus system CPU time with wait4. Across
eight runs, all 800 GPU samples and 80 host readings were present with
no skips or drops. Median process CPU time was 34.20 ms (A) and 33.12 ms
(B) per run, including startup. Median peak RSS was 31,902 and 31,850 KiB.
One B run had a 2.985 ms p99 sample duration (end minus start), above
the worst A run at 0.561 ms. The short runs varied too much to conclude
that overall CPU time or tail latency improved. No inference ran.

## Inference evidence

Two historical Qwen4 35B A3B compact trials used Strata 0.2.33 on the
RTX 5060 desktop above. Each measured 120 seconds after 30 seconds of
warmup. Recompute a row with `python3 lab.py evidence TRIAL_DIRECTORY`.
Aggregate throughput divides completed output tokens by the full measured
interval. First-token times and probe presentation gaps are in milliseconds.

| Fixture | Matched/completed | Tokens/s | First p50 / p99 | Gap p99 / max | Minimum free MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Coding | 153/153 | 52.28 | 98.09 / 574.89 | 6.259 / 90.938 | 614.81 |
| Short | 730/730 | 24.33 | 66.36 / 455.51 | 6.224 / 41.088 | 632.81 |

Both had zero failures, truncations, cutoffs and discarded frames. Neither
triggered a sustained warning below 512 MiB. The longest coding gap still
spanned about 15 refresh intervals. These observations cannot identify its
cause. The fixtures have different output lengths and each ran only once.

Neither trial bound reserve, precision or context to a settings snapshot
or included both idle and recovery controls. Keep them out of comparisons.
The installed automatic cache policy alone supplies no verified reserve pair.

### Qualification checklist

1. Use an isolated loopback server with two supported, verified reserve
   settings. Record effective settings privately. Never infer the reserve
   from free memory or edit old trial files to fill missing fields.
2. Set operator-approved positive `GPUCHECK_MIN_FREE_MIB`,
   `GPUCHECK_PRESSURE_MS`, `GPUCHECK_HEARTBEAT_MS` and
   `GPUCHECK_SILENCE_MS`. Check the supervisor, kernel monitoring, model
   identity and visible display before dispatch. Stop on loss of monitoring.
3. Capture two stable idle references. For each workload and cache state
   run ABBA then BAAB on the same boot, with idle, warmup, measurement and
   recovery inside each trial. Preserve aborted runs separately. Compare
   with tolerances fixed in advance and inspect exclusions and paired effects.
4. Repeat separately for a fixed desktop interaction and any user-started
   competing workload. Keep the interaction sequence and timing identical
   across conditions. Exclude unrelated activity and power profile changes.

The owner selected [Apache 2.0](../LICENSE). Live qualification remains open.
Application changes and rollback are unavailable. Run `bash tests/service.sh`
after a native build to test rotation, private directory permissions, stop
and failure handling with transient user units and mock NVML. This passed
locally. Login startup remains untested. No unit is installed or enabled.

## Frame analysis benchmark

The comparator validates and pairs frame records once per trial. It reuses
the index for idle, measurement and recovery. Only the explicit analysis
and capture commands need to save frame statistics. Evidence inspection
leaves an existing frame summary untouched.

On Python 3.12.16 with a historical coding trace of 54,300 rows, three
equal time slices took 223.51 ms median CPU time with the original reader
and 85.93 ms with duplicate-field validation and index construction (2.60×).
After loading, the queries alone took 13.90 ms. That is 16.1× faster than
reopening and parsing for each slice. The latter comparison applies only
when the caller already holds the index. Neither figure measures inference
speed. The slices exercise the parser and have no experimental meaning.

Run from the repository root with a local trial directory. Each line gives
total CPU ms, query CPU ms and a result checksum. All eight checksums must
agree. Compare medians separately for each revision.

```sh
trial=runs/a1  # Replace with a local trial directory.
before=$(mktemp -d)
git archive b260c2b gpucheck | tar -x -C "$before"
for revision in "$before" . . "$before" . "$before" "$before" .; do
  PYTHONPATH="$revision" python3 tests/bench_frames.py "$trial"
done
```

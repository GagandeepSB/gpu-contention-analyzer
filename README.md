<img src="assets/icon.svg" width="64" height="64" alt="">

# GPU Contention Analyzer

Record Linux GPU and host memory readings around a stutter. Replay the trace
offline to find sustained low GPU memory. An incident does not establish cause.

[Install, monitor a capture and remove the tools](docs/operations.md)

[Architecture, compatibility and roadmap](docs/architecture.md)

## Try synthetic data

Use CMake 3.20+, Make, a C++20 compiler, pkg-config, json-c 0.15+ development
files and Python 3.10+. The native build also needs wayland-scanner, wayland-protocols and Wayland client development
files unless you set `-DWAYLAND=OFF`. The NVIDIA driver is optional.
Tested on Omarchy with GCC 16.2, CMake 4.5.1, json-c 0.19 and Python 3.14.

```sh
cmake -S . -B build -DBUILD_TESTING=ON
cmake --build build --parallel 2
ctest --test-dir build --output-on-failure
build/gpucheck doctor
build/gpucheck record --backend fake --duration 4 --out runs/smoke
build/gpucheck report runs/smoke
```

The synthetic clock advances without sleeping. Expect 40 samples and one
alert at 1.000 s with recovery at 3.100 s. Choose a new output directory for
each recording. Reports can be regenerated. Keep the source tree in place
because the binary invokes the reporting script from the checkout.

## Observe a GPU

A single visible device is selected automatically. Multiple devices require explicit selection. On a multi-GPU desktop set `GPUCHECK_GPU_UUID` to the desired UUID from `nvidia-smi -L` before running doctor, recording or starting the lab. An invalid selection never falls back to another device. Lab comparisons check a digest of the boot ID and device selection. Keep the same selection across the block.

```sh
build/gpucheck record --backend nvml --duration 30 --out runs/desktop
build/gpucheck report runs/desktop
```

The recorder reads NVML every 100 ms and procfs once per second. It never
starts a workload. For a comparison, record a quiet desktop and ordinary
user-started activity separately. Keep model residency and settings fixed.
Repeat each condition and compare the spread before interpreting differences.
Use `nvidia-smi --query-gpu=memory.free,power.draw --format=csv -l 1` as
a coarse cross-check. Both tools use the same driver.

Use `--threshold-mib 512` to set the warning threshold from 1 to 767 MiB.
An incident opens after one continuous second strictly below the threshold.
Recovery requires two seconds strictly above 768 MiB. Missing data or a
gap over 300 ms resets the timer and leaves open incidents unresolved.
These defaults are illustrative. They do not guarantee desktop responsiveness.

## Mark a stutter

Send `kill -USR1 "$recorder_pid"` to your own running `gpucheck record` process after its manifest appears. The next sample carries a marker. Multiple signals between samples count as one. Run `gpucheck report` after recording. Each entry in `summary.json` under `clips` identifies an inclusive range of sample sequence numbers in the original trace. Manual markers and pressure alerts include up to 30 seconds or 16 MiB of history and through the first continuous sample at or beyond 10 seconds afterward. A sequence jump or delay over 300 ms breaks continuity. A sample with both counts as one gap. Both readers start at the beginning of the file, so missing initial samples count as one gap. Overlapping windows merge. Check `post_complete` for a recording that ended early.

## Trace files

```text
fake clock + sample  ─┐
                      ├─> C++ recorder ─> manifest.json + events.jsonl
NVML + procfs ────────┘                          |
                                       Python offline report
                                                 |
                                      summary.json + report.md
```

Synthetic filenames start with `synthetic-`. Each v1 JSON line holds one
sample. The source is fake or nvml. Sequence numbers start at zero.
The fields t_ns and end_ns use nanoseconds since the monotonic start.
GPU memory fields use bytes, power uses milliwatts, temperature uses Celsius
and utilization uses percent. Driver utilization windows may overlap.
Host fields include available_bytes and swap_in_pages and swap_out_pages
since the prior host sample. Null readings carry an error or baseline reason.
The raw trace stays local. Reports omit arbitrary strings from the trace.

The writer flushes each line and skips missed deadlines. The manifest tracks
skips and completion. Ctrl+C and the event file cap of 256 MiB by default
leave incomplete runs. Override the cap with `--max-bytes`. Without a
completed manifest, replay ignores an unfinished last line. Invalid interior
lines fail with a line number. Completion describes file integrity only.
Check missing readings even on a complete run.

## Verification and limits

For CPU-only testing add `-DNVML=OFF -DWAYLAND=OFF` to the configure command.
For a separate sanitizer build use a new directory and
`-DCMAKE_CXX_FLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer"`.
The enabled NVML lane tests a mock driver without requiring GPU hardware.
NVML signatures and units follow the NVIDIA go-nvml API 13 header.
The temperature query uses the legacy driver entry point.

Explicit selection requires the full UUID. If the driver cannot confirm the UUID for automatic or explicit selection, GPU readings stay unavailable and the manifest records the error.
Use `watch` for live warnings and `report` for incident windows in the original trace.
The analyzer never tunes applications automatically. The device sampler queues up to 4,096 samples. On overflow it drops the oldest pending sample, stops sampling and marks the capture incomplete. Always check the manifest before using events. A writer failure preserves the partial trace for diagnosis. Synthetic replay writes synchronously.
It does not identify other workloads or certify an idle baseline.

## Example from the four-second synthetic demo

### SYNTHETIC recording (complete)

40 samples, 0 dropped, 0 missing GPU memory readings, 0 sequence or time gaps (>300 ms).
Skipped sampling deadlines = 0.
Minimum free GPU memory was 500.0 MiB.
Minimum available host memory was unavailable.
Incident count below 512 MiB for at least one second = 1.
- Low at 0.000 s, alert at 1.000 s, recovered at 3.100 s.

Observation only. This recording cannot establish the cause of a stutter.

## Measure presentation

Keep the animated bar visible on one display. Substitute its fixed refresh
rate below. Omit `--hz` for VRR or unknown refresh. In that case only timing
distributions are meaningful. Keep the scene and power profile stable.
During inference, the watchdog stops on a changed or unknown presentation
output. With `--hz`, it also stops if reported refresh differs by over 2%.

On Hyprland, capture checks the lock and monitor state at both ends.
It uses the Lua dispatcher to pin its own floating probe across workspaces.
The pin disappears when the probe exits. No desktop rules change.
If preflight fails, check `hyprctl -j locked` and `hyprctl -j monitors`.
Use a floating rule for app ID `gpucheck` if the window tiles. A pinned window
can still be covered. Other compositors rely on presentation feedback.

```sh
python3 lab.py idle runs/reference --hz 60 --probe-only
python3 lab.py idle runs/desktop --hz 60
python3 lab.py overhead runs/reference runs/desktop
```

Each run lasts 60 seconds. Repeat both with normal applications open.
The trial file records CPU seconds, peak RSS in KiB, power profile and
one-minute load average. The overhead check flags a p99 gap increase over
20% or a rise over one percentage point in gaps above two periods.
These exploratory limits need calibration against repeated idle trials.

The probe uses frame callbacks for pacing and presentation feedback for
timing. Each submission has a local ID and a monotonic commit timestamp.
Feedback records output, refresh period, receipt and presentation in
nanoseconds. Zero presentation means discarded. Missing feedback stays
unresolved. Output IDs are local to each connection. The analyzer uses
nearest-rank percentiles and sorts by presentation time. It cannot verify
visibility or infer desktop-wide latency. If the protocol or monotonic
clock is unavailable, use the telemetry-only record command above.

### Replay a local model

**Supervised experiments only.** Keep an operator present. The optional
`--lead-ms` deadline (1–60000 ms) requires a host adapter to call
`gpucheck.guard.renew(root, usage, issued)` on each lead action with both current
quota percentages and the monotonic timestamp in nanoseconds. A stale or
missing heartbeat stops dispatch. No adapter ships in the archive. Expiry
cannot detect quota loss immediately or guarantee server cancellation.

Keep the probe visible. Live runs require four positive integer environment variables. Set `GPUCHECK_MIN_FREE_MIB` for the memory floor, `GPUCHECK_PRESSURE_MS` for the maximum sustained breach, `GPUCHECK_HEARTBEAT_MS` for telemetry age and `GPUCHECK_SILENCE_MS` for presentation silence. Choose device-specific limits before running. The controller checks the recorder, probe, journal and disk before granting each request a short dispatch lease. Killing the client leaves server cancellation unconfirmed.

Set GPUCHECK_URL to your loopback HTTP API base including /v1 and optionally GPUCHECK_KEY in the environment. Use a server already running locally. Confirm its model fits before starting. Set the shell variables below from the verified private settings snapshot described at the end of this guide.

```sh
python3 lab.py run runs/short --build build-native --hz 164.956 \
  --model MODEL --revision SERVER_VERSION --scene desktop --fixture short \
  --settings "$SETTINGS_FILE" --context "$CONTEXT" --precision "$PRECISION" \
  --reserve "$RESERVE_MIB"
```

Use your actual fixed refresh rate or omit it for unknown refresh. Repeat with coding in a fresh directory. The short fixture checks a single integer within 32 tokens. The coding fixture checks all ten terms of `sum(f(i) for i in range(10))` for `f(x) = x*x+1` and their sum in one exact equation within 128 tokens. The workload hash includes the output cap, pacing budgets and measurement duration. Start a new comparison block after changing fixtures.

A response that reaches the token limit fails even if its text matches. Matched/N counts exact answers among completed requests. Truncated counts server-reported length stops. Cutoffs count requests cancelled at a phase boundary.

A worker streams one request at a time with a 10 s socket timeout and a 15 s overall limit. The supervisor stops dispatch on low memory and cancels on sustained pressure, stale samples or stalled presentation. Disconnecting cannot guarantee server cancellation or driver recovery.

The default is 60 s idle, 30 s warmup, 120 s measured and 60 s recovery. The supervisor spaces up to 24 warmup and 96 measured requests across their phases (at least 1.25 s between launches within each default phase). Slow responses reduce the count. Aggregate rates reflect paced load. After manually restarting the server, use --cache cold --confirm-manual-restart to label the first request separately. Only warmed requests enter steady-state results. Record --reserve in MiB only when verified. These flags never change server settings. Request timestamps are absolute monotonic nanoseconds. Raw replies and authorization headers stay out of the logs.

### Compare one reserve change

Use two 60-second idle captures with telemetry and four independent runs on the same boot. Keep the probe on the same output. Verify the reserve option in your server version first. Manually select stock A, higher B, repeat B, then return to A. Supply the effective `--reserve` in MiB, `--context` in tokens and `--precision` for each run. Hold the model, fixture, cache protocol, power profile and scene fixed. Run each fixture as its own block. Append additional chronological groups of four trials to compare multiple blocks separately. Give each directory a unique name.

```sh
python3 lab.py compare runs/idle1 runs/idle2 runs/a1 runs/b1 runs/b2 runs/a2 --out runs/comparison
```

Read report.md for exclusions, trials.csv for the table, summary.json for latency, gaps, discards and incidents, and timeline.csv for measured events relative to phase start. Request end values are server token counts. The first-content and decode columns summarize completed requests. Aggregate throughput includes dispatch overhead and idle time. A stream must report a finish reason before [DONE]. Missing usage leaves token-count rates blank.

The report compares each run to both idle references using the overhead limits above. It shows both paired changes and the range of each configuration. Opposite signs are inconclusive. Results remain descriptive until tolerance and baseline noise are calibrated. These are exploratory comparisons with two repeats per setting. Confirm visibility, actual server settings, identical hardware and graphics logs separately before using a result. No process is launched to change the reserve.

```text
NVML and procfs -> recorder -> telemetry/
Wayland feedback -> probe -> frames.jsonl
loopback SSE -> supervised worker -> requests.jsonl
                 trial.json + monotonic timestamps -> offline comparison
```

The supervisor reads local files directly. During capture it follows current-boot kernel messages through journalctl for NVIDIA Xid, GPU hang, reset and DRM error patterns. A match stops dispatch. Only the monitor status is saved. An unavailable monitor excludes the trial from configuration selection. Restricted journal visibility can hide events. Check compositor logs and server restarts separately. Run directories contain local metadata. Review all exports before sharing.

### Reproduce the synthetic comparison

Run from the source root with fresh output directories.

```sh
python3 -c 'from pathlib import Path; from tests.test_evidence import demo; demo(Path("synthetic"))'
python3 lab.py compare synthetic/demo-* --tolerance 0.2 0.01 --out replay
diff SAMPLE.md replay/report.md
```

[Sample report](SAMPLE.md) uses invented data. The two example fractions allow
a 20% p99 gap increase and a one percentage point increase in long gaps.
Choose limits before collecting real evidence. For each fixture and cache
policy, supply ABBA followed by BAAB after the two idle references.
Metric version 2 compares median aggregate tokens/s against the full range
of four stock runs. Opposing pair directions prevent a speed verdict.

For every live inference trial, pass `--settings FILE` with a private JSON object
matching the CLI fields `model`, `revision`, `context`, `precision`, `reserve`
and `scene`. Include `isolated: true` and a nonempty `controls` object with
all other effective engine settings. The runner checks the model list and
hashes the snapshot except reserve at both ends. Verify settings against
the server yourself. The file records an operator assertion.

## Inspect a single trial

Run `python3 lab.py evidence runs/a1` to print numeric observations without
local names, prompts or settings. A complete capture can still fail qualification.
Qualification requires the same GPU UUID across references and trials, plus continuous telemetry through idle, warmup, inference and recovery. Comparison reports omit the UUID.
See [measured results and eligibility](docs/operations.md#inference-evidence).

## Check a plan offline

Run `python3 lab.py plan plans/example.json` from the checkout. Version 1
expands one A–B–B–A block per fixture without contacting a server or writing
a trial. A and B are labels. The example budgets 960 requests and 1 GiB of
traces across eight trials. Phase times total 36–56 minutes before setup,
manual restarts and cooldowns. These limits describe the plan only. The
experimental live runner does not consume or enforce it.

Run `bash archive.sh` to checksum and test a fresh source archive of HEAD.
The printed directory contains the archive, SHA256SUMS, extracted demo,
plan.json and demo.txt. The scan flags common private paths and credentials.
Review all files and licensing manually before distributing anything.

## Sample schema v1

If an event write or close fails, the recorder exits with an error. When
the manifest can still be updated, it records `write failure` and counts
only samples flushed successfully. Otherwise the original incomplete
manifest remains. Replay ignores a partial final line in incomplete traces.
Restart with a new output directory to keep the evidence.

Each trace line is a JSON object. The recorder writes `v=1`, `kind=sample`,
`source` (fake or nvml), increasing `seq` from zero, and monotonic offsets
`t_ns` and `end_ns` relative to the manifest origin. A missing `free_bytes`
reading uses JSON null with a nonempty `error`. A successful reading has
a null error. Optional readings include GPU utilization in percent, power
in milliwatts, temperature in Celsius, host memory in bytes and cumulative
swap counters in pages. Missing readings are unknown. Replay rejects
unsupported versions and non-increasing sample times. See [release checks](RELEASE.md).

## Source layout

- `src/main.cc` routes recorder commands. `src/recorder/` owns sampling,
  the driver interface and the writer queue. `src/probe/` owns Wayland timing.
- `lab.py` routes experiments to `gpucheck/`. Display checks, process
  supervision, inference, frame statistics and comparison live in separate modules.
- `tests/` contains offline fixtures and integration checks. `tests/cpp/`
  holds native tests and the mock driver.

Run `bash check.sh` before committing. Follow the Google
[C++](https://google.github.io/styleguide/cppguide.html),
[Python](https://google.github.io/styleguide/pyguide.html) and
[shell](https://google.github.io/styleguide/shellguide.html) guides.
CI checks Google clang-format, Ruff with an 80-column target and ShellCheck.

## License

GPU Contention Analyzer is licensed under the [Apache License 2.0](LICENSE).

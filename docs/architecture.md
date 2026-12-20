# Architecture and extension guide

GPU Contention Analyzer records local GPU and host telemetry, then analyzes the
saved evidence offline. A capture is observational. It does not identify the
workload responsible for pressure or prove that pressure caused a stutter.

## Components and data flow

```text
fake clock or NVML + procfs -> C++ gpucheck recorder -> manifest.json + events.jsonl
                                                        -> Python report -> summary.json + report.md
Wayland probe -> frame events ─┐
local SSE server -> supervised requests ─┴-> lab.py -> comparison reports
plan JSON -> offline plan validator
```

`src/main.cc` parses and routes native CLI commands. `src/recorder/` owns the
sampling loop, device interface and bounded writer queue; `src/probe/` owns the
Wayland presentation probe. Recorder output is JSON Lines plus a manifest.
Python modules in `gpucheck/` validate and replay traces, render reports,
check display conditions, supervise optional experiments, and compare runs.
`lab.py` is the experiment CLI. It connects these components through files and
monotonic timestamps, so analysis and comparison can run without a GPU or
server. Tests under `tests/` and `tests/cpp/` exercise the file contracts and
native boundaries.

## Extending the system

For a recorder source, implement the existing device sampling interface in
`src/recorder/gpu.h`, preserve explicit unavailable readings, and add the
source name and behavior to the recorder tests. Keep sampling separate from
serialization and ensure the manifest reports incomplete captures after queue
or writer failures. For a new report or comparison metric, add validation and
calculation in the relevant `gpucheck/` module, then expose it through
`lab.py` or the native report command only when its inputs and units are clear.
For new experiment phases, preserve the existing trial evidence and phase
boundaries; do not treat an offline plan as enforced by the live runner.

Keep JSONL contracts explicit and versioned. Add fixtures for valid, missing,
malformed and boundary data. Avoid silently assigning meaning to missing
readings or changing existing units. An extension should remain usable in the
CPU-only build where possible.

## CLI, schemas and compatibility

The native executable is the `gpucheck` CLI; `lab.py` is the Python entry point
for experiments and offline plans. Keep established command names and option
semantics stable. Trace schema v1 uses one JSON object per sample, `v=1`,
`kind=sample`, an increasing sequence, and monotonic `t_ns`/`end_ns` offsets.
Memory is in bytes, power in milliwatts, temperature in Celsius, and
utilization in percent. The manifest and event file belong together. Readers
reject unsupported versions and invalid interior lines; an incomplete final
line can be ignored only when the manifest is incomplete.

When a format or CLI change is needed, add a new schema version or option,
retain the old reader/behavior for a documented transition, and update fixtures,
examples and release checks together. Do not reinterpret v1 fields in place.
Deprecate only with a notice naming the replacement and removal boundary; keep
old inputs readable during that window where feasible. There is no published
release version or formal deprecation policy yet, so compatibility claims are
limited to the checked-in v1 format and current CLI behavior.

## Roadmap and known limits

The project is an experimental local analyzer. Useful next steps are broader
hardware and compositor coverage, calibration of alert and comparison
thresholds against repeated baselines, and stronger validation of exported
artifacts. There is no live alert service, automatic tuning, workload
attribution, or automatic server configuration. The recorder targets one
selected NVIDIA GPU and can lose pending samples on queue overflow; check the
manifest and missing readings. Presentation timing cannot verify visibility or
measure desktop-wide latency. Optional inference experiments depend on an
already-running local server, operator-verified settings, and manual
supervision; cancellation cannot guarantee server-side termination. Plan
validation does not drive or enforce those experiments.

A future action adapter must identify a user-managed target, produce a
read-only preview and require explicit approval. Recheck target identity and
fresh evidence before dispatch. Bound execution time, record the original
state and outcome, and test denial, interruption, rollback and restoration
failure before exposing an apply command.

# Release and operations guide

This repository currently builds from source. It does not define a package,
installer, or CMake install target. Treat a release as a reviewed source
checkout and build it on the target machine. Keep the checkout in place while
using `gpucheck`, because the executable locates its Python reporting script
in the source tree.

## Fresh CPU-only build and demo

Install CMake 3.20 or newer, Make, a C++20 compiler, pkg-config, json-c 0.15
or newer development files, and Python 3.10 or newer. For CPU-only builds,
Wayland development files, wayland-scanner, wayland-protocols, and an NVIDIA
driver are not needed. From a fresh checkout, run the following commands.

```sh
cmake -S . -B build-cpu -DBUILD_TESTING=ON -DNVML=OFF -DWAYLAND=OFF
cmake --build build-cpu --parallel 2
ctest --test-dir build-cpu --output-on-failure
build-cpu/gpucheck doctor
build-cpu/gpucheck record --backend fake --duration 4 --out runs/smoke
build-cpu/gpucheck report runs/smoke
```

The synthetic clock advances without sleeping. The expected demo has 40
samples and one alert at 1.000 seconds, recovered at 3.100 seconds. Use a new
output directory for each recording. This verifies the local CPU build and
synthetic replay. It does not qualify GPU sampling or live desktop behavior.

## Live observation prerequisites

Live NVIDIA recording requires a compatible NVIDIA driver and NVML available
to the build/runtime, plus access to procfs. The default device is index zero.
On a multi-GPU machine, set `GPUCHECK_GPU_UUID` to a UUID reported by
`nvidia-smi -L` consistently before doctor, recording, or a lab run. An invalid
selection does not fall back to another device. Use a build with NVML enabled
(the default CMake option) and run the following commands.

```sh
build/gpucheck doctor
build/gpucheck record --backend nvml --duration 30 --out runs/live
build/gpucheck report runs/live
```

The recorder samples NVML every 100 ms and procfs once per second. It does not
start a workload. Missing readings, sample gaps, incomplete manifests, driver
errors, and selection changes limit interpretation. Review the report and
trace metadata before drawing conclusions. An incident is an observation and
does not establish cause.

The presentation lab additionally needs Wayland development files,
wayland-scanner, wayland-protocols, and a usable Wayland compositor. Optional
model replay requires a local server that is already running and exposes a
loopback HTTP API at a `GPUCHECK_URL` ending in `/v1`. Set `GPUCHECK_KEY` only
when the server requires it. Check that the model fits before starting. The
lab does not launch or reconfigure the server. Follow the README for trial
setup, fixed refresh rate, repeated controls, and report interpretation. Live
GPU, compositor, and model-server behavior has not been qualified by the
CPU-only demo.

## Privacy review

All traces and reports are local by default. Before sharing or archiving any
run, inspect its manifest, reports, trial metadata, and any exported files.
The trace may include machine and run metadata. Reports omit arbitrary strings
from the trace. Model replies and authorization headers are not written to
logs. The lab's monitor status can indicate matching kernel events, while
restricted journal visibility can hide them. Keep run directories private
until reviewed. Do not commit `runs/`, private data, credentials, model files,
logs, or environment files. `check.sh` rejects several common generated and
sensitive file patterns in Git. It is not a complete privacy review.

## Release checklist

- [ ] Verify repository ownership and license before publication.
- [ ] Run `bash archive.sh` at the reviewed revision. From the printed directory,
      run `sha256sum -c SHA256SUMS` and review demo.txt.

- [ ] Review the source diff and confirm only intended source and documentation
      are included.
- [ ] Run `bash check.sh` in an environment with its required tools (ShellCheck,
      Ruff, clang-format, CMake, a compiler, and Python). It builds and tests a
      CPU-only configuration when `CMakeLists.txt` is present.
- [ ] On a clean checkout, follow the CPU-only build and synthetic demo above.
      Inspect the reported sample count and alert/recovery times.
- [ ] Review `git status --short` and `git diff --check`. Remove generated or
      private files from the release candidate.
- [ ] Record the exact source revision and build environment with any internal
      release notes. Do not describe CPU demo results as live qualification.

## Rollback

There is no installed package to downgrade. Stop any running recorder or lab
process. Preserve run directories only if needed, then switch the checkout to
the previously reviewed source revision and rebuild it in a separate build
directory. Keep recordings from different revisions in distinct output
directories. To remove a local checkout build and demo data, delete only the
build directory and run directories you have chosen to discard. This does not
remove system dependencies installed separately.

## Tested environment matrix

| Area | Environment or evidence | Status |
| --- | --- | --- |
| Documented source build | CMake 3.20+, Make, C++20, pkg-config, json-c 0.15+, Python 3.10+ | Prerequisites stated in README. Broad version range not independently qualified here |
| CPU-only build and synthetic replay | `-DNVML=OFF -DWAYLAND=OFF`. README demo sequence | Documented. Synthetic expected output is 40 samples and one alert |
| Named tested platform | Omarchy, GCC 16.2, CMake 4.5.1, json-c 0.19, Python 3.14 | README reports tested |
| Live NVIDIA sampling | NVIDIA driver/NVML and procfs | Prerequisites documented. No live qualification claim |
| Wayland presentation lab | Wayland compositor and protocol development tools | Prerequisites documented. No live qualification claim |
| Local model replay | Existing loopback API server | Optional. No server compatibility matrix claimed |

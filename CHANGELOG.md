# Changelog

Changes are listed by source revision. There is no published version number yet.

## Unreleased

- Added a private CMake install for the recorder and reporting tools.
- Added live incident monitoring, a compute process snapshot and recorder overhead checks.
- Require matched GPU identities and phase coverage for trial comparisons.

- Added offline plan validation and clean-archive checks.
- Split presentation gaps at output and refresh changes.

- Added the CPU-only build path and deterministic synthetic recorder demo.
- Added NVIDIA NVML and procfs recording, local trace replay, and incident
  markers.
- Added Wayland presentation timing and exploratory lab comparisons with an
  already-running local model server.
- Bounded the recorder's pending write queue; overflow drops the oldest pending
  sample and marks the capture incomplete.
- Tightened lab evidence validation, including full coding-equation checking
  and rejection of incomplete trial evidence.
- Documented source-build release steps, live prerequisites, privacy review,
  rollback, and the limits of the tested environment matrix.

# Run files

The recorder needs to escape driver names and write nullable readings.
Use the system json-c library for C++ serialization.
Hand-built JSON would need separate escaping and validation.
The development system provides json-c 0.19 via pkg-config.
Replacing it affects the writer only.

Offline validation and incident reporting need a JSON reader.
Use Python 3.10+ with its standard library, invoked through gpucheck.
A C++ report would require additional ownership and formatting code.
The CPU replay test exercises the interpreter selected by CMake.
A native replacement can keep the same JSONL contract.

## Source boundaries and probe visibility

Problem — Workspace changes can hide a floating probe and suspend callbacks.
Simplest option — Pin only the mapped Hyprland probe identified by child PID and app ID.
Alternative — A layer-shell surface would replace the required xdg-shell path.
Evidence — The mapped probe was floating and unpinned during preflight.
Reversal — Remove the display adapter call. No persistent rules change.

Problem — Flat sources mix production modules, test fixtures and entry points.
Simplest option — Group Python modules by package and C++ by executable responsibility.
Alternative — Separate repositories would complicate the single archive and cross-language tests.
Evidence — CTest builds both tools and runs Python replay against the compiled CLI.
Reversal — Move sources back and adjust build paths and imports.

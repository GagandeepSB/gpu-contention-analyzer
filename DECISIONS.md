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

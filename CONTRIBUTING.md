# Contributing

Thanks for helping improve GPU Contention Analyzer. Keep changes focused and
preserve its descriptive, offline-first behavior.

## Development

Use the synthetic workflow in README.md for routine changes; it needs no GPU.
Run `bash check.sh` before submitting. It checks whitespace, tracked private
or generated files, shell/Python/C++ style, and CPU-only build and tests.
For C++ and Python, follow the Google style guides linked in README.md. Add or
update offline tests for behavior changes. Do not make ordinary checks depend
on a GPU, model server, or network service.

Describe the behavior changed, how you checked it, and any limitations. Keep
recording and reporting claims observational: a trace does not establish the
cause of a stutter.

## Data and privacy

Recordings and experiment runs may contain local machine and workload metadata.
Keep them out of commits. Before sharing an archive or report, inspect every
file and remove private data and credentials. Raw replies and authorization
headers must not be logged. Use synthetic data in examples and bug reports
unless real data is essential and has been reviewed for disclosure.

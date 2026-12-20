# Security policy

## Reporting a vulnerability

Please do not report security issues in public issues. Contact the project
maintainer privately with a concise description, impact, affected versions,
and steps to reproduce. Avoid including credentials, raw model replies, or
unreviewed recordings. The maintainer will acknowledge the report and
coordinate a fix and disclosure with the reporter.

## Handling local data

The recorder writes traces locally; experiment directories can include
machine, display, workload, and settings metadata. Review all files before
sharing. Keep API keys and authorization headers out of logs and reports.
The archive check scans for common private paths and credentials, but it is
not a complete privacy review; inspect exports manually.

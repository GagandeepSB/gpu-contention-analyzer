"""Share numeric observations without exporting local identities or prompts."""

import math
from pathlib import Path

from gpucheck.compare import inspect, terminal


def _number(value: object) -> float | None:
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return None


def summarize(root: Path) -> dict[str, object]:
    """Report one inference trial without inferring comparative eligibility."""
    state = terminal(root)
    result = dict(state=state, verdict="insufficient evidence")
    if state != "complete":
        return result
    try:
        row = inspect(root, False)
        fixture = row["settings"][0]
        result["fixture"] = fixture if fixture in ("short", "coding") else None
        result["synthetic"] = row["synthetic"] is not False
        result["issue_count"] = len(row["issues"])
        result["settings_bound"] = bool(row["binding"])
        result["has_phase_controls"] = "idle" in row and "recovery" in row
        for key in (
            "matched",
            "completed",
            "failed",
            "truncated",
            "cutoffs",
            "aggregate",
            "minimum_mib",
            "pressure_s",
            "discarded",
            "max_gap_ms",
        ):
            result[key] = _number(row[key])
        for key in ("gap_ms", "first_ms"):
            stats = row[key] or {}
            result[key] = {
                k: _number(stats.get(k)) for k in ("n", "p50", "p95", "p99")
            }
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ArithmeticError,
    ):
        return dict(state="invalid", verdict="insufficient evidence")
    return result

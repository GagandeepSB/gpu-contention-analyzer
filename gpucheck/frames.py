"""Measure gaps and latency within one presentation phase."""

import json
import math

from gpucheck.storage import save


def percentile(values, p):
    """Return the nearest-rank percentile or None for empty input."""
    return (
        sorted(values)[math.ceil(len(values) * p / 100) - 1] if values else None
    )


def distribution(values):
    """Summarize sample count and median and tail percentiles."""
    return {
        "n": len(values),
        **{f"p{p}": percentile(values, p) for p in (50, 95, 99)},
    }


def frames(rows, start, end, hz):
    """Match commits to feedback and measure continuous presentation gaps."""
    commits = {}
    feedback = {}
    for row in rows:
        if any(type(x) is not int or not 0 <= x < 2**63 for x in row.values()):
            raise ValueError("invalid frame field")
        i = row["id"]
        target = commits if "commit_ns" in row else feedback
        if i in target:
            raise ValueError("duplicate frame ID")
        target[i] = row
    if feedback.keys() - commits.keys() or set(commits) != set(
        range(len(commits))
    ):
        raise ValueError("unmatched frame ID")
    visible = []
    lat = []
    outputs = set()
    discarded = unresolved = 0
    periods = []
    late = 0
    for i, c in commits.items():
        t = c["commit_ns"]
        if not start <= t < end:
            continue
        f = feedback.get(i)
        if f is None:
            unresolved += 1
            continue
        at = f["present_ns"]
        if not at:
            discarded += 1
            continue
        if at < t or at > f["received_ns"]:
            raise ValueError("presentation clock mismatch")
        if at >= end:
            late += 1
            continue
        visible.append((at, f["output"], f["refresh_ns"]))
        lat.append((at - t) / 1e6)
        outputs.add(f["output"])
        periods.append(f["refresh_ns"])
    visible.sort()
    gaps = [
        (b[0] - a[0]) / 1e6
        for a, b in zip(visible, visible[1:])
        if a[1:] == b[1:]
    ]
    tail = (end - (visible[-1][0] if visible else start)) / 1e6
    reasons = []
    if len(outputs) != 1 or 0 in outputs:
        reasons.append("output changed or unknown")
    if not gaps:
        reasons.append("no presentation gaps")
    if tail > 500 or (visible and visible[0][0] - start > 500000000):
        reasons.append("boundary stall")
    if gaps and max(gaps) > 500:
        reasons.append("presentation stalled over 500 ms")
    if unresolved:
        reasons.append("unresolved frames")
    if not hz:
        reasons.append("variable or unknown refresh")
    elif any(abs(x * hz / 1e9 - 1) > 0.02 for x in periods):
        reasons.append("refresh mismatch")
    return dict(
        max_gap_ms=max(gaps, default=None),
        gap_ms=distribution(gaps),
        latency_ms=distribution(lat),
        discarded=discarded,
        discard_fraction=discarded / (len(visible) + discarded)
        if visible or discarded
        else None,
        late=late,
        unresolved=unresolved,
        terminal_ms=tail,
        long_fraction=sum(x > 2000 / hz for x in gaps) / len(gaps)
        if hz and gaps
        else None,
        reasons=reasons,
    )


def analyze(root):
    """Summarize a recorded presentation interval."""
    m = json.loads((root / "trial.json").read_text())
    if "end" not in m:
        raise ValueError("capture has no end marker")
    if m["clock"] != "CLOCK_MONOTONIC":
        raise ValueError("unsupported clock")
    with (root / "frames.jsonl").open() as f:
        stats = frames(
            map(json.loads, f),
            m.get("phase_start", m["start"]),
            m.get("phase_end", m["end"]),
            m["hz"],
        )
    if m["incomplete"]:
        stats["reasons"].append("interrupted")
    save(root / "frames.json", stats)
    return stats


def effect(a, b):
    """Compare presentation metrics against a reference."""
    if a["reasons"] or b["reasons"]:
        return "insufficient evidence"
    return (
        "material change"
        if b["gap_ms"]["p99"] > 1.2 * a["gap_ms"]["p99"]
        or b["long_fraction"] - a["long_fraction"] > 0.01
        else "within exploratory limits"
    )

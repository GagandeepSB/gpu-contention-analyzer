"""Offline comparison of manually configured trials."""

import csv
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from statistics import median
from typing import Protocol

from gpucheck.frames import distribution, effect, measure, read_frames, summary
from gpucheck.report import Pressure, decode_record, integer, samples
from gpucheck.storage import save


def read(path: Path) -> dict:
    """Decode a JSON evidence file."""
    return decode_record(path.read_text())


def telemetry(
    root: Path,
    start: int,
    end: int,
    issues: list[str],
    coverage: tuple[int, int],
) -> dict:
    """Check recorder integrity and summarize the requested interval."""
    folder = root / "telemetry"
    m = read(folder / "manifest.json")
    if (
        m["v"] != 1
        or m["clock"] != "CLOCK_MONOTONIC"
        or m["simulated"]
        or m["incomplete"]
        or m["skipped"]
        or m.get("dropped", 0)
        or m["stop"] != "duration"
        or m["threshold_mib"] != 512
    ):
        issues.append("invalid or lost telemetry")
    device = m.get("gpu_uuid")
    if not isinstance(device, str) or not re.fullmatch(
        r"GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
        device,
        re.ASCII | re.IGNORECASE,
    ):
        issues.append("unverified GPU identity")
        device = None
    else:
        device = device.lower()
    observed, until = coverage
    gap = False
    pressure = Pressure(512 * 1048576)
    last = start
    free = []
    count = 0
    for x in samples(folder / "events.jsonl", True):
        count += 1
        t = m["origin_ns"] + x["t_ns"]
        if observed <= t < until:
            if t - observed > 300000000 or x["free_bytes"] is None:
                gap = True
            observed = t
        if start <= t < end:
            if t - last > 300000000 or x["free_bytes"] is None:
                gap = True
            last = t
            pressure.update(t, x["free_bytes"])
            if x["free_bytes"] is not None:
                free.append(x["free_bytes"])
    if gap or until - observed > 300000000:
        issues.append("telemetry gap")
    if count != m["samples"] or end - last > 300000000 or not free:
        issues.append("incomplete coverage")
    duration = sum(
        (i["end_ns"] or end) - i["start_ns"] for i in pressure.incidents
    )
    return dict(
        _device=device,
        simulated=m["simulated"] is not False,
        gpu=m["gpu_model"],
        driver=m["driver"],
        minimum_mib=min(free) / 1048576 if free else None,
        pressure_s=duration / 1e9,
        incidents=pressure.incidents,
    )


def requests(
    rows: Iterable[dict], start: int, end: int, issues: list[str]
) -> dict:
    """Summarize phase timings and flag incomplete responses."""
    first = []
    rates = []
    speeds = []
    tokens = []
    failed = cutoffs = matched = truncated = 0
    known_limits = True
    warmed = False
    last = start
    for x in rows:
        if x["phase"] != "inference":
            warmed = True
            if (
                x["phase"] not in ("warmup", "cold")
                or x["end"] > start
                or "error" in x
            ):
                issues.append("invalid warmup or overlapping request")
            continue
        if "error" in x:
            if x["error"] == "phase cutoff":
                cutoffs += 1
            else:
                failed += 1
            continue
        a, b, c = x["sent"], x["first"], x["end"]
        if (
            not all(map(integer, (a, b, c)))
            or not last <= a <= b <= c <= end
            or c == a
        ):
            raise ValueError("invalid request interval")
        if a - last > 3e9:
            issues.append("request log gap")
        last = c
        first.append((b - a) / 1e6)
        known_limits &= type(x.get("truncated")) is bool
        if x.get("truncated"):
            truncated += 1
            issues.append("output token limit")
        elif x["correct"] is True:
            matched += 1
        else:
            issues.append("wrong fixture answer")
        if integer(x["tokens"]) and x["tokens"] > 0:
            tokens.append(x["tokens"])
            rates.append(x["tokens"] * 1e9 / (c - a))
        if x["decode"] is not None and 0 < x["decode"] < 1e9:
            speeds.append(x["decode"])
    if not warmed or end - last > 3e9:
        issues.append("missing warmup or truncated request log")
    if failed or cutoffs:
        issues.append("failed or cut off request")
    complete = bool(first) and len(tokens) == len(first)
    if not complete:
        issues.append("missing usage or completions")
    return dict(
        first_ms=distribution(first),
        decode=median(speeds) if first and len(speeds) == len(first) else None,
        e2e=median(rates) if complete else None,
        aggregate=sum(tokens) * 1e9 / (end - start) if complete else None,
        matched=matched,
        completed=len(first),
        truncated=truncated if known_limits else None,
        failed=failed,
        cutoffs=cutoffs,
    )


def inspect(root: Path, idle: bool) -> dict:
    """Collect metrics and exclusions for one capture."""
    m = read(root / "trial.json")
    if m.get("v") != 1:
        raise ValueError("unsupported trial schema")
    index = read_frames(root)
    f = summary(m, index)
    issues = f["reasons"].copy()
    if m.get("graphics") != "no match":
        issues.append("graphics monitoring incomplete or fault detected")
    if m.get("abort"):
        issues.append(m["abort"])
        if "phase_start" not in m:
            return dict(name=root.name, issues=issues, failed=1)
    if idle:
        start, end = m["start"], m["end"]
        if "fixture" in m or end - start < 60e9:
            issues.append("invalid idle reference")
    else:
        start, end = m["phase_start"], m["phase_end"]
        if (
            not m["start"] <= m["warmup"] <= start - 30e9
            or end - start < 120e9
            or end > m["end"]
        ):
            issues.append("incomplete phase")
    coverage = (
        (start, end)
        if idle
        else (m.get("idle", start), m.get("recovery_end", end))
    )
    gpu = telemetry(root, start, end, issues, coverage)
    scene = [m["hz"], m["profile"], gpu["gpu"], gpu["driver"], m.get("session")]
    if not all(scene) or "unknown" in scene or not 0 < m["hz"] < 10000:
        issues.append("unknown environment")
    data = dict(
        start=start,
        end=end,
        capture_start=m["start"],
        capture_end=m["end"],
        name=root.name,
        issues=issues,
        synthetic=m.get("synthetic", False) is not False or gpu["simulated"],
        environment=scene + [m.get("synthetic", False)],
        **gpu,
        **f,
    )
    if not idle:
        if "idle" in m:
            if not (
                m["start"] <= m["idle"] <= m["warmup"] - 60e9
                and end <= m["recovery"] <= m["recovery_end"] - 60e9
                and m["recovery_end"] <= m["end"]
            ):
                issues.append("incomplete idle or recovery")
            else:
                for phase, stop in (
                    ("idle", "warmup"),
                    ("recovery", "recovery_end"),
                ):
                    data[phase] = measure(index, m[phase], m[stop], m["hz"])
                    issues.extend(
                        f"{phase} {reason}" for reason in data[phase]["reasons"]
                    )
        data["binding"] = m.get("binding")
        data["reserve"] = m["reserve"]
        if (
            not m.get("precision")
            or m["precision"] == "unknown"
            or not integer(m.get("context"))
            or not m["context"]
        ):
            issues.append("unverified precision or context")
        data["model_config"] = [m.get("precision"), m.get("context")]
        data["settings"] = [
            m[k]
            for k in (
                "fixture",
                "workload_hash",
                "cache",
                "model",
                "revision",
                "scene",
                "restart",
            )
        ]
        if (
            any(
                not isinstance(v, str)
                or not v.strip()
                or v.lower() == "unknown"
                for v in data["settings"][:-1]
            )
            or type(m["restart"]) is not bool
            or m["fixture"] not in ("short", "coding")
            or m["cache"] not in ("warm", "cold")
            or (m["cache"] == "cold" and not m["restart"])
        ):
            issues.append("unverified workload settings")
        with (root / "requests.jsonl").open() as log:
            data.update(requests(map(decode_record, log), start, end, issues))
        if not integer(m["reserve"]):
            issues.append("unverified reserve")
    data["issues"] = list(dict.fromkeys(issues))
    return data


def decide(rows: list[dict], metrics: dict | None = None) -> str:
    """Check one four-trial block against two idle references."""
    a, b, *trials = rows
    if len(trials) != 4:
        return "insufficient evidence — four trials required per block"
    if any(r["issues"] for r in rows):
        return "insufficient evidence — see exclusions"
    if any(r["environment"] != a["environment"] for r in rows) or any(
        (t["settings"], t["model_config"])
        != (trials[0]["settings"], trials[0]["model_config"])
        for t in trials
    ):
        return "insufficient evidence — unmatched conditions"
    if any(
        effect(x, y) != "within exploratory limits" for x, y in [(a, b), (b, a)]
    ):
        return "insufficient evidence — unstable idle"
    for t in trials:
        if "idle" in t:
            if any(
                effect(ref, t["idle"]) != "within exploratory limits"
                for ref in (a, b)
            ):
                t["issues"].append("degraded trial idle")
            for phase, window in (("measured", t), ("recovery", t["recovery"])):
                if effect(t["idle"], window) != "within exploratory limits":
                    t["issues"].append(phase + " outside trial idle limits")
        if any(effect(ref, t) != "within exploratory limits" for ref in (a, b)):
            t["issues"].append("outside exploratory desktop limits")
    if any(t["issues"] for t in trials):
        return "insufficient evidence — desktop limits exceeded"
    if any(left["end"] > right["start"] for left, right in zip(rows, rows[1:])):
        return "insufficient evidence — overlapping or unordered captures"
    order = [t["reserve"] for t in trials]
    if order[0] == order[1] or order != order[::-1]:
        return "insufficient evidence — supply one chronological ABBA or BAAB block"
    x, y, z, w = [t["aggregate"] for t in trials]
    if order[0] > order[1]:
        x, y, z, w = y, x, w, z
    delta = [y - x, z - w]
    if metrics is not None:
        metrics.update(
            delta_tokens_s=delta,
            median_tokens_s=median(delta),
            range_tokens_s=[min(delta), max(delta)],
            reserve_mib=sorted(set(order)),
        )
    detail = f"B − A paired tokens/s {delta[0]:+.2f}, {delta[1]:+.2f}. A range {min(x, w):.2f}–{max(x, w):.2f}, B range {min(y, z):.2f}–{max(y, z):.2f}."
    if delta[0] * delta[1] < 0:
        return detail + " insufficient evidence — inconsistent pairs"
    return (
        detail
        + f" Median B − A {median(delta):+.2f} tokens/s, range {min(delta):+.2f} to {max(delta):+.2f}. Results are descriptive only pending tolerance and noise calibration."
    )


def workload_group(settings: object) -> tuple[str | None, str | None]:
    """Extract fixture and cache identity from recorded settings."""
    if isinstance(settings, list) and len(settings) >= 3:
        fixture, cache = settings[0], settings[2]
        if all(isinstance(v, str) and v for v in (fixture, cache)):
            return fixture, cache
    return None, None


def blocks(rows: list[dict]) -> list[dict]:
    """Evaluate consecutive blocks using the same idle references."""
    reports = []
    for i in range(2, len(rows), 4):
        trials = rows[i : i + 4]
        report = dict(trials=[t["name"] for t in trials])
        settings = trials[0].get("settings")
        fixture, cache = workload_group(settings)
        if fixture and all(t.get("settings") == settings for t in trials):
            report.update(fixture=fixture, cache=cache)
        report["result"] = decide(rows[:2] + trials, report)
        reports.append(report)
    return reports


def terminal(root: Path) -> str:
    """Classify the final state from the trial manifest."""
    try:
        m = read(root / "trial.json")
        if m.get("abort"):
            return "aborted"
        if m.get("incomplete") or "end" not in m:
            return "incomplete"
        return "complete"
    except FileNotFoundError:
        return "incomplete"
    except (OSError, ValueError, AttributeError, TypeError):
        return "invalid"


def qualify(
    rows: list[dict], gap_limit: float, long_limit: float
) -> list[dict]:
    """Require an independent reverse block in each workload/cache group."""
    groups = {}
    for i, t in enumerate(rows[2:]):
        key = workload_group(t.get("settings"))
        if i % 4 == 0:
            block_key = key
        elif key != block_key:
            key = (None, None)
        groups.setdefault(key, []).append(t)
    if (None, None) in groups:
        return [
            dict(
                fixture="unknown",
                cache="unknown",
                trials=[r["name"] for r in rows[2:]],
                result="insufficient evidence — unassigned trial or mixed block",
            )
        ]
    results = []
    for (fixture, cache), trials in groups.items():
        item = dict(
            fixture=fixture, cache=cache, trials=[t["name"] for t in trials]
        )
        item["result"] = rank(rows[:2], trials, item, gap_limit, long_limit)
        results.append(item)
    return results


def rank(
    refs: list[dict],
    trials: list[dict],
    item: dict,
    gap_limit: float,
    long_limit: float,
) -> str:
    """Apply presentation limits before comparing paired throughput."""

    def exceeds(base: dict, run: dict) -> bool:
        return (
            run["gap_ms"]["p99"] > base["gap_ms"]["p99"] * (1 + gap_limit)
            or run["long_fraction"] - base["long_fraction"] > long_limit
        )

    if (
        len(refs) != 2
        or len(trials) != 8
        or any(r["issues"] for r in refs + trials)
    ):
        return "insufficient evidence — two complete matched blocks required"
    if any(
        r["environment"] != refs[0]["environment"] for r in refs + trials
    ) or any(
        not t.get("binding")
        or t.get("truncated") != 0
        or "idle" not in t
        or "recovery" not in t
        or any(
            t.get(k) != trials[0].get(k)
            for k in ("binding", "settings", "model_config")
        )
        for t in trials
    ):
        return "insufficient evidence — missing phases or unmatched settings"
    if exceeds(*refs) or exceeds(*refs[::-1]):
        return "insufficient evidence — unstable idle"
    order = [t["reserve"] for t in trials]
    if len(set(order)) != 2:
        return "insufficient evidence — two reserves required"
    a, b = sorted(set(order))
    if order != [a, b, b, a, b, a, a, b]:
        return "insufficient evidence — require ABBA then BAAB"
    rates = {a: [], b: []}
    exclusions = {}
    for t in trials:
        rates[t["reserve"]].append(t["aggregate"])
        if any(exceeds(ref, t["idle"]) for ref in refs):
            exclusions[t["name"]] = "degraded starting idle"
        elif exceeds(t["idle"], t["recovery"]):
            exclusions[t["name"]] = "failed recovery"
        elif any(exceeds(ref, t) for ref in [*refs, t["idle"]]):
            exclusions[t["name"]] = "desktop tolerance exceeded"
    item.update(
        exclusions=exclusions,
        reserve_mib=[a, b],
        median_tokens_s=[median(rates[r]) for r in (a, b)],
    )
    if any(
        reason != "desktop tolerance exceeded" for reason in exclusions.values()
    ):
        return "insufficient evidence — unstable starting idle or recovery"
    eligible = [
        label
        for r, label in [(a, "A"), (b, "B")]
        if all(t["name"] not in exclusions for t in trials if t["reserve"] == r)
    ]
    if not eligible:
        return "neither setting qualifies"
    if len(eligible) == 1:
        return eligible[0] + " is the sole qualifying setting"
    noise = max(rates[a]) - min(rates[a])
    delta = []
    for i in range(0, len(trials), 2):
        left, right = trials[i : i + 2]
        stock, candidate = (
            (left, right) if left["reserve"] == a else (right, left)
        )
        delta.append(candidate["aggregate"] - stock["aggregate"])
    item.update(stock_range_tokens_s=noise, delta_tokens_s=delta)
    if min(delta) < 0 < max(delta):
        return "insufficient evidence — inconsistent pairs"
    if abs(median(rates[b]) - median(rates[a])) <= noise:
        return "tie within observed stock variation"
    return (
        "B" if median(rates[b]) > median(rates[a]) else "A"
    ) + " faster under tested conditions"


def verdict(d: dict) -> str:
    """Format a workload decision for the human report."""
    lines = [f"{d['fixture']} / {d['cache']} — {d['result']}"]
    if "median_tokens_s" in d:
        lines.append(
            "Median aggregate tokens/s "
            + ", ".join(
                f"{name} ({reserve} MiB) {rate:.3f}"
                for name, reserve, rate in zip(
                    "AB", d["reserve_mib"], d["median_tokens_s"]
                )
            )
        )
    if "stock_range_tokens_s" in d:
        lines.append(
            f"Stock range {d['stock_range_tokens_s']:.3f} tokens/s across four trials."
        )
    lines.extend(
        f"{name} excluded for {why}"
        for name, why in d.get("exclusions", {}).items()
    )
    return "\n\n".join(lines)


def compare(
    roots: Sequence[Path], out: Path, tolerance: Sequence[float] | None = None
) -> None:
    """Write comparison evidence in capture order."""
    rows = []
    reference = None
    for i, root in enumerate(roots):
        try:
            r = inspect(root, i < 2)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            r = dict(name=root.name, issues=["invalid capture " + str(exc)])
        device = r.pop("_device", None)
        if reference is None:
            reference = device
        elif device and device != reference:
            r["issues"].append("different GPU device")
        r["status"] = terminal(root)
        if r["status"] == "complete" and "start" not in r:
            r["status"] = "invalid"
        if r["status"] != "complete":
            r["issues"].append(r["status"])
        rows.append(r)
    decisions = []
    reports = []
    if len(set(p.resolve() for p in roots)) != len(rows) or len(
        {r["name"] for r in rows}
    ) != len(rows):
        result = "insufficient evidence — duplicate capture"
    elif any(
        "end" in left
        and "start" in right
        and left["capture_end"] > right["capture_start"]
        for left, right in zip(rows, rows[1:])
    ):
        result = "insufficient evidence — overlapping or unordered captures"
    else:
        if tolerance is not None:
            if len(tolerance) != 2 or not all(
                type(x) in (int, float) and 0 <= x <= 1 for x in tolerance
            ):
                raise ValueError("use two fractions between zero and one")
            decisions = qualify(rows, *tolerance)
        reports = blocks(
            [dict(row, issues=row["issues"].copy()) for row in rows]
            if decisions
            else rows
        )
        result = (
            "\n\n".join(
                f"{r.get('fixture', 'unknown')} / {r.get('cache', 'unknown')} ({', '.join(r['trials'])}) — {r['result']}"
                for r in reports
            )
            or "insufficient evidence — no trials"
        )
    if decisions:
        result = (
            f"Gap tolerance {tolerance[0]:.2%}, long-gap increase {100 * tolerance[1]:.2f} percentage points.\n\n"
            + "\n\n".join(map(verdict, decisions))
            + "\n\nSeparate exploratory checks at 20% and 1 percentage point follow.\n\n"
            + result.replace(
                " Results are descriptive only pending tolerance and noise calibration.",
                "",
            )
        )
    if any(r.get("synthetic") for r in rows):
        result = "SYNTHETIC FIXTURE — no hardware evidence.\n\n" + result
    out.mkdir(mode=0o700, parents=True)
    save(
        out / "summary.json",
        dict(
            metric_version=2,
            tolerance=tolerance,
            qualification=decisions,
            result=result,
            rows=rows,
            blocks=reports,
        ),
    )
    with (out / "timeline.csv").open("w") as stream:
        writer = csv.writer(stream)
        writer.writerow(["trial", "offset_ns", "event", "id", "value"])
        for root, row in zip(roots, rows):
            timeline(root, row, writer)
    table = [
        [
            "Trial",
            "Status",
            "Fixture",
            "Cache",
            "Reserve MiB",
            "Matched/N",
            "Truncated",
            "First p50/p95 ms",
            "Decode",
            "E2E",
            "Aggregate",
            "Gaps N",
            "Gap p99 ms",
            "Long %",
            "Min MiB",
            "Pressure s",
            "Incidents",
            "Discards",
            "Failed",
            "Cutoffs",
            "Exclusions",
        ]
    ]

    def fmt(v: float | None) -> str:
        return "—" if v is None else f"{v:.3f}"

    for r in rows:
        f = r.get("first_ms", {})
        long = r.get("long_fraction")
        table.append(
            [
                r["name"],
                r["status"],
                *(r["settings"][::2][:2] if "settings" in r else ["—", "—"]),
                str(r.get("reserve") if r.get("reserve") is not None else "—"),
                f"{r['matched']}/{r['completed']}" if "matched" in r else "—",
                str(r["truncated"]) if r.get("truncated") is not None else "—",
                fmt(f.get("p50")) + "/" + fmt(f.get("p95")),
                *[fmt(r.get(k)) for k in ("decode", "e2e", "aggregate")],
                str(r.get("gap_ms", {}).get("n", "—")),
                fmt(r.get("gap_ms", {}).get("p99")),
                fmt(long * 100 if long is not None else None),
                fmt(r.get("minimum_mib")),
                fmt(r.get("pressure_s")),
                str(len(r["incidents"])) if "incidents" in r else "—",
                str(r.get("discarded", "—")),
                str(r.get("failed", "—")),
                str(r.get("cutoffs", "—")),
                ", ".join(r["issues"]) or "—",
            ]
        )
    with (out / "trials.csv").open("w") as csvfile:
        csv.writer(csvfile).writerows(table)
    table.insert(1, ["---"] * len(table[0]))
    report = (
        result
        + "\n\n"
        + "\n".join("| " + " | ".join(row) + " |" for row in table)
        + "\n\nMetric version 2. Rates in tokens/s. E2E = end-to-end generated tokens divided by elapsed time. Aggregate uses the full measured interval.\n"
    )
    (out / "report.md").write_text(report)
    print(report)


class RowWriter(Protocol):
    """Accept rows for the timeline CSV."""

    def writerow(self, row: Iterable[object], /) -> object:
        """Write one row."""
        ...


def timeline(root: Path, row: dict, writer: RowWriter) -> None:
    """Join observed events on the monotonic clock without interpolating."""
    if "first_ms" not in row:
        return
    events = []
    start, end = row["start"], row["end"]
    with (root / "frames.jsonl").open() as stream:
        for frame in map(decode_record, stream):
            if start <= frame.get("present_ns", 0) < end:
                events.append((frame["present_ns"], "present", frame["id"], ""))
    with (root / "requests.jsonl").open() as stream:
        for i, x in enumerate(map(decode_record, stream)):
            for key in ("sent", "first", "end"):
                if x["phase"] == "inference" and key in x:
                    events.append(
                        (
                            x[key],
                            "request_" + key,
                            i,
                            x.get("tokens") if key == "end" else "",
                        )
                    )
    folder = root / "telemetry"
    origin = read(folder / "manifest.json")["origin_ns"]
    for x in samples(folder / "events.jsonl", True):
        at = origin + x["t_ns"]
        if start <= at < end:
            events.append((at, "free_bytes", x["seq"], x["free_bytes"]))
    for i, incident in enumerate(row["incidents"]):
        for key, at in incident.items():
            if at is not None:
                events.append((at, "pressure_" + key, i, ""))
    for at, event, i, value in sorted(events):
        writer.writerow([root.name, at - start, event, i, value])

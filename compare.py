"""Offline comparison of manually configured trials."""

import csv
import json
from statistics import median

from capture import save
from frames import analyze, distribution, effect, frames
from report import Pressure, integer, samples


def read(path):
    return json.loads(path.read_text())


def telemetry(root, start, end, issues):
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
    pressure = Pressure(512 * 1048576)
    last = start
    free = []
    count = 0
    for x in samples(folder / "events.jsonl", True):
        count += 1
        t = m["origin_ns"] + x["t_ns"]
        if start <= t < end:
            if t - last > 300000000 or x["free_bytes"] is None:
                issues.append("telemetry gap")
            last = t
            pressure.update(t, x["free_bytes"])
            if x["free_bytes"] is not None:
                free.append(x["free_bytes"])
    if count != m["samples"] or end - last > 300000000 or not free:
        issues.append("incomplete coverage")
    duration = sum((i["end_ns"] or end) - i["start_ns"] for i in pressure.incidents)
    return dict(
        gpu=m["gpu_model"],
        driver=m["driver"],
        minimum_mib=min(free) / 1048576 if free else None,
        pressure_s=duration / 1e9,
        incidents=pressure.incidents,
    )


def requests(rows, start, end, issues):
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
            if x["phase"] not in ("warmup", "cold") or x["end"] > start or "error" in x:
                issues.append("invalid warmup or overlapping request")
            continue
        if "error" in x:
            if x["error"] == "phase cutoff":
                cutoffs += 1
            else:
                failed += 1
            continue
        a, b, c = x["sent"], x["first"], x["end"]
        if not all(map(integer, (a, b, c))) or not last <= a <= b <= c <= end or c == a:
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


def inspect(root, idle):
    m = read(root / "trial.json")
    f = analyze(root)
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
    gpu = telemetry(root, start, end, issues)
    scene = [m["hz"], m["profile"], gpu["gpu"], gpu["driver"], m.get("session")]
    if not all(scene) or "unknown" in scene or not 0 < m["hz"] < 10000:
        issues.append("unknown environment")
    data = dict(
        start=start,
        end=end,
        name=root.name,
        issues=issues,
        environment=scene,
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
                for phase, stop in (("idle", "warmup"), ("recovery", "recovery_end")):
                    with (root / "frames.jsonl").open() as stream:
                        data[phase] = frames(
                            map(json.loads, stream), m[phase], m[stop], m["hz"]
                        )
                    issues.extend(
                        f"{phase} {reason}" for reason in data[phase]["reasons"]
                    )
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
                not isinstance(v, str) or not v.strip() or v.lower() == "unknown"
                for v in data["settings"][:-1]
            )
            or type(m["restart"]) is not bool
            or m["fixture"] not in ("short", "coding")
            or m["cache"] not in ("warm", "cold")
            or (m["cache"] == "cold" and not m["restart"])
        ):
            issues.append("unverified workload settings")
        with (root / "requests.jsonl").open() as log:
            data.update(requests(map(json.loads, log), start, end, issues))
        if not integer(m["reserve"]):
            issues.append("unverified reserve")
    data["issues"] = list(dict.fromkeys(issues))
    return data


def decide(rows, metrics=None):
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
    if any(effect(x, y) != "within exploratory limits" for x, y in [(a, b), (b, a)]):
        return "insufficient evidence — unstable idle"
    for t in trials:
        if "idle" in t:
            if any(
                effect(ref, t["idle"]) != "within exploratory limits" for ref in (a, b)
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


def blocks(rows):
    reports = []
    for i in range(2, len(rows), 4):
        trials = rows[i : i + 4]
        report = dict(trials=[t["name"] for t in trials])
        settings = trials[0].get("settings")
        if settings and all(t.get("settings") == settings for t in trials):
            report.update(fixture=settings[0], cache=settings[2])
        report["result"] = decide(rows[:2] + trials, report)
        reports.append(report)
    return reports


def terminal(root):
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


def compare(roots, out):
    rows = []
    for i, root in enumerate(roots):
        try:
            r = inspect(root, i < 2)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            r = dict(name=root.name, issues=["invalid capture " + str(exc)])
        r["status"] = terminal(root)
        if r["status"] == "complete" and "start" not in r:
            r["status"] = "invalid"
        if r["status"] != "complete":
            r["issues"].append(r["status"])
        rows.append(r)
    reports = []
    if len(set(p.resolve() for p in roots)) != len(rows) or len(
        {r["name"] for r in rows}
    ) != len(rows):
        result = "insufficient evidence — duplicate capture"
    elif any(
        "end" in left and "start" in right and left["end"] > right["start"]
        for left, right in zip(rows, rows[1:])
    ):
        result = "insufficient evidence — overlapping or unordered captures"
    else:
        reports = blocks(rows)
        result = (
            "\n\n".join(
                f"{r.get('fixture', 'unknown')} / {r.get('cache', 'unknown')} ({', '.join(r['trials'])}) — {r['result']}"
                for r in reports
            )
            or "insufficient evidence — no trials"
        )
    out.mkdir(mode=0o700, parents=True)
    save(
        out / "summary.json",
        dict(metric_version=1, result=result, rows=rows, blocks=reports),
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

    def fmt(v):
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
        + "\n\nRates in tokens/s. E2E = end-to-end generated tokens divided by elapsed time. Aggregate uses the full measured interval.\n"
    )
    (out / "report.md").write_text(report)
    print(report)


def timeline(root, row, writer):
    """Join observed events on the monotonic clock without interpolating."""
    if "first_ms" not in row:
        return
    events = []
    start, end = row["start"], row["end"]
    with (root / "frames.jsonl").open() as stream:
        for frame in map(json.loads, stream):
            if start <= frame.get("present_ns", 0) < end:
                events.append((frame["present_ns"], "present", frame["id"], ""))
    with (root / "requests.jsonl").open() as stream:
        for i, x in enumerate(map(json.loads, stream)):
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

"""Offline validation and expansion of a benchmark plan."""

import json
from pathlib import Path

_FIELDS = {
    "version",
    "mode",
    "order",
    "workloads",
    "cache_group",
    "idle_s",
    "warmup_min_s",
    "warmup_timeout_s",
    "measure_s",
    "recovery_s",
    "concurrency",
    "request_timeout_s",
    "max_requests_per_trial",
    "max_output_tokens",
    "max_trace_mib_per_trial",
}
_DURATIONS = (
    "idle_s",
    "warmup_min_s",
    "warmup_timeout_s",
    "measure_s",
    "recovery_s",
    "request_timeout_s",
)


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate plan keys during JSON decoding."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate plan key")
    return result


def dry_run(path: Path) -> dict:
    """Validate and expand a plan without performing any external side effects."""
    try:
        plan = json.loads(
            Path(path).read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("plan must be readable JSON") from exc
    if not isinstance(plan, dict) or set(plan) != _FIELDS:
        raise ValueError("plan has missing or unknown fields")
    if (
        type(plan["version"]) is not int
        or plan["version"] != 1
        or plan["mode"] != "dry-run"
    ):
        raise ValueError("unsupported plan version or mode")
    if plan["cache_group"] not in ("warm", "cold"):
        raise ValueError("unsupported cache group")
    for field in _DURATIONS + (
        "concurrency",
        "max_requests_per_trial",
        "max_output_tokens",
        "max_trace_mib_per_trial",
    ):
        if (
            type(plan[field]) is not int
            or plan[field] <= 0
            or plan[field] > 86400
        ):
            raise ValueError(f"invalid bounded setting: {field}")
    if (
        plan["concurrency"] != 1
        or plan["warmup_min_s"] > plan["warmup_timeout_s"]
    ):
        raise ValueError("unsupported concurrency or warmup bounds")
    if plan["order"] not in (["A", "B", "B", "A"], ["B", "A", "A", "B"]):
        raise ValueError("order must be the golden ABBA or reverse BAAB block")
    if (
        not isinstance(plan["workloads"], list)
        or not plan["workloads"]
        or any(w not in ("short", "coding") for w in plan["workloads"])
        or len(set(plan["workloads"])) != len(plan["workloads"])
    ):
        raise ValueError("workloads must be unique short or coding fixtures")
    for field, minimum in (
        ("idle_s", 60),
        ("warmup_min_s", 30),
        ("measure_s", 120),
        ("recovery_s", 60),
    ):
        if plan[field] < minimum:
            raise ValueError(f"{field} must be at least {minimum}")
    trials = [
        {
            "id": f"{workload}-{index + 1}-{config}",
            "workload": workload,
            "configuration": config,
            "trial": index + 1,
        }
        for workload in plan["workloads"]
        for index, config in enumerate(plan["order"])
    ]
    per_trial_s = sum(
        plan[key]
        for key in ("idle_s", "warmup_min_s", "measure_s", "recovery_s")
    )
    return {
        "mode": "dry-run",
        "effective_settings": plan,
        "trials": trials,
        "estimated_wall_s": len(trials) * per_trial_s,
        "maximum_phase_wall_s": len(trials)
        * (per_trial_s + plan["warmup_timeout_s"] - plan["warmup_min_s"]),
        "requests_allowed": len(trials) * plan["max_requests_per_trial"],
        "disk_limit_mib": len(trials) * plan["max_trace_mib_per_trial"],
        "stop_conditions": [
            "request cap",
            "phase deadlines",
            "watchdog or safety limit",
            "recovery outside baseline envelope",
        ],
    }

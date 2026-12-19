"""Fixed public fixtures. Only timings and correctness leave the HTTP worker."""

import hashlib
import http.client
import json
import multiprocessing
import os
import time
from urllib.parse import urlsplit

from capture import capture, now, save

FIXTURES = {
    "short": (["Return only the decimal value of 17 times 23."], "391"),
    "coding": (
        [
            "In Python, define f(x) to return x*x+1.",
            "def f(x):\n    return x*x+1",
            "Evaluate sum(f(i) for i in range(10)). Show your work by writing the addition of the ten individual return values followed by = and their sum. No prose.",
        ],
        "1 + 2 + 5 + 10 + 17 + 26 + 37 + 50 + 65 + 82 = 295",
    ),
}


TOKEN_LIMIT = {"short": 32, "coding": 64}


def stream(response):
    parts = []
    for _ in range(4096):
        line = response.readline(16385)
        if not line or len(line) > 16384:
            raise ValueError("truncated stream")
        line = line.decode().rstrip("\r\n")
        if line.startswith("data:"):
            parts.append(line[5:].lstrip())
        if not line and parts:
            data = "\n".join(parts)
            parts = []
            if data == "[DONE]":
                return
            yield json.loads(data)
    raise ValueError("stream limit")


def request(base, model, fixture, timeout):
    url = urlsplit(base)
    if (
        url.scheme != "http"
        or url.hostname not in ("127.0.0.1", "::1", "localhost")
        or url.username
        or url.query
        or url.fragment
    ):
        raise ValueError("loopback HTTP required")
    client = http.client.HTTPConnection(
        "::1" if url.hostname == "::1" else "127.0.0.1", url.port or 80, timeout=timeout
    )
    prompts, answer = FIXTURES[fixture]
    body = json.dumps(
        dict(
            model=model,
            messages=[
                dict(role="assistant" if i % 2 else "user", content=x)
                for i, x in enumerate(prompts)
            ],
            temperature=0,
            max_tokens=TOKEN_LIMIT[fixture],
            stream=True,
            stream_options={"include_usage": True},
            chat_template_kwargs={"enable_thinking": False},
        )
    )
    headers = {"Content-Type": "application/json"}
    if key := os.getenv("GPUCHECK_KEY"):
        headers["Authorization"] = "Bearer " + key
    sent = now()
    first = tokens = decode = None
    output = ""
    truncated = False
    try:
        client.request(
            "POST", url.path.rstrip("/") + "/chat/completions", body, headers
        )
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("HTTP failure")
        for event in stream(response):
            if "error" in event:
                raise ValueError("server error")
            usage = event.get("usage") or {}
            count = usage.get("completion_tokens")
            if type(count) is int and count > 0:
                tokens = count
            speed = (event.get("timings") or {}).get("predicted_per_second")
            if type(speed) in (int, float) and 0 < speed < 1e9:
                decode = speed
            for choice in event.get("choices", []):
                truncated |= choice.get("finish_reason") == "length"
                content = choice.get("delta", {}).get("content")
                if content:
                    if first is None:
                        first = now()
                    output += content
                    if len(output) > 65536:
                        raise ValueError("response limit")
        if first is None:
            raise ValueError("empty response")
        return dict(
            sent=sent,
            first=first,
            end=now(),
            tokens=tokens,
            decode=decode,
            correct=not truncated and output.strip() == answer,
            truncated=truncated,
        )
    finally:
        client.close()


def worker(pipe, model, fixture):
    try:
        pipe.send(request(os.environ["GPUCHECK_URL"], model, fixture, 10))
    except Exception as exc:
        pipe.send(dict(error=type(exc).__name__, end=now()))


def rows(file):
    while True:
        pos = file.tell()
        line = file.readline()
        if not line.endswith(b"\n"):
            file.seek(pos)
            return
        yield json.loads(line)


class Watchdog:
    def __init__(self, check_graphics=lambda: None):
        self.check_graphics = check_graphics
        self.last_frame = self.last_sample = self.low = None

    def check(self):
        self.check_graphics()
        for x in rows(self.frames):
            if x.get("present_ns"):
                self.last_frame = x["present_ns"]
        for x in rows(self.events):
            self.last_sample = self.origin + x["t_ns"]
            if x["free_bytes"] is None:
                raise RuntimeError("GPU unavailable")
            if x["free_bytes"] < 512 * 1048576:
                if self.low is None:
                    self.low = self.last_sample
                if self.last_sample - self.low >= 10**9:
                    raise RuntimeError("sustained pressure")
            else:
                self.low = None
        t = now()
        if self.last_frame is None or t - self.last_frame > 500000000:
            raise RuntimeError("probe stalled")
        if self.last_sample is None or t - self.last_sample > 300000000:
            raise RuntimeError("telemetry stalled")


def supervised(w, a, deadline):
    ctx = multiprocessing.get_context("spawn")
    recv, send = ctx.Pipe(False)
    proc = ctx.Process(target=worker, args=(send, a.model, a.fixture))
    launched = now()
    proc.start()
    send.close()
    try:
        while not recv.poll(0.05):
            w.check()
            if now() - launched > 15e9:
                raise RuntimeError("request timeout")
            if now() >= deadline:
                raise RuntimeError("phase cutoff")
        result = recv.recv()
    except (RuntimeError, EOFError) as exc:
        result = dict(error=str(exc) or "worker exited", end=now())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = dict(error="monitor " + type(exc).__name__, end=now())
    finally:
        recv.close()
        if proc.is_alive():
            proc.kill()
        proc.join()
    if "error" not in result and result["end"] > deadline:
        result = dict(error="phase cutoff", end=result["end"])
    return dict(launched=launched, **result)


def run(a):
    if a.seconds < 120:
        raise ValueError("use at least 120 seconds")
    if not os.getenv("GPUCHECK_URL"):
        raise ValueError("set GPUCHECK_URL")
    if a.cache == "cold" and not a.restart:
        raise ValueError("cold first request requires an operator-confirmed restart")
    with capture(a.root, a.build, a.seconds + 45, a.hz) as (m, check_graphics):
        m.update(
            model=a.model,
            fixture=a.fixture,
            cache=a.cache,
            reserve=a.reserve,
            precision=a.precision,
            context=a.context,
            revision=a.revision,
            scene=a.scene,
            restart=a.restart,
            workload_hash=hashlib.sha256(
                json.dumps((FIXTURES[a.fixture], TOKEN_LIMIT[a.fixture])).encode()
            ).hexdigest(),
        )
        w = Watchdog(check_graphics)
        time.sleep(1)
        folder = a.root / "telemetry"
        w.origin = json.loads((folder / "manifest.json").read_text())["origin_ns"]
        with (
            (folder / "events.jsonl").open("rb") as w.events,
            (a.root / "frames.jsonl").open("rb") as w.frames,
            (a.root / "requests.jsonl").open("w") as log,
        ):
            try:
                w.check()
                m["warmup"] = now()
                save(a.root / "trial.json", m)
                cold = a.cache == "cold"
                for phase, duration in [("warmup", 30), ("inference", a.seconds)]:
                    start = now()
                    deadline = start + duration * 10**9
                    if phase == "inference":
                        m.update(phase_start=start, phase_end=deadline)
                        save(a.root / "trial.json", m)
                    while now() < deadline:
                        w.check()
                        if w.low is not None:
                            time.sleep(0.05)
                            continue
                        result = supervised(w, a, deadline)
                        label = "cold" if cold else phase
                        cold = False
                        print(
                            json.dumps(dict(phase=label, **result)),
                            file=log,
                            flush=True,
                        )
                        if result.get("error") == "phase cutoff":
                            break
                        if "error" in result:
                            raise RuntimeError(result["error"])
                        if deadline - now() < 2e9:
                            while now() < deadline:
                                w.check()
                                time.sleep(0.05)
                            break
                m["recovery"] = now()
            except RuntimeError as exc:
                m["abort"] = str(exc)
                raise
            finally:
                save(a.root / "trial.json", m)

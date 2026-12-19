"""Fixed public fixtures. Only timings and correctness leave the HTTP worker."""

import hashlib
import http.client
import json
import multiprocessing
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from capture import capture, check_display, now, save
from plan import unique_object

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


def endpoint(base):
    url = urlsplit(base)
    if (
        url.scheme != "http"
        or url.hostname not in ("127.0.0.1", "::1", "localhost")
        or url.username is not None
        or url.port == 0
        or url.query
        or url.fragment
    ):
        raise ValueError("loopback HTTP required")
    return url


class DispatchConnection(http.client.HTTPConnection):
    """Recheck the lease for each write, including the request body."""

    def __init__(self, *args, lease, **kwargs):
        super().__init__(*args, **kwargs)
        self.lease = lease
        self.auto_open = False

    def send(self, data):
        if now() >= self.lease:
            raise RuntimeError("expired lease")
        super().send(data)


def request(base, model, fixture, timeout, lease=None):
    url = endpoint(base)
    host = "::1" if url.hostname == "::1" else "127.0.0.1"
    port = url.port or 80
    client = (
        http.client.HTTPConnection(host, port, timeout=timeout)
        if lease is None
        else DispatchConnection(host, port, timeout=timeout, lease=lease)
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
    finished = truncated = False
    try:
        if lease is not None:
            client.connect()
            sent = now()
            if sent >= lease:
                raise RuntimeError("expired lease")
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
                reason = choice.get("finish_reason")
                if finished:
                    raise ValueError("choice after finish")
                if reason is not None:
                    if reason not in ("stop", "length"):
                        raise ValueError("unexpected finish reason")
                    finished = True
                    truncated = reason == "length"
                content = choice.get("delta", {}).get("content")
                if content:
                    if first is None:
                        first = now()
                    output += content
                    if len(output) > 65536:
                        raise ValueError("response limit")
        if not finished:
            raise ValueError("missing finish reason")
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
        pipe.send("ready")
        lease = pipe.recv() if pipe.poll(1) else 0
        if lease <= now():
            raise RuntimeError("expired lease")
        pipe.send(request(os.environ["GPUCHECK_URL"], model, fixture, 10, lease))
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


def limits():
    keys = ("MIN_FREE_MIB", "PRESSURE_MS", "HEARTBEAT_MS", "SILENCE_MS")
    values = tuple(int(os.getenv("GPUCHECK_" + k, "0")) for k in keys)
    if min(values) <= 0:
        raise ValueError("positive GPUCHECK limits required: " + ", ".join(keys))
    return values


def lease_path(root):
    return root.with_name("." + root.name + ".lease")


def binding(root):
    return hashlib.sha256(
        Path("/proc/sys/kernel/random/boot_id").read_bytes()
        + os.fsencode(root.resolve())
    ).hexdigest()


def renew(root, usage, issued):
    """One heartbeat per lead action. Never renew from a timer."""
    path = lease_path(root)
    if len(usage) != 2 or any(type(x) is not int or not 0 <= x < 100 for x in usage):
        path.unlink(missing_ok=True)
        raise RuntimeError("quota exhausted or unknown")
    with tempfile.NamedTemporaryFile(mode="w", dir=root.parent, delete=False) as stream:
        json.dump(dict(binding=binding(root), issued=issued), stream)
    os.replace(stream.name, path)


def lead_deadline(root, age_ms):
    try:
        lease = json.loads(lease_path(root).read_text())
        issued = lease["issued"]
        if (
            lease["binding"] == binding(root)
            and type(issued) is int
            and 0 < age_ms <= 60000
            and 0 <= now() - issued < age_ms * 10**6
        ):
            return issued + age_ms * 10**6
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise RuntimeError("missing or expired lead heartbeat")


class Watchdog:
    def __init__(self, check_graphics=lambda: None, policy=(512, 1000, 300, 500)):
        self.minimum, self.pressure, self.heartbeat, self.silence = policy
        self.check_graphics = check_graphics
        self.lead = None
        self.expires = 2**63 - 1
        self.last_frame = self.last_sample = self.low = None

    def check(self):
        self.check_graphics()
        if self.lead:
            self.expires = lead_deadline(*self.lead)
        for x in rows(self.frames):
            if x.get("present_ns"):
                self.last_frame = x["present_ns"]
        for x in rows(self.events):
            self.last_sample = self.origin + x["t_ns"]
            if x["free_bytes"] is None:
                raise RuntimeError("GPU unavailable")
            if x["free_bytes"] < self.minimum * 1048576:
                if self.low is None:
                    self.low = self.last_sample
                if self.last_sample - self.low >= self.pressure * 10**6:
                    raise RuntimeError("sustained pressure")
            else:
                self.low = None
        t = now()
        if self.last_frame is None or t - self.last_frame > self.silence * 10**6:
            raise RuntimeError("probe stalled")
        if self.last_sample is None or t - self.last_sample > self.heartbeat * 10**6:
            raise RuntimeError("telemetry stalled")


def supervised(w, a, deadline):
    try:
        w.check()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return dict(error="monitor " + type(exc).__name__, end=now())
    ctx = multiprocessing.get_context("spawn")
    recv, send = ctx.Pipe()
    proc = ctx.Process(target=worker, args=(send, a.model, a.fixture))
    launched = now()
    proc.start()
    send.close()
    try:
        if not recv.poll(1) or recv.recv() != "ready":
            raise RuntimeError("worker startup failed")
        w.check()
        if w.low is not None or now() >= deadline:
            raise RuntimeError("dispatch denied")
        recv.send(
            min(
                deadline,
                w.expires,
                w.last_sample + w.heartbeat * 10**6,
                w.last_frame + w.silence * 10**6,
            )
        )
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
    if "error" in result:
        result["server_cancellation"] = "unconfirmed"
    return dict(launched=launched, **result)


def observe(watchdog, until):
    while True:
        watchdog.check()
        remaining = until - now()
        if remaining <= 0:
            return
        time.sleep(min(0.05, remaining / 1e9))


def verify_model(url, model):
    client = http.client.HTTPConnection(
        "::1" if url.hostname == "::1" else "127.0.0.1", url.port or 80, timeout=3
    )
    try:
        headers = {}
        if key := os.getenv("GPUCHECK_KEY"):
            headers["Authorization"] = "Bearer " + key
        client.request("GET", url.path.rstrip("/") + "/models", headers=headers)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("model discovery failed")
        raw = response.read(1048577)
        if len(raw) > 1048576 or not any(
            x["id"] == model for x in json.loads(raw)["data"]
        ):
            raise ValueError("requested model unavailable")
    finally:
        client.close()


def snapshot(a):
    """Hash all operator-verified controls except the tested reserve."""
    if not a.settings:
        return None
    data = json.loads(a.settings.read_text(), object_pairs_hook=unique_object)
    if (
        not isinstance(data, dict)
        or data.get("isolated") is not True
        or not isinstance(data.get("controls"), dict)
        or not data["controls"]
    ):
        raise ValueError("verify isolation and effective controls")
    for key in ("model", "revision", "context", "precision", "reserve", "scene"):
        value = getattr(a, key)
        if (
            value is None
            or type(data.get(key)) is not type(value)
            or data[key] != value
        ):
            raise ValueError("unmatched setting " + key)
    del data["reserve"]
    return hashlib.sha256(
        json.dumps(
            [data, os.environ["GPUCHECK_URL"], limits(), a.seconds],
            sort_keys=True,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def run(a):
    policy = limits()
    if a.seconds < 120:
        raise ValueError("use at least 120 seconds")
    if not os.getenv("GPUCHECK_URL"):
        raise ValueError("set GPUCHECK_URL")
    url = endpoint(os.environ["GPUCHECK_URL"])
    binding_hash = snapshot(a)
    if a.lead_ms is not None:
        lead_deadline(a.root, a.lead_ms)
    if a.cache == "cold" and not a.restart:
        raise ValueError("cold first request requires an operator-confirmed restart")
    check_display()
    verify_model(url, a.model)
    with capture(a.root, a.build, a.seconds + 155, a.hz) as (m, check_graphics):
        m.update(
            binding=binding_hash,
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
        m["limits_mib_ms"] = policy
        w = Watchdog(check_graphics, policy)
        if a.lead_ms is not None:
            w.lead = (a.root, a.lead_ms)
            m["lead_ms"] = a.lead_ms
        time.sleep(1)
        folder = a.root / "telemetry"
        w.origin = json.loads((folder / "manifest.json").read_text())["origin_ns"]
        with (
            (folder / "events.jsonl").open("rb") as w.events,
            (a.root / "frames.jsonl").open("rb") as w.frames,
            (a.root / "requests.jsonl").open("w") as log,
        ):
            try:
                m["idle"] = now()
                save(a.root / "trial.json", m)
                observe(w, m["idle"] + 60 * 10**9)
                m["warmup"] = now()
                save(a.root / "trial.json", m)
                dispatched = 0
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
                        if dispatched >= 120:
                            raise RuntimeError("request cap reached before phase end")
                        dispatched += 1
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
                save(a.root / "trial.json", m)
                observe(w, m["recovery"] + 60 * 10**9)
                m["recovery_end"] = now()
                if snapshot(a) != binding_hash:
                    raise RuntimeError("settings changed during trial")
            except KeyboardInterrupt:
                m["abort"] = "interrupted"
                m["server_cancellation"] = "unconfirmed"
                raise
            except RuntimeError as exc:
                m["abort"] = str(exc)
                raise
            finally:
                save(a.root / "trial.json", m)

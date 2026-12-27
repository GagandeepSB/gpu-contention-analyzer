import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from gpucheck.compare import requests
from gpucheck.graphics import graphics
from gpucheck.guard import Watchdog
from gpucheck.workload import (
    endpoint,
    now,
    request,
    supervised,
    verify_model,
)


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/models" else 404)
        self.end_headers()
        self.wfile.write(b'{"data":[{"id":"coding"}]}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        mode = body["model"]
        self.server.body = body
        if mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
            return
        self.send_response(500 if mode == "error" else 200)
        self.end_headers()
        if mode == "timeout":
            time.sleep(0.3)
            return
        if mode == "error":
            return
        parts = ["", "39", "1"]
        if mode == "coding":
            terms = [i * i + 1 for i in range(10)]
            parts = [" + ".join(map(str, terms)), " = ", str(sum(terms))]
        elif mode == "wrong":
            parts = ["285"]
        for text in parts:
            event = {"choices": [{"delta": {"content": text}}]}
            if mode == "utf8":
                event["note"] = "café"
            data = json.dumps(event, ensure_ascii=mode != "utf8")
            if mode == "multiline":
                split = data.index(":", data.index("choices")) + 1
                self.wfile.write(("data: " + data[:split] + "\r\n").encode())
                self.wfile.write(
                    ("data: " + data[split:] + "\r\n\r\n").encode()
                )
            elif mode == "array":
                self.wfile.write(b"data: []\n\n")
                return
            elif mode == "duplicate":
                self.wfile.write(b'data: {"usage":{"count":1,"count":2}}\n\n')
                return
            elif mode == "malformed":
                self.wfile.write(b"data: {bad json}\n\n")
                return
            elif mode == "utf8" and text == "":
                wire = ("data: " + data + "\r\n\r\n").encode()
                split = wire.index("é".encode()) + 1
                self.wfile.write(wire[:split])
                self.wfile.write(wire[split:])
            else:
                self.wfile.write(b"da")
                self.wfile.write(("ta: " + data + "\r\n\r\n").encode())
        if mode == "length":
            self.wfile.write(
                b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
            )
        elif mode != "unfinished":
            self.wfile.write(
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            )
        if mode == "usage":
            self.wfile.write(
                b'data: {"choices":[],"usage":{"completion_tokens":7}}\n\n'
            )
        if mode != "broken":
            self.wfile.write(b"data: [DONE]\n\n")


class Client(unittest.TestCase):
    def test_stream(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Mock) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = "http://127.0.0.1:" + str(server.server_port)
                verify_model(endpoint(url), "coding")
                with self.assertRaises(ValueError):
                    verify_model(endpoint(url), "other")
                with patch.dict("os.environ", GPUCHECK_URL=url):
                    args = SimpleNamespace(model="timeout", fixture="short")
                    w = Watchdog()
                    w.frames = io.BytesIO(b"bad\n")
                    self.assertEqual(
                        supervised(w, args, now() + 2_000_000_000)["error"],
                        "monitor JSONDecodeError",
                    )
                self.assertTrue(request(url, "coding", "coding", 2)["correct"])
                self.assertEqual(server.body["max_tokens"], 128)
                self.assertEqual(
                    [m["role"] for m in server.body["messages"]],
                    ["user", "assistant", "user"],
                )
                for mode in ("utf8", "multiline"):
                    self.assertTrue(request(url, mode, "short", 2)["correct"])
                self.assertFalse(request(url, "wrong", "coding", 2)["correct"])
                clipped = request(url, "length", "short", 2)
                self.assertTrue(clipped["truncated"])
                self.assertFalse(clipped["correct"])
                r = request(url, "usage", "short", 2)
                self.assertTrue(r["correct"])
                self.assertEqual(r["tokens"], 7)
                self.assertLessEqual(r["sent"], r["first"])
                self.assertIsNone(request(url, "none", "short", 2)["tokens"])
                for mode, reason in (
                    ("array", "expected JSON object"),
                    ("duplicate", "duplicate JSON field"),
                ):
                    with self.assertRaisesRegex(ValueError, reason):
                        request(url, mode, "short", 2)
                for mode in ("broken", "error", "unfinished"):
                    self.assertRaises(
                        ValueError, request, url, mode, "short", 2
                    )
                self.assertRaises(
                    ValueError, request, url, "malformed", "short", 2
                )
                self.assertRaises(
                    ValueError, request, url, "redirect", "short", 2
                )
                self.assertRaises(
                    TimeoutError, request, url, "timeout", "short", 0.05
                )
            finally:
                server.shutdown()
                thread.join()
        self.assertRaises(
            ValueError, request, "https://example.com", "test", "short", 2
        )

    def test_request_timing_metrics(self):
        start = 100_000_000
        clock = start

        def events(response):
            nonlocal clock
            clock = 110_000_000
            yield {"choices": [{"delta": {"role": "assistant"}}]}
            clock = 350_000_000
            yield {"choices": [{"delta": {"content": "391"}}]}
            clock = 1_100_000_000
            yield {"choices": [{"finish_reason": "stop"}]}
            yield {"usage": {"completion_tokens": 20}}

        with (
            patch("gpucheck.workload.now", side_effect=lambda: clock),
            patch("gpucheck.workload.stream", events),
            patch("gpucheck.workload.http.client.HTTPConnection") as connection,
        ):
            connection.return_value.getresponse.return_value.status = 200
            row = request("http://127.0.0.1", "mock", "short", 2)
        row["phase"] = "inference"
        issues = []
        warmup = dict(phase="warmup", end=90_000_000)
        result = requests([warmup, row], start, 1_100_000_000, issues)
        self.assertEqual(result["first_ms"]["p50"], 250)
        self.assertEqual(result["e2e"], 20)
        self.assertEqual(issues, [])

    def test_graphics(self):
        meta = {}
        with patch(
            "gpucheck.graphics.subprocess.Popen", side_effect=FileNotFoundError
        ):
            with graphics(meta) as check:
                check()
        self.assertEqual(meta["graphics"], "unavailable")
        with (
            patch("gpucheck.graphics.subprocess.Popen") as popen,
            patch(
                "gpucheck.graphics.select.select", return_value=([1], [], [])
            ),
        ):
            proc = popen.return_value
            proc.poll.return_value = None
            proc.stdout = io.BytesIO(b"fault")
            with (
                self.assertRaisesRegex(RuntimeError, "graphics fault"),
                graphics(meta) as check,
            ):
                Watchdog(check).check()
            self.assertEqual(meta["graphics"], "fault")
            proc.wait.assert_called_once()

    def test_watchdog(self):
        w = Watchdog()
        w.origin = now() - 10**9
        w.frames = io.BytesIO()
        w.events = io.BytesIO(
            b"".join(
                (
                    json.dumps(dict(t_ns=i * 100000000, free_bytes=1)) + "\n"
                ).encode()
                for i in range(11)
            )
        )
        with self.assertRaisesRegex(RuntimeError, "pressure"):
            w.check()
        with self.assertRaisesRegex(RuntimeError, "probe"):
            w.check()


if __name__ == "__main__":
    unittest.main()

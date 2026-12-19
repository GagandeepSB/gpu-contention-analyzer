import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from graphics import graphics
from workload import Watchdog, now, request, supervised


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        mode = body["model"]
        self.server.body = body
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
            data = json.dumps({"choices": [{"delta": {"content": text}}]})
            self.wfile.write(b"da")
            self.wfile.write(("ta: " + data + "\r\n\r\n").encode())
        if mode == "length":
            self.wfile.write(
                b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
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
                with patch.dict("os.environ", GPUCHECK_URL=url):
                    args = SimpleNamespace(model="timeout", fixture="short")
                    w = Watchdog()
                    w.frames = io.BytesIO(b"bad\n")
                    self.assertEqual(
                        supervised(w, args, now() + 2_000_000_000)["error"],
                        "monitor JSONDecodeError",
                    )
                self.assertTrue(request(url, "coding", "coding", 2)["correct"])
                self.assertEqual(server.body["max_tokens"], 64)
                self.assertEqual(
                    [m["role"] for m in server.body["messages"]],
                    ["user", "assistant", "user"],
                )
                self.assertFalse(request(url, "wrong", "coding", 2)["correct"])
                clipped = request(url, "length", "short", 2)
                self.assertTrue(clipped["truncated"])
                self.assertFalse(clipped["correct"])
                r = request(url, "usage", "short", 2)
                self.assertTrue(r["correct"])
                self.assertEqual(r["tokens"], 7)
                self.assertLessEqual(r["sent"], r["first"])
                self.assertIsNone(request(url, "none", "short", 2)["tokens"])
                for mode in ("broken", "error"):
                    self.assertRaises(ValueError, request, url, mode, "short", 2)
                self.assertRaises(TimeoutError, request, url, "timeout", "short", 0.05)
            finally:
                server.shutdown()
                thread.join()
        self.assertRaises(
            ValueError, request, "https://example.com", "test", "short", 2
        )

    def test_graphics(self):
        meta = {}
        with patch("graphics.subprocess.Popen", side_effect=FileNotFoundError):
            with graphics(meta) as check:
                check()
        self.assertEqual(meta["graphics"], "unavailable")
        with (
            patch("graphics.subprocess.Popen") as popen,
            patch("graphics.select.select", return_value=([1], [], [])),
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
                (json.dumps(dict(t_ns=i * 100000000, free_bytes=1)) + "\n").encode()
                for i in range(11)
            )
        )
        with self.assertRaisesRegex(RuntimeError, "pressure"):
            w.check()
        with self.assertRaisesRegex(RuntimeError, "probe"):
            w.check()


if __name__ == "__main__":
    unittest.main()

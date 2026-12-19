import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from workload import Watchdog, now, request, supervised


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        mode = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        self.send_response(500 if mode == "error" else 200)
        self.end_headers()
        if mode == "timeout":
            time.sleep(0.3)
            return
        if mode == "error":
            return
        for text in ["", "39", "1"]:
            data = json.dumps({"choices": [{"delta": {"content": text}}]})
            self.wfile.write(b"da")
            self.wfile.write(("ta: " + data + "\r\n\r\n").encode())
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

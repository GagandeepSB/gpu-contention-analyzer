import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from workload import Watchdog, limits, now, request, supervised


class Guard(unittest.TestCase):
    def test_expired_after_connect(self):
        with (
            patch("workload.http.client.HTTPConnection") as client,
            patch("workload.now", side_effect=[1, 3]),
        ):
            with self.assertRaisesRegex(RuntimeError, "expired lease"):
                request("http://localhost", "mock", "short", 1, lease=2)
            client.return_value.request.assert_not_called()
            client.return_value.close.assert_called_once()

    def test_limits(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                limits()
            for key in ("MIN_FREE_MIB", "PRESSURE_MS", "HEARTBEAT_MS", "SILENCE_MS"):
                os.environ["GPUCHECK_" + key] = "100"
            self.assertEqual(limits(), (100, 100, 100, 100))
            os.environ["GPUCHECK_PRESSURE_MS"] = "0"
            with self.assertRaises(ValueError):
                limits()

    def test_no_launch_after_trip(self):
        for reason in (
            "recorder exited",
            "probe stalled",
            "graphics unavailable",
            "disk full",
        ):

            def trip(reason=reason):
                raise RuntimeError(reason)

            with patch("workload.multiprocessing.get_context") as ctx:
                with self.assertRaisesRegex(RuntimeError, reason):
                    supervised(Watchdog(trip), SimpleNamespace(), now() + 10**9)
                ctx.assert_not_called()

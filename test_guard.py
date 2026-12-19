import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from workload import Watchdog, limits, now, observe, request, supervised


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

    def test_observe(self):
        watchdog = Mock()
        with (
            patch("workload.now", side_effect=[0, 50_000_000, 100_000_000]),
            patch("workload.time.sleep") as sleep,
        ):
            observe(watchdog, 100_000_000)
        self.assertEqual(watchdog.check.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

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

    def test_cleanup_after_dispatch(self):
        for failure in (
            KeyboardInterrupt(),
            RuntimeError("probe stalled"),
            OSError("disk full"),
            RuntimeError("recorder exited"),
        ):
            with (
                self.subTest(failure=failure),
                patch("workload.multiprocessing.get_context") as context,
            ):
                recv, send = Mock(), Mock()
                recv.poll.side_effect = [True, False]
                recv.recv.return_value = "ready"
                ctx = context.return_value
                ctx.Pipe.return_value = recv, send
                proc = ctx.Process.return_value
                watchdog = Watchdog()
                watchdog.last_frame = watchdog.last_sample = now()
                watchdog.check = Mock(side_effect=[None, None, failure])
                args = SimpleNamespace(model="m", fixture="short")
                if isinstance(failure, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        supervised(watchdog, args, now() + 10**9)
                else:
                    result = supervised(watchdog, args, now() + 10**9)
                    self.assertEqual(result["server_cancellation"], "unconfirmed")
                    self.assertEqual(
                        result["error"],
                        "monitor OSError"
                        if isinstance(failure, OSError)
                        else str(failure),
                    )
                recv.send.assert_called_once()
                recv.close.assert_called_once()
                send.close.assert_called_once()
                proc.kill.assert_called_once()
                proc.join.assert_called_once()

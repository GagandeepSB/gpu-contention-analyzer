import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gpucheck.guard import Watchdog
from gpucheck.workload import (
    limits,
    now,
    observe,
    request,
    supervised,
)


class Guard(unittest.TestCase):
    def monitor(self):
        guard = Watchdog(policy=(1, 10, 100, 100), hz=60)
        guard.origin = 100
        guard.frames = io.BytesIO(
            b'{"output":8,"refresh_ns":16666667,"present_ns":200,"received_ns":200}\n'
        )
        guard.events = io.BytesIO(b'{"t_ns":100,"free_bytes":1}\n')
        return guard

    @patch("gpucheck.guard.now", return_value=200)
    def test_invalid_observations(self, _clock):
        for stream, data in (
            (
                "frames",
                b'{"present_ns":201,"received_ns":200}\n{"output":8,"refresh_ns":16666667,"present_ns":200,"received_ns":200}\n',
            ),
            ("frames", b'{"present_ns":true,"received_ns":200}\n'),
            ("frames", b"x" * 65537),
            ("events", b'{"t_ns":100,"free_bytes":0,"free_bytes":1}\n'),
            ("events", b'{"t_ns":101,"free_bytes":1}\n'),
            ("events", b'{"t_ns":100,"free_bytes":-1}\n'),
            ("events", b'{"t_ns":100,"free_bytes":true}\n'),
            (
                "events",
                b'{"t_ns":90,"free_bytes":1}\n{"t_ns":89,"free_bytes":1}\n',
            ),
        ):
            with self.subTest(stream=stream, data=data[:60]):
                guard = self.monitor()
                setattr(guard, stream, io.BytesIO(data))
                with self.assertRaises(RuntimeError):
                    guard.check()

    @patch("gpucheck.guard.now", return_value=200)
    def test_feedback_order_and_discards(self, _clock):
        guard = self.monitor()
        guard.frames = io.BytesIO(
            b'{"commit_ns":100}\n'
            b'{"output":8,"refresh_ns":16666667,"present_ns":150,"received_ns":160}\n'
            b'{"present_ns":0,"received_ns":200}\n'
        )
        guard.check()
        self.assertEqual(guard.last_frame, 150)
        guard.frames = io.BytesIO(b'{"present_ns":160,"received_ns":170}\n')
        with self.assertRaisesRegex(RuntimeError, "presentation"):
            guard.check()

    @patch("gpucheck.guard.now", return_value=201)
    def test_output_and_refresh_across_polls(self, _clock):
        for output, period, reason in (
            (9, 16666667, "output"),
            (0, 16666667, "output"),
            (True, 16666667, "output"),
            (8, 0, "refresh"),
            (8, 8333333, "refresh"),
            (8, None, "refresh"),
        ):
            with self.subTest(output=output, period=period):
                guard = self.monitor()
                guard.check()
                row = dict(
                    output=output,
                    refresh_ns=period,
                    present_ns=201,
                    received_ns=201,
                )
                guard.frames = io.BytesIO(json.dumps(row).encode() + b"\n")
                with self.assertRaisesRegex(RuntimeError, reason):
                    guard.check()

    @patch("gpucheck.guard.now", return_value=200)
    def test_unknown_refresh_allows_timing_only(self, _clock):
        guard = self.monitor()
        guard.hz = 0
        guard.frames = io.BytesIO(
            b'{"output":8,"refresh_ns":0,"present_ns":150,"received_ns":160}\n'
        )
        guard.check()
        self.assertEqual(guard.last_frame, 150)

    def test_pressure_bounds_lease_even_without_new_samples(self):
        guard = self.monitor()
        with patch("gpucheck.guard.now", return_value=200):
            guard.check()
        self.assertEqual(guard.expires, 10_000_200)
        with patch("gpucheck.guard.now", return_value=guard.expires):
            with self.assertRaisesRegex(RuntimeError, "pressure"):
                guard.check()

    def test_expired_after_connect(self):
        with (
            patch("gpucheck.workload.DispatchConnection") as client,
            patch("gpucheck.workload.now", side_effect=[1, 3]),
        ):
            with self.assertRaisesRegex(RuntimeError, "expired lease"):
                request("http://localhost", "mock", "short", 1, lease=2)
            client.return_value.request.assert_not_called()
            client.return_value.close.assert_called_once()

    def test_lease_expires_between_headers_and_body(self):
        from gpucheck.workload import DispatchConnection

        client = DispatchConnection("localhost", lease=2)
        client.sock = Mock()
        with patch("gpucheck.workload.now", side_effect=[1, 2]):
            with self.assertRaisesRegex(RuntimeError, "expired lease"):
                client.request("POST", "/", b"payload")
        client.sock.sendall.assert_called_once()
        self.assertNotIn(b"payload", client.sock.sendall.call_args.args[0])

    def test_observe(self):
        watchdog = Mock()
        with (
            patch(
                "gpucheck.workload.now",
                side_effect=[0, 50_000_000, 100_000_000],
            ),
            patch("gpucheck.workload.time.sleep") as sleep,
        ):
            observe(watchdog, 100_000_000)
        self.assertEqual(watchdog.check.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_limits(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                limits()
            for key in (
                "MIN_FREE_MIB",
                "PRESSURE_MS",
                "HEARTBEAT_MS",
                "SILENCE_MS",
            ):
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

            with patch("gpucheck.workload.multiprocessing.get_context") as ctx:
                with self.assertRaisesRegex(RuntimeError, reason):
                    supervised(Watchdog(trip), SimpleNamespace(), now() + 10**9)
                ctx.assert_not_called()

    def test_cleanup_after_dispatch(self):
        for failure in (
            KeyboardInterrupt(),
            RuntimeError("probe stalled"),
            OSError("disk full"),
            RuntimeError("recorder exited"),
            RuntimeError("missing or expired lead heartbeat"),
        ):
            with (
                self.subTest(failure=failure),
                patch(
                    "gpucheck.workload.multiprocessing.get_context"
                ) as context,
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
                    self.assertEqual(
                        result["server_cancellation"], "unconfirmed"
                    )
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


class LeadLease(unittest.TestCase):
    def test_bound_to_trial_time_and_both_windows(self):
        import tempfile
        from pathlib import Path

        from gpucheck.guard import lead_deadline, renew

        with (
            tempfile.TemporaryDirectory() as d,
            patch("gpucheck.guard.now", return_value=100) as clock,
        ):
            root = Path(d) / "run"
            with self.assertRaises(RuntimeError):
                lead_deadline(root, 10)
            renew(root, [22, 88], 100)
            self.assertEqual(lead_deadline(root, 10), 10000100)
            with self.assertRaises(RuntimeError):
                lead_deadline(root.with_name("another"), 10)
            for t in [99, 10000100]:
                clock.return_value = t
                with self.assertRaises(RuntimeError):
                    lead_deadline(root, 10)
            clock.return_value = 100
            for usage in [
                [100, 2],
                [22, 100],
                [True, 0],
                [-1, 0],
                [],
                [0, 0, 0],
            ]:
                with self.assertRaises(RuntimeError):
                    renew(root, usage, 100)
                with self.assertRaises(RuntimeError):
                    lead_deadline(root, 10)

    def test_settings_snapshot(self):
        import json
        import tempfile
        from pathlib import Path

        from gpucheck.workload import snapshot

        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, GPUCHECK_URL="http://localhost"),
            patch("gpucheck.workload.limits", return_value=(1, 2, 3, 4)),
        ):
            with self.assertRaisesRegex(ValueError, "isolated"):
                snapshot(SimpleNamespace(settings=None))
            path = Path(d) / "settings"
            fields = dict(
                model="test",
                revision="1",
                scene="desktop",
                precision="q4",
                context=4096,
                reserve=400,
            )
            args = SimpleNamespace(**fields, settings=path, seconds=120)

            def write(reserve, threads):
                data = dict(
                    fields,
                    isolated=True,
                    controls={"threads": threads},
                    reserve=reserve,
                )
                path.write_text(json.dumps(data))

            write(400, 4)
            original = snapshot(args)
            write(600, 4)
            with self.assertRaises(ValueError):
                snapshot(args)
            args.reserve = 600
            self.assertEqual(original, snapshot(args))
            write(600, 5)
            self.assertNotEqual(original, snapshot(args))


class PacingTest(unittest.TestCase):
    def test_fast_and_slow_replies(self):
        from gpucheck import workload

        for phase, duration, latency, expected in [
            ("warmup", 30, 0, 23),
            ("inference", 120, 0, 95),
            ("inference", 120, 3, 40),
        ]:
            clock = [0]
            watchdog = Mock(low=None)

            def advance(seconds, clock=clock):
                clock[0] += round(seconds * 1e9)

            launches = []
            with (
                patch.object(workload, "now", lambda clock=clock: clock[0]),
                patch.object(workload.time, "sleep", advance),
            ):
                for _ in workload.dispatch_slots(
                    watchdog, phase, 0, duration * 10**9
                ):
                    launches.append(clock[0])
                    advance(latency)
            self.assertEqual(len(launches), expected)
            self.assertEqual(clock[0], duration * 10**9)
            self.assertGreater(watchdog.check.call_count, expected)

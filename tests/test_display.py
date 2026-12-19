import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpucheck.capture import capture
from gpucheck.display import DisplayError, check_display, pin_probe


@patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"})
@patch("gpucheck.display.subprocess.check_output")
class Display(unittest.TestCase):
    def test_preflight_before_creation(self, query):
        for replies in (
            ['{"locked":true}'],
            ['{"locked":0}'],
            ['{"locked":false}', "[]"],
            ['{"locked":false}', '[{"focused":true,"dpmsStatus":false}]'],
            ['{"locked":false}', '[{"focused":false,"dpmsStatus":true}]'],
            ["bad json"],
            [FileNotFoundError()],
            [subprocess.TimeoutExpired("hyprctl", 2)],
        ):
            query.side_effect = replies
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "trial"
                with (
                    self.assertRaises(DisplayError),
                    capture(root, Path("."), 60, 60),
                ):
                    self.fail("capture started")
                self.assertFalse(root.exists())

    def test_lock_at_finish(self, query):
        query.side_effect = [
            '{"locked":false}',
            '[{"focused":true,"dpmsStatus":true}]',
            '{"locked":true}',
        ]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("gpucheck.capture.pin_probe", return_value=True),
            patch("gpucheck.capture.profile", return_value="mock"),
            patch("gpucheck.capture.graphics"),
            patch("gpucheck.capture.subprocess.Popen"),
            patch(
                "gpucheck.capture.os.wait4",
                return_value=(
                    1,
                    0,
                    unittest.mock.Mock(ru_utime=0, ru_stime=0, ru_maxrss=0),
                ),
            ),
        ):
            root = Path(tmp) / "trial"
            with (
                self.assertRaises(DisplayError),
                capture(root, Path("."), 60, 60, False),
            ):
                pass
            meta = json.loads((root / "trial.json").read_text())
            self.assertTrue(meta["incomplete"])
            self.assertIn("locked", meta["abort"])

    def test_pin_own_window_once(self, query):
        child = unittest.mock.Mock(pid=42)
        child.poll.return_value = None
        window = dict(
            pid=42, mapped=True, hidden=False, floating=True, pinned=False
        )
        window["class"] = "gpucheck"
        query.side_effect = [
            json.dumps([dict(window, pid=43), window]),
            b"ok",
            json.dumps([dict(window, pinned=True)]),
        ]
        self.assertTrue(pin_probe(child))
        self.assertEqual(
            query.call_args_list[1].args[0],
            ["hyprctl", "dispatch", 'hl.dsp.window.pin({ window = "pid:42" })'],
        )

    def test_unrelated_window_never_pinned(self, query):
        child = unittest.mock.Mock(pid=42)
        child.poll.side_effect = [None, 0]
        query.return_value = json.dumps(
            [
                {
                    "class": "other",
                    "pid": 42,
                    "mapped": True,
                    "hidden": False,
                    "floating": True,
                    "pinned": False,
                }
            ]
        )
        with self.assertRaises(DisplayError):
            pin_probe(child)
        query.assert_called_once()
        self.assertEqual(query.call_args.args[0], ["hyprctl", "-j", "clients"])

    def test_visible(self, query):
        query.side_effect = [
            '{"locked":false}',
            '[{"focused":true,"dpmsStatus":true}]',
        ]
        check_display()

    def test_other_compositor(self, query):
        del os.environ["HYPRLAND_INSTANCE_SIGNATURE"]
        check_display()
        query.assert_not_called()


if __name__ == "__main__":
    unittest.main()

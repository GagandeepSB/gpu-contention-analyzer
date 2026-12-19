import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capture import DisplayError, capture, check_display


@patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"})
@patch("capture.subprocess.check_output")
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
                with self.assertRaises(DisplayError), capture(root, Path("."), 60, 60):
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
            patch("capture.profile", return_value="mock"),
            patch("capture.graphics"),
            patch("capture.subprocess.Popen"),
            patch(
                "capture.os.wait4",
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

    def test_visible(self, query):
        query.side_effect = ['{"locked":false}', '[{"focused":true,"dpmsStatus":true}]']
        check_display()

    def test_other_compositor(self, query):
        del os.environ["HYPRLAND_INSTANCE_SIGNATURE"]
        check_display()
        query.assert_not_called()


if __name__ == "__main__":
    unittest.main()

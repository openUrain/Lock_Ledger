"""旧配置兼容和两个窗口交替写入偏好。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import sys


@unittest.skipUnless(sys.platform == "win32", "Windows 窗口偏好")
class Appearance(unittest.TestCase):
    def setUp(self):
        from window_host import WindowHost
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.open_host = lambda: WindowHost(None, self.folder)
        self.path = self.folder / "window-preferences.json"

    def test_old_settings_and_partial_updates(self):
        self.path.write_text(json.dumps(dict(light=False, close_confirmed=True,
                                            close_to_tray=False, batches_collapsed=True)), "utf8")
        host = self.open_host()
        self.assertFalse(host.light)
        self.assertFalse(host.close_to_tray)
        self.assertTrue(host.batches_collapsed)
        host.preferences(None, None, appearance=dict(chinese="等线", separate=True, profit="purple"))
        host.preferences(None, None, False)
        host.preferences(None, None, appearance=dict(separate=False, loss="blue"))
        restored = self.open_host()
        self.assertEqual(restored.appearance, dict(chinese="等线", separate=False, profit="purple", loss="blue"))
        self.assertTrue(restored.close_confirmed)
        self.assertFalse(restored.light or restored.batches_collapsed or restored.close_to_tray)

    def test_first_close_not_confirmed_by_appearance(self):
        host = self.open_host()
        host.preferences(None, True, appearance=dict(unified="Noto Sans SC", digits="Consolas"))
        self.assertFalse(self.open_host().close_confirmed)
        host.preferences(False, False)
        self.assertEqual(self.open_host().appearance["digits"], "Consolas")

    def test_bad_value_or_write_failure_preserves_last_good_choice(self):
        host = self.open_host()
        host.preferences(None, True, appearance={"profit": "blue"})
        with self.assertRaises(ValueError):
            host.preferences(None, False, appearance={"profit": "invalid"})
        with patch("window_host.os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            host.preferences(None, False, appearance={"profit": "purple"})
        self.assertTrue(host.light)
        self.assertEqual(host.appearance, {"profit": "blue"})
        self.assertEqual(self.open_host().appearance, host.appearance)

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import app


class WindowsLaunchTests(unittest.TestCase):
    def test_existing_window_is_activated_before_creating_a_server(self):
        server = Mock()
        with patch.dict(sys.modules, {"server": server}), \
             patch.object(sys, "argv", ["app.py"]), \
             patch.object(app, "find_app_window", return_value=123), \
             patch.object(app, "bring_to_front") as activate, \
             patch.object(app, "wait_ready", return_value=False):
            self.assertEqual(app.main(), 0)
        activate.assert_called_once_with(123)
        server.serve.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Requires Windows cmd.exe")
    def test_batch_launchers_forward_help(self):
        for script in ("run_app", "run_voice_record", "run_transcribe"):
            with self.subTest(script=script):
                result = subprocess.run(
                    ["cmd.exe", "/d", "/c", script + ".bat", "--help"],
                    cwd=Path(__file__).resolve().parents[1], check=True, timeout=60,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
                self.assertIn(b"--help", result.stdout)

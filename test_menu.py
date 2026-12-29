"""Check menu startup without a desktop, a keyboard or a real notification."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class MenuStartupTest(unittest.TestCase):
    def test_missing_requirements(self):
        menu = Path(__file__).parent / "examples" / "kbrgb-menu"
        for missing in ("walker", "presets.conf"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as home:
                root = Path(home)
                for program in ("notify-send", "walker"):
                    if program != missing:
                        stub = root / program
                        stub.write_text('#!/bin/sh\necho "$@" > "$HOME/' + program + '.log"\n')
                        stub.chmod(0o755)
                if missing == "walker":
                    config = root / ".config/kbrgb/presets.conf"
                    config.parent.mkdir(parents=True)
                    config.write_text("night=aaaaaa\n")
                result = subprocess.run(
                    ["/bin/bash", str(menu)], env={"HOME": home, "PATH": home},
                    capture_output=True, text=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(missing, (root / "notify-send.log").read_text())
                self.assertFalse((root / "walker.log").exists())

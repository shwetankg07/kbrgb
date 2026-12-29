"""Check menu selection and startup without a desktop or real notifications."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


MENU = Path(__file__).parent / "examples" / "kbrgb-menu"


class MenuStartupTest(unittest.TestCase):
    def _run(self, home, extra_path=None):
        path = os.pathsep.join([str(extra_path or home), "/usr/bin", "/bin"])
        return subprocess.run(
            ["/bin/bash", str(MENU)],
            env={"HOME": str(home), "PATH": path},
            capture_output=True,
            text=True,
        )

    @staticmethod
    def _stub(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    @staticmethod
    def _config(home):
        config = home / ".config/kbrgb/presets.conf"
        config.parent.mkdir(parents=True)
        config.write_text("Work Mode=--mode work --level 3\nNight preset=--mode night\n")

    def test_missing_menu_and_unreadable_config(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            self._stub(home / "notify-send", 'printf "%s\n" "$*" >> "$HOME/notifications"')
            result = self._run(home, extra_path=home)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("omarchy-menu-select", (home / "notifications").read_text())

            self._stub(home / "walker", 'exit 0')
            result = self._run(home, extra_path=home)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Cannot read", (home / "notifications").read_text())

    def test_prefers_omarchy_picker_and_preserves_spaces_in_choice(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            self._config(home)
            self._stub(home / "notify-send", 'exit 0')
            self._stub(home / "omarchy-menu-select", 'printf "%s\n" "$@" > "$HOME/menu.args"; echo "Work Mode"')
            self._stub(home / "walker", 'echo walker-ran > "$HOME/walker.log"; exit 99')
            self._stub(home / ".local/bin/kbrgb", 'printf "%s\n" "$@" > "$HOME/kbrgb.args"')

            result = self._run(home, extra_path=home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((home / "menu.args").read_text().splitlines(), ["Keyboard RGB", "Work Mode", "Night preset"])
            self.assertFalse((home / "walker.log").exists())
            self.assertEqual((home / "kbrgb.args").read_text().splitlines(), ["--mode", "work", "--level", "3"])

    def test_falls_back_to_walker_when_omarchy_picker_is_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            self._config(home)
            self._stub(home / "notify-send", 'exit 0')
            self._stub(home / "walker", 'cat > /dev/null; printf "Night preset\n"; printf "%s\n" "$@" > "$HOME/walker.args"')
            self._stub(home / ".local/bin/kbrgb", 'printf "%s\n" "$@" > "$HOME/kbrgb.args"')

            result = self._run(home, extra_path=home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((home / "kbrgb.args").read_text().splitlines(), ["--mode", "night"])
            self.assertIn("--dmenu", (home / "walker.args").read_text())

    def test_picker_cancel_is_success_and_does_not_apply_a_preset(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            self._config(home)
            self._stub(home / "notify-send", 'exit 0')
            self._stub(home / "omarchy-menu-select", 'exit 1')
            self._stub(home / ".local/bin/kbrgb", 'echo called > "$HOME/kbrgb.called"')

            result = self._run(home, extra_path=home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((home / "kbrgb.called").exists())


if __name__ == "__main__":
    unittest.main()

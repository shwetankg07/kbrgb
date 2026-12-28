import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import kbrgb


class PresetBrightnessTest(unittest.TestCase):
    def test_brightness_precedence(self):
        for args, expected in [
            (["night", "dim"], 15),
            (["-b", "60", "night", "dim"], 60),
            (["-b", "100", "night", "dim"], 100),
            (["aaaaaa"], 100),
        ]:
            with self.subTest(args=args), TemporaryDirectory() as home:
                conf = Path(home) / ".config/kbrgb/presets.conf"
                conf.parent.mkdir(parents=True)
                conf.write_text("Night Dim = -b 15 aaaaaa\n")
                state = Path(home) / "last"
                with (
                    patch.dict("os.environ", HOME=home),
                    patch.object(sys, "argv", ["kbrgb", *args]),
                    patch.object(kbrgb, "STATE", state),
                    patch.object(kbrgb, "stop_fx"),
                    patch.object(kbrgb, "open_dev"),
                    patch.object(kbrgb, "send") as send,
                ):
                    kbrgb.main()
                self.assertEqual(send.call_args.args[-1], expected)
                self.assertEqual(state.read_text(), f"-b {expected} aaaaaa")

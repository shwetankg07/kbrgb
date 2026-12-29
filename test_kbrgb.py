import os
import runpy
import struct
import sys
import unittest
from io import StringIO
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

    def test_lowercase_preset_starting_with_effect_name(self):
        with TemporaryDirectory() as home:
            conf = Path(home) / ".config/kbrgb/presets.conf"
            conf.parent.mkdir(parents=True)
            conf.write_text("Ocean Fade = -b 40 00aaff\nGlitch = glitch\n")
            state = Path(home) / "last"
            with (
                patch.dict("os.environ", HOME=home),
                patch.object(sys, "argv", ["kbrgb", "ocean", "fade"]),
                patch.object(kbrgb, "STATE", state),
                patch.object(kbrgb, "stop_fx"),
                patch.object(kbrgb, "open_dev"),
                patch.object(kbrgb, "send") as send,
            ):
                kbrgb.main()
            self.assertEqual(send.call_args.args[-1], 40)
            self.assertEqual(state.read_text(), "-b 40 00aaff")

            with (
                patch.dict("os.environ", HOME=home),
                patch.object(sys, "argv", ["kbrgb", "ocean", "nonexistent"]),
                patch.object(kbrgb, "STATE", state),
            ):
                with self.assertRaises(SystemExit) as raised:
                    kbrgb.main()
            self.assertIn("ocean takes up to", str(raised.exception.code))

            with (
                patch.dict("os.environ", HOME=home),
                patch.object(sys, "argv", ["kbrgb", "Glitch"]),
                patch.object(kbrgb, "STATE", state),
                patch.object(kbrgb, "THEME", Path(home) / "theme"),
                patch.object(kbrgb, "stop_fx"),
                patch.object(kbrgb, "open_dev"),
                patch.object(kbrgb, "run_effect") as run_effect,
            ):
                kbrgb.main()
            run_effect.assert_called_once()


class PauseTest(unittest.TestCase):
    def test_pause_and_lid_need_a_saved_keyboard_setting(self):
        for command in ("pause", "lid"):
            for saved in (None, "  ", "logo only"):
                with self.subTest(command=command, saved=saved), TemporaryDirectory() as home:
                    state = Path(home) / "last"
                    logo = Path(home) / "logo"
                    lid = Path(home) / "lid"
                    lid.write_text("state: closed")
                    if saved == "logo only":
                        logo.write_text("-b 100 aaaaaa")
                    elif saved is not None:
                        state.write_text(saved)
                    with (
                        patch.object(sys, "argv", ["kbrgb", command]),
                        patch.object(kbrgb, "STATE", state),
                        patch.object(kbrgb, "LOGO_STATE", logo),
                        patch.object(kbrgb.glob, "glob", side_effect=[[lid], []]),
                        patch.object(kbrgb, "stop_fx") as stop,
                        patch.object(kbrgb, "write_packets") as write,
                        patch("sys.stdout", new_callable=StringIO),
                        patch("sys.stderr", new_callable=StringIO) as err,
                    ):
                        try:
                            kbrgb.main()
                        except SystemExit as e:
                            err.write(str(e))
                        self.assertIn("no saved keyboard setting", err.getvalue())
                        stop.assert_not_called()
                        # lid still restores a saved logo when it opens
                        for call in write.call_args_list:
                            self.assertEqual(call.args[2], kbrgb.LOGO)

    def test_lid_reapplies_the_saved_color_after_opening(self):
        with TemporaryDirectory() as home:
            state = Path(home) / "last"
            state.write_text("-b 40 aabbcc")
            lid = Path(home) / "lid"
            lid.write_text("state: closed")
            with (
                patch.object(sys, "argv", ["kbrgb", "lid"]),
                patch.object(kbrgb, "STATE", state),
                patch.object(kbrgb, "LOGO_STATE", Path(home) / "logo"),
                patch.object(kbrgb.glob, "glob", side_effect=[[lid], []]),
                patch.object(kbrgb, "open_dev"),
                patch.object(kbrgb, "stop_fx"),
                patch.object(kbrgb, "write_packets") as write,
            ):
                kbrgb.main()
            self.assertEqual([call.args[0][0][0] for call in write.call_args_list], [
                (kbrgb.ZONE_ALL, 0, 0, 0, 1),
                (kbrgb.ZONE_ALL, 0xaa, 0xbb, 0xcc, 40),
            ])
            self.assertEqual(state.read_text(), "-b 40 aabbcc")


class EffectDeviceTest(unittest.TestCase):
    def test_effect_reports_device_unavailable_before_saving(self):
        for device, error in [
            (None, "keyboard controller not found"),
            ("/dev/hidraw-test", "no access to /dev/hidraw-test"),
        ]:
            with self.subTest(device=device), TemporaryDirectory() as home:
                state = Path(home) / "last"
                state.write_text("aaaaaa")

                def open_file(path, *args, **kwargs):
                    if path == device:
                        raise PermissionError(path)
                    return open(path, *args, **kwargs)

                with (
                    patch.object(sys, "argv", ["kbrgb", "storm"]),
                    patch.object(kbrgb, "STATE", state),
                    patch.object(kbrgb, "THEME", Path(home) / "theme"),
                    patch.object(kbrgb, "find_dev", return_value=device),
                    patch("kbrgb.open", side_effect=open_file, create=True),
                    patch.object(kbrgb, "stop_fx") as stop_fx,
                    patch.object(kbrgb, "run_effect") as run_effect,
                ):
                    with self.assertRaises(SystemExit) as raised:
                        kbrgb.main()
                self.assertIn(error, str(raised.exception.code))
                stop_fx.assert_not_called()
                run_effect.assert_not_called()
                self.assertEqual(state.read_text(), "aaaaaa")

    def test_effect_probes_device_unless_restoring(self):
        for restoring in (False, True):
            with self.subTest(restoring=restoring), TemporaryDirectory() as home:
                state = Path(home) / "last"
                logo_state = Path(home) / "logo"
                if restoring:
                    state.write_text("storm")
                args = ["restore"] if restoring else ["storm"]
                with (
                    patch.object(sys, "argv", ["kbrgb", *args]),
                    patch.object(kbrgb, "STATE", state),
                    patch.object(kbrgb, "THEME", Path(home) / "theme"),
                    patch.object(kbrgb, "LOGO_STATE", logo_state),
                    patch.object(kbrgb, "open_dev") as open_dev,
                    patch.object(kbrgb, "stop_fx"),
                    patch.object(kbrgb, "run_effect") as run_effect,
                ):
                    kbrgb.main()
                run_effect.assert_called_once()
                if restoring:
                    open_dev.assert_not_called()
                    self.assertEqual(state.read_text(), "storm")
                else:
                    open_dev.assert_called_once_with()
                    open_dev.return_value.close.assert_called_once_with()
                    self.assertEqual(state.read_text(), "-b 100 -s 1.0 storm")


class NetpulseTest(unittest.TestCase):
    def test_interface_disappears(self):
        def counters(name, rx, tx):
            return f"{name}: {rx} 0 0 0 0 0 0 0 {tx} 0 0 0 0 0 0 0\n"

        # Losing tun0 can lower either total while eth0 is still busy.
        for rx, tx, expected in [
            (1000, 1000, (0, 0)),
            (1000, 0, (0, 40)),
            (0, 1000, (30, 0)),
        ]:
            samples = [
                StringIO("\n\n" + counters("eth0", 100, 200) + counters("tun0", rx, tx)),
                StringIO("\n\n" + counters("eth0", 130, 240)),
                StringIO("\n\n" + counters("eth0", 160, 280)),
            ]
            state = {}
            with (
                self.subTest(rx=rx, tx=tx),
                patch("kbrgb.open", side_effect=samples, create=True),
                patch("kbrgb.time.monotonic", side_effect=[1, 2, 3]),
            ):
                self.assertEqual(kbrgb._net_rates(state), (0, 0))
                self.assertEqual(kbrgb._net_rates(state), expected)
                self.assertEqual(kbrgb._net_rates(state), (30, 40))


class ProbeTest(unittest.TestCase):
    def test_permission_denied_keeps_running_effect(self):
        with (
            patch.object(kbrgb, "find_dev", return_value="/dev/hidraw-test"),
            patch("kbrgb.open", side_effect=PermissionError, create=True),
            patch.object(kbrgb, "stop_fx") as stop_fx,
            self.assertRaisesRegex(SystemExit, "install-udev"),
        ):
            kbrgb.cmd_probe()
        stop_fx.assert_not_called()


class ReactiveKeysTest(unittest.TestCase):
    def test_key_press_is_read(self):
        # a pipe stands in for /dev/input/event*: one KEY_A press
        r, w = os.pipe()
        os.set_blocking(r, False)
        os.write(w, struct.pack("QQHHi", 0, 0, 1, kbrgb.KEY_A, 1))
        state = {}
        try:
            with patch.object(kbrgb, "open_keyboards", return_value={}):
                kbrgb.drain_keys({r: "keyboard"}, state)
        finally:
            os.close(r)
            os.close(w)
        self.assertEqual([code for _, code in state["new"]], [kbrgb.KEY_A])

class ThemeFallbackTest(unittest.TestCase):
    def test_prefers_omarchy_state_theme_and_supports_older_versions(self):
        for state, config in [(True, False), (True, True), (False, True), (False, False)]:
            with self.subTest(state=state, config=config), TemporaryDirectory() as home:
                current = Path(home) / ".local/state/omarchy/current/theme"
                legacy = Path(home) / ".config/omarchy/current/theme"
                if state:
                    current.mkdir(parents=True)
                    (current / "colors.toml").write_text('accent = "#ff0000"\n')
                if config:
                    legacy.mkdir(parents=True)
                    (legacy / "colors.toml").write_text('accent = "#0000ff"\n')

                # The CLI resolves THEME at import time.
                with patch.dict(os.environ, HOME=home, USERPROFILE=home):
                    cli = runpy.run_path(kbrgb.__file__)
                if state or config:
                    expected = (255, 0, 0) if state else (0, 0, 255)
                    self.assertEqual(cli["theme_colors"]()[0], expected)
                else:
                    self.assertEqual(cli["theme_or_default"](), kbrgb.FALLBACK_COLORS)

    def test_invalid_toml_falls_back_to_default_colors(self):
        with TemporaryDirectory() as home:
            theme = Path(home) / "theme"
            theme.mkdir()
            (theme / "colors.toml").write_text("accent = #7aa2f7\n")
            with patch.object(kbrgb, "THEME", theme):
                self.assertEqual(kbrgb.theme_or_default(), kbrgb.FALLBACK_COLORS)
                with self.assertRaises(SystemExit) as caught:
                    kbrgb.theme_colors()
            self.assertIn("cannot read theme colors", str(caught.exception))

    def test_invalid_utf8_falls_back_to_default_colors(self):
        with TemporaryDirectory() as home:
            theme = Path(home) / "theme"
            theme.mkdir()
            (theme / "colors.toml").write_bytes(b"\xff\xfe")
            with patch.object(kbrgb, "THEME", theme):
                self.assertEqual(kbrgb.theme_or_default(), kbrgb.FALLBACK_COLORS)

    def test_unreadable_theme_falls_back_to_default_colors(self):
        with TemporaryDirectory() as home:
            theme = Path(home) / "theme"
            theme.mkdir()
            (theme / "colors.toml").write_text('accent = "#7aa2f7"\n')
            with (
                patch.object(kbrgb, "THEME", theme),
                patch("builtins.open", side_effect=OSError("denied")),
            ):
                self.assertEqual(kbrgb.theme_or_default(), kbrgb.FALLBACK_COLORS)
                with self.assertRaises(SystemExit) as caught:
                    kbrgb.theme_colors()
            self.assertIn("cannot read theme colors", str(caught.exception))

    def test_broken_alacritty_file_falls_back_to_default_colors(self):
        with TemporaryDirectory() as home:
            theme = Path(home) / "theme"
            theme.mkdir()
            (theme / "alacritty.toml").write_bytes(b"\xff\xfe")
            with patch.object(kbrgb, "THEME", theme):
                self.assertEqual(kbrgb.theme_or_default(), kbrgb.FALLBACK_COLORS)


class DeviceCheckTest(unittest.TestCase):
    def run_main(self, args, saved=None):
        """Run a command with no keyboard attached; was the effect stopped?"""
        with TemporaryDirectory() as home:
            state = Path(home) / "last"
            if saved:
                state.write_text(saved)
            with (
                patch.object(sys, "argv", ["kbrgb", *args]),
                patch.object(kbrgb, "STATE", str(state)),
                patch.object(kbrgb, "LOGO_STATE", str(Path(home) / "logo")),
                patch.object(kbrgb, "find_dev", return_value=None),
                patch.object(kbrgb.time, "sleep"),
                patch.object(kbrgb, "stop_fx") as stop_fx,
                self.assertRaises(SystemExit),
            ):
                kbrgb.main()
        return stop_fx.called

    def test_missing_device_keeps_the_running_effect(self):
        for args in (["ff0000"], ["off"], ["native", "neon"]):
            with self.subTest(args=args):
                self.assertFalse(self.run_main(args))

    def test_restore_still_stops_the_effect_first(self):
        for saved in ("-b 100 ff0000", "-b 100 native neon"):
            with self.subTest(saved=saved):
                self.assertTrue(self.run_main(["restore"], saved))

    def test_lid_restores_after_a_failed_pause(self):
        with TemporaryDirectory() as home:
            lid = Path(home) / "lid"
            lid.write_text("state: closed\n")
            calls = []

            def fake_main():
                calls.append(sys.argv[1:])
                if calls == [["pause"]]:
                    lid.write_text("state: open\n")
                    sys.exit("kbrgb: no keyboard")

            with (
                patch.object(sys, "argv", ["kbrgb", "lid"]),
                patch.object(kbrgb, "LID", str(lid)),
                patch.object(kbrgb, "STATE", str(Path(home) / "last")),
                patch.object(kbrgb, "main", fake_main),
                patch("sys.stderr", new_callable=StringIO),
            ):
                kbrgb.cmd_lid()
            self.assertEqual(calls, [["pause"], ["restore"]])

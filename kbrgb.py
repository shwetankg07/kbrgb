#!/usr/bin/env python3
"""kbrgb — control the Predator PHN16S-71 4-zone keyboard RGB (ENEK5130 i2c-HID).

Protocol credit: cleyton1986/predator-sense (hid_rgb.rs) and the
Linuwu-Sense community research it builds on.

Usage:
  kbrgb RRGGBB                  one static color, all zones
  kbrgb C1 C2 C3 C4             one static color per zone (left to right)
  kbrgb theme                   paint zones from the current omarchy theme
  kbrgb off                     all zones dark (also stops any effect)
  kbrgb pause                   dark, but "restore" brings the setting back
  kbrgb lid                     dark until the lid opens (bind to lid close)
  kbrgb restore                 reapply last setting (controller forgets on power-off)
  kbrgb <preset name>           run a preset from presets.conf (case insensitive)

Lid logo (own saved setting; a running keyboard effect keeps going):
  kbrgb logo RRGGBB             one static color
  kbrgb logo theme              first color of the current omarchy theme
  kbrgb logo off                logo dark (off, pause and lid: keyboard only)
  kbrgb logo native breathe     fades by itself (the chip picks the color)
  kbrgb logo native neon        cycles through the colors by itself

Effects (animated, run until replaced):
  kbrgb breathe [C]             breathing fade in/out
  kbrgb rainbow                 all zones cycle the color wheel together
  kbrgb wave                    moving rainbow across the zones
  kbrgb snake [C]               scanner: bright head ping-pongs, tail fades
  kbrgb meteor [C]              comet sweeping one way with wrap-around tail
  kbrgb police [C1 C2]          alternating zone strobe (default red/blue)
  kbrgb sparkle [C...]          random zones twinkle and fade (default theme)
  kbrgb fire                    flickering embers
  kbrgb heartbeat [C]           double-pulse rhythm
  kbrgb aurora                  slow northern-lights hue drift
  kbrgb ocean                   rolling blue swells across zones
  kbrgb lava                    slow oozing magma
  kbrgb matrix                  green digital rain
  kbrgb candle                  cozy warm flicker
  kbrgb storm                   dark night sky with lightning strikes
  kbrgb disco                   beat-cut random zones and colors
  kbrgb duel [C1 C2]            two comets bouncing from opposite ends
  kbrgb shadow [C]              lit field with a roaming dark gap
  kbrgb ripple [C]              breathing that flows zone to zone
  kbrgb chase [C]               hard marquee: one zone at a time
  kbrgb strobe [C]              party strobe (use responsibly)
  kbrgb cpuheat                 zones show CPU temp: green=cool red=hot
  kbrgb battery                 4-zone battery bar, breathes while charging
  kbrgb prism                   flowing ripple that shifts hue every sweep
  kbrgb glitch [C]              stable color with cyberpunk malfunction bursts
  kbrgb eruption                smoldering volcano with violent eruptions
  kbrgb redalert [C]            klaxon ramp-and-cut alarm sweep
  kbrgb supernova               slow charge-up, explosion, fading embers
  kbrgb shockwave [C]           fast bright front slams across, then silence
  kbrgb load                    live load meter: CPU left half, GPU right
  kbrgb clock                   ambient hue that follows the time of day
  kbrgb netpulse                network meter: download cyan, upload orange
  kbrgb pomo [MIN]              pomodoro timer, default 25 minutes

Reactive effects (read your typing; needs the "input" group, see README):
  kbrgb typewriter [C]          every keystroke glows the board brighter
  kbrgb keyflash [C]            the zone under each key flashes and spills
  kbrgb wpmheat [WPM]           typing speed as heat, red at WPM (def. 96)
  kbrgb zen [C]                 fades out after -s idle seconds, keys wake it
  kbrgb flow [WPM]              wpmheat + zen: speed heat that sleeps with you

EC-native effects (one write, the controller animates on its own — zero CPU):
  kbrgb native <name> [C]       breathe neon wave zoom meteor twinkle
  kbrgb native list             native effect names + which take a color

Flags:
  -b N    brightness percent 0-100 (default 100)
  -s N    effect cycle period in seconds (default per effect);
          for native effects: EC speed 0-10 (default 5)
  -r      reverse the native wave (direction byte; other effects ignore it)

Tools:
  kbrgb list                    list every effect name
  kbrgb demo                    tour all effects, ~4s each (Ctrl-C stops)
  kbrgb probe                   guided hardware diagnostic — run this to
                                report support for a new laptop model
  kbrgb status                  show device, saved state, daemon state
  kbrgb --version               print the version
  kbrgb install-udev            install the udev rule (needs sudo; only
                                pip/pipx installs need this, distro
                                packages ship it)

Colors are RRGGBB hex. Effect defaults come from the active omarchy theme
when available, with built-in fallbacks otherwise.
"""
import fcntl, glob, math, os, random, re, select, signal, struct, sys, time
from collections import deque

__version__ = "0.2.1"

# NOTE (verified on PHN16S-71 hardware, two machines):
# - brightness byte range is 0-100 (predator-sense shipped the same fix
#   in v0.2.27 after our report)
# - mask 0x0f writes all four zones at once and works fine; an earlier
#   "0x0f is broken" claim was a test artifact (packet sent at brightness
#   15 before the 0-100 range was understood)
# packet: a4 target mode bright speed dir R G B mask 00 (mode 0x02 = static;
# native-effect mode bytes below, discovered in DAMX PR #213)
HIDIOCSFEATURE_11 = 0xC00B4806
HIDIOCSFEATURE_2 = 0xC0024806
HIDIOCGFEATURE_5 = 0xC0054807
# targets. 0x65, the mode button LED, is left alone on purpose: an animation
# sent to it is the suspect in an i2c bus hang that took a reboot to clear
KEYBOARD = 0x21
LOGO = 0x83
ZONES = [0x01, 0x02, 0x04, 0x08]
ZONE_ALL = 0x0F

# EC-native onboard effects: one feature report, hardware loops it forever.
# Mode byte mapped by abduvaliy-engineer (DAMX PR #213) on a Nitro ANV16S-41,
# confirmed identical on the PHN16S-71 after his 0x07/0x09 retest (see
# PROTOCOL.md). Hostile bytes deliberately unreachable:
# 0x01/0x03 off, 0x06 flash, 0x08 glitchy, 0x0c freezes the lighting.
NATIVE = {              # name: (mode byte, respects the RGB bytes)
    "breathe": (0x04, True),
    "neon":    (0x05, False),
    "wave":    (0x07, False),
    "zoom":    (0x09, False),
    "meteor":  (0x0A, True),
    "twinkle": (0x0B, True),
}
# udev rule that hands device access to whoever is at the keyboard. Numbered
# below 70 so the uaccess TAG is set before systemd's uaccess builtin runs
# (73-seat-late.rules); otherwise the ACL granting the logged-in user their
# access is never applied and kbrgb needs sudo. This lives here, not in a
# data file, because `pipx install kbrgb` ships only this module: keeping one
# copy means the rule cannot drift between the distro packages and pip.
UDEV_RULE_NAME = "60-kbrgb-enek5130.rules"
UDEV_RULE = """\
# ENE KB5130 i2c-HID keyboard RGB controller (Acer Predator/Nitro)
KERNEL=="hidraw*", SUBSYSTEMS=="hid", ATTRS{modalias}=="hid:b0018g*v00000CF2p00005130", MODE="0660", TAG+="uaccess"
"""

# Omarchy 4 moved the active theme from the config directory to state.
THEME = os.path.expanduser("~/.local/state/omarchy/current/theme")
if not os.path.isdir(THEME):
    THEME = os.path.expanduser("~/.config/omarchy/current/theme")
STATE = os.path.expanduser("~/.local/state/kbrgb/last")
LOGO_STATE = os.path.expanduser("~/.local/state/kbrgb/logo")
PIDFILE = os.path.expanduser("~/.local/state/kbrgb/fx.pid")
LID = "/proc/acpi/button/lid/*/state"

# effect: (default period sec, max color args, frame interval sec)
EFFECTS = {
    "breathe":   (3.0, 1, 0.06),
    "rainbow":   (8.0, 0, 0.06),
    "wave":      (4.0, 0, 0.08),
    "snake":     (2.2, 1, 0.05),
    "meteor":    (1.8, 1, 0.05),
    "police":    (0.9, 2, 0.05),
    "sparkle":   (1.0, 4, 0.09),
    "fire":      (1.0, 0, 0.09),
    "heartbeat": (1.6, 1, 0.04),
    "aurora":    (20.0, 0, 0.10),
    "ocean":     (5.0, 0, 0.08),
    "lava":      (1.0, 0, 0.12),
    "matrix":    (1.0, 0, 0.08),
    "candle":    (1.0, 0, 0.12),
    "storm":     (1.0, 0, 0.06),
    "disco":     (0.5, 0, 0.05),
    "duel":      (2.6, 2, 0.05),
    "shadow":    (2.4, 1, 0.05),
    "ripple":    (3.5, 1, 0.06),
    "chase":     (1.2, 1, 0.05),
    "strobe":    (0.3, 1, 0.04),
    "cpuheat":   (4.0, 0, 0.15),
    "battery":   (6.0, 0, 0.15),
    "typewriter": (1.0, 1, 0.04),
    "keyflash":  (1.0, 1, 0.03),
    "wpmheat":   (1.0, 0, 0.06),
    "zen":       (30.0, 1, 0.06),
    "flow":      (30.0, 0, 0.06),
    "load":      (1.0, 0, 0.15),
    "clock":     (8.0, 0, 0.5),
    "netpulse":  (1.0, 0, 0.06),
    "pomo":      (25.0, 0, 0.25),
    "prism":     (3.0, 0, 0.06),
    "glitch":    (1.0, 1, 0.05),
    "eruption":  (1.0, 0, 0.07),
    "redalert":  (1.6, 1, 0.05),
    "supernova": (6.0, 0, 0.05),
    "shockwave": (2.5, 1, 0.04),
}

DEFAULT_COLORS = {
    "police":    [(255, 0, 0), (0, 51, 255)],
    "duel":      [(255, 42, 42), (0, 234, 255)],
    "strobe":    [(255, 255, 255)],
    "redalert":  [(255, 0, 0)],
    "shockwave": [(0, 234, 255)],
}


def die(msg):
    sys.exit(f"kbrgb: {msg}")


def _sudo_self():
    """How to spell this program inside a 'sudo ...' hint.

    pipx and `pip install --user` land the entry point in ~/.local/bin, which
    sudo's secure_path deliberately excludes, so telling those users to run
    'sudo kbrgb' hands them a command-not-found. Only suggest the bare name
    when we are somewhere root's PATH actually looks.
    """
    import shlex

    me = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    if not me or os.path.dirname(me) in (
            "/usr/bin", "/usr/local/bin", "/usr/sbin", "/usr/local/sbin"):
        return "kbrgb"
    return shlex.quote(me)


def find_dev():
    for p in glob.glob("/sys/class/hidraw/hidraw*"):
        try:
            if "ENEK5130" in open(p + "/device/uevent").read():
                return "/dev/" + os.path.basename(p)
        except OSError:
            pass
    return None


REACTIVE = {"typewriter", "keyflash", "wpmheat", "zen", "flow"}

# per-run tunables set from the CLI before the daemon forks
# (e.g. the WPM that maps to full red in wpmheat/flow)
FX_OPT = {}

# EVIOCGBIT(EV_KEY, 96): read the key-capability bitmap. A device that can
# emit KEY_A (code 30) is a keyboard for our purposes — this admits the AT
# keyboard, external boards and keyd/kmonad virtual devices, and rejects
# mice, power buttons and lid switches.
EVIOCGBIT_EV_KEY = 0x80604521
KEY_A = 30


def open_keyboards():
    kbs = {}
    for path in sorted(glob.glob("/dev/input/event*")):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        caps = bytearray(96)
        try:
            fcntl.ioctl(fd, EVIOCGBIT_EV_KEY, caps)
        except OSError:
            os.close(fd)
            continue
        if caps[KEY_A >> 3] >> (KEY_A & 7) & 1:
            kbs[fd] = path
        else:
            os.close(fd)
    return kbs


def drain_keys(kbs, st):
    """Non-blocking drain of pending key events into st: the kernel
    buffers between frames, we collect once per frame. Keycodes live
    only in memory — nothing is stored or logged."""
    now = time.monotonic()
    st["now"] = now
    st["new"] = []
    # pick up hotplugged keyboards (and a restarted keyd) every 5 s
    if now - st.get("rescan", 0) > 5.0:
        st["rescan"] = now
        watched = set(kbs.values())
        for fd, path in open_keyboards().items():
            if path in watched:
                os.close(fd)
            else:
                kbs[fd] = path
    if not kbs:
        return
    try:
        ready, _, _ = select.select(list(kbs), [], [], 0)
    except OSError:
        ready = []
    for fd in ready:
        while True:
            try:
                data = os.read(fd, 24 * 64)
            except BlockingIOError:
                break                              # buffer drained
            except OSError:
                os.close(fd)
                del kbs[fd]
                break
            if not data:
                break
            for off in range(0, len(data) - 23, 24):
                _, _, etype, code, value = struct.unpack_from("QQHHi", data, off)
                if etype == 1 and value == 1:      # EV_KEY press
                    st["new"].append((now, code))
            if len(data) < 24 * 64:
                break                              # short read: caught up
    if st["new"]:
        q = st.setdefault("keys", deque(maxlen=64))
        q.extend(st["new"])
        st["last_key"] = now


def open_dev(path=None):
    dev = path or find_dev()
    if dev is None:
        die("ENEK5130 keyboard controller not found "
            "(check: grep -l ENEK5130 /sys/class/hidraw/*/device/uevent)")
    try:
        return open(dev, "rb+", buffering=0)
    except PermissionError:
        die(f"no access to {dev}. The udev rule is probably missing: run "
            f"'sudo {_sudo_self()} install-udev' (distro packages ship it "
            "already), then replug or reboot. Running kbrgb with sudo also "
            "works.")


def cmd_install_udev(args):
    """Lay down the udev rule. Only pip/pipx installs need this; the AUR and
    RPM packages ship the same rule in /usr/lib/udev/rules.d."""
    import subprocess

    if args == ["--print"]:      # used by the packaging recipes at build time
        sys.stdout.write(UDEV_RULE)
        return
    if args:
        die("usage: kbrgb install-udev [--print]")
    if os.geteuid() != 0:
        die("install-udev writes to /etc/udev/rules.d, so it needs root: "
            f"sudo {_sudo_self()} install-udev")

    dest = os.path.join("/etc/udev/rules.d", UDEV_RULE_NAME)
    try:
        with open(dest, "w") as f:
            f.write(UDEV_RULE)
        os.chmod(dest, 0o644)
    except OSError as e:
        die(f"could not write {dest}: {e}")

    old = "/etc/udev/rules.d/99-kbrgb-enek5130.rules"   # pre-0.x rule name
    if os.path.exists(old):
        try:
            os.remove(old)
        except OSError:
            pass

    for cmd in (["udevadm", "control", "--reload-rules"], ["udevadm", "trigger"]):
        try:
            ok = subprocess.run(cmd, timeout=10).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if not ok:
            print(f"kbrgb: warning: '{' '.join(cmd)}' failed. The rule is "
                  "written; replug or reboot to apply it.", file=sys.stderr)
            break

    print(f"installed {dest}")
    print("if the keyboard still needs sudo, replug it or reboot once.")


def send(fd, mask, r, g, b, bri=100, mode=0x02, speed=0, direction=0,
         target=KEYBOARD):
    if target == LOGO:       # a single LED; "direction" is 1 static, 2 effect
        mask, direction = 0x01, 1 if mode == 0x02 else 2
    pkt = bytearray([0xA4, target, mode, bri, speed, direction, r, g, b, mask, 0])
    fcntl.ioctl(fd, HIDIOCSFEATURE_11, pkt)


def select_target(fd, target):
    """Point the chip at a target. The keyboard works without this, so leave
    it on the keyboard: a running effect daemon never selects."""
    if target != KEYBOARD:
        ids = bytearray([0xA1, 0, 0, 0, 0])          # report, count, 3 ids
        fcntl.ioctl(fd, HIDIOCGFEATURE_5, ids)
        if target not in ids[2:]:
            die("this controller has no lid logo")
    fcntl.ioctl(fd, HIDIOCSFEATURE_2, bytearray([0xA2, target]))


def write_packets(packets, tries=1, target=KEYBOARD):
    """Open the controller and send (args, kwargs) packets. 'restore' runs
    right after resume, when the i2c bus may not answer yet, so it asks for
    several tries; everything else fails on the first error."""
    for left in reversed(range(tries)):
        try:
            with open_dev() as f:
                if target != KEYBOARD:
                    select_target(f.fileno(), target)
                try:
                    for args, kw in packets:
                        send(f.fileno(), *args, target=target, **kw)
                finally:
                    if target != KEYBOARD:
                        select_target(f.fileno(), KEYBOARD)
            return
        except (OSError, SystemExit):      # open_dev() exits via die()
            if not left:
                raise
            time.sleep(0.5)


def parse_hex(s):
    s = s.lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        die(f"bad color {s!r} (want RRGGBB)")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def is_hexish(s):
    return re.fullmatch(r"#?[0-9a-fA-F]{6}", s) is not None


def hsv(h, s=1.0, v=1.0):
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


def dim(rgb, f):
    f = max(0.0, min(1.0, f))
    return tuple(int(c * f) for c in rgb)


def is_colorful(rgb):
    return max(rgb) - min(rgb) >= 40


def theme_colors():
    """Pick 4 accent colors from the active omarchy theme."""
    order = ["accent", "color4", "color1", "color5", "color2", "color3",
             "color6", "color9", "color10", "color11", "color12", "color13"]
    toml_path = os.path.join(THEME, "colors.toml")
    alac_path = os.path.join(THEME, "alacritty.toml")
    raw = {}
    if os.path.exists(toml_path):
        import tomllib
        try:
            with open(toml_path, "rb") as f:
                data = tomllib.load(f)
        except (OSError, ValueError) as exc:
            die(f"cannot read theme colors from {toml_path}: {exc}")
        raw = {k: v for k, v in data.items() if isinstance(v, str)}
    elif os.path.exists(alac_path):
        try:
            txt = open(alac_path).read()
        except (OSError, ValueError) as exc:
            die(f"cannot read theme colors from {alac_path}: {exc}")
        for i, key in enumerate(["blue", "red", "magenta", "green",
                                 "yellow", "cyan"], start=1):
            m = re.search(rf'^{key}\s*=\s*["\']#?([0-9a-fA-F]{{6}})',
                          txt, re.M)
            if m:
                raw[f"color{i}"] = m.group(1)
        order = [f"color{i}" for i in range(1, 7)]
    else:
        die(f"no colors.toml or alacritty.toml in {THEME}")

    def add():
        for k in order:
            v = raw.get(k, "").lstrip("#")
            if re.fullmatch(r"[0-9a-fA-F]{6}", v or ""):
                yield parse_hex(v)

    found = []
    for c in add():
        if is_colorful(c) and c not in found:
            found.append(c)
    if len(found) < 4:
        for c in add():
            if c not in found:
                found.append(c)
    if not found:
        die("no usable colors in theme")
    while len(found) < 4:
        found.append(found[-1])
    return found[:4]


def stop_fx():
    try:
        pid = int(open(PIDFILE).read())
        # only kill if that pid is actually a kbrgb process (stale-pid safety)
        if b"kbrgb" in open(f"/proc/{pid}/cmdline", "rb").read():
            os.kill(pid, signal.SIGTERM)
            time.sleep(0.05)
    except (OSError, ValueError):
        pass
    try:
        os.remove(PIDFILE)
    except OSError:
        pass


def daemonize():
    if os.fork() > 0:
        os._exit(0)
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    os.makedirs(os.path.dirname(PIDFILE), exist_ok=True)
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))


# ---------------------------------------------------------------- effects

def fx_breathe(t, p, cols, st):
    f = (1 - math.cos(2 * math.pi * t / p)) / 2
    return [dim(cols[0], f)] * 4


def fx_rainbow(t, p, cols, st):
    return [hsv(t / p)] * 4


def fx_wave(t, p, cols, st):
    return [hsv(t / p + i / 4) for i in range(4)]


def fx_snake(t, p, cols, st):
    """Bright head ping-pongs across zones, dimming tail behind it."""
    x = (2 * t / p) % 2.0
    pos = 3 * x if x < 1 else 3 * (2 - x)
    out = []
    for i in range(4):
        inten = max(0.0, 1.0 - abs(i - pos)) ** 1.6
        out.append(dim(cols[0], inten))
    return out


def fx_meteor(t, p, cols, st):
    """Comet moving one direction, tail wraps around."""
    pos = (4 * t / p) % 4.0
    out = []
    for i in range(4):
        dist = (pos - i) % 4.0
        out.append(dim(cols[0], max(0.0, 1.0 - dist / 2.6) ** 1.4))
    return out


def fx_police(t, p, cols, st):
    """Zones 1+3 flash color A, zones 2+4 flash color B, alternating."""
    a = cols[0] if cols else (255, 0, 0)
    b = cols[1] if len(cols) > 1 else (0, 51, 255)
    ph = int((2 * t / p) % 2)
    off = (0, 0, 0)
    return [a if ph == 0 else off, off if ph == 0 else b,
            a if ph == 0 else off, off if ph == 0 else b]


def fx_sparkle(t, p, cols, st):
    """Random zones ignite and fade; others stay dark."""
    lev = st.setdefault("lev", [0.0] * 4)
    col = st.setdefault("col", [cols[0]] * 4)
    for i in range(4):
        lev[i] *= 0.80
    if random.random() < 0.35:
        i = random.randrange(4)
        lev[i] = 1.0
        col[i] = random.choice(cols)
    return [dim(col[i], lev[i]) for i in range(4)]


def fx_fire(t, p, cols, st):
    """Flickering embers, warm gradient per zone."""
    v = st.setdefault("v", [random.uniform(0.5, 1.0) for _ in range(4)])
    out = []
    for i in range(4):
        v[i] = max(0.30, min(1.0, v[i] + random.uniform(-0.22, 0.22)))
        out.append((int(255 * v[i]), int(115 * v[i] ** 1.8),
                    int(10 * v[i] ** 3)))
    return out


def fx_heartbeat(t, p, cols, st):
    """Lub-dub double pulse, then rest."""
    x = (t % p) / p
    env = (math.exp(-((x - 0.10) / 0.045) ** 2)
           + 0.62 * math.exp(-((x - 0.30) / 0.055) ** 2) + 0.03)
    return [dim(cols[0], min(1.0, env))] * 4


def fx_aurora(t, p, cols, st):
    """Northern lights: greens through purples, slowly drifting per zone."""
    out = []
    for i in range(4):
        hue = 0.45 + 0.25 * math.sin(2 * math.pi * (t / p + i * 0.13))
        val = 0.55 + 0.45 * math.sin(2 * math.pi * (t / (p * 0.7) + i * 0.31))
        out.append(hsv(hue, 0.85, 0.35 + 0.65 * max(0.0, val)))
    return out


def fx_ocean(t, p, cols, st):
    """Blue swells rolling across the zones."""
    out = []
    for i in range(4):
        swell = max(0.0, math.sin(2 * math.pi * (t / p - i / 4))) ** 1.5
        hue = 0.52 + 0.06 * math.sin(2 * math.pi * (t / (p * 3) + i / 7))
        out.append(hsv(hue, 1.0, 0.15 + 0.85 * swell))
    return out


def fx_lava(t, p, cols, st):
    """Slow oozing magma: deep reds wandering into orange."""
    v = st.setdefault("v", [random.uniform(0.4, 0.9) for _ in range(4)])
    out = []
    for i in range(4):
        v[i] = max(0.25, min(1.0, v[i] + random.uniform(-0.06, 0.06)))
        out.append((int(255 * v[i]), int(60 * v[i] ** 2.2), 0))
    return out


def fx_matrix(t, p, cols, st):
    """Digital rain: dim green field, bright drops decaying."""
    lev = st.setdefault("lev", [0.0] * 4)
    for i in range(4):
        lev[i] *= 0.72
    if random.random() < 0.30:
        lev[random.randrange(4)] = 1.0
    return [(0, int(45 + 210 * lev[i]), int(20 * lev[i])) for i in range(4)]


def fx_candle(t, p, cols, st):
    """Cozy warm flicker, subtler and slower than fire."""
    v = st.setdefault("v", [0.76] * 4)
    out = []
    for i in range(4):
        # small random step + pull back toward the resting level, so the
        # flame drifts instead of strobing (issue #2 reported it as a flash)
        v[i] += random.uniform(-0.025, 0.025) + 0.06 * (0.76 - v[i])
        v[i] = max(0.62, min(0.90, v[i]))
        out.append(dim((255, 150, 30), v[i]))
    return out


def fx_storm(t, p, cols, st):
    """Dark night sky, random lightning strikes."""
    lev = st.setdefault("lev", [0.0] * 4)
    for i in range(4):
        lev[i] *= 0.55
    if random.random() < 0.035:
        strike = random.sample(range(4), random.choice((1, 2, 4)))
        for i in strike:
            lev[i] = 1.0
    base = (2, 5, 22)
    return [tuple(min(255, int(b + (f - b) * lev[i]))
                  for b, f in zip(base, (225, 235, 255))) for i in range(4)]


def fx_disco(t, p, cols, st):
    """Hard cuts on the beat: random zones, random vivid colors."""
    beat = int(t / p)
    if st.get("beat") != beat:
        st["beat"] = beat
        st["frame"] = [hsv(random.random()) if random.random() < 0.6
                       else (0, 0, 0) for _ in range(4)]
        if all(c == (0, 0, 0) for c in st["frame"]):
            st["frame"][random.randrange(4)] = hsv(random.random())
    return st["frame"]


def fx_duel(t, p, cols, st):
    """Two comets from opposite ends, additive blend where they cross."""
    x = (2 * t / p) % 2.0
    pos_a = 3 * x if x < 1 else 3 * (2 - x)
    pos_b = 3 - pos_a
    a, b = cols[0], cols[1] if len(cols) > 1 else cols[0]
    out = []
    for i in range(4):
        ia = max(0.0, 1.0 - abs(i - pos_a)) ** 1.6
        ib = max(0.0, 1.0 - abs(i - pos_b)) ** 1.6
        out.append(tuple(min(255, int(ca * ia + cb * ib))
                         for ca, cb in zip(a, b)))
    return out


def fx_shadow(t, p, cols, st):
    """Inverse snake: lit field with a roaming dark gap."""
    x = (2 * t / p) % 2.0
    pos = 3 * x if x < 1 else 3 * (2 - x)
    return [dim(cols[0], min(1.0, (abs(i - pos) / 1.2) ** 1.3))
            for i in range(4)]


def fx_ripple(t, p, cols, st):
    """Breathing that flows through the zones with a phase lag."""
    return [dim(cols[0], (1 - math.cos(2 * math.pi * (t / p - i * 0.18))) / 2)
            for i in range(4)]


def fx_chase(t, p, cols, st):
    """Marquee: one zone hard-on at a time."""
    idx = int(4 * t / p) % 4
    return [cols[0] if i == idx else dim(cols[0], 0.04) for i in range(4)]


def fx_strobe(t, p, cols, st):
    on = int(2 * t / p) % 2 == 0
    return [cols[0] if on else (0, 0, 0)] * 4


def _cpu_temp(st):
    now = time.monotonic()
    if now - st.get("t_read", 0) > 2.0:
        st["t_read"] = now
        cpu_sensors = {"coretemp", "k10temp", "zenpower"}
        cpu_temp = None
        fallback_temp = None
        for hw in glob.glob("/sys/class/hwmon/hwmon*"):
            try:
                name = open(hw + "/name").read().strip()
                temps = [int(open(f).read()) / 1000
                         for f in glob.glob(hw + "/temp*_input")]
                if not temps:
                    continue
                reading = max(temps)
                if name in cpu_sensors:
                    cpu_temp = reading if cpu_temp is None else max(cpu_temp, reading)
                elif fallback_temp is None:
                    fallback_temp = reading
            except (OSError, ValueError):
                continue
        st["temp"] = cpu_temp if cpu_temp is not None else (fallback_temp if fallback_temp is not None else 60.0)
    return st["temp"]


def _cpu_busy(st):
    """Aggregate CPU busy %, /proc/stat delta, cached 1 s."""
    now = time.monotonic()
    if now - st.get("c_read", 0) > 1.0:
        st["c_read"] = now
        try:
            parts = [int(x) for x in
                     open("/proc/stat").readline().split()[1:]]
            idle, total = parts[3] + parts[4], sum(parts[:8])
            p_idle, p_total = st.get("c_prev", (idle, total))
            st["c_prev"] = (idle, total)
            d_total = total - p_total
            if d_total > 0:
                st["cpu"] = 100.0 * (1 - (idle - p_idle) / d_total)
        except (OSError, ValueError, IndexError):
            pass
    return st.get("cpu", 0.0)


def _gpu_busy(st):
    """NVIDIA dGPU busy %. A suspended card reads 0 and is left asleep —
    querying nvidia-smi while it's in D3cold can hang in the kernel."""
    now = time.monotonic()
    if now - st.get("g_read", 0) < 5.0:
        return st.get("gpu", 0.0)
    import subprocess
    st["g_read"] = now
    st["gpu"] = 0.0
    try:
        for dev in glob.glob("/sys/bus/pci/devices/*"):
            if open(dev + "/vendor").read().strip() != "0x10de":
                continue
            if not open(dev + "/class").read().startswith("0x03"):
                continue
            if open(dev + "/power/runtime_status").read().strip() != "active":
                return 0.0
            break
        else:
            return 0.0
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=1, text=True)
        st["gpu"] = float(out.stdout.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        pass
    return st["gpu"]


def fx_load(t, p, cols, st):
    """CPU load fills the left pair of zones, GPU the right, green->red."""
    # measurements arrive ~1/s; glide the displayed value between them so
    # the bars sweep instead of stepping
    cpu = st["d_cpu"] = st.get("d_cpu", 0.0) * 0.88 + _cpu_busy(st) * 0.12
    gpu = st["d_gpu"] = st.get("d_gpu", 0.0) * 0.88 + _gpu_busy(st) * 0.12
    out = []
    for load, zones in ((cpu, (0, 1)), (gpu, (3, 2))):
        color = hsv(0.33 * (1.0 - load / 100.0))
        fills = (min(1.0, load / 50.0) ** 0.5,
                 max(0.0, (load - 50.0) / 50.0) ** 0.5)
        for zone, fill in zip(zones, fills):
            out.append((zone, dim(color, 0.15 + 0.85 * fill)))
    return [c for _, c in sorted(out)]


def fx_cpuheat(t, p, cols, st):
    """CPU temp gauge: 45C green -> 90C red, gentle pulse for life."""
    temp = _cpu_temp(st)
    frac = max(0.0, min(1.0, (temp - 45.0) / 45.0))
    pulse = 0.88 + 0.12 * math.sin(2 * math.pi * t / p)
    return [dim(hsv(0.33 * (1 - frac)), pulse)] * 4


def fx_battery(t, p, cols, st):
    """Four zones = four charge quarters; breathes while charging."""
    now = time.monotonic()
    if now - st.get("t_read", 0) > 5.0:
        st["t_read"] = now
        try:
            bat = glob.glob("/sys/class/power_supply/BAT*")[0]
            st["cap"] = int(open(bat + "/capacity").read())
            st["chg"] = open(bat + "/status").read().strip() == "Charging"
        except (IndexError, OSError, ValueError):
            st["cap"], st["chg"] = 100, False
    cap, chg = st["cap"], st["chg"]
    color = hsv(0.33 * cap / 100)
    breath = ((1 - math.cos(2 * math.pi * t / p)) / 2) if chg else 1.0
    out = []
    for i in range(4):
        fill = max(0.0, min(1.0, (cap - i * 25) / 25))
        out.append(dim(color, fill * (0.35 + 0.65 * breath)))
    return out


def fx_prism(t, p, cols, st):
    """Ripple whose hue advances one step per sweep — the color switch
    happens at each zone's dark trough, so every bloom arrives in the
    next tone. Progressive spectrum, seamless forever."""
    out = []
    for i in range(4):
        ph = t / p - i * 0.18
        cycle = math.floor(ph)
        inten = (1 - math.cos(2 * math.pi * ph)) / 2
        out.append(dim(hsv((cycle * 0.14) % 1.0), inten))
    return out


def fx_glitch(t, p, cols, st):
    """Rock-steady base color, randomly seized by malfunction bursts."""
    base = cols[0]
    wrong = [(255, 0, 144), (255, 255, 255), (0, 255, 65),
             (0, 234, 255), (0, 0, 0)]
    n = st.get("burst", 0)
    if n > 0:
        st["burst"] = n - 1
        return [random.choice(wrong) if random.random() < 0.7 else base
                for _ in range(4)]
    if random.random() < 0.04:
        st["burst"] = random.randint(2, 7)
    return [base] * 4


def fx_eruption(t, p, cols, st):
    """Dim smoldering magma; occasionally the whole thing blows."""
    v = st.setdefault("v", [0.25] * 4)
    e = st.get("e", 0.0) * 0.93
    if random.random() < 0.015:
        e = 1.0
    st["e"] = e
    out = []
    for i in range(4):
        v[i] = max(0.12, min(0.40, v[i] + random.uniform(-0.05, 0.05)))
        flare = e * random.uniform(0.75, 1.0)
        r = min(1.0, v[i] + flare)
        out.append((int(255 * r), int(40 * v[i] + 160 * flare ** 1.5),
                    int(190 * flare ** 3)))
    return out


def fx_redalert(t, p, cols, st):
    """Klaxon: tense ramp up, hold, hard cut. Repeat until crisis over."""
    x = (t % p) / p
    if x < 0.55:
        env = (x / 0.55) ** 2
    elif x < 0.72:
        env = 1.0
    else:
        env = max(0.06, 1.0 - (x - 0.72) / 0.10)
    return [dim(cols[0], env)] * 4


def fx_supernova(t, p, cols, st):
    """Charge-up in the core, detonation front, orange afterglow."""
    x = (t % p) / p
    out = []
    for i in range(4):
        d = abs(i - 1.5)          # distance from keyboard center
        if x < 0.60:              # charging: core brightens blue-white
            f = (x / 0.60) ** 2 * max(0.15, 1.0 - d * 0.55)
            out.append(dim((170, 200, 255), f))
        elif x < 0.75:            # detonation front races outward
            front = (x - 0.60) / 0.15 * 2.4
            f = math.exp(-((d - front) * 2.0) ** 2)
            out.append(dim((255, 255, 255), f))
        else:                     # embers fade
            f = max(0.0, 1.0 - (x - 0.75) / 0.25) ** 2 * (1.0 - d * 0.25)
            out.append(dim((255, 120, 20), f))
    return out


def fx_shockwave(t, p, cols, st):
    """Silence, then a bright front slams across the board."""
    x = (t % p) / p
    if x >= 0.30:
        return [dim(cols[0], 0.05)] * 4
    pos = x / 0.30 * 4.6 - 0.8
    return [dim(cols[0], min(1.0, 0.05 + math.exp(-((i - pos) * 1.8) ** 2)))
            for i in range(4)]


def fx_typewriter(t, p, cols, st):
    """Whole board glows brighter with every keystroke, decays back."""
    env = st.get("env", 0.0) * 0.90
    env = min(1.0, env + 0.35 * len(st.get("new", ())))
    st["env"] = env
    return [dim(cols[0], 0.25 + 0.75 * env)] * 4


# QWERTY split into the four lighting zones by physical column. Keys not
# listed (media keys etc.) light the whole board softly instead.
KEYZONE = {code: zone for zone, codes in enumerate((
    (1, 41, 15, 58, 42, 29, 2, 16, 30, 44, 3, 17, 31, 45, 125),      # esc..x
    (4, 5, 6, 18, 19, 20, 32, 33, 34, 46, 47, 48, 56, 57),           # 3..b,space
    (7, 8, 9, 21, 22, 23, 35, 36, 37, 49, 50, 51, 100),              # 6..comma
    (10, 11, 12, 13, 14, 24, 25, 26, 27, 28, 38, 39, 40, 43, 52,
     53, 54, 97, 103, 105, 106, 108, 102, 104, 107, 109, 110, 111),  # 9..arrows
)) for code in codes}


def fx_keyflash(t, p, cols, st):
    """The zone under each keystroke flashes and spills on its neighbors."""
    z = st.setdefault("z", [0.0] * 4)
    for i in range(4):
        z[i] *= 0.82
    for _, code in st.get("new", ()):
        zone = KEYZONE.get(code)
        if zone is None:
            for i in range(4):
                z[i] = max(z[i], 0.30)
            continue
        z[zone] = 1.0
        for n in (zone - 1, zone + 1):
            if 0 <= n < 4:
                z[n] = max(z[n], 0.40)
    return [dim(cols[0], 0.15 + 0.85 * z[i]) for i in range(4)]


def _typing_heat(st):
    """(hue_frac, brightness_frac) from typing speed. Red is reached at
    FX_OPT["wpm"] (default 96); WPM/12 = keys per second."""
    now = st.get("now", 0.0)
    kps = sum(1 for ts, _ in st.get("keys", ()) if now - ts < 3.0) / 3.0
    ema = st["ema"] = 0.85 * st.get("ema", 0.0) + 0.15 * kps
    kmax = FX_OPT.get("wpm", 96.0) / 12.0
    return min(1.0, ema / kmax), min(1.0, ema / (kmax / 2.0))


def fx_wpmheat(t, p, cols, st):
    """Typing speed as heat: idle blue, red at your ceiling WPM."""
    frac, drive = _typing_heat(st)
    return [dim(hsv(0.60 * (1.0 - frac)), 0.30 + 0.70 * drive)] * 4


def _idle_env(st, p):
    """Sleep/wake envelope: holds 1.0 while keys arrive, fades to 0 over
    ~2 s once p seconds pass without one, snaps back up on the next key."""
    now = st.get("now", 0.0)
    if "t0" not in st:
        st["t0"] = now
    idle = now - st.get("last_key", st["t0"])
    env = st.get("env", 1.0)
    env = min(1.0, env + 0.5) if idle < p else max(0.0, env - 0.03)
    st["env"] = env
    return env


def fx_flow(t, p, cols, st):
    """wpmheat and zen in one: color tracks typing speed, and the board
    falls asleep after p idle seconds (default 30) like zen does."""
    frac, drive = _typing_heat(st)
    return [dim(hsv(0.60 * (1.0 - frac)),
                (0.30 + 0.70 * drive) * _idle_env(st, p))] * 4


def fx_zen(t, p, cols, st):
    """Static color that sleeps when you do: fades out after p idle
    seconds (default 30, set with -s), any key wakes it instantly."""
    return [dim(cols[0], _idle_env(st, p))] * 4


# hour-of-day anchors: (hour, hue, saturation, value)
CLOCK_STOPS = [(0, 0.62, 0.90, 0.25), (5, 0.62, 0.90, 0.30),
               (6.5, 0.06, 1.00, 0.80), (8, 0.10, 0.60, 0.90),
               (12, 0.12, 0.40, 1.00), (17, 0.09, 0.80, 0.95),
               (20, 0.78, 0.70, 0.60), (22, 0.66, 0.90, 0.35),
               (24, 0.62, 0.90, 0.25)]


def fx_clock(t, p, cols, st):
    """Ambient hue that follows the time of day."""
    lt = time.localtime()
    h = lt.tm_hour + lt.tm_min / 60.0
    for (h0, *a), (h1, *b) in zip(CLOCK_STOPS, CLOCK_STOPS[1:]):
        if h0 <= h <= h1:
            f = (h - h0) / (h1 - h0)
            hue, sat, val = (x + f * (y - x) for x, y in zip(a, b))
            break
    breathe = 1.0 + 0.08 * math.sin(2 * math.pi * t / 8.0)
    return [dim(hsv(hue, sat, val), min(1.0, breathe))] * 4


def _net_rates(st):
    """(rx, tx) bytes/s across non-lo interfaces, cached 0.5 s."""
    now = time.monotonic()
    if now - st.get("n_read", 0) > 0.5:
        rx = tx = 0
        try:
            for line in open("/proc/net/dev").readlines()[2:]:
                name, data = line.split(":", 1)
                if name.strip() == "lo":
                    continue
                f = data.split()
                rx += int(f[0]); tx += int(f[8])
        except (OSError, ValueError, IndexError):
            pass
        p_rx, p_tx, p_t = st.get("n_prev", (rx, tx, now))
        dt_ = max(1e-3, now - p_t)
        # An interface disappearing can make the aggregate counters drop.
        st["rates"] = (max(0, rx - p_rx) / dt_, max(0, tx - p_tx) / dt_)
        st["n_prev"] = (rx, tx, now)
        st["n_read"] = now
    return st.get("rates", (0.0, 0.0))


def fx_netpulse(t, p, cols, st):
    """Download flows cyan right-to-left, upload orange left-to-right."""
    rx, tx = _net_rates(st)
    lvl = lambda r: min(1.0, math.log10(1 + r) / 8.0)   # 100 MB/s = max
    rxl, txl = lvl(rx), lvl(tx)
    st["ph"] = st.get("ph", 0.0) + 0.05 * (0.3 + 3.0 * max(rxl, txl))
    out = []
    for i in range(4):
        wr = 0.5 + 0.5 * math.sin(2 * math.pi * (i / 4.0 + st["ph"]))
        wt = 0.5 + 0.5 * math.sin(2 * math.pi * (i / 4.0 - st["ph"]))
        r = min(255, int(6 + 255 * txl * wt))
        gch = min(255, int(6 + 140 * txl * wt + 200 * rxl * wr))
        b = min(255, int(10 + 255 * rxl * wr))
        out.append((r, gch, b))
    return out


def fx_pomo(t, p, cols, st):
    """Pomodoro: zones drain as quarters of the timer, green->red;
    triple white flash at zero, then holds dim red until stopped."""
    rem = p - t
    if rem <= 0:
        fl = -rem
        if fl < 1.8 and (fl % 0.6) < 0.3:
            return [(255, 255, 255)] * 4
        return [dim((255, 0, 0), 0.25)] * 4
    frac = 1.0 - rem / p                        # elapsed fraction
    color = hsv(0.33 * (1.0 - frac))
    pulse = (0.55 + 0.45 * math.sin(2 * math.pi * t * 2.0)) if rem < 10 else 1.0
    q = p / 4.0
    return [dim(color, pulse * max(0.04, min(1.0, (rem - i * q) / q)))
            for i in range(4)]


FX_FUNCS = {
    "breathe": fx_breathe, "rainbow": fx_rainbow, "wave": fx_wave,
    "snake": fx_snake, "meteor": fx_meteor, "police": fx_police,
    "sparkle": fx_sparkle, "fire": fx_fire, "heartbeat": fx_heartbeat,
    "aurora": fx_aurora, "ocean": fx_ocean, "lava": fx_lava,
    "matrix": fx_matrix, "candle": fx_candle, "storm": fx_storm,
    "disco": fx_disco, "duel": fx_duel, "shadow": fx_shadow,
    "ripple": fx_ripple, "chase": fx_chase, "strobe": fx_strobe,
    "cpuheat": fx_cpuheat, "battery": fx_battery, "prism": fx_prism,
    "glitch": fx_glitch, "eruption": fx_eruption, "redalert": fx_redalert,
    "supernova": fx_supernova, "shockwave": fx_shockwave,
    "typewriter": fx_typewriter, "keyflash": fx_keyflash,
    "wpmheat": fx_wpmheat, "zen": fx_zen, "flow": fx_flow, "load": fx_load,
    "clock": fx_clock, "netpulse": fx_netpulse, "pomo": fx_pomo,
}


def run_effect(effect, colors, period, bright):
    daemonize()
    bmax = max(1, min(100, bright))
    fn = FX_FUNCS[effect]
    dt = EFFECTS[effect][2]
    st = {}
    dev = None
    kbs = open_keyboards() if effect in REACTIVE else {}
    t0 = time.monotonic()
    while True:
        try:
            if effect in REACTIVE:
                drain_keys(kbs, st)
            if dev is None:
                path = find_dev()
                if path is None:
                    raise OSError("device absent")
                dev = open(path, "rb+", buffering=0)
            zones = fn(time.monotonic() - t0, period, colors, st)
            if zones.count(zones[0]) == 4:
                # uniform frame: one 0x0f write instead of four
                send(dev.fileno(), ZONE_ALL, *zones[0], bmax)
            else:
                for mask, (r, g, b) in zip(ZONES, zones):
                    send(dev.fileno(), mask, r, g, b, bmax)
            time.sleep(dt)
        except OSError:
            # device blipped (suspend/resume, i2c reset) — reopen and go on
            try:
                if dev:
                    dev.close()
            except OSError:
                pass
            dev = None
            time.sleep(2)


# ---------------------------------------------------------------- tools

FALLBACK_COLORS = [(255, 42, 42), (0, 234, 255), (255, 179, 0), (0, 255, 65)]


def theme_or_default():
    try:
        return theme_colors()
    except SystemExit:
        return FALLBACK_COLORS


def preset_args(name):
    """Look up a preset by (case-insensitive) name, return its args or None."""
    conf = os.path.expanduser("~/.config/kbrgb/presets.conf")
    try:
        lines = open(conf).read().splitlines()
    except OSError:
        return None
    for line in lines:
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        k, v = line.split("=", 1)
        if k.strip().lower() == name.lower():
            return v.split()
    return None


def cmd_lid():
    """Dark while the lid is closed, then restore. Polls the lid (frozen, so
    free, during suspend) instead of trusting a lid-open event: compositors
    can miss it, e.g. when the NVIDIA driver switches VT around suspend."""
    def closed():
        return any("closed" in open(p).read() for p in glob.glob(LID))

    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    # one waiter at a time: a wake with the lid still shut sends a second
    # lid-close event, and two restores would leave two effect daemons
    with open(os.path.join(os.path.dirname(STATE), "lid.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not closed():
            return
        sys.argv[1:] = ["pause"]
        try:
            main()
        except (Exception, SystemExit) as e:   # still restore when it opens
            print(f"kbrgb: keyboard not turned dark: {e}", file=sys.stderr)
        while closed():
            time.sleep(0.5)
    sys.argv[1:] = ["restore"]     # lock is released: the daemon must not hold it
    main()


def cmd_status():
    path = find_dev()
    print(f"device:  {path or 'NOT FOUND'}")
    for label, state in (("saved:", STATE), ("logo:", LOGO_STATE)):
        try:
            print(f"{label:8} {open(state).read()}")
        except OSError:
            print(f"{label:8} (nothing)")
    try:
        pid = int(open(PIDFILE).read())
        alive = os.path.exists(f"/proc/{pid}")
        print(f"daemon:  pid {pid} ({'running' if alive else 'dead, stale pidfile'})")
    except (OSError, ValueError):
        print("daemon:  not running")


def cmd_demo():
    stop_fx()
    print("touring all effects, ~4s each — Ctrl-C to stop\n")
    try:
        with open_dev() as dev:
            fd = dev.fileno()
            for name in FX_FUNCS:
                print(f"  {name}", flush=True)
                p, _, dt = EFFECTS[name]
                cols = DEFAULT_COLORS.get(name) or theme_or_default()
                st = {}
                t0 = time.monotonic()
                while time.monotonic() - t0 < 4.0:
                    zones = FX_FUNCS[name](time.monotonic() - t0, p, cols, st)
                    for mask, (r, g, b) in zip(ZONES, zones):
                        send(fd, mask, r, g, b)
                    time.sleep(dt)
    except KeyboardInterrupt:
        print()
    print("\ndemo over — apply one with: kbrgb <effect>")


def cmd_probe():
    """Guided diagnostic for testing new hardware. Produces a paste-ready
    report for a GitHub issue."""
    path = find_dev()
    if path is None:
        print("RESULT: no ENEK5130 device — this tool does not apply to "
              "your machine as-is.\nDevices present:")
        for p in glob.glob("/sys/class/hidraw/hidraw*"):
            uev = dict(l.split("=", 1) for l in
                       open(p + "/device/uevent").read().splitlines())
            print(f"  {p}: {uev.get('HID_NAME', '?')}")
        sys.exit(1)

    answers = []

    def step(desc, fn):
        fn()
        ans = input(f"[{len(answers) + 1}] {desc}\n    what you see> ").strip()
        answers.append((desc, ans))

    try:
        with open_dev(path) as f:
            stop_fx()
            print(f"kbrgb hardware probe — device {path}")
            print("answer each question with what your keyboard actually shows.\n")
            fd = f.fileno()

            def dark():
                for m in ZONES:
                    send(fd, m, 0, 0, 0)

            dark()
            step("zone 1 (leftmost) RED only?",
                 lambda: send(fd, 0x01, 255, 0, 0))
            step("zone 2 GREEN added?", lambda: send(fd, 0x02, 0, 255, 0))
            step("zone 3 BLUE added?", lambda: send(fd, 0x04, 0, 0, 255))
            step("zone 4 (rightmost) WHITE added?",
                 lambda: send(fd, 0x08, 255, 255, 255))

            def all_mask():
                dark()
                send(fd, 0x0F, 255, 0, 255)
            step("mask 0x0f: ALL zones magenta? full brightness or dim?",
                 all_mask)

            def red15():
                for m in ZONES:
                    send(fd, m, 255, 0, 0, 15)
            step("red at brightness byte 15 — how bright?", red15)

            def red100():
                for m in ZONES:
                    send(fd, m, 255, 0, 0, 100)
            step("red at brightness byte 100 — brighter than before?", red100)

            def burst():
                t0 = time.monotonic()
                while time.monotonic() - t0 < 3.0:
                    t = time.monotonic() - t0
                    for i, m in enumerate(ZONES):
                        send(fd, m, *hsv(t / 2 + i / 4))
                    time.sleep(0.05)
            step("3s animation burst — smooth, or flicker/stalls?", burst)
            dark()
    except KeyboardInterrupt:
        print("\nprobe aborted")
        sys.exit(1)

    model = "?"
    try:
        model = open("/sys/class/dmi/id/product_name").read().strip()
    except OSError:
        pass
    print("\n--- copy everything below into a GitHub issue ---")
    print(f"Model: {model}")
    print(f"Device: {path}")
    for desc, ans in answers:
        print(f"- {desc} -> {ans}")


# ---------------------------------------------------------------- main

def main(_seen_presets=None):
    args = sys.argv[1:]
    if args and args[0] in ("-V", "--version"):
        print(f"kbrgb {__version__}")
        return

    if args == ["restore"] and os.path.exists(LOGO_STATE):
        # logo first: a saved keyboard effect daemonizes and never returns
        sys.argv[1:] = ["logo", "restore"]
        if not os.path.exists(STATE):
            return main()
        try:
            main()
        except (Exception, SystemExit) as e:   # the keyboard still gets its turn
            print(f"kbrgb: logo not restored: {e}", file=sys.stderr)

    restoring = args in (["restore"], ["logo", "restore"])
    tries = 10 if restoring else 1
    if restoring:
        try:
            state = LOGO_STATE if args[0] == "logo" else STATE
            args = args[:-1] + open(state).read().split()   # keeps "logo"
        except OSError:
            die("nothing saved to restore")

    brightness_override, period = None, None
    for flag in ("-b", "-s"):
        while flag in args:  # last occurrence wins (preset + user override)
            i = args.index(flag)
            try:
                val = float(args[i + 1])
            except (IndexError, ValueError):
                die(f"{flag} needs a number")
            if not math.isfinite(val):
                die(f"{flag} needs a finite number")
            if flag == "-b":
                brightness_override = int(val)
            else:
                period = val
            del args[i:i + 2]

    brightness = 100 if brightness_override is None else brightness_override
    reverse = False
    while "-r" in args:
        args.remove("-r")
        reverse = True

    if not args or args[0] in ("-h", "--help"):
        print(__doc__.strip())
        return

    if args == ["list"]:
        print("\n".join(EFFECTS))
        return
    if args == ["status"]:
        cmd_status()
        return
    if args == ["lid"]:
        cmd_lid()
        return
    if args[0] == "install-udev":
        cmd_install_udev(args[1:])
        return
    if args == ["demo"]:
        cmd_demo()
        return
    if args == ["probe"]:
        cmd_probe()
        return

    # the logo is a second target on the same chip. Past this check it shares
    # the code below. Only these effects: the others turn it off or stick
    logo = args[0] == "logo"
    if logo:
        args = args[1:]
        if not (args in (["off"], ["theme"], ["native", "breathe"],
                         ["native", "neon"])
                or len(args) == 1 and is_hexish(args[0])):
            die("usage: kbrgb logo RRGGBB | off | theme | native breathe | "
                "native neon")
    target = LOGO if logo else KEYBOARD

    def save():
        if restoring:
            return
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        extra = (["-s", str(period)] if period is not None else []) \
            + (["-r"] if reverse else [])
        with open(LOGO_STATE if logo else STATE, "w") as st:
            st.write(" ".join(["-b", str(brightness)] + extra + args))

    # --- EC-native effects (single write, hardware animates) ---
    if args[0] == "native":
        rest = args[1:]
        if not rest or rest[0] in ("list", "-h", "--help"):
            for name, (byte, uses_color) in NATIVE.items():
                tag = "[C]" if uses_color else "   (color ignored)"
                print(f"{name:8} 0x{byte:02x} {tag}")
            return
        name = rest[0]
        if name not in NATIVE:
            die(f"unknown native effect {name!r} (see: kbrgb native list)")
        if len(rest) > 2 or (len(rest) == 2 and not is_hexish(rest[1])):
            die(f"native {name} takes one optional hex color")
        mode, uses_color = NATIVE[name]
        if len(rest) == 2:
            color = parse_hex(rest[1])
        else:
            color = theme_or_default()[0] if uses_color else (255, 0, 0)
        speed = 5 if period is None else int(period)
        lo, hi = (1, 5) if logo else (0, 10)
        if not lo <= speed <= hi:
            die(f"for native effects -s is the EC speed byte, {lo}-{hi}")
        if not logo:
            if not restoring:
                open_dev().close()   # a missing device leaves the effect running
            stop_fx()
        write_packets([((ZONE_ALL, *color, max(1, min(100, brightness))),
                        dict(mode=mode, speed=speed,
                             direction=2 if reverse else 1))], tries, target)
        save()
        return

    def try_preset():
        preset_name = " ".join(args)
        seen = set() if _seen_presets is None else _seen_presets
        key = preset_name.casefold()
        if key in seen:
            die(f"preset loop detected involving {preset_name!r}")
        pargs = preset_args(preset_name)
        if pargs is None:
            return False
        seen.add(key)
        extra = (["-b", str(brightness)] if brightness_override is not None else []) \
            + (["-s", str(period)] if period is not None else []) \
            + (["-r"] if reverse else [])
        sys.argv = [sys.argv[0]] + pargs + extra
        main(_seen_presets=seen)
        return True

    # --- animated effects (daemonized) ---
    if args[0] in EFFECTS:
        effect, rest = args[0], args[1:]
        d_period, max_cols, _ = EFFECTS[effect]
        if effect == "pomo":
            # kbrgb pomo 25 = 25 minutes; the EFFECTS default is minutes too
            d_period *= 60.0
            if rest and re.fullmatch(r"\d+(\.\d+)?", rest[0]):
                period = period or float(rest[0]) * 60.0
                rest = rest[1:]
        if effect in ("wpmheat", "flow") \
                and rest and re.fullmatch(r"\d+(\.\d+)?", rest[0]):
            # kbrgb wpmheat 80 = full red at 80 WPM (default 96)
            FX_OPT["wpm"] = max(12.0, float(rest[0]))
            rest = rest[1:]
        if len(rest) > max_cols or not all(is_hexish(a) for a in rest):
            if try_preset():
                return
            die(f"{effect} takes up to {max_cols} hex color(s)")
        colors = [parse_hex(a) for a in rest]
        if not colors:
            colors = DEFAULT_COLORS.get(effect) or theme_or_default()
        period = period or d_period
        if effect in REACTIVE:
            probe = open_keyboards()
            if not probe:
                die("reactive effects need read access to /dev/input — "
                    "add yourself to the input group: "
                    "sudo usermod -aG input $USER (then log out and back in)")
            for fd in probe:
                os.close(fd)
        if not restoring:
            open_dev().close()
        stop_fx()
        save()
        run_effect(effect, colors, period, brightness)
        return  # unreachable (daemon loops)

    # --- static modes ---
    if args == ["pause"]:
        # We cannot read back the boot effect, and a saved logo cannot restore it.
        try:
            with open(STATE) as state:
                saved = state.read().strip()
        except (OSError, UnicodeError):
            saved = ""
        if not saved:
            die("no saved keyboard setting to restore; leaving the keyboard unchanged")
    if args in (["off"], ["pause"]):
        colors = [(0, 0, 0)] * 4
        brightness = 1
    elif args == ["theme"]:
        colors = theme_colors()
        if logo:
            colors = colors[:1] * 4
    elif len(args) == 1 and is_hexish(args[0]):
        colors = [parse_hex(args[0])] * 4
    elif len(args) == 4 and all(is_hexish(a) for a in args):
        colors = [parse_hex(a) for a in args]
    else:
        # not a color or effect: try it as a preset name ("thunderstorm")
        if try_preset():
            return
        die("give colors, 'theme', an effect, a preset name, or 'off' "
            "(see --help)")

    if not logo:
        if not restoring:
            open_dev().close()
        stop_fx()
    bri = max(1, min(100, brightness))
    if colors.count(colors[0]) == 4:
        packets = [((ZONE_ALL, *colors[0], bri), {})]
    else:
        packets = [((mask, *c, bri), {}) for mask, c in zip(ZONES, colors)]
    write_packets(packets, tries, target)
    if args != ["pause"]:      # pause leaves the saved setting for restore
        save()


if __name__ == "__main__":
    main()

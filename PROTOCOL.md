# ENEK5130 keyboard RGB protocol notes

Verified by direct testing on an **Acer Predator Helios Neo 16S AI
(PHN16S-71)**, BIOS V1.26, 2026-07-11. Corrections/additions from other
models very welcome — open an issue.

## Device

- ENE KB5130 controller, i2c-HID bus (`0018`), VID `0x0CF2`, PID `0x5130`
- Appears as `ENEK5130:00 0CF2:5130` in `/sys/class/hidraw/*/device/uevent`
- The internal keyboard itself is a separate i2c-HID device (`1025:174B`);
  RGB goes through the ENE chip only
- The Acer WMI gaming interface (method 20 / four-zone) **accepts writes but
  does not reach this controller** — `AE_OK` is returned, LEDs never change.
  Brightness-only WMI calls do flash the LEDs briefly before being overridden.

## The `0xa4` feature report

11-byte HID feature report via `HIDIOCSFEATURE` (`ioctl 0xC00B4806`):

| Offset | Value | Meaning |
|---|---|---|
| 0 | `0xa4` | report ID |
| 1 | `0x21` | **target ID**, `0x21` = keyboard (see [targets](#targets-byte-1)) |
| 2 | mode | **effect selector** — `0x02` = static; see the native effects table below |
| 3 | `0..100` | **brightness percent** (see finding 1) |
| 4 | speed | effect speed for dynamic modes (`0..10` tested); ignored for static |
| 5 | direction | direction for dynamic modes — appears ignored on hardware tested so far |
| 6 | R | red 0–255 (ignored by some native effects, see table) |
| 7 | G | green 0–255 |
| 8 | B | blue 0–255 |
| 9 | mask | zone select: `0x01` `0x02` `0x04` `0x08`, `0x0f` = all (see finding 2) |
| 10 | `0x00` | high byte of the zone mask (the HID descriptor declares it as 16 bit) |

Bytes 2/4/5 were documented here as "unknown, constant" until
[abduvaliy-engineer](https://github.com/abduvaliy-engineer) mapped them while working
on [DAMX PR #213](https://github.com/PXDiv/Div-Acer-Manager-Max/pull/213):
byte 2 selects the effect (`0x02` just means "static"), byte 4 is the speed,
byte 5 is a direction field. The native effects section below is documented
here with his permission.

## Targets (byte 1)

Byte 1 was documented here as "command: lighting". It is a target ID: it
selects which light the report drives. `GET_FEATURE` on report `0xA1` lists
the targets the chip has. Measured on the PHN16S-71:

```
a1 03 65 21 83        # report ID, count = 3, then the three target IDs
```

| target | light |
|---|---|
| `0x21` | keyboard, 4 zones |
| `0x83` | lid logo, one LED |
| `0x65` | mode button, one LED. kbrgb never writes to it, see below |

Not every ENEK5130 laptop has all three, so check the list before writing.
The roles come from other projects that confirmed them by eye:
[Archer](https://github.com/otectus/Archer/blob/HEAD/docs/ENE_PROTOCOL.md)
(PHN16S-71),
[predator-sense PR #21](https://github.com/cleyton1986/predator-sense/pull/21)
(PHN16-73) and
[Nitro16S-AI-RGB-Keyboard](https://github.com/ArnarValur/Nitro16S-AI-RGB-Keyboard)
(AN16S-61).

### Lid logo (`0x83`)

```
a2 83                               # select the logo
a4 83 02 64 00 01 RR GG BB 01 00    # static color
a2 21                               # select the keyboard again
```

- Same layout as the keyboard, but the zone mask is `0x01` and byte 5 is `1`
  for static, `2` for effects.
- Sources disagree on whether the `a2` select is required. The keyboard works
  without it. kbrgb selects the logo, writes, and selects the keyboard again,
  which is right either way.
- Use only modes `0x02` static, `0x04` breathing and `0x05` neon. The RGB bytes
  count only for static. Archer saw `0x04` as a fixed red, others as breathing.
- Mode `0x06` leaves the logo stuck on one color, and other modes turn it off.
- Speed is `1..5` here, not `0..10`.

### Mode button (`0x65`)

Left alone on purpose. On an AN16S-61 the i2c bus hung after an animation was
sent to it, and only a reboot brought the controller back
([predator-sense#31](https://github.com/cleyton1986/predator-sense/issues/31)).
The cause was never pinned down.

## EC-native effects (mode byte)

The controller has onboard animations (the rainbow wave it boots with is
one). Writing a single `0xa4` report with one of these mode bytes starts
the effect and the hardware loops it on its own — no further writes, no
host-side frame streaming.

Confirmed safe values, as observed on both machines tested:

| mode | ANV16S-41 (abduvaliy-engineer) | PHN16S-71 (this repo) | RGB bytes |
|---|---|---|---|
| `0x02` | static | static | used |
| `0x04` | breathing | breathing fade | used |
| `0x05` | neon | all zones cycle the color wheel together | ignored |
| `0x07` | wave / shifting | **the boot rainbow wave**, flowing across zones | ignored |
| `0x09` | zoom | **center-out bounce that cycles hue** (PredatorSense "Zoom") | ignored |
| `0x0a` | meteor (snake-like) | snake-like sweep | used |
| `0x0b` | twinkling (random) | random sparkle | used |

The `0x07`/`0x09` labels initially disagreed between the two machines'
reports. abduvaliy-engineer retested both bytes on the ANV16S-41 (DAMX PR #213
thread, 2026-07-15) and confirmed they behave the same on both models —
his earlier `0x09 = wave` was a visual misclassification. So: `0x07` is
the wave/shifting slide, `0x09` is the center-out zoom, consistently, and
`0x09` is indeed the "Zoom" byte PR #213 originally couldn't find.

**Hostile values — do not send:**

| mode | behavior |
|---|---|
| `0x01`, `0x03` | lights off / black state |
| `0x06` | short flash, then reverts to the previous effect |
| `0x08` | glitchy/unstable |
| `0x0c` | freezes the current lighting until another effect is written |

Speed byte: PR #213 used `0..9` for breathing/neon and `1..10` for the
rest; `4`–`5` verified mid-speed on the PHN16S-71. Direction byte: it
works, but only for effects that have a direction. `0x07` honors it
(`direction=1` wave left→right, `direction=2` right→left) while `0x09`
ignores it (zoom has no direction to reverse) — found by abduvaliy-engineer
on the ANV16S-41, reproduced on the PHN16S-71, so it holds on both
machines tested. Earlier "byte 5 is inert" observations came from testing
it against directionless effects.

A `0x02` static write cleanly reclaims control from any native effect
(verified) — that is also the safe way out if you ever hit `0x0c`.

## Findings on this EC revision

1. **Brightness byte is 0–100.** Verified: identical packet with byte 3 =
   `15` vs `100` → clearly different LED output, `100` ≈ full. Values > 100
   untested (deliberately). Earlier predator-sense versions mapped their UI
   to 1–15; after this was reported upstream
   ([predator-sense#12](https://github.com/cleyton1986/predator-sense/issues/12)),
   the maintainer confirmed `0x64` (100) was the working value in the
   original PHN16-73 capture all along and shipped the fix in
   **v0.2.27-preview**. Whether 100 = full also holds on the PHN16-73 EC
   remains unconfirmed until someone tests that machine.
2. **Correction (2026-07-12): zone mask `0x0f` works.** An earlier version
   of this document claimed the all-zones mask produced dim/incorrect
   output. That was a test artifact: the original experiment sent the
   `0x0f` packet with brightness byte 15, before the 0-100 range was
   understood, so the "broken mask" was really just 15% brightness. An
   independent probe on a second PHN16S-71 (kbrgb issue #1) showed `0x0f`
   working at brightness 100, and a retest on the original machine
   confirmed it. `0x0f` sets all four zones in one write and is safe.
   Individual masks `0x01/0x02/0x04/0x08` also work as documented,
   including four different colors simultaneously. (predator-sense removed
   its unused `ZONE_ALL` constant based on the earlier claim; a correction
   has been posted there.)
3. **No transitions, no persistence.** Writes apply instantly (no EC-side
   fade). The controller loses all state on full power-off and boots into
   its built-in color wave. Reapply on boot (see `examples/omarchy/`).
4. **Write rate**: sustained ~50–80 feature reports/sec is handled fine
   (that's how the animation engine works). No flicker, no i2c errors.
5. The Fn brightness keys adjust a global EC gain that any subsequent
   `0xa4` write overrides. While an animation streams frames, Fn changes
   appear for a split second and are then clobbered — use the tool's own
   brightness instead.
6. **Use `ioctl HIDIOCSFEATURE`, not `write()`.** On the PHN16-73,
   `write()` to the hidraw node works exactly once after boot and is then
   silently ignored; the feature-report ioctl works every time (reported by
   papodesysadmin in the
   [DAMX PR #213](https://github.com/PXDiv/Div-Acer-Manager-Max/pull/213)
   thread). `write()` has not been observed to
   misbehave on the PHN16S-71, but there is no reason to risk it — every
   packet in this document is an ioctl.

## Open questions

- **Init sequence**: `0xa4, 0x41–0x48` seen in decompiled
  `AcerECKeyboardController.dll` remains unexplored (the native effects
  above don't need it). A HID capture from Windows PredatorSense would
  settle what it does.
- **Direction coverage**: byte 5 is confirmed on `0x07` (both machines)
  and confirmed ignored on `0x09`. Meteor `0x0a` was A/B'd on the
  PHN16S-71 but the result is inconclusive by symmetry: its motion
  bounces both ways, so a reversed run looks identical to a normal one.
  No other effect has a visible direction to test against.
- **GET report**: reading feature report `0xa4` back (state query) untested.
- Mode bytes above `0x0c` unprobed (deliberately).
- Whether the 0–100 brightness and `0x0f` behavior are common to all
  ENEK5130 firmwares or specific to this revision — **needs testers**.

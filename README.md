# RC-28 → SDRconnect

Use an **Icom RC-28 remote encoder** as a tuning knob for **SDRplay SDRconnect** on macOS.

The RC-28 is a USB HID device that SDRconnect does not support on its own. This utility reads the
dial and buttons directly from the controller and tunes SDRconnect through its WebSocket API, so
the frequency stays exact, the dial feels like a real radio, and nothing depends on window focus or
mouse position.

The controller is opened in **shared (non-exclusive) mode**, so SDRControl, SDRReceiver and this
bridge can all use the same RC-28 at the same time. See [Sharing the RC-28](#sharing-the-rc-28-with-sdrcontrol--sdrreceiver).

```
 RC-28 (USB HID)                        SDRconnect
 ┌──────────────┐   hidapi    ┌──────────────────┐  WebSocket :5454  ┌────────────┐
 │ dial, 3 keys │ ──────────► │ rc28 (this tool) │ ────────────────► │ SDRconnect │
 │ 4 LEDs       │ ◄────────── │                  │ ◄──────────────── │            │
 └──────────────┘   LED out   └──────────────────┘  state / pushes   └────────────┘
```

## Requirements

- macOS (tested on macOS 26/27, Apple Silicon)
- Python 3.9 or newer
- Icom RC-28 connected over USB
- SDRconnect 1.0.9 or newer, running, with its WebSocket server enabled
  (**Settings/Preferences → WebSocket server**, port `5454`). SDRconnect listens on port 5454 by
  default in current releases.

## Install

1. Double-click **`setup.command`**. It creates `.venv` and installs `hidapi` and
   `websocket-client`.
2. Make sure SDRconnect is running.
3. Double-click **`run.command`**.

You should see a startup banner, `HID shared mode: ...`, `RC-28 connected (...)`, and
`SDRconnect online`. The LINK LED only lights if you enable LEDs with `--leds`.

> The first launch may be blocked by Gatekeeper because the scripts were created locally. If so,
> right-click → Open once.

## Controls (defaults)

| Control | Action |
|---|---|
| Main dial | Tune up/down, velocity-sensitive (faster spin = bigger steps) |
| **F-1** | Finer tuning step |
| **F-2** | Coarser tuning step |
| **PTT** | Mute / unmute audio |

Tuning steps cycle through `10 Hz, 100 Hz, 500 Hz, 1 kHz, 2.5 kHz, 5 kHz, 9 kHz, 10 kHz, 12.5 kHz,
25 kHz, 100 kHz`. The step applies to the dial only; SDRconnect's own step setting is untouched.

LEDs (optional, off by default): **LINK** = connected to SDRconnect, **TX** = audio muted,
**F-1/F-2** = button pressed. Enable them with `--leds` or `"leds": {"enabled": true}`.

### Remapping buttons

Edit `buttons` in `config.json`. Each button takes either a single action (fires on press) or a
`press`/`release` pair:

```json
"buttons": {
  "ptt": { "press": "fine_hold", "release": "fine_hold" },
  "f1":  { "press": "step_prev" },
  "f2":  { "press": "mode_next" }
}
```

Available actions:

| Action | Effect |
|---|---|
| `step_next` / `step_prev` | Coarser / finer step |
| `step_up` / `step_down` | Aliases for the above |
| `tune_up` / `tune_down` | Move one step |
| `fine_hold` | While held, divide the step by `fine_factor` (press **and** release) |
| `mute_toggle` | Toggle audio mute |
| `squelch_toggle` | Toggle squelch |
| `mode_next` / `mode_prev` | Cycle demodulator (order from `modes`) |
| `center_to_vfo` | Move the hardware center frequency to the VFO |
| `vfo_to_center` | Move the VFO to the center frequency |
| `band_next` / `band_prev` | Jump to the next/previous entry in `bands` |
| `none` | Do nothing |

Combining `fine_hold` with a normal press action is not possible on one button (it is a hold, not
a tap); use it on PTT if you prefer a "fine tune" button over mute.

## Sharing the RC-28 with SDRControl / SDRReceiver

The controller can be read by several applications at once, provided none of them takes
exclusive ownership. This bridge always opens it **non-exclusively**
(`hid_darwin_set_open_exclusive(0)`), so it never locks other apps out.

Two things are outside this tool's control:

- If another application opens the RC-28 in **exclusive/seize** mode (hidapi's macOS default),
  that app gets the input and everyone else stops seeing the dial. The log reports
  `RC-28 not available; another application may be using it exclusively`. If the other app has a
  shared/non-exclusive option, enable it there.
- Every app receives every dial click and button press. If SDRControl should own the PTT button,
  turn ours off with `"buttons": {"ptt": {"press": "none"}}`.

**LEDs are off by default** because two programs writing the LED bitmask would overwrite each
other's state. Turn them on with `--leds` only when SDRconnect is the sole user of the controller.

**Several WebSocket clients are fine.** SDRconnect serves multiple connections at once, and this
bridge follows VFO changes made by SDRReceiver (or the SDRconnect UI) through `property_changed`,
then tunes relative to whatever frequency the other client selected.

If SDRReceiver itself maps the RC-28 dial onto SDRconnect's VFO, both programs would apply the
same click and the dial would move twice as far. In that case run this bridge with `--no-tune`
(or `"tuning": {"enabled": false}`); the buttons keep working without moving the frequency.

## Configuration

`config.json` is created on first run and is safe to edit. Restart the tool after changes.

| Key | Default | Meaning |
|---|---|---|
| `sdrconnect.url` | `ws://127.0.0.1:5454` | SDRconnect WebSocket endpoint |
| `sdrconnect.device` | `primary` | `primary` or `secondary` (dual-tuner RSPduo) |
| `device.serial` | `null` | Pick one RC-28 when several are attached |
| `device.invert_dial` | `false` | Reverse dial direction |
| `device.velocity_cap` | `12` | Max clicks applied per report (lower = calmer dial) |
| `tuning.enabled` | `true` | Set to `false` to ignore the dial (buttons only) |
| `tuning.steps_hz` | see file | Step list for the dial |
| `tuning.default_step_hz` | `1000` | Starting step |
| `tuning.flush_hz` | `25` | Max VFO updates per second |
| `tuning.fine_factor` | `10` | Divisor used by `fine_hold` |
| `tuning.min_hz` / `max_hz` | `1000` / `2000000000` | Tuning clamps |
| `tuning.center_offset_hz` | `0` | Offset added by `center_to_vfo` (e.g. `10000` to keep the VFO off the DC spike at high sample rates) |
| `leds.enabled` | `false` | Drive the RC-28 LEDs (see sharing notes) |
| `modes` | LSB…WFM | Order used by `mode_next` / `mode_prev` |
| `bands` | amateur bands | Targets for `band_next` / `band_prev` |
| `status_interval_s` | `60` | Periodic status log line |

## CLI

```bash
.venv/bin/python -m rc28 [options]

  --config PATH     use another config file
  --url URL         override the WebSocket URL
  --step HZ         starting tuning step (e.g. 100)
  --serial SERIAL   choose an RC-28
  --dry-run         no SDRconnect; log what would be tuned
  --leds            drive the RC-28 LEDs (off by default)
  --no-leds         never drive the LEDs
  --no-tune         ignore the dial; buttons only (e.g. SDRReceiver tunes SDRconnect)
  -v, --verbose     log every HID report (great for diagnosis)
  --list-devices    list attached RC-28s
```

Useful diagnostics:

```bash
.venv/bin/python tools/selftest.py     # parser + tuning math, no hardware
.venv/bin/python tools/monitor.py      # raw HID dump; turn the dial and watch
```

## Start at login (optional)

Double-click **`install-autostart.command`**. It installs
`~/Library/LaunchAgents/com.rc28.sdrconnect.plist` and starts the bridge. Logs go to
`~/Library/Logs/rc28-sdrconnect.log`. Remove it with `uninstall-autostart.command`.

Do not run `run.command` and the LaunchAgent at the same time; a second instance exits with
`Another rc28 instance is already running.`

Background agents cannot show permission prompts, so add the virtualenv Python to
**System Settings → Privacy & Security → Input Monitoring**:

```
/path/to/this/folder/.venv/bin/python
```

## Troubleshooting

**No reaction to the dial, but the process starts.**
macOS blocks HID input until the controlling app has *Input Monitoring* permission. Open
**System Settings → Privacy & Security → Input Monitoring** and enable **Terminal** (when started
with `run.command`) or the Python binary (when started as a LaunchAgent). Quit and relaunch.
`tools/monitor.py` is the quickest way to check: if it stays silent while you turn the dial,
permission is the likely cause.

**`SDRconnect was not reachable` / keeps retrying.**
SDRconnect must be running and its WebSocket server enabled on port 5454. Check with
`lsof -nP -iTCP:5454 -sTCP:LISTEN`. If you changed the port, update `sdrconnect.url`.

**`HID shared mode unavailable` in the log.**
The installed `hidapi` is too old to open the device non-exclusively. Re-run `setup.command` (or
`.venv/bin/python -m pip install -U hidapi`) so other apps are not locked out.

**Dial feels too fast or too slow.**
Lower `device.velocity_cap` (e.g. `4`) for a calmer knob, or set it to `1` for exactly one step per
report. Edit `tuning.steps_hz` to change the available steps.

**Dial turns the wrong way.**
Set `device.invert_dial` to `true`.

**The tool exits when I close the Terminal window.**
That is expected for `run.command`. Use the LaunchAgent for a background service.

**Frequency jumps after SDRconnect was closed and reopened.**
While disconnected, pending dial movement is dropped; tuning resumes from SDRconnect's current VFO
when the connection returns.

## How it works

- **Device**: Icom RC-28, USB `0c26:001e`. It exposes 32-byte HID input/output reports with no
  report IDs. Bytes: `[0]=0x01`, `[1]=velocity`, `[3]=direction (1=CW, 2=CCW)`, `[5]=buttons`
  (active-low: bit0 PTT, bit1 F-1, bit2 F-2). LEDs are written as `[0x01][mask]` with the mask
  active-low: bit0 TX, bit1 F-1, bit2 F-2, bit3 LINK.
- **Tuning**: the API only sets absolute frequencies, so dial deltas are accumulated and applied
  against the last known VFO at up to `flush_hz` updates per second. SDRconnect's
  `property_changed` pushes keep the local copy in sync (including changes made in the UI).
- **SDRconnect**: WebSocket JSON, `set_property` / `get_property` on `device_vfo_frequency`,
  `demodulator`, `audio_mute`, `squelch_enable`, `device_center_frequency`.

Protocol details were cross-checked against the RC-28 HID report descriptor and the open-source
[wfview](https://gitlab.com/eliggett/wfview) and
[FlexRC-28](https://github.com/CerberusSolutions/FlexRC-28) implementations. SDRconnect's API is
documented in SDRplay's *SDRconnect WebSocket API* specification.

## Limitations

- SDRconnect is receive-only, so the RC-28 PTT is used as an audio mute (configurable).
- The dial controls the VFO, not the waterfall zoom; stop the stream and the knob simply has no
  effect until SDRconnect can accept frequency changes.
- One RC-28 instance drives one SDRconnect VFO (`primary` by default).

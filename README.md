# Dabdeck

Control a Dr. Dabber Switch² from a Windows PC over Bluetooth: press a hotkey to start a session, and
hear a jingle when it has reached temperature. By Spunworks, MIT licensed.

Unofficial. Not made by, endorsed by or affiliated with Dr. Dabber. Dr. Dabber says that using
third-party apps may void the warranty; you use this at your own risk.

- **Hotkey starts a session.** `Ctrl+Alt+D` starts heating on the profile the unit is set to.
  `Ctrl+Alt+Shift+D` stops it.
- **Sound when it is ready.** A jingle plays when the live temperature reaches the profile's target,
  also for sessions started from the unit's own button.

| Unit | State |
| --- | --- |
| Switch² | Built and used daily on one (hardware V2.0.0). |
| Switch GO | Not tested: nobody has run this on one yet. See [Switch GO](#switch-go). |

## What you need

- Windows 10 or 11 with Bluetooth. The hotkeys and the sounds use Windows calls, so it does not run
  on macOS or Linux.
- [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12 or newer by itself).

## Install and first run

```powershell
git clone https://github.com/Spunworks/dabdeck.git
cd dabdeck
uv sync
```

1. Close the Dr. Dabber app in Chrome and on your phone. The unit talks to one app at a time.
2. Wake the unit with its button.
3. Check the PC can hear it:

   ```powershell
   uv run python -m dabdeck scan
   ```

   It prints the unit's name and model. `scan -v` also lists every other Bluetooth device it heard.
4. Check the PC can read it (this sends nothing that heats):

   ```powershell
   uv run python -m dabdeck watch --seconds 30
   ```

   You should see `connected to ...` and then `the unit reported its state`, among lines of `rx`
   packets (`watch` prints every packet it gets).
5. Run it and press `Ctrl+Alt+D`:

   ```powershell
   uv run python -m dabdeck
   ```

That holds the terminal until you press `Ctrl+C`. To run it with no window and get the prompt
back, start `pythonw` from the repo folder:

```powershell
Start-Process .venv\Scripts\pythonw.exe -ArgumentList '-m', 'dabdeck'
```

and to stop that one:

```powershell
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object CommandLine -match '-m dabdeck' | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
```

Only one copy runs at a time; a second one says so in the log and exits.

## Settings

Copy `config.example.toml` to `config.toml` and change what you like. Every line is optional.

- `start_hotkey`, `stop_hotkey`: for example `"ctrl+alt+d"`, `"ctrl+shift+f9"`. Modifiers are `ctrl`,
  `alt`, `shift`, `win`; keys are letters, digits, `f1` to `f24` and a few named ones (`space`,
  `insert`, `pause`, ...).
- `ready_sound`: a `.wav` file, or a folder of them. A folder is played in random order, each file
  once before any comes round again, and a wav dropped in the folder joins in. Left out, it is the
  `sounds/ready` folder here.
- `ready_repeat`: how many times in a row the ready sound plays. The stop hotkey quiets it.
- `start_sound`, `error_sound`: any `.wav`; an empty string turns that sound off.
- `ready_margin_f`, `ready_margin_c`: how many degrees under the target still counts as ready.

The log (`dabdeck.log`) and every session's temperature readings (`sessions.jsonl`) go to the `data`
folder next to this file. Set `DABDECK_DATA` to use another folder. `-v` logs every packet.

## How it behaves

- **Heating starts only from a key press.** Nothing in this app starts a session by itself.
- **One app at a time.** While Dabdeck is connected, the phone app cannot connect, and the other way
  round. Stop Dabdeck when you want the official app.
- **A sleeping unit cannot be woken from the PC.** It shuts off by itself (its auto shut-off time,
  15 minutes after its last activity on the unit this was built with; a connect counts as activity)
  and stops answering Bluetooth. Wake it with its button;
  Dabdeck hears it within a few seconds, connects (4 to 8 seconds), and knows what the unit is set to
  about half a second later. A hotkey pressed while nothing is connected plays the error sound.
- **Firmware updates and factory reset stay in the official app.** Dabdeck never sends either.

## When it does not work

Look at `data/dabdeck.log` first.

| The log says | What it means |
| --- | --- |
| `hotkey ignored: no unit connected` | The unit is asleep, out of range, or another app holds it. Wake it, close the other app, wait for `connected to ...`. |
| `hotkey ... is taken by another program` | Pick another hotkey in `config.toml`. |
| `connection failed: no answer within 20 s` | The unit went back to sleep or out of range, or another app took it. |
| `... is not a unit this app knows` | It was found by name, but it has neither model's Bluetooth channels. |
| `the unit has sent no state ...` | Connected, but no status packet came. Run `watch --seconds 30 -v` and see [Switch GO](#switch-go). |
| nothing after `looking for a unit` | Nothing is advertising. Check Bluetooth is on, then `scan -v`. |

## Switch GO

The Switch GO's Bluetooth service and channels below come from the official web app's code, and the
packets are assumed to be the same as the Switch²'s. None of it has been run on a real GO. To find
out, in this order:

1. `uv run python -m dabdeck scan` should print your unit with `SwitchGo`.
2. `uv run python -m dabdeck watch --seconds 30 -v` should print `connected to ... (SwitchGo)`, then
   lines of `rx` packets, then `the unit reported its state`. A status packet starts with `a9`.
3. Leave `watch` running a little longer (`--seconds 120`) and start a session with the unit's own
   button. The log should say `session started`, then `ready at ...` when it is hot.
4. Only then try the hotkey with the normal `uv run python -m dabdeck`.

If step 2 connects but never reports its state, the GO's status packet differs: compare the `rx`
lines with the status row in the table below and adjust `parse_status` and `settings_packet` in
`dabdeck/protocol.py`. If step 1 finds nothing, `scan -v` shows what the unit advertises; the
service and channel IDs live in `MODELS` in the same file. A fix or a report of what you saw is
welcome as an issue or a pull request.

## Protocol

Read from the official web app (`drdabber.app`, which uses Web Bluetooth). Packets are
`[command, length, payload..., command]`: plain bytes, no checksum, no encryption.

| Model | Find by service | Unit -> app (notify) | App -> unit (write, no response) |
| --- | --- | --- | --- |
| Switch² | `fee7` | `fec2` | `fec1` |
| Switch GO | `55e4` | `49535343-1e4d-4bd9-ba61-23c647249616` | `49535343-8841-43f4-a8d4-ecbe34729bb3` |

From the unit:

| Cmd | Meaning | Bytes |
| --- | --- | --- |
| 163 | preset temperature | `[2]` preset, `[3..4]` °F, `[5..6]` °C |
| 165 | preset heating profile | `[2]` preset, `[3]` profile (161 Steady, 177 Ascent, 193 Descent, 209 Valley, 225 Hill, 241 Custom) |
| 167 | preset hold time | `[2]` preset, `[3..4]` seconds |
| 169 | status | `[2]` temp shift (signed), `[3]` preset, `[6]` light mode, `[7]` session, `[8]` auto shut-off, `[10..11]` live temp, `[12]` unit (15 = F), `[13]` seconds left, `[14]` haptic (170 = on), `[15]` extend, `[16]` battery %, `[17]` charging (170 = yes), `[18]` brightness |
| 225 | health | `[2]` device, `[3]` battery, `[4]` PCB, `[5]` chamber |
| 241 | cleaning assist | `[2]` state, `[3]` seconds left |
| 162 | usage totals | several layouts by length |

To the unit:

| Cmd | Meaning | Bytes |
| --- | --- | --- |
| 177 | clock sync (sent on connect) | year hi, year lo, month, day, hour, minute (UTC) |
| 179 | set preset temperature | preset, °F hi, lo, °C hi, lo |
| 181 | set preset heating profile | preset, profile |
| 183 | set preset hold time | preset, seconds hi, lo |
| 185 | settings, all at once | `0, preset, 0, 0, light mode, 0, auto shut-off, unit, session (170 start / 0 stop), haptic, extend, brightness, temp shift, 0, 0, 0, 0` |
| 186 / 187 | custom heating profile, points 1-3 / 4-6 | preset, then per point °F hi, lo, °C hi, lo, seconds |
| 198 | cleaning assist | 170 start / 0 stop |
| 178 | request usage totals | 255 |
| 184 | factory reset | not used here |

Dabdeck itself sends only 177 and 185. The rest is listed for whoever builds on this.

Connecting (measured on a Switch², 2026-12-05): once the app listens on the notify channel, the unit
sends status (169) twice a second by itself. It answers the clock sync (177) with a burst of
everything it holds, about 35 packets over 6 to 7 seconds: 161 (its clock), 162 x3, 163 x5, 165 x5,
167 x5, 170 and 171 x5 each (custom profile points), 173 to 175, 193 (the unit's name, text), 194, 195
and 196 (model name, text). It sends no status during the burst, and a second clock sync starts the
burst again. So Dabdeck takes the first status, then sends the clock sync once, and never repeats it.
A start sent during the burst heated as fast as one sent outside it (one session each way).

During a session (measured on the same unit): the status's session byte is 170, and "seconds left"
stays at the profile's hold time while the unit heats, then counts down once it is at temperature;
the session ends at 0. A 440 °F profile with a 10 second hold ran about 32 seconds from a cold start.

Light modes run 0-37 by number (names in `dabdeck/protocol.py`). The settings packet carries every
setting, so the app echoes back the unit's last status and changes only the field it means to.

## Sounds

The three jingles in `sounds/ready` are Spunworks originals and come under this repo's license. Their
notes are in `sounds/src` as JSON (tempo, tracks, notes as `[start beat, length in beats, pitch,
velocity]`), written for Fontbard, Spunworks' own music tool, and played by its built-in chip
voices. Put only sounds you may share in `sounds/ready`; your own go anywhere else, named by
`ready_sound`.

## Develop

```powershell
uv run pytest -q
```

- `dabdeck/protocol.py`: packet layouts and the two models. No Bluetooth in it, fully tested.
- `dabdeck/ready.py`: decides when a session has reached temperature.
- `dabdeck/hotkeys.py`: global hotkeys (`RegisterHotKey`).
- `dabdeck/app.py`: scanning, the connection, sounds, the commands.
- `tests/`: no test needs a unit or a radio.
- `AGENTS.md`: the rules for a coding agent working in this repo.

## License

MIT, see `LICENSE`. "Dr. Dabber" and "Switch" are their owner's names, used here only to say what
this works with.

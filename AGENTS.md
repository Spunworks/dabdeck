# Dabdeck: rules for a coding agent

Dabdeck drives a heating device over Bluetooth from a Windows PC. Read `README.md` first: it holds
the behaviour, the protocol tables and the Switch GO check steps.

## Never

- Never start a session yourself. Heating starts only from the person's own key press. Do not send a
  synthetic hotkey, do not call `set_session(True)` against a real unit, and do not write a settings
  packet (command 185) with the session byte set from a script, a test or a probe.
- Never send a factory reset (184) or anything firmware related. Those stay in the official app.
- Never add a feature that starts or lengthens heating on a timer, on connect, or on any event other
  than a key press.

## Safe to do

- `uv run pytest -q`: the tests use fake clients, no radio, no unit.
- `uv run python -m dabdeck scan` (add `-v` to list every device heard): listens only.
- `uv run python -m dabdeck watch --seconds 30 -v`: connects, sends only the clock sync, prints
  every packet. A unit talks to one app at a time, so stop a running Dabdeck first (the README has the
  command) and start it again after.
- Read `data/dabdeck.log` and `data/sessions.jsonl`.

## How to work here

- Windows only (`winsound`, `RegisterHotKey`). Python 3.12+, `uv sync`, no build step.
- A change to packet handling goes with a test in `tests/test_protocol.py`; a change to the
  connection or the hotkey path goes with one in `tests/test_state.py` (see its `FakeClient`).
- asyncio timers under about 16 ms fire at once on Windows; keep test waits at 50 ms or more.
- Keep `README.md` true: when behaviour or a measured fact changes, change the README in the same
  commit. Say what was measured on a real unit and what is assumed.
- Another model (Switch GO or newer): add it to `MODELS` in `dabdeck/protocol.py`, check it with
  `watch -v` on the real unit before touching `settings_packet`, and write down what you saw.
- `config.toml` and `data/` are the person's own and are not committed.

"""Dabdeck: start a session from a hotkey, hear a sound when it is ready."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import logging
import os
import random
import sys
import threading
import time
import tomllib
import winsound
from dataclasses import asdict, dataclass
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from .hotkeys import HotkeyListener
from .protocol import (
    MODELS, Model, Status, clock_sync_packet, parse_preset_temp, parse_status,
    settings_packet,
)
from .ready import ReadyDetector

log = logging.getLogger("dabdeck")

ROOT = Path(__file__).resolve().parent.parent
# The log and the session readings sit in the repo folder, not in %LOCALAPPDATA%: Windows gives a program started
# from a packaged (MSIX) app, such as a terminal or editor from the Store, its own copy of that folder, so two
# starts of this app wrote to two different places and a watcher read an empty log (2026-12-04).
DATA_DIR = Path(os.environ.get("DABDECK_DATA") or ROOT / "data")
NAME_HINTS = ("switch", "dabber")
CONNECT_TIMEOUT = 20.0  # seconds; bleak's own 10 ran out on the first real try
SCAN_SECONDS = 6.0  # one look for a unit; it ends the moment a unit is heard
SCAN_REST = 3.0  # pause between looks: the radio is shared with Bluetooth audio
STATE_FIRST = 3.0  # how long a new connection listens for the unit's state before the clock sync goes out
STATE_WAIT = 12.0  # how long a hotkey press waits for that state: the listen above, then one burst (about 7 s)
STATE_LATE = 20.0  # seconds after the clock sync with still no state: say so in the log


def why(error: BaseException) -> str:
    """One readable line for a failed or dropped connection. A timeout carries no text of its own."""
    if isinstance(error, TimeoutError):
        return (f"no answer within {CONNECT_TIMEOUT:.0f} s "
                "(the unit went to sleep or out of range, or another app took it)")
    text = str(error).strip()
    return f"{type(error).__name__}: {text}" if text else type(error).__name__


@dataclass
class Config:
    start_hotkey: str = "ctrl+alt+d"
    stop_hotkey: str = "ctrl+alt+shift+d"
    ready_sound: str = (ROOT / "sounds" / "ready").as_posix()  # a wav file, or a folder of them
    ready_repeat: int = 1  # how many times in a row the ready sound plays
    start_sound: str = "C:/Windows/Media/Windows Notify System Generic.wav"
    error_sound: str = "C:/Windows/Media/Windows Critical Stop.wav"
    ready_margin_f: int = 5
    ready_margin_c: int = 3

    @classmethod
    def load(cls, path: Path) -> "Config":
        if not path.exists():
            return cls()
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
        known = {key: raw[key] for key in cls.__dataclass_fields__ if key in raw}
        return cls(**known)


_hush = threading.Event()


def play(path: str, repeat: int = 1) -> None:
    """Play a wav file without blocking, ``repeat`` times in a row. An empty path means no sound."""
    if not path:
        return
    if not Path(path).exists():
        log.warning("sound file not found: %s", path)
        return
    if repeat <= 1:
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        return
    # Windows' own no-wait flag plays a file once, so repeats are waiting plays on their own thread.
    _hush.clear()
    threading.Thread(target=_play_times, args=(path, repeat), daemon=True, name="dabdeck-sound").start()


def _play_times(path: str, times: int) -> None:
    for _ in range(times):
        if _hush.is_set():
            return
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_NODEFAULT)


def hush() -> None:
    """Quiet the sounds: a single play is cut off, a repeating one stops after the pass it is on."""
    _hush.set()
    winsound.PlaySound(None, 0)


def sound_files(path: str) -> list[str]:
    """The wav files a sound setting names: the file itself, or every wav in a folder."""
    if not path:
        return []
    if Path(path).is_dir():
        return sorted(str(item) for item in Path(path).glob("*.wav"))
    return [path]


class SoundBag:
    """Hands out a setting's sounds in random order, each one once before any comes round again."""

    def __init__(self, path: str, shuffle=random.shuffle) -> None:
        self.path = path
        self._shuffle = shuffle
        self._left: list[str] = []
        self._last = ""

    def next(self) -> str:
        """The next sound to play, or an empty string when there is none."""
        if not self._left:
            self._left = sound_files(self.path)  # read again each round, so a new file joins in
            self._shuffle(self._left)
            if len(self._left) > 1 and self._left[-1] == self._last:
                self._left.insert(0, self._left.pop())  # never the same sound twice running
            if self.path and not self._left:
                log.warning("no wav files in %s", self.path)
        self._last = self._left.pop() if self._left else ""
        return self._last


def is_unit(device: BLEDevice, adv) -> bool:
    """True when what a scan heard comes from a unit: known by its service, or by its name."""
    services = {uuid.lower() for uuid in adv.service_uuids}
    name = (adv.local_name or device.name or "").lower()
    return bool(services & {model.scan_service for model in MODELS}) or any(hint in name for hint in NAME_HINTS)


async def find_unit(timeout: float = SCAN_SECONDS) -> BLEDevice | None:
    """Scan for a unit and return the moment one is heard.

    A unit advertises only while it is awake and no other app is connected, so a sleeping unit cannot be
    woken from here. The scan used to run its full time before anything looked at what it heard, then rest
    8 s: up to 14 s after the unit woke before a connect even began, and a hotkey pressed in that time did
    nothing (2026-12-04).
    """
    return await BleakScanner.find_device_by_filter(is_unit, timeout=timeout)


def model_of(client: BleakClient) -> Model | None:
    for model in MODELS:
        if client.services.get_characteristic(model.write_char) is not None:
            return model
    return None


class Dabdeck:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.ready = ReadyDetector(config.ready_margin_f, config.ready_margin_c)
        self.ready_sounds = SoundBag(config.ready_sound)
        self.status: Status | None = None
        self._client: BleakClient | None = None
        self._model: Model | None = None
        self._last_logged: tuple | None = None
        self._state = asyncio.Event()  # set while a connected unit has reported its state
        self._wanted: bool | None = None  # the newest press, while one waits for that state

    # -- packets from the unit -------------------------------------------

    def on_packet(self, _char, data: bytearray) -> None:
        packet = bytes(data)
        log.debug("rx %s", packet.hex(" "))
        preset = parse_preset_temp(packet)
        if preset:
            self.ready.set_target(*preset)
            return
        status = parse_status(packet)
        if not status:
            return
        was_active = bool(self.status and self.status.session_active)
        if self.status is None:
            log.info("the unit reported its state (preset %d, battery %d%%)", status.preset, status.battery)
        self.status = status
        self._state.set()
        if status.session_active:
            self._record(status)
        if status.session_active != was_active:
            log.info("session %s", "started" if status.session_active else "ended")
            if not status.session_active:
                hush()
        if self.ready.update(status):
            sound = self.ready_sounds.next()
            log.info("ready at %d%s (target %d), playing %s", status.temp, status.unit,
                     self.ready.target_for(status), Path(sound).name or "nothing")
            play(sound, self.config.ready_repeat)
        summary = (status.session_active, status.temp, status.time_remaining, status.battery)
        if summary != self._last_logged:
            self._last_logged = summary
            log.debug("status %s", status)

    def _record(self, status: Status) -> None:
        """Keep each session's readings, so the ready point can be tuned."""
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        row = {"t": round(time.time(), 2), "target": self.ready.target_for(status), **asdict(status)}
        with (DATA_DIR / "sessions.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")

    # -- commands to the unit --------------------------------------------

    async def set_session(self, on: bool) -> None:
        """Start or stop a session. Only ever called from a hotkey press."""
        if not on:
            hush()  # the stop key also quiets a ready sound that is still repeating
        if not self._link():
            log.warning("hotkey ignored: no unit connected")
            play(self.config.error_sound)
            return
        if not self.status:
            # A unit that has only just connected has not said what it is set to yet, and the packet that
            # starts a session echoes those settings back. A press 4 s after a connect was thrown away
            # (2026-12-05); now it waits for the state instead, which is normally under a second away.
            waiting = self._wanted is not None
            self._wanted = on  # the newest press wins: start, then stop, ends as a stop
            if waiting:
                return  # the press already waiting acts on it
            try:
                await asyncio.wait_for(self._state.wait(), STATE_WAIT)
            except TimeoutError:
                pass
            on, self._wanted = bool(self._wanted), None
        link, status = self._link(), self.status
        if not link or not status:
            log.warning("hotkey ignored: %s",
                        "the unit has not reported its state yet" if link else "the unit disconnected")
            play(self.config.error_sound)
            return
        if status.session_active == on:
            log.info("session already %s", "running" if on else "stopped")
            return
        client, model = link
        packet = settings_packet(status, session=on)
        log.info("%s session (preset %d)", "starting" if on else "stopping", status.preset)
        log.debug("tx %s", packet.hex(" "))
        await client.write_gatt_char(model.write_char, packet, response=False)
        if on:
            play(self.config.start_sound)

    # -- connection ------------------------------------------------------

    def _link(self) -> tuple[BleakClient, Model] | None:
        """The connected unit and its model, or None while there is no connection."""
        if self._client and self._model and self._client.is_connected:
            return self._client, self._model
        return None

    async def run(self) -> None:
        log.info("looking for a unit (close the Dr. Dabber app in Chrome and on the phone)")
        while True:
            device = await find_unit()
            if device is None:
                await asyncio.sleep(SCAN_REST)
                continue
            log.info("found %s, connecting", device.name or device.address)
            try:
                await self._hold_connection(device)
            except Exception as error:  # a dropped link must never end the app
                log.warning("connection failed: %s", why(error))
            await asyncio.sleep(2)

    async def _hold_connection(self, device: BLEDevice) -> None:
        loop = asyncio.get_running_loop()
        gone = asyncio.Event()
        client = BleakClient(device, timeout=CONNECT_TIMEOUT,
                             disconnected_callback=lambda _: loop.call_soon_threadsafe(gone.set))
        async with client:
            model = model_of(client)
            if model is None:
                log.warning("%s is not a unit this app knows", device.name)
                return
            self._client, self._model = client, model
            log.info("connected to %s (%s)", device.name or device.address, model.name)
            try:
                await client.start_notify(model.notify_char, self.on_packet)
                # The unit sends its status twice a second from the moment something listens, so the first
                # one is here within half a second. Take it before the clock sync: the unit answers the
                # clock sync with a burst of every setting it holds (about 35 packets, 6 to 7 s) and sends no
                # status until the burst is over. Sending the clock sync first left the hotkeys dead for
                # those seconds, and sending it again started the burst again (measured 2026-12-05).
                await self._state_or_gone(gone, STATE_FIRST)
                if not gone.is_set():
                    # Same first packet as the official app; the burst carries the preset temperatures.
                    await client.write_gatt_char(model.write_char, clock_sync_packet(), response=False)
                    await self._state_or_gone(gone, STATE_LATE)
                    if self.status is None and not gone.is_set():
                        log.warning("the unit has sent no state %.0f s after connecting; "
                                    "the hotkeys cannot work until it does", STATE_FIRST + STATE_LATE)
                await gone.wait()
            finally:
                self._client = self._model = None
                self.status = None
                self._state.clear()
                log.info("disconnected")

    async def _state_or_gone(self, gone: asyncio.Event, timeout: float) -> None:
        """Wait until the unit has reported its state, the link has dropped, or ``timeout`` seconds have passed."""
        waits = [asyncio.ensure_future(self._state.wait()), asyncio.ensure_future(gone.wait())]
        try:
            await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()


def single_instance() -> bool:
    """True when this is the only running copy."""
    ctypes.windll.kernel32.CreateMutexW(None, False, "Spunworks.Dabdeck")
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def setup_logging(verbose: bool) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(DATA_DIR / "dabdeck.log", encoding="utf-8")]
    if sys.stderr is not None:  # pythonw has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )
    logging.getLogger("bleak").setLevel(logging.WARNING)


async def cmd_scan(verbose: bool = False) -> int:
    """Say whether a unit is in range. With ``verbose``, list every Bluetooth device heard."""
    found = await BleakScanner.discover(timeout=8, return_adv=True)
    wanted = {model.scan_service: model.name for model in MODELS}
    hits = 0
    for device, adv in sorted(found.values(), key=lambda pair: -pair[1].rssi):
        services = {uuid.lower() for uuid in adv.service_uuids}
        name = adv.local_name or device.name or ""
        match = next((wanted[s] for s in services if s in wanted), None)
        if match or any(hint in name.lower() for hint in NAME_HINTS):
            hits += 1
            print(f"{name or '(no name)'}  {match or 'matched by name'}  rssi {adv.rssi}")
        elif verbose:
            print(f"  other: {name or '(no name)'}  rssi {adv.rssi}  services {' '.join(sorted(services)) or '-'}")
    if not hits:
        print(f"no unit found among {len(found)} Bluetooth devices"
              + ("" if verbose else " (scan -v lists them)"))
    return 0 if hits else 1


async def cmd_watch(app: Dabdeck, seconds: float) -> int:
    """Connect, print what the unit reports, send nothing but the clock sync."""
    task = asyncio.create_task(app.run())
    await asyncio.sleep(seconds)
    task.cancel()
    return 0 if app.ready.targets or app.status else 1


async def cmd_run(app: Dabdeck) -> int:
    loop = asyncio.get_running_loop()
    keys = HotkeyListener()
    keys.add(app.config.start_hotkey,
             lambda: asyncio.run_coroutine_threadsafe(app.set_session(True), loop))
    keys.add(app.config.stop_hotkey,
             lambda: asyncio.run_coroutine_threadsafe(app.set_session(False), loop))
    keys.start()
    for text in keys.failed:
        log.error("hotkey %s is taken by another program", text)
    log.info("start: %s   stop: %s", app.config.start_hotkey, app.config.stop_hotkey)
    try:
        await app.run()
    finally:
        keys.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dabdeck", description=__doc__)
    parser.add_argument("command", nargs="?", default="run", choices=("run", "scan", "watch"))
    parser.add_argument("--seconds", type=float, default=20, help="how long 'watch' listens")
    parser.add_argument("--config", type=Path, default=ROOT / "config.toml")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    setup_logging(args.verbose or args.command == "watch")
    if args.command == "scan":
        return asyncio.run(cmd_scan(args.verbose))
    app = Dabdeck(Config.load(args.config))
    if args.command == "watch":
        return asyncio.run(cmd_watch(app, args.seconds))
    if not single_instance():
        log.error("dabdeck is already running")
        return 1
    try:
        return asyncio.run(cmd_run(app))
    except KeyboardInterrupt:
        return 0

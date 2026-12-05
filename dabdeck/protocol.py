"""Packet layout for Dr. Dabber Switch2 / Switch GO units.

Read from the official web app (drdabber.app). Every packet is
``[command, length, payload..., command]``: the command byte opens and closes
it, and ``length`` counts the whole packet. No checksum, no encryption.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

# Commands the unit sends.
PKT_PRESET_TEMP = 163  # [163, len, preset, tempF hi, tempF lo, tempC hi, tempC lo]
PKT_STATUS = 169
PKT_HEALTH = 225  # [225, len, device, battery, pcb, chamber]

# Commands the unit accepts.
CMD_CLOCK_SYNC = 177
CMD_SETTINGS = 185

ON = 170  # the unit's "true" byte (0xAA)
UNIT_F = 15
UNIT_C = 12

LIGHT_MODES = {
    0: "Stealth", 1: "Calm", 2: "Purple", 3: "Blue", 4: "Cyan", 5: "Green",
    6: "Yellow", 7: "Orange", 8: "Red", 9: "Pink", 10: "Cali Sunset",
    11: "Purple Haze", 12: "Northern Lights", 13: "Vegas Nights",
    14: "Blue Dream", 15: "Strawberry Cough", 16: "Florida Groves",
    17: "Lime Light", 18: "Candy Cane", 19: "Deck the Halls",
    24: "Blue Cheese", 25: "Golden Goat", 26: "Grape Ape", 27: "Miami Vice",
    28: "Purple Urkle", 29: "Candy Corn", 30: "Redrum", 31: "Skull & Bones",
    32: "Witches Brew", 33: "Jack-O-Lantern", 34: "Poinsettia", 35: "Icicles",
    36: "Sleigh Bells", 37: "Wintergreen",
}

HEATING_PROFILES = {
    161: "Steady", 177: "Ascent", 193: "Descent", 209: "Valley", 225: "Hill",
    241: "Custom",
}


@dataclass(frozen=True)
class Model:
    name: str
    scan_service: str  # advertised, used to find the unit
    notify_char: str  # unit -> app
    write_char: str  # app -> unit


def _short(uuid16: str) -> str:
    return f"0000{uuid16}-0000-1000-8000-00805f9b34fb"


# The official app talks over what its code calls the "demo" service.
SWITCH2 = Model(
    name="Switch2",
    scan_service=_short("fee7"),
    notify_char=_short("fec2"),
    write_char=_short("fec1"),
)
SWITCH_GO = Model(
    name="SwitchGo",
    scan_service=_short("55e4"),
    notify_char="49535343-1e4d-4bd9-ba61-23c647249616",
    write_char="49535343-8841-43f4-a8d4-ecbe34729bb3",
)
MODELS = (SWITCH2, SWITCH_GO)


@dataclass(frozen=True)
class Status:
    """One status packet (command 169)."""

    temp_shift: int  # signed, degrees added for this session
    preset: int  # active profile, 1-5 (0 = custom temperature)
    light_mode: int
    session: int  # non-zero while a session runs
    auto_shut_off: int
    temp: int  # live temperature, in ``unit``
    unit_raw: int  # 15 = F, anything else = C
    time_remaining: int  # seconds
    haptic: bool
    extend: int
    battery: int  # percent
    charging: bool
    brightness: int

    @property
    def unit(self) -> str:
        return "F" if self.unit_raw == UNIT_F else "C"

    @property
    def session_active(self) -> bool:
        return self.session != 0


def parse_status(data: bytes) -> Status | None:
    """Decode a status packet, or None when ``data`` is not one."""
    if len(data) < 19 or data[0] != PKT_STATUS:
        return None
    shift = data[2] - 256 if data[2] > 127 else data[2]
    return Status(
        temp_shift=shift,
        preset=data[3],
        light_mode=data[6],
        session=data[7],
        auto_shut_off=data[8],
        temp=data[10] << 8 | data[11],
        unit_raw=data[12],
        time_remaining=data[13],
        haptic=data[14] == ON,
        extend=data[15],
        battery=data[16],
        charging=data[17] == ON,
        brightness=data[18],
    )


def parse_preset_temp(data: bytes) -> tuple[int, int, int] | None:
    """Decode a preset temperature packet into (preset, temp_f, temp_c)."""
    if len(data) < 7 or data[0] != PKT_PRESET_TEMP:
        return None
    return data[2], data[3] << 8 | data[4], data[5] << 8 | data[6]


def clock_sync_packet(now: datetime | None = None) -> bytes:
    """The packet the official app sends right after it connects."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return bytes([
        CMD_CLOCK_SYNC, 9, now.year >> 8, now.year & 255,
        now.month, now.day, now.hour, now.minute, CMD_CLOCK_SYNC,
    ])


def settings_packet(status: Status, *, session: bool) -> bytes:
    """Build the settings packet that starts or stops a session.

    The unit takes every setting in one packet, so each field other than the
    session flag is echoed back from the unit's own last status. Out-of-range
    values fall back the same way the official app does.
    """
    preset = status.preset if 0 <= status.preset <= 5 else 1
    light = status.light_mode if 0 <= status.light_mode <= 37 else 1
    brightness = status.brightness if 0 <= status.brightness <= 100 else 100
    unit = UNIT_F if status.unit_raw == UNIT_F else UNIT_C
    # A new session starts with no extension and no temperature shift.
    extend = 0 if session else status.extend
    shift = 0 if session else status.temp_shift
    return bytes([
        CMD_SETTINGS, 20, 0, preset, 0, 0, light, 0,
        status.auto_shut_off, unit, ON if session else 0,
        ON if status.haptic else 0, extend, brightness, shift & 255,
        0, 0, 0, 0, CMD_SETTINGS,
    ])

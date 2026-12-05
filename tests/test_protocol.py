from datetime import datetime, timezone

import pytest

from dabdeck.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse_hotkey
from dabdeck.protocol import (
    ON, UNIT_C, UNIT_F, clock_sync_packet, parse_preset_temp, parse_status,
    settings_packet,
)
from dabdeck.ready import ReadyDetector


def status_packet(**over) -> bytes:
    """A status packet as the unit sends it, with fields set by name."""
    fields = dict(shift=0, preset=2, light=11, session=0, auto_off=10, temp=75,
                  unit=UNIT_F, remaining=0, haptic=ON, extend=0, battery=80,
                  charging=0, brightness=60)
    fields.update(over)
    data = bytearray(20)
    data[0], data[1], data[19] = 169, 20, 169
    data[2] = fields["shift"] & 255
    data[3] = fields["preset"]
    data[6] = fields["light"]
    data[7] = fields["session"]
    data[8] = fields["auto_off"]
    data[10], data[11] = fields["temp"] >> 8, fields["temp"] & 255
    data[12] = fields["unit"]
    data[13] = fields["remaining"]
    data[14] = fields["haptic"]
    data[15] = fields["extend"]
    data[16] = fields["battery"]
    data[17] = fields["charging"]
    data[18] = fields["brightness"]
    return bytes(data)


def test_parse_status_reads_every_field():
    status = parse_status(status_packet(temp=545, session=ON, remaining=30, shift=-10))
    assert status.temp == 545
    assert status.unit == "F"
    assert status.session_active
    assert status.time_remaining == 30
    assert status.temp_shift == -10
    assert status.preset == 2
    assert status.light_mode == 11
    assert status.haptic and not status.charging
    assert status.battery == 80 and status.brightness == 60


def test_parse_status_rejects_other_packets():
    assert parse_status(bytes([225, 7, 0, 0, 0, 0, 225])) is None
    assert parse_status(bytes([169, 5, 0, 0, 169])) is None


def test_parse_preset_temp():
    assert parse_preset_temp(bytes([163, 8, 3, 0x02, 0x26, 0x01, 0x20, 163])) == (3, 550, 288)


def test_start_packet_matches_the_official_app_layout():
    status = parse_status(status_packet(preset=3, light=12, auto_off=15, brightness=70))
    packet = settings_packet(status, session=True)
    assert packet == bytes([185, 20, 0, 3, 0, 0, 12, 0, 15, UNIT_F, ON, ON, 0, 70, 0,
                            0, 0, 0, 0, 185])


def test_start_keeps_the_unit_settings_and_clears_session_tweaks():
    status = parse_status(status_packet(unit=UNIT_C, haptic=0, extend=4, shift=20))
    packet = settings_packet(status, session=True)
    assert packet[9] == UNIT_C
    assert packet[10] == ON
    assert packet[11] == 0  # haptic stays off
    assert packet[12] == 0 and packet[14] == 0  # no extend, no shift on a new session


def test_stop_packet_clears_the_session_flag_only():
    status = parse_status(status_packet(session=ON, extend=2, shift=-5))
    packet = settings_packet(status, session=False)
    assert packet[10] == 0
    assert packet[12] == 2
    assert packet[14] == (-5 & 255)


def test_out_of_range_values_fall_back_like_the_official_app():
    status = parse_status(status_packet(preset=9, light=99, brightness=200))
    packet = settings_packet(status, session=True)
    assert (packet[3], packet[6], packet[13]) == (1, 1, 100)


def test_clock_sync_packet():
    moment = datetime(2026, 12, 4, 21, 30, tzinfo=timezone.utc)
    assert clock_sync_packet(moment) == bytes([177, 9, 2026 >> 8, 2026 & 255, 12, 4, 21, 30, 177])


def feed(detector: ReadyDetector, **over) -> bool:
    return detector.update(parse_status(status_packet(**over)))


def test_ready_fires_once_when_the_target_is_reached():
    detector = ReadyDetector(margin_f=5)
    detector.set_target(2, 550, 288)
    assert not feed(detector, session=0, temp=75)
    assert not feed(detector, session=ON, temp=200)
    assert not feed(detector, session=ON, temp=544)
    assert feed(detector, session=ON, temp=545)
    assert not feed(detector, session=ON, temp=550)


def test_ready_fires_again_on_the_next_session():
    detector = ReadyDetector()
    detector.set_target(2, 550, 288)
    assert feed(detector, session=ON, temp=550)
    assert not feed(detector, session=0, temp=300)
    assert feed(detector, session=ON, temp=548)


def test_ready_uses_celsius_and_the_session_shift():
    detector = ReadyDetector(margin_c=3)
    detector.set_target(2, 550, 288)
    assert not feed(detector, session=ON, unit=UNIT_C, temp=290, shift=10)
    assert feed(detector, session=ON, unit=UNIT_C, temp=295, shift=10)


def test_ready_without_a_known_target_waits_for_the_temperature_to_level():
    detector = ReadyDetector()
    readings = [80, 200, 400, 520, 548, 549, 550]
    fired = [feed(detector, session=ON, temp=temp) for temp in readings]
    assert fired == [False, False, False, False, False, False, False]
    assert feed(detector, session=ON, temp=550)


def test_parse_hotkey():
    assert parse_hotkey("ctrl+alt+d") == (MOD_CONTROL | MOD_ALT, ord("D"))
    assert parse_hotkey("Ctrl + Alt + Shift + F9") == (MOD_CONTROL | MOD_ALT | MOD_SHIFT, 0x78)
    with pytest.raises(ValueError):
        parse_hotkey("hyper+d")


def test_why_names_a_failure_that_carries_no_text():
    from dabdeck.app import why

    assert "no answer within 20 s" in why(TimeoutError())
    assert why(OSError("radio off")) == "OSError: radio off"
    assert why(RuntimeError()) == "RuntimeError"

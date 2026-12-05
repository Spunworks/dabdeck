"""A unit that has only just connected: asking for its state, and hotkey presses that come before it."""

import asyncio
import logging
from types import SimpleNamespace

import pytest

from dabdeck import app
from dabdeck.protocol import ON, SWITCH2, clock_sync_packet
from test_protocol import status_packet


class FakeClient:
    """Stands in for bleak's client: records what is written, hands packets to the app on request."""

    def __init__(self, device=None, timeout=None, disconnected_callback=None):
        self.written: list[bytes] = []
        self.is_connected = True
        self.notify = None
        self._on_gone = disconnected_callback
        self.services = self

    def get_characteristic(self, uuid):
        return uuid if uuid == SWITCH2.write_char else None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.is_connected = False

    async def start_notify(self, _char, callback):
        self.notify = callback

    async def write_gatt_char(self, _char, data, response=False):
        self.written.append(bytes(data))

    def drop(self):
        self.is_connected = False
        self._on_gone(self)


@pytest.fixture
def sounds(monkeypatch):
    """Record the sounds asked for, play nothing."""
    played = []
    monkeypatch.setattr(app, "play", lambda path, repeat=1: played.append(path))
    monkeypatch.setattr(app, "hush", lambda: None)
    return played


def connected(deck: app.Dabdeck) -> FakeClient:
    client = FakeClient()
    deck._client, deck._model = client, SWITCH2
    return client


def new_deck() -> app.Dabdeck:
    return app.Dabdeck(app.Config(start_sound="start.wav", error_sound="error.wav"))


async def ticks(count: int = 5) -> None:
    for _ in range(count):
        await asyncio.sleep(0)


def test_a_press_right_after_connecting_waits_for_the_state(sounds, caplog):
    caplog.set_level(logging.INFO, logger="dabdeck")

    async def scene():
        deck = new_deck()
        client = connected(deck)
        press = asyncio.create_task(deck.set_session(True))
        await ticks()
        assert client.written == []  # nothing is sent before the unit has said what it is set to
        deck.on_packet(None, bytearray(status_packet(preset=3, battery=71)))
        await press
        return client

    client = asyncio.run(scene())
    assert len(client.written) == 1
    assert client.written[0][0] == 185 and client.written[0][3] == 3 and client.written[0][10] == ON
    assert sounds == ["start.wav"]
    assert "the unit reported its state (preset 3, battery 71%)" in caplog.text
    assert "hotkey ignored" not in caplog.text


def test_a_press_gives_up_when_no_state_comes(sounds, caplog, monkeypatch):
    monkeypatch.setattr(app, "STATE_WAIT", 0.1)

    async def scene():
        deck = new_deck()
        client = connected(deck)
        await deck.set_session(True)
        assert deck._wanted is None  # the next press starts a new wait
        return client

    assert asyncio.run(scene()).written == []
    assert sounds == ["error.wav"]
    assert "hotkey ignored: the unit has not reported its state yet" in caplog.text


def test_a_unit_that_drops_during_the_wait_is_named_as_gone(sounds, caplog, monkeypatch):
    monkeypatch.setattr(app, "STATE_WAIT", 0.1)

    async def scene():
        deck = new_deck()
        client = connected(deck)
        press = asyncio.create_task(deck.set_session(True))
        await ticks()
        client.is_connected = False
        await press
        return client

    assert asyncio.run(scene()).written == []
    assert sounds == ["error.wav"]
    assert "hotkey ignored: the unit disconnected" in caplog.text


def test_presses_while_waiting_start_one_session(sounds):
    async def scene():
        deck = new_deck()
        client = connected(deck)
        presses = [asyncio.create_task(deck.set_session(True)) for _ in range(3)]
        await ticks()
        deck.on_packet(None, bytearray(status_packet()))
        await asyncio.gather(*presses)
        return client

    assert len(asyncio.run(scene()).written) == 1
    assert sounds == ["start.wav"]


def test_stop_pressed_while_a_start_waits_wins(sounds, caplog):
    caplog.set_level(logging.INFO, logger="dabdeck")

    async def scene():
        deck = new_deck()
        client = connected(deck)
        start = asyncio.create_task(deck.set_session(True))
        await ticks()
        stop = asyncio.create_task(deck.set_session(False))
        await ticks()
        deck.on_packet(None, bytearray(status_packet(session=0)))
        await asyncio.gather(start, stop)
        return client

    assert asyncio.run(scene()).written == []  # no heat: the unit was idle and the last press said stop
    assert sounds == []
    assert "session already stopped" in caplog.text


def test_a_press_with_the_state_known_acts_at_once(sounds):
    async def scene():
        deck = new_deck()
        client = connected(deck)
        deck.on_packet(None, bytearray(status_packet()))
        await deck.set_session(True)
        return client

    assert len(asyncio.run(scene()).written) == 1


def test_the_first_state_of_a_connection_is_logged_once(caplog):
    caplog.set_level(logging.INFO, logger="dabdeck")
    deck = new_deck()
    for battery in (80, 79, 78):
        deck.on_packet(None, bytearray(status_packet(battery=battery)))
    assert caplog.text.count("the unit reported its state") == 1
    assert "battery 80%" in caplog.text


# Longer than Windows' 16 ms clock tick: asyncio runs a timer that is due within one tick at once.
LISTEN = 0.1


def hold(monkeypatch, scene, late=1.0):
    """Run ``_hold_connection`` against a fake client and hand both to ``scene``."""
    made = []

    def client(*args, **kwargs):
        made.append(FakeClient(*args, **kwargs))
        return made[0]

    monkeypatch.setattr(app, "BleakClient", client)
    monkeypatch.setattr(app, "STATE_FIRST", LISTEN)
    monkeypatch.setattr(app, "STATE_LATE", late)

    async def run():
        deck = new_deck()
        unit = SimpleNamespace(name="Switch2", address="00:00:00:00:00:00")
        held = asyncio.create_task(deck._hold_connection(unit))
        await ticks()
        await asyncio.wait_for(scene(deck, made[0]), 5)  # a scene that never ends fails, it does not hang
        assert not held.done(), "the connection ended before the unit dropped"
        made[0].drop()
        await asyncio.wait_for(held, 5)
        return deck, made[0]

    return asyncio.run(run())


def test_the_clock_sync_waits_for_the_first_state(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="dabdeck")

    async def scene(deck, client):
        assert client.notify is not None and client.written == []  # listening, nothing sent yet
        client.notify(None, bytearray(status_packet()))
        await ticks()
        assert client.written == [clock_sync_packet()]  # sent the moment the state is in, not after the listen
        await asyncio.sleep(LISTEN * 3)

    deck, client = hold(monkeypatch, scene)
    assert len(client.written) == 1  # one clock sync a connection: another would start the burst again
    assert "has sent no state" not in caplog.text


def test_a_press_during_the_burst_acts_at_once(monkeypatch, sounds):
    async def scene(deck, client):
        client.notify(None, bytearray(status_packet(preset=4)))
        await ticks()
        await deck.set_session(True)  # the burst is under way: no status comes, the first one still counts

    deck, client = hold(monkeypatch, scene)
    assert [packet[0] for packet in client.written] == [177, 185]
    assert client.written[1][3] == 4 and client.written[1][10] == ON
    assert sounds == ["start.wav"]


def test_a_unit_that_stays_quiet_still_gets_the_clock_sync(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="dabdeck")

    async def scene(deck, client):
        await asyncio.sleep(LISTEN * 3)
        assert client.written == [clock_sync_packet()]  # sent once the listen ran out
        client.notify(None, bytearray(status_packet()))  # the state comes after the burst instead
        await ticks()

    deck, client = hold(monkeypatch, scene)
    assert len(client.written) == 1
    assert "the unit reported its state" in caplog.text
    assert "has sent no state" not in caplog.text


def test_a_unit_that_never_reports_its_state_is_named_in_the_log(monkeypatch, caplog):
    async def scene(deck, client):
        await asyncio.sleep(LISTEN * 5)

    deck, client = hold(monkeypatch, scene, late=LISTEN)
    assert len(client.written) == 1
    assert caplog.text.count("the unit has sent no state") == 1


def test_a_unit_that_drops_while_listened_to_gets_no_clock_sync(monkeypatch):
    async def scene(deck, client):
        pass  # the hold drops the unit right away, inside the listen

    deck, client = hold(monkeypatch, scene)
    assert client.written == []


def test_a_dropped_connection_forgets_the_state(monkeypatch):
    async def scene(deck, client):
        client.notify(None, bytearray(status_packet()))
        assert deck.status is not None and deck._state.is_set()

    deck, client = hold(monkeypatch, scene)
    assert deck.status is None and not deck._state.is_set()
    assert deck._link() is None

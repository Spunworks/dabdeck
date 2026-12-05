import asyncio
from types import SimpleNamespace

from dabdeck import app
from dabdeck.protocol import MODELS


def heard(name="", services=(), device_name=""):
    """What a scan hands over for one device: the device, and what it advertised."""
    return SimpleNamespace(name=device_name), SimpleNamespace(local_name=name, service_uuids=list(services))


def test_a_unit_is_known_by_its_service():
    for model in MODELS:
        assert app.is_unit(*heard(name="My Unit", services=[model.scan_service.upper()]))


def test_a_unit_is_known_by_its_name():
    assert app.is_unit(*heard(name="Switch2"))
    assert app.is_unit(*heard(device_name="Dr. Dabber"))


def test_other_devices_are_not_units():
    assert not app.is_unit(*heard(name="WH-1000XM4", services=["0000180f-0000-1000-8000-00805f9b34fb"]))
    assert not app.is_unit(*heard())


def test_find_unit_returns_at_the_first_unit_heard(monkeypatch):
    asked = {}

    async def first_match(filterfunc, timeout):
        asked["filter"], asked["timeout"] = filterfunc, timeout
        return "the unit"

    monkeypatch.setattr(app.BleakScanner, "find_device_by_filter", first_match)
    assert asyncio.run(app.find_unit()) == "the unit"
    assert asked == {"filter": app.is_unit, "timeout": app.SCAN_SECONDS}


def test_the_rest_between_scans_is_shorter_than_a_scan():
    assert 0 < app.SCAN_REST < app.SCAN_SECONDS


def scan_of(monkeypatch, capsys, verbose, *devices):
    """Run the scan command over ``devices`` (name, services, rssi) and return (exit code, what it printed)."""
    found = {}
    for index, (name, services, rssi) in enumerate(devices):
        found[index] = (SimpleNamespace(name=name),
                        SimpleNamespace(local_name=name, service_uuids=list(services), rssi=rssi))

    async def discover(timeout, return_adv):
        return found

    monkeypatch.setattr(app.BleakScanner, "discover", discover)
    code = asyncio.run(app.cmd_scan(verbose))
    return code, capsys.readouterr().out


def test_scan_names_a_unit_and_its_model(monkeypatch, capsys):
    go = MODELS[1]
    code, out = scan_of(monkeypatch, capsys, False, ("Headphones", [], -50), ("My Unit", [go.scan_service], -60))
    assert code == 0
    assert out.strip() == f"My Unit  {go.name}  rssi -60"


def test_scan_without_a_unit_fails_and_points_at_the_list(monkeypatch, capsys):
    code, out = scan_of(monkeypatch, capsys, False, ("Headphones", [], -50))
    assert code == 1
    assert "no unit found among 1 Bluetooth devices (scan -v lists them)" in out
    assert "Headphones" not in out


def test_a_verbose_scan_lists_every_device_heard(monkeypatch, capsys):
    code, out = scan_of(monkeypatch, capsys, True, ("Headphones", ["0000180f-0000-1000-8000-00805f9b34fb"], -50))
    assert code == 1
    assert "other: Headphones  rssi -50  services 0000180f-0000-1000-8000-00805f9b34fb" in out

import time
import winsound
from pathlib import Path

import pytest

from dabdeck import app
from dabdeck.app import Config, SoundBag, sound_files

ONCE = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
WAITING = winsound.SND_FILENAME | winsound.SND_NODEFAULT


@pytest.fixture
def played(monkeypatch):
    """Stand in for Windows' player: record each call, play nothing."""
    calls = []
    monkeypatch.setattr(app.winsound, "PlaySound", lambda sound, flags: calls.append((sound, flags)))
    app._hush.clear()
    return calls


@pytest.fixture
def wav(tmp_path):
    path = tmp_path / "ready.wav"
    path.write_bytes(b"RIFF")
    return str(path)


def test_one_play_does_not_wait(played, wav):
    app.play(wav)
    assert played == [(wav, ONCE)]


def test_repeats_are_waiting_plays_one_after_another(played, wav):
    app._play_times(wav, 3)
    assert played == [(wav, WAITING)] * 3


def test_a_repeat_runs_off_the_main_thread(played, wav):
    app.play(wav, repeat=2)
    deadline = time.monotonic() + 2
    while len(played) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert played == [(wav, WAITING)] * 2


def test_hush_stops_further_repeats(monkeypatch, wav):
    calls = []

    def fake(sound, flags):
        calls.append(sound)
        if sound is not None:
            app.hush()

    monkeypatch.setattr(app.winsound, "PlaySound", fake)
    app._hush.clear()
    app._play_times(wav, 5)
    assert calls == [wav, None]


def test_a_new_repeat_plays_after_an_earlier_hush(played, wav):
    app.hush()
    played.clear()
    app.play(wav, repeat=2)
    deadline = time.monotonic() + 2
    while len(played) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(played) == 2


def test_no_sound_for_an_empty_or_missing_path(played, tmp_path):
    app.play("")
    app.play(str(tmp_path / "gone.wav"), repeat=3)
    assert played == []


def names(bag, count):
    return [Path(bag.next()).name for _ in range(count)]


def test_a_folder_gives_each_sound_once_a_round(tmp_path):
    for name in ("a.wav", "b.wav", "c.wav", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    bag = SoundBag(str(tmp_path))
    for _ in range(20):
        assert sorted(names(bag, 3)) == ["a.wav", "b.wav", "c.wav"]


def test_never_the_same_sound_twice_running(tmp_path):
    for name in ("a.wav", "b.wav", "c.wav"):
        (tmp_path / name).write_bytes(b"")
    flips = iter([False, True] * 10)

    def shuffle(items):  # every second round would start with the sound the last round ended on
        if next(flips):
            items.reverse()

    bag = SoundBag(str(tmp_path), shuffle=shuffle)
    played = names(bag, 12)
    assert sorted(played[3:6]) == ["a.wav", "b.wav", "c.wav"]
    assert all(first != second for first, second in zip(played, played[1:]))


def test_a_file_dropped_in_the_folder_joins_the_next_round(tmp_path):
    (tmp_path / "a.wav").write_bytes(b"")
    bag = SoundBag(str(tmp_path))
    assert names(bag, 1) == ["a.wav"]
    (tmp_path / "b.wav").write_bytes(b"")
    assert sorted(names(bag, 2)) == ["a.wav", "b.wav"]


def test_one_file_plays_every_time_and_nothing_means_silence(tmp_path):
    assert names(SoundBag("C:/sounds/one.wav"), 3) == ["one.wav"] * 3
    assert SoundBag("").next() == ""
    assert SoundBag(str(tmp_path)).next() == ""  # an empty folder


def test_the_shipped_ready_sounds_are_there():
    files = sound_files(Config().ready_sound)
    assert len(files) >= 3 and all(Path(item).stat().st_size > 1000 for item in files)


def test_config_reads_ready_repeat(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('ready_repeat = 3\nready_sound = "x.wav"\n', encoding="utf-8")
    config = Config.load(path)
    assert (config.ready_repeat, config.ready_sound) == (3, "x.wav")
    assert Config.load(tmp_path / "none.toml").ready_repeat == 1

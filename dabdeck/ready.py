"""Decides when a session has reached temperature."""

from __future__ import annotations

from dataclasses import dataclass, field

from .protocol import Status


@dataclass
class ReadyDetector:
    """Fires once per session, when the live temperature reaches the target.

    ``margin`` is how many degrees below the target still counts as ready.
    When the target is unknown (the unit never reported the preset), it falls
    back to the temperature levelling off after a clear rise.
    """

    margin_f: int = 5
    margin_c: int = 3
    targets: dict[int, tuple[int, int]] = field(default_factory=dict)  # preset -> (F, C)
    _fired: bool = False
    _was_active: bool = False
    _start_temp: int | None = None
    _recent: list[int] = field(default_factory=list)

    def set_target(self, preset: int, temp_f: int, temp_c: int) -> None:
        self.targets[preset] = (temp_f, temp_c)

    def target_for(self, status: Status) -> int:
        temp_f, temp_c = self.targets.get(status.preset, (0, 0))
        base = temp_f if status.unit == "F" else temp_c
        return base + status.temp_shift if base else 0

    def update(self, status: Status) -> bool:
        """Feed one status packet. True exactly once, at the ready moment."""
        if not status.session_active:
            self._was_active = False
            return False
        if not self._was_active:
            self._was_active = True
            self._fired = False
            self._start_temp = status.temp
            self._recent = []
        if self._fired:
            return False

        target = self.target_for(status)
        if target:
            margin = self.margin_f if status.unit == "F" else self.margin_c
            ready = status.temp >= target - margin
        else:
            self._recent = (self._recent + [status.temp])[-4:]
            rose = status.temp - (self._start_temp or 0) >= 50
            level = len(self._recent) == 4 and max(self._recent) - min(self._recent) <= 2
            ready = rose and level
        if ready:
            self._fired = True
        return ready

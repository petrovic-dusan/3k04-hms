"""Scripted implementation of the User Interface Manager.

A second implementation of the same interface: inputs are pushed in by code and
every screen is recorded with its time.  The tests and the narrated demo use it,
which also shows that nothing above ``adc.ui`` depends on the console."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, List, Optional, Tuple

from adc.types import AlertKind, UiEvent, View
from adc.ui.interface import UserInterface


@dataclass
class Shown:
    at: float
    view: View
    text: str


class ScriptedUI(UserInterface):
    def __init__(self, now: Callable[[], float] = lambda: 0.0) -> None:
        super().__init__()
        self._now = now
        self._inputs: Deque[UiEvent] = deque()
        self.shown: List[Shown] = []
        self.alerts: List[Tuple[float, AlertKind, str]] = []
        self.echo: Optional[Callable[[str], None]] = None   # set to print for a narrated demo

    def push(self, event: UiEvent) -> None:
        self._inputs.append(event)

    def next_event(self, timeout: float) -> Optional[UiEvent]:
        return self._inputs.popleft() if self._inputs else None

    def _render(self, view: View, text: str) -> None:
        self.shown.append(Shown(self._now(), view, text))
        if self.echo:
            self.echo(f"    UI> [{view.screen.value}] {text}")

    def _render_alert(self, kind: AlertKind, text: str) -> None:
        self.alerts.append((self._now(), kind, text))
        if self.echo:
            self.echo(f"    UI> !! ALERT {kind.value}: {text}")

    # --- helpers for assertions ----------------------------------------------

    def keys(self) -> List[str]:
        return [s.view.message_key for s in self.shown]

    def last(self) -> Optional[Shown]:
        return self.shown[-1] if self.shown else None

    def find(self, key: str) -> List[Shown]:
        return [s for s in self.shown if s.view.message_key == key]

    def all_text(self) -> str:
        return "\n".join(s.text for s in self.shown) + "\n" + "\n".join(t for _, _, t in self.alerts)

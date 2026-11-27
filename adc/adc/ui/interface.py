"""User Interface Manager (abstract).

Secret hidden here: screen technology, layout and the input device.  The rest
of the ADC sees only these operations and the vocabulary in ``adc.types``
(View, UiEvent, AlertKind).  Wording lives in ``adc.messages``.

``show`` is concrete on purpose: the rule "no patient or medication identifier
before login" (NFR-SEC-01) is enforced once, here, for every implementation.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from adc import messages
from adc.types import AlertKind, UiEvent, View


class UserInterface(ABC):
    def __init__(self) -> None:
        self._session_active = False
        self._notice_key: Optional[str] = None
        self.refused_views = 0

    # --- concrete: the shared rules -------------------------------------------

    def set_session_active(self, active: bool) -> None:
        """AdcApp tells the UI whether a user is logged in."""
        self._session_active = active

    def set_notice(self, key: Optional[str]) -> None:
        """A persistent banner (e.g. communication lost) shown with every screen
        until cleared with ``set_notice(None)`` (FR-COM-10)."""
        self._notice_key = key

    @property
    def notice_text(self) -> str:
        return messages.text(self._notice_key) if self._notice_key else ""

    def show(self, view: View) -> bool:
        """Render ``view``.  Returns False (and shows nothing) when the view
        needs a session and none is open (NFR-SEC-01)."""
        if view.requires_session and not self._session_active:
            self.refused_views += 1
            return False
        self._render(view, messages.text(view.message_key, **view.params))
        return True

    def alert(self, kind: AlertKind, key: str, **params: object) -> None:
        """Visual cue (icon and text) plus a sound cue; never colour alone (NFR-USA-01)."""
        self._render_alert(kind, messages.text(key, **params))

    # --- abstract: what an implementation provides ---------------------------

    @abstractmethod
    def next_event(self, timeout: float) -> Optional[UiEvent]:
        """Wait up to ``timeout`` seconds for one user input; None if there is none."""

    @abstractmethod
    def _render(self, view: View, text: str) -> None:
        ...

    @abstractmethod
    def _render_alert(self, kind: AlertKind, text: str) -> None:
        ...

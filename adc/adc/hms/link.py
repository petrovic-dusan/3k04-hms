"""HMS Link.

Secret hidden here: how a message reaches the Hospital Monitoring System.  Two
implementations exist: ``UdpHmsLink`` (adc.hms.udp_link) talks to the real HMS
over UDP, and the in-process simulator used by the tests and the narrated demo
implements this interface directly.  The ADC above this layer cannot tell them
apart.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Dict, Optional

Message = Dict[str, object]


class HmsLink(ABC):
    @abstractmethod
    def send(self, message: Message) -> Optional[Message]:
        """Hand ``message`` to the HMS.

        Returns None when the HMS is unavailable.  Never raises.  A request
        (``additional_fields`` holds a ``request_id``) returns the HMS reply
        ``{"request_id", "approved"}``.  A one-way message (status, inventory)
        returns an empty dict once it has been handed over."""

    def close(self) -> None:
        """Release the transport (a socket, for example)."""

    def describe(self) -> str:
        return type(self).__name__


class CallableHmsLink(HmsLink):
    """Adapter that wraps any function taking a message dict and returning a
    reply dict, e.g. ``CallableHmsLink(hms.receive)``."""

    def __init__(self, handler: Callable[[Message], Optional[Message]]) -> None:
        self._handler = handler

    def send(self, message: Message) -> Optional[Message]:
        try:
            return self._handler(message)
        except Exception:  # noqa: BLE001 - an HMS fault must never reach the ADC as an exception
            return None

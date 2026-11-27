"""Internal event bus.  Lower modules tell higher ones that something happened
(a fault was raised, a drug became critically low, the mode changed) without
importing them, so calls go down and notifications go up with no import cycles."""
from __future__ import annotations

import enum
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


class EventType(enum.Enum):
    FAULT_RAISED = "fault raised"                    # data: fault
    FAULT_CLEARED = "fault cleared"                  # data: fault, user_id
    CRITICALLY_LOW_SET = "critically low set"        # data: drug
    CRITICALLY_LOW_CLEARED = "critically low cleared"  # data: drug
    MODE_CHANGED = "mode changed"                    # data: old, new
    SESSION_STARTED = "session started"              # data: session
    SESSION_ENDED = "session ended"                  # data: session, reason
    COMM_LOST = "communication lost"
    COMM_RESTORED = "communication restored"
    REBOOT = "reboot requested"


@dataclass(frozen=True)
class Event:
    type: EventType
    data: Dict[str, Any] = field(default_factory=dict)


Handler = Callable[[Event], None]


class EventBus:
    """Synchronous, in-process publish/subscribe."""

    def __init__(self) -> None:
        self._handlers: Dict[EventType, List[Handler]] = defaultdict(list)
        self._on_error: Optional[Callable[[Exception, Event], None]] = None

    def subscribe(self, event_type: EventType, handler: Handler) -> None:
        self._handlers[event_type].append(handler)

    def set_error_handler(self, handler: Callable[[Exception, Event], None]) -> None:
        """FaultManager installs this: a handler that raises is reported as an
        INVALID_STATE fault instead of crashing the main loop."""
        self._on_error = handler

    def publish(self, event: Event) -> None:
        for handler in list(self._handlers[event.type]):
            try:
                handler(event)
            except Exception as exc:  # noqa: BLE001 - deliberate: isolate subscribers
                if self._on_error is None:
                    raise
                self._on_error(exc, event)

"""Shared data types: enums, dataclasses and exceptions.  Data only, no behaviour.

Imported as ``adc.types`` (never put the ``adc`` folder itself on sys.path, or
this file would shadow the standard library module of the same name).
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


# --- Roles, modes, faults ----------------------------------------------------

class Role(enum.Enum):
    NURSE = "nurse"
    PHARMACIST = "pharmacist"
    REPAIR_TECH = "repair technician"

    @staticmethod
    def parse(text: str) -> Optional["Role"]:
        """Return the Role named by ``text`` or None if it is not a valid role."""
        cleaned = text.strip().lower().replace("_", " ")
        for role in Role:
            if cleaned == role.value:
                return role
        return None


class Mode(enum.Enum):
    NORMAL = "NORMAL"
    REFILL = "REFILL"
    REPAIR = "REPAIR"
    FAULT = "FAULT"


class FaultClass(enum.Enum):
    HARDWARE = "hardware"
    SOFTWARE = "software"


class FaultKind(enum.Enum):
    # hardware (FR-FLT-02)
    BROKEN_ACTUATOR = "BROKEN_ACTUATOR"
    BROKEN_LOCK = "BROKEN_LOCK"
    INACCURATE_SENSOR = "INACCURATE_SENSOR"
    # software (FR-FLT-01)
    UNRESPONSIVE_MOTOR = "UNRESPONSIVE_MOTOR"
    FALSE_ALARM = "FALSE_ALARM"
    INVALID_STATE = "INVALID_STATE"
    UNRESPONSIVE_MODULE = "UNRESPONSIVE_MODULE"

    @property
    def fault_class(self) -> FaultClass:
        return FaultClass.HARDWARE if self in _HARDWARE_KINDS else FaultClass.SOFTWARE


_HARDWARE_KINDS = frozenset(
    {FaultKind.BROKEN_ACTUATOR, FaultKind.BROKEN_LOCK, FaultKind.INACCURATE_SENSOR}
)


@dataclass(frozen=True)
class Fault:
    fault_id: int
    kind: FaultKind
    component: str
    raised_at: float


# --- Sessions, drugs, users --------------------------------------------------

@dataclass
class Session:
    session_id: str
    user_id: str
    role: Role
    started_at: float          # epoch seconds (for the log)
    last_input_at: float       # monotonic seconds (for the idle timeout)


@dataclass
class Drug:
    name: str
    drawer: int
    quantity: int
    threshold: int
    critically_low: bool = False


@dataclass(frozen=True)
class UserRecord:
    user_id: str
    secret: str
    roles: Tuple[str, ...]


class AuthResult(enum.Enum):
    GRANTED = "granted"
    DENIED_UNKNOWN_USER = "unknown user"
    DENIED_BAD_CREDENTIALS = "bad credentials"
    DENIED_LOCKED_OUT = "locked out"
    DENIED_ROLE_INVALID = "role invalid"
    DENIED_FAULT_ACTIVE = "fault active"
    DENIED_HMS_TIMEOUT = "HMS unavailable"


class Permission(enum.Enum):
    SELECT_DRUG = "select drug"
    REFILL = "refill"
    REPAIR_MENU = "repair menu"
    CLEAR_FAULT = "clear fault"
    VIEW_EVENT_LOG = "view event log"


@dataclass(frozen=True)
class EventRecord:
    """One immutable event-log entry (seq is None until it is stored)."""
    seq: Optional[int]
    ts: float
    kind: str
    user_id: Optional[str] = None
    component: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)


# --- User-interface vocabulary ----------------------------------------------

class Screen(enum.Enum):
    LOGIN = "LOGIN"
    NURSE = "DISPENSE"
    REFILL = "REFILL"
    REPAIR = "REPAIR"
    LOG = "EVENT LOG"
    STATUS = "STATUS"


class UiEventKind(enum.Enum):
    CREDENTIALS = "credentials"     # data: user_id, secret
    SELECT_DRUG = "select drug"     # data: name
    QUANTITY = "quantity"           # data: value (int or None if not a number)
    MENU_CHOICE = "menu choice"     # data: menu ("refill"/"repair"), command, args
    END_SESSION = "end session"


@dataclass(frozen=True)
class UiEvent:
    kind: UiEventKind
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class View:
    """What the application asks the UI to show.  Wording lives in messages.py."""
    screen: Screen
    message_key: str
    params: Dict[str, Any] = field(default_factory=dict)
    requires_session: bool = False   # True: UI refuses to show it with no session open


class AlertKind(enum.Enum):
    FAULT = "FAULT"
    CRITICALLY_LOW = "CRITICALLY LOW"
    COMM_LOST = "COMMUNICATION LOST"
    SESSION = "SESSION"


# --- Exceptions --------------------------------------------------------------

class AdcError(Exception):
    """Base class of every error the ADC raises on purpose."""


class HardwareError(AdcError):
    """A device did not do what it was told.  ``component`` names it, for
    example ``drawer3.lock``, ``drawer3.actuator``, ``drawer3.motor``,
    ``drawer3.sensor``; FaultManager classifies the fault from its suffix."""

    def __init__(self, component: str, message: str = ""):
        super().__init__(f"{component}: {message}" if message else component)
        self.component = component


class StorageError(AdcError):
    """The local database could not be read or written."""


class PermissionDenied(AdcError):
    """The session's role does not allow the requested action."""


class InvalidState(AdcError):
    """An operation was called when its pre-condition did not hold."""

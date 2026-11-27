"""Operational Mode Manager (policy layer).

Secret hidden here: the mode-transition table and the session-end rules.  It
owns the one mode variable, so the ADC is in exactly one of NORMAL, REFILL,
REPAIR or FAULT at all times (FR-MOD-01).

Transitions (numbers match the state diagram in the design document):
  1  NORMAL -> REFILL   pharmacist logs in, no hardware/software fault
  2  NORMAL -> REPAIR   repair technician logs in
  3  NORMAL -> FAULT    hardware/software fault: at once (within 1 s);
                        critically low or communication lost: when the user
                        session has ended
  4  FAULT  -> REFILL   pharmacist logs in and the only fault is critically low
  5  FAULT  -> REPAIR   repair technician logs in
  6  REFILL -> NORMAL   session ends and nothing is wrong
  7  REFILL -> FAULT    session ends and something is wrong
  8  REPAIR -> NORMAL   session ends and nothing is wrong
  9  REPAIR -> FAULT    session ends and something is wrong
  10 FAULT  -> NORMAL   communication restored and nothing else is wrong
A fault that appears during REFILL or REPAIR is recorded and shown at once, but
the mode changes only when that session ends (D1 decision).

"Something is wrong" = an active hardware/software fault, a critically low drug,
or no communication with the HMS (the "offline" cause of FAULT mode).
"""
from __future__ import annotations

from typing import List, Optional

from adc.event_log import EventLog
from adc.events import Event, EventBus, EventType
from adc.fault_manager import FaultManager
from adc.hms.client import HmsClient
from adc.inventory import Inventory
from adc.types import Mode, Role, Session


class ModeManager:
    def __init__(self, faults: FaultManager, inventory: Inventory, hms: HmsClient,
                 event_log: EventLog, bus: EventBus) -> None:
        self._faults = faults
        self._inventory = inventory
        self._hms = hms
        self._log = event_log
        self._bus = bus
        self._mode = Mode.NORMAL
        self._started = False
        self._session_role: Optional[Role] = None
        bus.subscribe(EventType.FAULT_RAISED, self._on_fault_raised)
        bus.subscribe(EventType.CRITICALLY_LOW_SET, self._on_deferrable_condition)
        bus.subscribe(EventType.COMM_LOST, self._on_deferrable_condition)
        bus.subscribe(EventType.COMM_RESTORED, self._on_comm_restored)
        bus.subscribe(EventType.SESSION_ENDED, lambda e: self.on_session_ended(e.data["session"]))

    # --- queries ------------------------------------------------------------------------------

    def mode(self) -> Mode:
        return self._mode

    def can_dispense(self) -> bool:                  # FR-MOD-04
        return self._mode is Mode.NORMAL

    def refill_available(self) -> bool:              # FR-MOD-14
        return self._mode is Mode.REFILL

    def repair_menu_available(self) -> bool:         # FR-MOD-15
        return self._mode is Mode.REPAIR

    def conditions(self) -> List[str]:
        """Why the ADC is (or would be) in FAULT mode, as message-catalogue cause keys
        ("fault", "critically_low", "offline"); the wording is in adc.messages."""
        causes = []
        if self._faults.has_active():
            causes.append("fault")
        if self._inventory.any_critically_low():
            causes.append("critically_low")
        if not self._hms.is_online():
            causes.append("offline")
        return causes

    def primary_cause(self) -> str:
        """Message-catalogue key of the most important reason dispensing is unavailable."""
        if self._faults.has_active():
            return "fault"
        if self._inventory.any_critically_low():
            return "critically_low"
        if not self._hms.is_online():
            return "offline"
        return "mode"

    def _something_wrong(self) -> bool:
        return bool(self.conditions())

    # --- start-up and sessions ---------------------------------------------------------------------

    def start(self) -> Mode:
        """FR-MOD-02/03: NORMAL if nothing is wrong, otherwise FAULT."""
        self._started = True
        self._mode = Mode.FAULT if self._something_wrong() else Mode.NORMAL
        self._log.mode_changed(None, self._mode.value)
        self._bus.publish(Event(EventType.MODE_CHANGED, {"old": None, "new": self._mode,
                                                         "causes": self.conditions()}))
        return self._mode

    def on_session_started(self, session: Session) -> bool:
        """Apply the entry rules.  False means the pharmacist may not refill now."""
        if session.role is Role.NURSE:
            self._session_role = Role.NURSE
        elif session.role is Role.PHARMACIST:
            if any(True for _ in self._faults.active()):         # FR-MOD-05/06
                return False
            self._session_role = Role.PHARMACIST
            self._set_mode(Mode.REFILL)
        elif session.role is Role.REPAIR_TECH:                    # FR-MOD-07
            self._session_role = Role.REPAIR_TECH
            self._set_mode(Mode.REPAIR)
        return True

    def on_session_ended(self, session: Session) -> Mode:
        """FR-MOD-10..13: settle into NORMAL or FAULT."""
        self._session_role = None
        if self._started:
            self._settle()
        return self._mode

    # --- reactions to what happens in the cabinet ----------------------------------------------------

    def _on_fault_raised(self, event: Event) -> None:
        if self._started and self._mode is Mode.NORMAL:           # FR-MOD-08/09, FR-FLT-03
            self._set_mode(Mode.FAULT)

    def _on_deferrable_condition(self, event: Event) -> None:
        """Critically low or communication lost: act now only if nobody is logged in."""
        if self._started and self._mode is Mode.NORMAL and self._session_role is None:
            self._set_mode(Mode.FAULT)

    def _on_comm_restored(self, event: Event) -> None:
        if self._started and self._mode is Mode.FAULT and self._session_role is None:
            self._settle()                                        # transition 10

    # --- internals --------------------------------------------------------------------------------------

    def _settle(self) -> None:
        self._set_mode(Mode.FAULT if self._something_wrong() else Mode.NORMAL)

    def _set_mode(self, new: Mode) -> None:
        old = self._mode
        if new is old:
            return
        self._mode = new
        self._log.mode_changed(old.value, new.value)
        self._bus.publish(Event(EventType.MODE_CHANGED, {"old": old, "new": new,
                                                         "causes": self.conditions()}))

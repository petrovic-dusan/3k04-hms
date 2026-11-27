"""Dispensing Controller (behaviour layer, nurse sessions).

Secret hidden here: the dispense procedure and the order of its steps.

    drug <name>   ->  qty <n>  ->  HMS approves  ->  unlock  ->  extend
        ->  (nurse removes items)  ->  drawer closed  ->  check the count
        ->  commit, log, send the new stock to the HMS  ->  re-lock
        ->  "dispensed", session ends

The HMS is asked before anything moves.  A refusal or no answer leaves every
drawer locked and the session open, so the nurse can try again or log out.

The controller contains no timeout logic: after each command it asks the
FaultManager to watch for the expected feedback (``unlocked within 1 s``,
``open within 2 s``, ``locked within 1 s``).  A missing effect becomes a fault,
the fault puts the ADC into FAULT mode, and ``abort`` ends the session.

The recorded quantity changes only after the drawer has been closed with exactly
the requested number of items missing (FR-DSP-07..10).  A wrong count re-opens
the drawer for correction (FR-DSP-09).
"""
from __future__ import annotations

import enum
from typing import List, Optional

from adc import config
from adc.auth.access_control import require_permission
from adc.auth.auth_manager import AuthManager
from adc.clock import Clock
from adc.event_log import EventLog
from adc.fault_manager import FaultManager
from adc.hardware.interface import HardwareInterface
from adc.hms.client import HmsClient
from adc.inventory import Inventory
from adc.mode_manager import ModeManager
from adc.types import (FaultKind, HardwareError, Permission, Screen, Session, UiEvent,
                       UiEventKind, View)
from adc.ui.interface import UserInterface


class _Phase(enum.Enum):
    IDLE = "idle"
    UNLOCKING = "unlocking"
    EXTENDING = "extending"
    OPEN = "open"
    RELOCKING = "relocking"


class DispensingController:
    function_name = "dispensing"

    def __init__(self, hardware: HardwareInterface, inventory: Inventory, faults: FaultManager,
                 hms: HmsClient, event_log: EventLog, auth: AuthManager, mode: ModeManager,
                 ui: UserInterface, clock: Clock) -> None:
        self._hw = hardware
        self._inventory = inventory
        self._faults = faults
        self._hms = hms
        self._log = event_log
        self._auth = auth
        self._mode = mode
        self._ui = ui
        self._clock = clock
        self._session: Optional[Session] = None
        self._watches: List[object] = []
        self._reset()

    # --- session lifecycle ---------------------------------------------------------------

    def begin(self, session: Session) -> None:
        self._reset()
        self._session = session
        if self._mode.can_dispense():
            names = [d.name for d in self._inventory.list_drugs()]
            self._show("NURSE_MENU", user_id=session.user_id, drugs=names)
        else:
            self._show("DISPENSE_UNAVAILABLE", cause=self._mode.primary_cause())

    def on_session_end(self) -> None:
        """Abandon whatever was in progress and leave the drawer locked."""
        if self._phase is not _Phase.IDLE and self._drawer:
            try:
                self._hw.lock(self._drawer)
            except HardwareError:
                pass                    # already reported as a fault
        self._reset()
        self._session = None

    def abort(self, session: Session) -> None:
        """The ADC went into FAULT mode while this nurse was logged in."""
        self._show("DISPENSE_UNAVAILABLE", cause=self._mode.primary_cause())
        self._auth.logout(session, reason="fault")

    # --- user input -------------------------------------------------------------------------

    def handle(self, session: Session, event: UiEvent) -> None:
        require_permission(session, Permission.SELECT_DRUG)
        if self._phase is not _Phase.IDLE:
            self._show("DISPENSE_BUSY", drawer=self._drawer)
            return
        if not self._mode.can_dispense():
            self._show("DISPENSE_UNAVAILABLE", cause=self._mode.primary_cause())
            return
        if event.kind is UiEventKind.SELECT_DRUG:
            self._select(event.data.get("name", ""))
        elif event.kind is UiEventKind.QUANTITY:
            self._request(event.data.get("value"), str(event.data.get("raw", "")))

    def _select(self, name: str) -> None:
        drug = self._inventory.find(name)
        if drug is None:
            names = ", ".join(d.name for d in self._inventory.list_drugs())
            self._show("DRUG_UNKNOWN", name=name, drugs=names)
            return
        self._drug = drug.name
        self._show("DRUG_SELECTED", drug=drug.name, available=drug.quantity)

    def _request(self, value: Optional[int], raw: str) -> None:
        if self._drug is None:
            self._show("NO_DRUG_SELECTED")
            return
        if value is None or value <= 0:
            self._show("QTY_INVALID", value=raw)
            return
        drug = self._inventory.find(self._drug)
        if not self._inventory.can_dispense(drug.name, value):
            self._show("QTY_INSUFFICIENT", quantity=value, drug=drug.name, available=drug.quantity)
            return
        approval = self._hms.request_dispense(self._session.user_id, drug.name, value)
        if not approval:
            self._log.record("dispense_not_approved", user_id=self._session.user_id,
                             component="hms_link", drug=drug.name, quantity=value,
                             reason="no reply" if approval is None else "refused")
            if approval is None:
                self._show("DISPENSE_HMS_NO_REPLY")
            else:
                self._show("DISPENSE_HMS_DENIED", quantity=value, drug=drug.name,
                           user=self._session.user_id)
            return
        drawer = drug.drawer
        try:
            baseline = self._hw.read_quantity(drawer)
            self._hw.unlock(drawer)
        except HardwareError as exc:
            self._faults.report_hardware_error(exc)
            return
        self._quantity, self._drawer, self._baseline = value, drawer, baseline
        self._phase = _Phase.UNLOCKING
        self._watch(lambda: not self._hw.is_locked(drawer), config.UNLOCK_DEADLINE_S,
                    FaultKind.BROKEN_LOCK, f"drawer{drawer}.lock")
        self._show("QTY_ACCEPTED", quantity=value, drug=drug.name, drawer=drawer)

    # --- progress, driven by the main loop ------------------------------------------------------

    def tick(self) -> None:
        if self._phase is _Phase.IDLE or self._session is None:
            return
        drawer = self._drawer
        if self._phase is _Phase.UNLOCKING and not self._hw.is_locked(drawer):
            self._start_extend()
        elif self._phase is _Phase.EXTENDING and self._hw.is_open(drawer):
            self._phase = _Phase.OPEN
            self._show("DISPENSE_PROMPT", drawer=drawer, quantity=self._quantity, drug=self._drug)
        elif self._phase is _Phase.RELOCKING and self._hw.is_locked(drawer):
            self._complete()

    def on_drawer_closed(self, session: Session, drawer: int) -> None:
        if self._phase is not _Phase.OPEN or drawer != self._drawer:
            return
        try:
            reading = self._hw.read_quantity(drawer)
        except HardwareError as exc:
            self._faults.report_hardware_error(exc)
            return
        removed = self._baseline - reading
        if removed == self._quantity:
            self._commit(session)
        else:
            self._show("QTY_INCORRECT", removed=removed, quantity=self._quantity, drawer=drawer)
            self._start_extend()

    # --- steps ----------------------------------------------------------------------------------

    def _start_extend(self) -> None:
        drawer = self._drawer
        self._phase = _Phase.EXTENDING
        try:
            self._hw.extend(drawer)
        except HardwareError as exc:
            self._faults.report_hardware_error(exc)
            return
        self._watch(lambda: self._hw.is_open(drawer), config.EXTEND_DEADLINE_S,
                    FaultKind.BROKEN_ACTUATOR, f"drawer{drawer}.actuator")

    def _commit(self, session: Session) -> None:
        drawer, name, quantity = self._drawer, self._drug, self._quantity
        self._inventory.commit_dispense(name, quantity)
        self._log.dispense(session.user_id, name, quantity, drawer)
        self._hms.send_inventory(name)
        self._phase = _Phase.RELOCKING
        try:
            self._hw.lock(drawer)
        except HardwareError as exc:
            self._faults.report_hardware_error(exc)
            return
        self._watch(lambda: self._hw.is_locked(drawer), config.RELOCK_DEADLINE_S,
                    FaultKind.BROKEN_LOCK, f"drawer{drawer}.lock")

    def _complete(self) -> None:
        session = self._session
        self._show("DISPENSE_DONE", quantity=self._quantity, drug=self._drug, drawer=self._drawer)
        self._phase = _Phase.IDLE
        self._auth.logout(session, reason="complete")

    # --- helpers ----------------------------------------------------------------------------------

    def _watch(self, check, seconds: float, kind: FaultKind, component: str) -> None:
        self._watches.append(
            self._faults.watch(check, self._clock.monotonic() + seconds, kind, component))

    def _reset(self) -> None:
        for handle in self._watches:
            self._faults.cancel(handle)
        self._watches = []
        self._phase = _Phase.IDLE
        self._drug: Optional[str] = None
        self._quantity = 0
        self._drawer = 0
        self._baseline = 0

    def _show(self, key: str, **params: object) -> None:
        self._ui.show(View(Screen.NURSE, key, dict(params), requires_session=True))

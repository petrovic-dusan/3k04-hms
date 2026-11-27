"""Refill Controller (behaviour layer, pharmacist sessions).

Secret hidden here: the refill procedure.

    refill unlock <d>  ->  refill extend <d>  ->  (pharmacist adds items)
        ->  drawer closed: the sensor count becomes the recorded quantity,
            logged, sent to the HMS, drawer re-locked
        ->  ... another drawer ...  ->  refill finish

Only one drawer is unlocked at a time; every other drawer stays locked
(FR-INV-04).  ``finish`` clears the critically-low flag of every drug that is no
longer low (FR-INV-08).  A drug that is still low keeps the ADC in FAULT mode
once the session ends.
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
from adc.types import (FaultKind, HardwareError, Permission, Screen, Session, UiEvent, View)
from adc.ui.interface import UserInterface


class _Phase(enum.Enum):
    NONE = "none"
    UNLOCKING = "unlocking"
    UNLOCKED = "unlocked"
    EXTENDING = "extending"
    OPEN = "open"
    RELOCKING = "relocking"


class RefillController:
    function_name = "refill"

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
        self._show_list()

    def on_session_end(self) -> None:
        if self._phase is not _Phase.NONE and self._drawer:
            try:
                self._hw.lock(self._drawer)
            except HardwareError:
                pass
        self._reset()
        self._session = None

    # --- user input -------------------------------------------------------------------------

    def handle(self, session: Session, event: UiEvent) -> None:
        require_permission(session, Permission.REFILL)
        if not self._mode.refill_available():
            self._show("NOT_AVAILABLE_IN_MODE", function=self.function_name, mode=self._mode.mode().value)
            return
        command = event.data.get("command", "")
        args = event.data.get("args", [])
        if command == "list":
            self._show("REFILL_ALL", drugs=[{"drawer": d.drawer, "drug": d.name, "quantity": d.quantity,
                                             "threshold": d.threshold, "low": d.critically_low}
                                            for d in self._inventory.list_drugs()])
        elif command == "unlock":
            self._unlock(args)
        elif command == "extend":
            self._extend(args)
        elif command == "finish":
            self._finish()
        else:
            self._show("REFILL_USAGE", command=command)

    def _drawer_arg(self, args: List[str]) -> Optional[int]:
        valid = [d.drawer for d in self._inventory.list_drugs()]
        raw = args[0] if args else ""
        if raw.isdigit() and int(raw) in valid:
            return int(raw)
        self._show("REFILL_BAD_DRAWER", drawer=raw or "?", last=max(valid))
        return None

    def _drug_name(self, drawer: int) -> str:
        drug = self._inventory.drug_in(drawer)
        return drug.name if drug else "(empty)"

    def _unlock(self, args: List[str]) -> None:
        drawer = self._drawer_arg(args)
        if drawer is None:
            return
        if self._phase is not _Phase.NONE and self._drawer != drawer:
            self._show("REFILL_CLOSE_FIRST", drawer=self._drawer)
            return
        if self._phase is _Phase.NONE:
            try:
                self._hw.unlock(drawer)
            except HardwareError as exc:
                self._faults.report_hardware_error(exc)
                return
            self._drawer = drawer
            self._phase = _Phase.UNLOCKING
            self._watch(lambda: not self._hw.is_locked(drawer), config.UNLOCK_DEADLINE_S,
                        FaultKind.BROKEN_LOCK, f"drawer{drawer}.lock")
        self._show("REFILL_UNLOCKED", drawer=drawer, drug=self._drug_name(drawer))

    def _extend(self, args: List[str]) -> None:
        drawer = self._drawer_arg(args)
        if drawer is None:
            return
        if drawer != self._drawer or self._phase is _Phase.NONE:
            self._show("REFILL_UNLOCK_FIRST", drawer=drawer)
            return
        if self._phase is _Phase.UNLOCKING:           # the bolt has not confirmed yet
            self._show("REFILL_UNLOCKED", drawer=drawer, drug=self._drug_name(drawer))
            return
        if self._phase is not _Phase.UNLOCKED:
            return                                    # already extending or open
        self._phase = _Phase.EXTENDING
        try:
            self._hw.extend(drawer)
        except HardwareError as exc:
            self._faults.report_hardware_error(exc)
            return
        self._watch(lambda: self._hw.is_open(drawer), config.EXTEND_DEADLINE_S,
                    FaultKind.BROKEN_ACTUATOR, f"drawer{drawer}.actuator")

    def _finish(self) -> None:
        if self._finishing:
            return
        opened = next((d for d in self._hw.drawers() if self._hw.is_open(d)), None)
        if opened is not None:
            self._show("DRAWER_STILL_OPEN", drawer=opened)
            return
        if self._phase in (_Phase.UNLOCKING, _Phase.UNLOCKED, _Phase.EXTENDING):
            self._relock(report=False)                # unlocked but never opened
        self._finishing = True
        self._finish_deadline = self._clock.monotonic() + config.RELOCK_DEADLINE_S

    # --- progress, driven by the main loop ------------------------------------------------------

    def tick(self) -> None:
        if self._session is None:
            return
        drawer = self._drawer
        if self._phase is _Phase.UNLOCKING and not self._hw.is_locked(drawer):
            self._phase = _Phase.UNLOCKED
        elif self._phase is _Phase.EXTENDING and self._hw.is_open(drawer):
            self._phase = _Phase.OPEN
            self._show("REFILL_DRAWER_OPEN", drawer=drawer, drug=self._drug_name(drawer))
        elif self._phase is _Phase.RELOCKING and self._hw.is_locked(drawer):
            if self._update is not None:
                name, quantity = self._update
                self._show("REFILL_UPDATED", drawer=drawer, drug=name, quantity=quantity)
            self._phase, self._drawer, self._update = _Phase.NONE, 0, None
        if self._finishing and (self._phase is _Phase.NONE
                                or self._clock.monotonic() >= self._finish_deadline):
            self._complete()

    def on_drawer_closed(self, session: Session, drawer: int) -> None:
        if drawer != self._drawer or self._phase not in (_Phase.UNLOCKED, _Phase.EXTENDING, _Phase.OPEN):
            return
        try:
            counted = self._hw.read_quantity(drawer)
        except HardwareError as exc:
            self._faults.report_hardware_error(exc)
            return
        name = self._drug_name(drawer)
        self._inventory.apply_refill(drawer, counted)            # FR-INV-07
        self._log.refill(session.user_id, drawer, name, counted)
        self._hms.send_inventory(name)
        self._update = (name, counted)
        self._relock(report=True)

    # --- steps ----------------------------------------------------------------------------------

    def _relock(self, report: bool) -> None:
        drawer = self._drawer
        self._phase = _Phase.RELOCKING
        if not report:
            self._update = None
        try:
            self._hw.lock(drawer)
        except HardwareError as exc:
            self._faults.report_hardware_error(exc)
            return
        self._watch(lambda: self._hw.is_locked(drawer), config.RELOCK_DEADLINE_S,
                    FaultKind.BROKEN_LOCK, f"drawer{drawer}.lock")

    def _complete(self) -> None:
        session = self._session
        self._finishing = False
        self._inventory.complete_refill()
        self._show("REFILL_DONE", still_low=self._inventory.critically_low())
        self._auth.logout(session, reason="complete")

    def _show_list(self) -> None:
        flagged = [{"drawer": d.drawer, "drug": d.name, "quantity": d.quantity, "threshold": d.threshold}
                   for d in self._inventory.list_drugs() if d.critically_low]
        self._show("REFILL_LIST", user_id=self._session.user_id, flagged=flagged)

    # --- helpers ----------------------------------------------------------------------------------

    def _watch(self, check, seconds: float, kind: FaultKind, component: str) -> None:
        self._watches.append(
            self._faults.watch(check, self._clock.monotonic() + seconds, kind, component))

    def _reset(self) -> None:
        for handle in self._watches:
            self._faults.cancel(handle)
        self._watches = []
        self._phase = _Phase.NONE
        self._drawer = 0
        self._update = None
        self._finishing = False
        self._finish_deadline = 0.0

    def _show(self, key: str, **params: object) -> None:
        self._ui.show(View(Screen.REFILL, key, dict(params), requires_session=True))

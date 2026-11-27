"""Repair Controller (behaviour layer, repair-technician sessions).

Secret hidden here: the repair menu and what each repair action does.

    repair faults                       list the active faults
    repair clear <id>                   clear one fault (the only way a fault is cleared)
    repair lock|unlock|extend <d>       drive one drawer
    repair calibrate <d> <count>        calibrate the quantity sensor and correct the record
    repair reboot                       restart the cabinet controller
    repair log [page]                   event log, newest first, 20 entries a page
    repair finish                       lock every drawer, send a snapshot to the HMS, end

Every action is logged with the technician's ID (FR-LOG-06).  Permission is
checked for each command, not only at login.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import List, Optional

from adc import config
from adc.auth.access_control import require_permission
from adc.auth.auth_manager import AuthManager
from adc.clock import Clock
from adc.event_log import EventLog
from adc.events import Event, EventBus, EventType
from adc.fault_manager import FaultManager
from adc.hardware.interface import HardwareInterface
from adc.hms.client import HmsClient
from adc.inventory import Inventory
from adc.mode_manager import ModeManager
from adc.types import (FaultKind, HardwareError, InvalidState, Permission, Screen, Session,
                       UiEvent, View)
from adc.ui.interface import UserInterface


class RepairController:
    function_name = "repair"

    def __init__(self, hardware: HardwareInterface, inventory: Inventory, faults: FaultManager,
                 hms: HmsClient, event_log: EventLog, auth: AuthManager, mode: ModeManager,
                 ui: UserInterface, clock: Clock, bus: EventBus) -> None:
        self._hw = hardware
        self._inventory = inventory
        self._faults = faults
        self._hms = hms
        self._log = event_log
        self._auth = auth
        self._mode = mode
        self._ui = ui
        self._clock = clock
        self._bus = bus
        self._session: Optional[Session] = None
        self._watches: List[object] = []
        self._finishing = False
        self._finish_deadline = 0.0
        self._log_total: Optional[int] = None

    # --- session lifecycle ---------------------------------------------------------------

    def begin(self, session: Session) -> None:
        self._session = session
        self._finishing = False
        self._log_total = None
        self._show("REPAIR_MENU", user_id=session.user_id, faults=self._fault_rows())

    def on_session_end(self) -> None:
        for handle in self._watches:
            self._faults.cancel(handle)
        self._watches = []
        self._finishing = False
        self._session = None

    # --- user input -------------------------------------------------------------------------

    def handle(self, session: Session, event: UiEvent) -> None:
        require_permission(session, Permission.REPAIR_MENU)
        if not self._mode.repair_menu_available():
            self._show("NOT_AVAILABLE_IN_MODE", function=self.function_name, mode=self._mode.mode().value)
            return
        command = event.data.get("command", "")
        args: List[str] = event.data.get("args", [])
        user = session.user_id
        if command == "faults":
            self._show("REPAIR_FAULTS", faults=self._fault_rows())
        elif command == "clear":
            self._clear(session, args)
        elif command in ("lock", "unlock", "extend"):
            self._drawer_action(user, command, args)
        elif command == "calibrate":
            self._calibrate(user, args)
        elif command == "reboot":
            self._reboot(session)
        elif command == "log":
            self._view_log(session, args)
        elif command == "finish":
            self._finish()
        else:
            self._show("REPAIR_USAGE", command=command)

    # --- commands -----------------------------------------------------------------------------

    def _clear(self, session: Session, args: List[str]) -> None:
        raw = args[0] if args else ""
        if not raw.isdigit():
            self._show("REPAIR_BAD_ARGS", usage="repair clear <fault id>")
            return
        try:
            fault = self._faults.clear(session, int(raw))       # logs fault_cleared (FR-LOG-02)
        except InvalidState:
            self._show("REPAIR_NO_SUCH_FAULT", fault_id=raw)
            return
        self._log.repair_action(session.user_id, "clear_fault", fault_id=fault.fault_id)
        self._show("REPAIR_FAULT_CLEARED", fault_id=fault.fault_id, kind=fault.kind.value,
                   component=fault.component, user_id=session.user_id,
                   remaining=len(self._faults.active()))

    def _drawer_arg(self, args: List[str]) -> Optional[int]:
        drawers = self._hw.drawers()
        raw = args[0] if args else ""
        if raw.isdigit() and int(raw) in drawers:
            return int(raw)
        self._show("REPAIR_BAD_DRAWER", drawer=raw or "?", last=max(drawers))
        return None

    def _drawer_action(self, user: str, action: str, args: List[str]) -> None:
        drawer = self._drawer_arg(args)
        if drawer is None:
            return
        try:
            if action == "unlock":
                self._hw.unlock(drawer)
                self._watch(lambda: not self._hw.is_locked(drawer), config.UNLOCK_DEADLINE_S,
                            FaultKind.BROKEN_LOCK, f"drawer{drawer}.lock")
            elif action == "lock":
                if self._hw.is_open(drawer):
                    self._show("DRAWER_STILL_OPEN", drawer=drawer)
                    return
                self._hw.lock(drawer)
                self._watch(lambda: self._hw.is_locked(drawer), config.RELOCK_DEADLINE_S,
                            FaultKind.BROKEN_LOCK, f"drawer{drawer}.lock")
            else:                                                 # extend
                if self._hw.is_locked(drawer):
                    self._show("REPAIR_UNLOCK_FIRST", drawer=drawer)
                    return
                self._hw.extend(drawer)
                self._watch(lambda: self._hw.is_open(drawer), config.EXTEND_DEADLINE_S,
                            FaultKind.BROKEN_ACTUATOR, f"drawer{drawer}.actuator")
        except HardwareError as exc:
            self._log.repair_action(user, action, drawer=drawer, result="hardware error")
            self._faults.report_hardware_error(exc)
            return
        self._log.repair_action(user, action, drawer=drawer)
        self._show("REPAIR_DRAWER_ACTION", drawer=drawer, action=action)

    def _calibrate(self, user: str, args: List[str]) -> None:
        usage = "repair calibrate <drawer> <count>"
        if len(args) != 2 or not args[1].isdigit():
            self._show("REPAIR_BAD_ARGS", usage=usage)
            return
        drawer = self._drawer_arg(args[:1])
        if drawer is None:
            return
        reference = int(args[1])
        if self._hw.is_open(drawer):
            self._show("DRAWER_STILL_OPEN", drawer=drawer)
            return
        try:
            self._hw.calibrate(drawer, reference)
            reading = self._hw.read_quantity(drawer)
        except HardwareError as exc:
            self._log.repair_action(user, "calibrate", drawer=drawer, reference=reference,
                                    result="hardware error")
            self._faults.report_hardware_error(exc)
            self._show("REPAIR_CALIBRATION_FAILED", drawer=drawer, reading="no reading",
                       reference=reference)
            return
        if reading != reference:
            self._log.repair_action(user, "calibrate", drawer=drawer, reference=reference,
                                    reading=reading, result="failed")
            self._faults.report(FaultKind.INACCURATE_SENSOR, f"drawer{drawer}.sensor")
            self._show("REPAIR_CALIBRATION_FAILED", drawer=drawer, reading=reading, reference=reference)
            return
        if self._inventory.drug_in(drawer) is not None:
            self._inventory.recount(drawer, reference)           # the record follows the true count
            self._hms.send_inventory(self._inventory.drug_in(drawer).name)
        self._log.repair_action(user, "calibrate", drawer=drawer, reference=reference, result="ok")
        self._show("REPAIR_CALIBRATED", drawer=drawer, reading=reading, reference=reference)

    def _reboot(self, session: Session) -> None:
        self._log.repair_action(session.user_id, "reboot")
        self._show("REPAIR_REBOOTING")
        self._hw.reboot()
        self._auth.logout(session, reason="reboot")
        self._bus.publish(Event(EventType.REBOOT, {"user_id": session.user_id}))

    def _view_log(self, session: Session, args: List[str]) -> None:
        """Pages are cut from the log as it was when page 1 was opened, so entries added
        while browsing (including this view's own audit record) never shift a page."""
        page = int(args[0]) if args and args[0].isdigit() and int(args[0]) > 0 else 1
        if page == 1 or self._log_total is None:
            self._log_total = self._log.count()
        offset = (page - 1) * config.EVENT_LOG_PAGE_SIZE
        added_since = self._log.count() - self._log_total
        entries = self._log.view(session, offset + added_since, config.EVENT_LOG_PAGE_SIZE)
        entries = [e for i, e in enumerate(entries) if offset + i < self._log_total]
        self._ui.show(View(Screen.LOG, "EVENT_LOG_PAGE",
                           {"entries": [asdict(e) for e in entries], "offset": offset,
                            "total": self._log_total}, requires_session=True))
        self._log.user_action(session.user_id, "view_log", page=page)

    def _finish(self) -> None:
        if self._finishing:
            return
        opened = next((d for d in self._hw.drawers() if self._hw.is_open(d)), None)
        if opened is not None:
            self._show("DRAWER_STILL_OPEN", drawer=opened)
            return
        for drawer in self._hw.drawers():
            if not self._hw.is_locked(drawer):
                try:
                    self._hw.lock(drawer)
                except HardwareError as exc:
                    self._faults.report_hardware_error(exc)
                    continue
                self._watch(lambda d=drawer: self._hw.is_locked(d), config.RELOCK_DEADLINE_S,
                            FaultKind.BROKEN_LOCK, f"drawer{drawer}.lock")
        self._finishing = True
        self._finish_deadline = self._clock.monotonic() + config.RELOCK_DEADLINE_S

    # --- progress, driven by the main loop ------------------------------------------------------

    def tick(self) -> None:
        if self._session is None or not self._finishing:
            return
        all_locked = all(self._hw.is_locked(d) for d in self._hw.drawers())
        if all_locked or self._clock.monotonic() >= self._finish_deadline:
            session = self._session
            self._finishing = False
            self._log.repair_action(session.user_id, "finish")
            self._show("REPAIR_FINISHED")
            self._hms.send_snapshot()                            # state after repair (FR-COM)
            self._auth.logout(session, reason="complete")

    def on_drawer_closed(self, session: Session, drawer: int) -> None:
        """A technician closing a drawer needs no automatic action; `finish` locks it."""

    # --- helpers ----------------------------------------------------------------------------------

    def _fault_rows(self) -> List[dict]:
        return [{"fault_id": f.fault_id, "kind": f.kind.value, "component": f.component}
                for f in self._faults.active()]

    def _watch(self, check, seconds: float, kind: FaultKind, component: str) -> None:
        self._watches.append(
            self._faults.watch(check, self._clock.monotonic() + seconds, kind, component))

    def _show(self, key: str, **params: object) -> None:
        self._ui.show(View(Screen.REPAIR, key, dict(params), requires_session=True))

"""ADC application: wiring and the main loop (composition root).

This is the only module that knows every other module.  It builds the modules
bottom-up, connects the notifications that travel upward (events), routes user
input to the controller that owns it, and runs one step of the system per
``tick``.  It holds no policy of its own: the decisions are in ModeManager,
AuthManager and the controllers.

One ``tick`` (called every 0.1 s by ``run``, or by hand in tests):
  1. user input        - at most the events already waiting
  2. drawer closures   - queued by the hardware, handled here on the main thread
  3. controller steps  - advance an unlock / extend / re-lock in progress
  4. fault detection   - deadlines, sensor self-check
  5. HMS               - heartbeat, retry, flush
  6. session timeout   - 120 s without input ends the session
Everything runs on one thread, so no module needs a lock.
"""
from __future__ import annotations

from typing import Callable, List, Optional

from adc import config
from adc.auth.auth_manager import AuthManager
from adc.auth.user_directory import UserDirectory
from adc.clock import Clock
from adc.controllers.dispensing import DispensingController
from adc.controllers.refill import RefillController
from adc.controllers.repair import RepairController
from adc.event_log import EventLog
from adc.events import Event, EventBus, EventType
from adc.fault_manager import FaultManager
from adc.hardware.interface import HardwareInterface
from adc.hms.client import HmsClient
from adc.hms.link import HmsLink
from adc.inventory import Inventory
from adc.mode_manager import ModeManager
from adc.status_indicator import StatusIndicator
from adc.storage.store import Storage
from adc.types import (AdcError, AuthResult, FaultKind, HardwareError, Mode, PermissionDenied,
                       Role, Screen, Session, UiEvent, UiEventKind, View)
from adc.ui.interface import UserInterface


class AdcApp:
    def __init__(self, hardware: HardwareInterface, storage: Storage, ui: UserInterface,
                 link: HmsLink, clock: Clock, unit_id: str = config.ADC_UNIT_ID,
                 seed_drugs=config.SEED_DRUGS) -> None:
        self.hardware = hardware
        self.storage = storage
        self.ui = ui
        self.clock = clock
        self.reboot_requested = False
        self.errors: List[str] = []              # unexpected failures caught by _guard (tests assert none)
        self._closures: List[int] = []

        storage.seed_defaults(seed_drugs, config.SEED_USERS)              # first run only

        # --- build, bottom-up -----------------------------------------------------------------
        self.bus = EventBus()
        self.event_log = EventLog(storage, clock)
        self.inventory = Inventory(storage, self.bus)
        self.faults = FaultManager(hardware, storage, self.event_log, self.bus, clock, self.inventory)
        self.hms = HmsClient(link, self.bus, clock, unit_id, self.inventory, self.faults, self.event_log)
        self.indicator = StatusIndicator(hardware, ui, self.faults, self.inventory, self.bus)
        self.auth = AuthManager(UserDirectory(storage), self.hms, self.faults, self.event_log,
                                self.bus, clock)
        self.mode = ModeManager(self.faults, self.inventory, self.hms, self.event_log, self.bus)
        common = (hardware, self.inventory, self.faults, self.hms, self.event_log, self.auth,
                  self.mode, ui, clock)
        self.dispensing = DispensingController(*common)
        self.refill = RefillController(*common)
        self.repair = RepairController(*common, bus=self.bus)
        self._by_role = {Role.NURSE: self.dispensing, Role.PHARMACIST: self.refill,
                         Role.REPAIR_TECH: self.repair}

        # --- notifications travelling upward ---------------------------------------------------------
        self.bus.subscribe(EventType.SESSION_STARTED, self._on_session_started)
        self.bus.subscribe(EventType.SESSION_ENDED, self._on_session_ended)
        self.bus.subscribe(EventType.MODE_CHANGED, self._on_mode_changed)
        self.bus.subscribe(EventType.REBOOT, lambda event: setattr(self, "reboot_requested", True))
        hardware.on_drawer_closed(self._closures.append)       # handled in tick, on the main thread

    # --- lifecycle --------------------------------------------------------------------------

    def start(self) -> Mode:
        """Power-on: reload persisted faults, tell the HMS, choose the first mode (FR-MOD-02/03)."""
        self.faults.start()
        self.indicator.refresh()
        self.hms.start()
        self.ui.set_session_active(False)
        mode = self.mode.start()
        self._show_login()
        return mode

    def tick(self, wait: float = 0.0) -> None:
        """One step of the system.  ``wait`` > 0 sleeps in the UI until input arrives."""
        self._guard(lambda: self._drain_input(wait))
        self._guard(self._drain_closures)
        self._guard(self._step_controllers)
        now = self.clock.monotonic()
        self._guard(lambda: self.faults.tick(now))
        self._guard(self.hms.tick)
        self._guard(lambda: self._idle_check(now))

    def run(self, should_stop: Callable[[], bool]) -> None:
        while not should_stop() and not self.reboot_requested:
            self.tick(wait=config.TICK_PERIOD_S)

    # --- input ------------------------------------------------------------------------------

    def _drain_input(self, wait: float) -> None:
        event = self.ui.next_event(wait)
        while event is not None:
            self._guard(lambda e=event: self._handle(e))
            event = self.ui.next_event(0.0)

    def _handle(self, event: UiEvent) -> None:
        session = self.auth.current_session()
        if event.kind is UiEventKind.CREDENTIALS:
            if session is not None:
                self._show(Screen.STATUS, "SESSION_BUSY", requires_session=True)
            else:
                self._login(str(event.data.get("user_id", "")), str(event.data.get("secret", "")))
            return
        if session is None:
            self._show(Screen.LOGIN, "LOGIN_REQUIRED")                  # nothing else before login
            return
        self.auth.touch(session)
        if event.kind is UiEventKind.END_SESSION:
            self._logout(session)
            return
        controller = self._controller_for(event)
        if controller is None:
            return
        try:
            controller.handle(session, event)
        except PermissionDenied:
            self._show(Screen.STATUS, "PERMISSION_DENIED", requires_session=True,
                       role=session.role.value, function=controller.function_name)

    def _controller_for(self, event: UiEvent):
        if event.kind in (UiEventKind.SELECT_DRUG, UiEventKind.QUANTITY):
            return self.dispensing
        if event.kind is UiEventKind.MENU_CHOICE:
            return self.refill if event.data.get("menu") == "refill" else self.repair
        return None

    def _login(self, user_id: str, secret: str) -> None:
        result, _ = self.auth.login(user_id, secret)
        if result is not AuthResult.GRANTED:
            minutes = self.auth.lock_minutes_left(user_id)
            # the failure that triggers the lockout is reported as a lockout, not as "0 attempts left"
            key = ("AUTH_DENIED_LOCKED_OUT" if minutes > 0
                   else "AUTH_DENIED_" + result.name[len("DENIED_"):])
            self._show(Screen.LOGIN, key, remaining=self.auth.attempts_remaining(user_id),
                       minutes=minutes)

    def _logout(self, session: Session) -> None:
        opened = self._open_drawer()
        if opened is not None:
            self._show(Screen.STATUS, "DRAWER_STILL_OPEN", requires_session=True, drawer=opened)
            return
        self.auth.logout(session, reason="user")

    # --- hardware and controllers ----------------------------------------------------------------

    def _drain_closures(self) -> None:
        closed, self._closures[:] = list(self._closures), []
        session = self.auth.current_session()
        for drawer in closed:
            if session is not None:
                self.auth.touch(session)
                self._by_role[session.role].on_drawer_closed(session, drawer)

    def _step_controllers(self) -> None:
        if self.auth.current_session() is not None:
            for controller in self._by_role.values():
                controller.tick()

    def _open_drawer(self) -> Optional[int]:
        return next((d for d in self.hardware.drawers() if self.hardware.is_open(d)), None)

    def _idle_check(self, now: float) -> None:
        session = self.auth.current_session()
        if session is not None and self._open_drawer() is not None:
            self.auth.touch(session)               # a drawer left open is not idleness
        self.auth.tick(now)

    # --- notifications -------------------------------------------------------------------------

    def _on_session_started(self, event: Event) -> None:
        session: Session = event.data["session"]
        self.ui.set_session_active(True)
        if not self.mode.on_session_started(session):
            self._show(Screen.STATUS, "REFILL_UNAVAILABLE", requires_session=True)
            self.auth.logout(session, reason="denied")
            return
        self._by_role[session.role].begin(session)

    def _on_session_ended(self, event: Event) -> None:
        reason = event.data.get("reason")
        for controller in self._by_role.values():
            controller.on_session_end()
        self.ui.set_session_active(False)
        if reason == "timeout":
            self._show(Screen.LOGIN, "SESSION_TIMEOUT")
        elif reason == "user":
            self._show(Screen.LOGIN, "SESSION_ENDED")
        else:
            self._show_login()

    def _on_mode_changed(self, event: Event) -> None:
        old, new = event.data["old"], event.data["new"]
        self._show(Screen.STATUS, "MODE_CHANGED", old=old.value if old else "OFF", new=new.value,
                   causes=event.data.get("causes", []))
        session = self.auth.current_session()
        if new is Mode.FAULT and session is not None and session.role is Role.NURSE:
            self.dispensing.abort(session)         # hardware/software fault: no dispensing, even mid-session

    # --- helpers ------------------------------------------------------------------------------

    def _guard(self, step: Callable[[], None]) -> None:
        """A failure inside one step is reported as a fault; it never stops the main loop."""
        try:
            step()
        except HardwareError as exc:
            self.faults.report_hardware_error(exc)
        except AdcError as exc:
            self.errors.append(repr(exc))
            self.faults.report(FaultKind.INVALID_STATE, f"app.{type(exc).__name__}")
        except Exception as exc:  # noqa: BLE001 - last line of defence for the safety-critical loop
            self.errors.append(repr(exc))
            self.faults.report(FaultKind.INVALID_STATE, "app.unexpected")

    def _show(self, screen: Screen, key: str, requires_session: bool = False, **params: object) -> None:
        self.ui.show(View(screen, key, params, requires_session=requires_session))

    def _show_login(self) -> None:
        self._show(Screen.LOGIN, "LOGIN_PROMPT")

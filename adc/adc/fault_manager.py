"""Fault Detection & Handling (service layer).

Secret hidden here: the fault catalogue, the detection rules and timeouts, and
the active-fault list.  Controllers never contain timeout logic: they register
what must be true by when (``watch``) and this module reports the fault if it
is not.  Everything is detected well inside the 10 s limit (FR-FLT-01/02):

* ``watch`` deadlines are 1 s (unlock, re-lock) or 2 s (extend);
* an idle self-check reads every closed drawer's sensor every 2 s;
* the module watchdog is evaluated on every tick.

Active faults are persisted, so a reboot or power cut never silently clears one
(faults are cleared only by a repair technician, FR-FLT-05/06).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from adc import config
from adc.auth.access_control import require_permission
from adc.clock import Clock
from adc.event_log import EventLog
from adc.events import Event, EventBus, EventType
from adc.hardware.interface import HardwareInterface
from adc.inventory import Inventory
from adc.storage.store import Storage
from adc.types import Fault, FaultKind, HardwareError, InvalidState, Permission, Session


@dataclass(eq=False)
class _Watch:
    check: Callable[[], bool]
    deadline: float
    kind: FaultKind
    component: str
    cancelled: bool = False


_SUFFIX_TO_KIND = {
    ".lock": FaultKind.BROKEN_LOCK,
    ".actuator": FaultKind.BROKEN_ACTUATOR,
    ".motor": FaultKind.UNRESPONSIVE_MOTOR,
    ".sensor": FaultKind.INACCURATE_SENSOR,
}


class FaultManager:
    def __init__(self, hardware: HardwareInterface, storage: Storage, event_log: EventLog,
                 bus: EventBus, clock: Clock, inventory: Inventory) -> None:
        self._hardware = hardware
        self._storage = storage
        self._log = event_log
        self._bus = bus
        self._clock = clock
        self._inventory = inventory
        self._active: Dict[int, Fault] = {}
        self._watches: List[_Watch] = []
        self._watchdogs: Dict[str, Callable[[], bool]] = {}
        self._next_self_check = 0.0
        bus.set_error_handler(self._on_bus_error)

    # --- lifecycle ---------------------------------------------------------------------

    def start(self) -> None:
        """Reload the faults that were active before the last shutdown (FR-MOD-03)."""
        self._active = {f.fault_id: f for f in self._storage.load_faults()}

    # --- reporting -----------------------------------------------------------------------

    def report(self, kind: FaultKind, component: str) -> Fault:
        """Add a fault to the active list (idempotent per kind and component), log it
        and publish FAULT_RAISED."""
        for fault in self._active.values():
            if fault.kind is kind and fault.component == component:
                return fault
        raised_at = self._clock.now()
        fault_id = self._storage.save_fault(kind, component, raised_at)
        fault = Fault(fault_id, kind, component, raised_at)
        self._active[fault_id] = fault
        self._log.fault_detected(fault)
        self._bus.publish(Event(EventType.FAULT_RAISED, {"fault": fault}))
        return fault

    def report_hardware_error(self, error: HardwareError) -> Fault:
        """Classify a HardwareError by the suffix of its component name."""
        for suffix, kind in _SUFFIX_TO_KIND.items():
            if error.component.endswith(suffix):
                return self.report(kind, error.component)
        return self.report(FaultKind.INVALID_STATE, error.component)

    def inject(self, kind: FaultKind, component: str) -> Fault:
        """Demo and test only: same path as a real detection."""
        return self.report(kind, component)

    # --- detection rules -----------------------------------------------------------------------

    def watch(self, check: Callable[[], bool], deadline: float, kind: FaultKind,
              component: str) -> object:
        """Expect ``check()`` to be true before ``deadline`` (monotonic seconds);
        otherwise report ``kind`` on ``component``.  Returns a handle for ``cancel``."""
        handle = _Watch(check, deadline, kind, component)
        self._watches.append(handle)
        return handle

    def cancel(self, handle: object) -> None:
        """Stop expecting what ``watch`` was told to expect (the operation was abandoned,
        so a missing effect is no longer a fault)."""
        if isinstance(handle, _Watch):
            handle.cancelled = True
            self._discard(handle)

    def _discard(self, handle: "_Watch") -> None:
        self._watches = [w for w in self._watches if w is not handle]

    def register_watchdog(self, component: str, alive: Callable[[], bool]) -> None:
        """Report UNRESPONSIVE_MODULE whenever ``alive()`` is false."""
        self._watchdogs[component] = alive

    def tick(self, now: float) -> None:
        """Call at least once a second with monotonic seconds."""
        for watch in list(self._watches):
            if watch.cancelled:
                continue
            try:
                ok = watch.check()
            except HardwareError as exc:
                self._discard(watch)
                self.report_hardware_error(exc)
                continue
            if ok:
                self._discard(watch)
            elif now >= watch.deadline:
                self._discard(watch)
                self.report(watch.kind, watch.component)
        for component, alive in self._watchdogs.items():
            try:
                healthy = alive()
            except Exception:  # noqa: BLE001 - a watchdog probe that fails means "not alive"
                healthy = False
            if not healthy:
                self.report(FaultKind.UNRESPONSIVE_MODULE, component)
        if now >= self._next_self_check:
            self._next_self_check = now + config.SENSOR_SELF_CHECK_PERIOD_S
            self._sensor_self_check()

    def _sensor_self_check(self) -> None:
        """A drawer at rest must read the quantity on record (FR-FLT-02, sensor)."""
        for drug in self._inventory.list_drugs():
            drawer = drug.drawer
            try:
                if self._hardware.is_open(drawer) or not self._hardware.is_locked(drawer):
                    continue                                   # in use: the count may change
                reading = self._hardware.read_quantity(drawer)
            except HardwareError as exc:
                self.report_hardware_error(exc)
                continue
            if reading != drug.quantity:
                self.report(FaultKind.INACCURATE_SENSOR, f"drawer{drawer}.sensor")

    def _on_bus_error(self, error: Exception, event: Event) -> None:
        """A subscriber raised: report it rather than crash the main loop."""
        self.report(FaultKind.INVALID_STATE, f"event_bus.{event.type.name}")

    # --- the active list ---------------------------------------------------------------------------

    def active(self) -> List[Fault]:
        return [self._active[i] for i in sorted(self._active)]

    def has_active(self) -> bool:
        return bool(self._active)

    def clear(self, session: Session, fault_id: int) -> Fault:
        """Repair technician only (FR-FLT-06).  Never automatic."""
        require_permission(session, Permission.CLEAR_FAULT)
        fault = self._active.get(fault_id)
        if fault is None:
            raise InvalidState(f"fault {fault_id} is not active")
        self._storage.delete_fault(fault_id)
        del self._active[fault_id]
        self._log.fault_cleared(fault, session.user_id)
        self._bus.publish(Event(EventType.FAULT_CLEARED, {"fault": fault, "user_id": session.user_id}))
        return fault

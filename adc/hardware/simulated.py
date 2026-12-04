"""Simulated cabinet: the HardwareInterface implementation used for the demo and
the tests, plus the controls the demonstrator uses to play the physical world.

The simulation is a pure function of the clock: a command schedules its effect
at ``now + delay`` and every read settles whatever is due.  There are no
threads, so it behaves identically with a real clock and a fake one.

Fault injection (``inject_fault(kind, drawer)``):
  lock      bolt is stuck: lock/unlock commands have no effect
  actuator  drawer pusher is broken: extend is accepted but nothing moves
  motor     motor controller does not answer: extend raises HardwareError
  sensor    quantity sensor returns invalid readings
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

from adc.adc_types import HardwareError
from adc.clock import Clock
from adc.hardware.interface import HardwareInterface

INJECTABLE = ("lock", "actuator", "motor", "sensor")

# assumed device delays (NAT-4), well inside the ADC's 1 s / 2 s deadlines
UNLOCK_DELAY = 0.5
LOCK_DELAY = 0.3
EXTEND_DELAY = 1.5


@dataclass
class _Drawer:
    count: int
    locked: bool = True
    open: bool = False
    offset: int = 0                                  # calibration offset
    pending_lock: Optional[Tuple[bool, float]] = None  # (target locked?, due time)
    pending_extend: Optional[float] = None           # due time
    faults: Set[str] = field(default_factory=set)


class SimulatedHardware(HardwareInterface):
    def __init__(self, clock: Clock, counts: Dict[int, int],
                 on_event: Optional[Callable[[str], None]] = None,
                 unlock_delay: float = UNLOCK_DELAY,
                 lock_delay: float = LOCK_DELAY,
                 extend_delay: float = EXTEND_DELAY) -> None:
        self._clock = clock
        self._drawers: Dict[int, _Drawer] = {d: _Drawer(count=c) for d, c in counts.items()}
        self._unlock_delay, self._lock_delay, self._extend_delay = unlock_delay, lock_delay, extend_delay
        self._closed_cb: Optional[Callable[[int], None]] = None
        self._say = on_event or (lambda message: None)
        self._powered = True
        self.led_on = False
        self.alerts: List[str] = []
        self.reboots = 0

    # --- internals -----------------------------------------------------------

    def _get(self, drawer: int) -> _Drawer:
        if drawer not in self._drawers:
            raise HardwareError(f"drawer{drawer}", "no such drawer")
        return self._drawers[drawer]

    def _need_power(self, component: str) -> None:
        if not self._powered:
            raise HardwareError(component, "no power")

    def _settle(self, drawer: int) -> _Drawer:
        dr = self._get(drawer)
        if not self._powered:
            return dr
        now = self._clock.monotonic()
        if dr.pending_lock is not None and now >= dr.pending_lock[1]:
            target = dr.pending_lock[0]
            if not target:
                dr.locked, dr.pending_lock = False, None
            elif not dr.open:                    # a bolt engages only on a closed drawer
                dr.locked, dr.pending_lock = True, None
        if dr.pending_extend is not None and now >= dr.pending_extend:
            dr.pending_extend = None
            if not dr.locked:
                dr.open = True
        return dr

    # --- HardwareInterface ----------------------------------------------------

    def drawers(self) -> List[int]:
        return sorted(self._drawers)

    def unlock(self, drawer: int) -> None:
        self._need_power(f"drawer{drawer}.lock")
        dr = self._settle(drawer)
        self._say(f"[HW] drawer {drawer}: unlock command")
        if "lock" in dr.faults:
            return                                # stuck bolt: no effect, no error
        dr.pending_lock = (False, self._clock.monotonic() + self._unlock_delay)

    def lock(self, drawer: int) -> None:
        self._need_power(f"drawer{drawer}.lock")
        dr = self._settle(drawer)
        self._say(f"[HW] drawer {drawer}: lock command")
        dr.pending_extend = None
        if "lock" in dr.faults:
            return
        dr.pending_lock = (True, self._clock.monotonic() + self._lock_delay)

    def extend(self, drawer: int) -> None:
        self._need_power(f"drawer{drawer}.motor")
        dr = self._settle(drawer)
        if "motor" in dr.faults:
            raise HardwareError(f"drawer{drawer}.motor", "the motor controller did not answer")
        self._say(f"[HW] drawer {drawer}: extend command")
        if "actuator" in dr.faults:
            return                                # broken pusher: accepted, nothing moves
        dr.pending_extend = self._clock.monotonic() + self._extend_delay

    def is_locked(self, drawer: int) -> bool:
        return self._settle(drawer).locked

    def is_open(self, drawer: int) -> bool:
        return self._settle(drawer).open

    def read_quantity(self, drawer: int) -> int:
        self._need_power(f"drawer{drawer}.sensor")
        dr = self._settle(drawer)
        if "sensor" in dr.faults:
            raise HardwareError(f"drawer{drawer}.sensor", "the quantity reading is out of range")
        return dr.count + dr.offset

    def calibrate(self, drawer: int, reference: int) -> None:
        self._need_power(f"drawer{drawer}.sensor")
        dr = self._settle(drawer)
        if "sensor" in dr.faults:
            raise HardwareError(f"drawer{drawer}.sensor", "the sensor cannot be calibrated")
        dr.offset = reference - dr.count

    def set_fault_led(self, on: bool) -> None:
        if on != self.led_on:
            self._say(f"[HW] fault LED {'ON' if on else 'OFF'}")
        self.led_on = on

    def sound_alert(self, tone: str) -> None:
        self.alerts.append(tone)
        self._say(f"[HW] buzzer: {tone}")

    def on_drawer_closed(self, callback: Callable[[int], None]) -> None:
        self._closed_cb = callback

    def reboot(self) -> None:
        self.reboots += 1
        self.led_on = False
        for dr in self._drawers.values():
            dr.pending_lock = dr.pending_extend = None
            dr.locked, dr.open = True, False      # re-home: retract and lock
        self._say("[HW] controller rebooted: every drawer retracted and locked")

    # --- the physical world (used by the control panel and the tests) ---------

    def inject_fault(self, kind: str, drawer: int) -> None:
        if kind not in INJECTABLE:
            raise ValueError(f"unknown fault '{kind}'; use one of {', '.join(INJECTABLE)}")
        self._get(drawer).faults.add(kind)
        self._say(f"[SIM] drawer {drawer}: {kind} failure injected")

    def clear_injection(self, kind: str, drawer: int) -> None:
        self._get(drawer).faults.discard(kind)
        self._say(f"[SIM] drawer {drawer}: {kind} repaired")

    def injected(self) -> Dict[int, Set[str]]:
        return {d: set(dr.faults) for d, dr in self._drawers.items() if dr.faults}

    def close_drawer(self, drawer: int) -> bool:
        """A person pushes the drawer closed.  Fires the closure callback."""
        dr = self._settle(drawer)
        if not dr.open:
            return False
        dr.open = False
        dr.pending_extend = None
        self._say(f"[SIM] drawer {drawer}: closed by hand")
        if self._closed_cb is not None:
            self._closed_cb(drawer)
        return True

    def pull(self, drawer: int) -> bool:
        """A person tries to pull the drawer open.  Works only if the bolt is free."""
        dr = self._settle(drawer)
        if dr.locked:
            self._say(f"[SIM] drawer {drawer}: pulled by hand, stays shut (bolt locked)")
            return False
        dr.open = True
        self._say(f"[SIM] drawer {drawer}: pulled open by hand (bolt was unlocked)")
        return True

    def remove_items(self, drawer: int, count: int) -> bool:
        dr = self._settle(drawer)
        if not dr.open:
            return False
        dr.count = max(0, dr.count - count)
        self._say(f"[SIM] drawer {drawer}: {count} item(s) removed, {dr.count} left")
        return True

    def add_items(self, drawer: int, count: int) -> bool:
        dr = self._settle(drawer)
        if not dr.open:
            return False
        dr.count += count
        self._say(f"[SIM] drawer {drawer}: {count} item(s) added, {dr.count} now")
        return True

    def drift(self, drawer: int, delta: int) -> None:
        """The physical count changes without the ADC being told (item taken or added
        by hand, or a sensor that drifted).  The idle self-check then finds a mismatch."""
        dr = self._get(drawer)
        dr.count = max(0, dr.count + delta)
        self._say(f"[SIM] drawer {drawer}: count changed by {delta:+d} behind the ADC's back")

    def true_count(self, drawer: int) -> int:
        """What is physically in the drawer, ignoring the sensor."""
        return self._get(drawer).count

    def open_drawers(self) -> List[int]:
        return [d for d in self.drawers() if self._settle(d).open]

    def drop_power(self) -> None:
        """Power is cut: every bolt springs shut and stays shut (NFR-SAF-01)."""
        self._powered = False
        for dr in self._drawers.values():
            dr.pending_lock = dr.pending_extend = None
            dr.locked = True
        self.led_on = False
        self._say("[SIM] POWER LOST: every bolt is locked, the ADC is off")

    def restore_power(self) -> None:
        self._powered = True
        self._say("[SIM] power restored")

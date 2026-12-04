"""Hardware Interface Manager (abstract).

Secret hidden here: device protocols, units, polling and calibration maths, and
which cabinet vendor is installed.  The rest of the ADC sees only these
operations.  There is no policy and no timing decision in this layer: callers
decide *when* something must have happened and ask FaultManager to watch it.

Conventions
* Drawers are numbered 1..N (``drawers()``).
* Commands return immediately.  Effects are confirmed by reading feedback
  (``is_locked``, ``is_open``), which is what the deadlines in FaultManager
  check.  A device that silently fails to act is therefore detected by its
  missing feedback, not by an exception.
* ``HardwareError`` is raised when the device refuses or cannot answer a
  command.  Its ``component`` ends in ``.lock``, ``.actuator``, ``.motor`` or
  ``.sensor`` so FaultManager can classify it.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, List


class HardwareInterface(ABC):
    @abstractmethod
    def drawers(self) -> List[int]:
        """Drawer numbers present in this cabinet."""

    @abstractmethod
    def unlock(self, drawer: int) -> None:
        """Drive the bolt of ``drawer`` open.  Confirm with ``is_locked``."""

    @abstractmethod
    def lock(self, drawer: int) -> None:
        """Drive the bolt shut (it engages once the drawer is closed)."""

    @abstractmethod
    def extend(self, drawer: int) -> None:
        """Push the drawer out.  Pre: bolt unlocked.  Confirm with ``is_open``.
        Raises HardwareError('drawerN.motor') if the motor does not answer."""

    @abstractmethod
    def is_locked(self, drawer: int) -> bool:
        """Bolt feedback."""

    @abstractmethod
    def is_open(self, drawer: int) -> bool:
        """Drawer-position feedback (True while the drawer is out)."""

    @abstractmethod
    def read_quantity(self, drawer: int) -> int:
        """Calibrated unit count.  Meaningful while the drawer is closed.
        Raises HardwareError('drawerN.sensor') if the reading is invalid."""

    @abstractmethod
    def calibrate(self, drawer: int, reference: int) -> None:
        """Afterwards ``read_quantity`` equals ``reference``.
        Raises HardwareError('drawerN.sensor') if the sensor cannot be calibrated."""

    @abstractmethod
    def set_fault_led(self, on: bool) -> None:
        """Fault / critically-low indicator LED."""

    @abstractmethod
    def sound_alert(self, tone: str) -> None:
        """Audible alert (NFR-USA-06).  ``tone`` names the pattern."""

    @abstractmethod
    def on_drawer_closed(self, callback: Callable[[int], None]) -> None:
        """Register the single callback fired once per physical closure.
        A later call replaces the earlier callback."""

    @abstractmethod
    def reboot(self) -> None:
        """Restart the cabinet controller.  Every bolt ends locked."""

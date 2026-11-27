"""Status Indication Control (service layer).

Secret hidden here: when the LED and the alerts are on, and how an alert is
expressed.  The LED is on if and only if a hardware or software fault is active
or any drug is critically low (FR-IND-01/02).  Every alert has an icon and text
on screen plus a sound, never colour alone (NFR-USA-01).  Alert text before
login never names a drug (NFR-SEC-01).
"""
from __future__ import annotations

from adc.events import Event, EventBus, EventType
from adc.fault_manager import FaultManager
from adc.hardware.interface import HardwareInterface
from adc.inventory import Inventory
from adc.types import AlertKind, Screen, View
from adc.ui.interface import UserInterface

_TONES = {
    AlertKind.FAULT: "triple-beep",
    AlertKind.CRITICALLY_LOW: "double-beep",
    AlertKind.COMM_LOST: "long-beep",
    AlertKind.SESSION: "single-beep",
}


class StatusIndicator:
    def __init__(self, hardware: HardwareInterface, ui: UserInterface, faults: FaultManager,
                 inventory: Inventory, bus: EventBus) -> None:
        self._hardware = hardware
        self._ui = ui
        self._faults = faults
        self._inventory = inventory
        bus.subscribe(EventType.FAULT_RAISED, self._on_fault_raised)
        bus.subscribe(EventType.FAULT_CLEARED, lambda e: self.refresh())
        bus.subscribe(EventType.CRITICALLY_LOW_SET, self._on_low_set)
        bus.subscribe(EventType.CRITICALLY_LOW_CLEARED, lambda e: self.refresh())
        bus.subscribe(EventType.COMM_LOST, self._on_comm_lost)
        bus.subscribe(EventType.COMM_RESTORED, self._on_comm_restored)

    def refresh(self) -> None:
        """LED on iff a hardware/software fault is active or a drug is critically low."""
        self._hardware.set_fault_led(self._faults.has_active() or self._inventory.any_critically_low())

    def alert(self, kind: AlertKind, key: str, **params: object) -> None:
        """Show the alert on screen and sound it."""
        self._ui.alert(kind, key, **params)
        self._hardware.sound_alert(_TONES[kind])

    # --- event handlers ---------------------------------------------------------------------

    def _on_fault_raised(self, event: Event) -> None:
        fault = event.data["fault"]
        self.refresh()
        self.alert(AlertKind.FAULT, "ALERT_FAULT", component=fault.component,
                   fault_kind=fault.kind.value)

    def _on_low_set(self, event: Event) -> None:
        self.refresh()
        self.alert(AlertKind.CRITICALLY_LOW, "ALERT_CRITICALLY_LOW")

    def _on_comm_lost(self, event: Event) -> None:
        self._ui.set_notice("NOTICE_COMM_LOST")                  # stays on screen until restored
        self.alert(AlertKind.COMM_LOST, "ALERT_COMM_LOST")

    def _on_comm_restored(self, event: Event) -> None:
        self._ui.set_notice(None)
        self._ui.show(View(Screen.STATUS, "COMM_RESTORED"))

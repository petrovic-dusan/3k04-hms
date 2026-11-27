"""Inventory Management (service layer).

Secret hidden here: the quantity, threshold and flag rules.  The one rule that
is likely to change (strictly below the threshold, or at or below; one
threshold or two) lives in ``_is_low``, so the wording difference in D1
(FR-INV-09 "below" vs US-MOD-11 "at or below") is a one-line change.

Recorded quantity changes only through ``commit_dispense`` or ``apply_refill``.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from adc.events import Event, EventBus, EventType
from adc.storage.store import Storage
from adc.types import Drug, InvalidState


class Inventory:
    def __init__(self, storage: Storage, bus: EventBus) -> None:
        self._storage = storage
        self._bus = bus
        self._drugs: Dict[str, Drug] = {d.name: d for d in storage.load_drugs()}

    # --- rules -----------------------------------------------------------------------

    @staticmethod
    def _is_low(drug: Drug) -> bool:
        """FR-INV-09: flagged when the quantity has fallen below the threshold."""
        return drug.quantity < drug.threshold

    # --- reads -------------------------------------------------------------------------

    def list_drugs(self) -> List[Drug]:
        return [self._copy(d) for d in sorted(self._drugs.values(), key=lambda d: d.drawer)]

    def find(self, name: str) -> Optional[Drug]:
        """Case-insensitive lookup; returns a copy."""
        for drug in self._drugs.values():
            if drug.name.lower() == name.strip().lower():
                return self._copy(drug)
        return None

    def quantity(self, name: str) -> int:
        return self._get(name).quantity

    def drawer_for(self, name: str) -> int:
        return self._get(name).drawer

    def drug_in(self, drawer: int) -> Optional[Drug]:
        for drug in self._drugs.values():
            if drug.drawer == drawer:
                return self._copy(drug)
        return None

    def can_dispense(self, name: str, quantity: int) -> bool:
        """FR-DSP-02: 0 < quantity <= recorded quantity.  Pure."""
        drug = self._drugs.get(name)
        return drug is not None and 0 < quantity <= drug.quantity

    def critically_low(self) -> List[str]:
        return [d.name for d in self.list_drugs() if d.critically_low]

    def any_critically_low(self) -> bool:
        return any(d.critically_low for d in self._drugs.values())

    # --- changes -------------------------------------------------------------------------

    def commit_dispense(self, name: str, removed: int) -> None:
        """Pre: 0 < removed <= recorded.  Quantity decreases, is persisted, and the
        flag is re-evaluated; CRITICALLY_LOW_SET is published when it newly sets."""
        drug = self._get(name)
        if not 0 < removed <= drug.quantity:
            raise InvalidState(f"cannot commit a dispense of {removed} from {drug.quantity} of {name}")
        drug.quantity -= removed
        newly_low = self._is_low(drug) and not drug.critically_low
        if newly_low:
            drug.critically_low = True
        self._storage.save_drug(drug)
        if newly_low:
            self._bus.publish(Event(EventType.CRITICALLY_LOW_SET, {"drug": name}))

    def apply_refill(self, drawer: int, counted: int) -> None:
        """The recorded quantity becomes the sensor count (FR-INV-07).  Does not clear
        flags: that happens only when the pharmacist finishes (``complete_refill``)."""
        drug = next((d for d in self._drugs.values() if d.drawer == drawer), None)
        if drug is None:
            raise InvalidState(f"no drug is stored in drawer {drawer}")
        if counted < 0:
            raise InvalidState("a count cannot be negative")
        drug.quantity = counted
        self._storage.save_drug(drug)

    def recount(self, drawer: int, counted: int) -> None:
        """A technician's calibration makes the record agree with the true count.  Unlike
        a refill it also sets the critically-low flag when the count is below threshold."""
        self.apply_refill(drawer, counted)
        drug = next(d for d in self._drugs.values() if d.drawer == drawer)
        if self._is_low(drug) and not drug.critically_low:
            drug.critically_low = True
            self._storage.save_drug(drug)
            self._bus.publish(Event(EventType.CRITICALLY_LOW_SET, {"drug": drug.name}))

    def complete_refill(self) -> bool:
        """FR-INV-08: clear the flag only on drugs no longer low.  True when no drug
        remains flagged."""
        for drug in self._drugs.values():
            if drug.critically_low and not self._is_low(drug):
                drug.critically_low = False
                self._storage.save_drug(drug)
                self._bus.publish(Event(EventType.CRITICALLY_LOW_CLEARED, {"drug": drug.name}))
        return not self.any_critically_low()

    def set_threshold(self, name: str, threshold: int) -> None:
        """FR-INV-02: persisted, then the flag is re-evaluated."""
        drug = self._get(name)
        if threshold < 0:
            raise InvalidState("a threshold cannot be negative")
        drug.threshold = threshold
        newly_low = self._is_low(drug) and not drug.critically_low
        if newly_low:
            drug.critically_low = True
        self._storage.save_drug(drug)
        if newly_low:
            self._bus.publish(Event(EventType.CRITICALLY_LOW_SET, {"drug": name}))

    # --- internals --------------------------------------------------------------------------

    def _get(self, name: str) -> Drug:
        if name not in self._drugs:
            raise InvalidState(f"unknown drug '{name}'")
        return self._drugs[name]

    @staticmethod
    def _copy(drug: Drug) -> Drug:
        return Drug(drug.name, drug.drawer, drug.quantity, drug.threshold, drug.critically_low)

"""Event Logging (service layer).

Secret hidden here: the record format and what counts as an event.  Callers use
the typed wrappers, so every D1 record has exactly the fields FR-LOG-01..06
name and a caller cannot leave one out.  Logging works while the HMS is
unreachable (NFR-AVL-02) because it only needs local storage.
"""
from __future__ import annotations

from typing import Any, List, Optional

from adc.auth.access_control import require_permission
from adc.clock import Clock
from adc.storage.store import Storage
from adc.types import EventRecord, Fault, Permission, Session


class EventLog:
    def __init__(self, storage: Storage, clock: Clock) -> None:
        self._storage = storage
        self._clock = clock

    def record(self, kind: str, user_id: Optional[str] = None, component: Optional[str] = None,
               **details: Any) -> int:
        """Stamp with the clock and append.  Raises StorageError if it cannot."""
        return self._storage.append_event(
            EventRecord(None, self._clock.now(), kind, user_id, component, details))

    # --- typed wrappers (one per D1 log requirement) -----------------------------------

    def fault_detected(self, fault: Fault) -> int:                       # FR-LOG-01
        return self.record("fault_detected", component=fault.component,
                           fault_id=fault.fault_id, fault_kind=fault.kind.value,
                           fault_class=fault.kind.fault_class.value)

    def fault_cleared(self, fault: Fault, user_id: str) -> int:          # FR-LOG-02
        return self.record("fault_cleared", user_id=user_id, component=fault.component,
                           fault_id=fault.fault_id, fault_kind=fault.kind.value)

    def refill(self, user_id: str, drawer: int, drug: str, quantity: int) -> int:   # FR-LOG-03
        return self.record("refill", user_id=user_id, component=f"drawer{drawer}",
                           drawer=drawer, drug=drug, quantity=quantity)

    def auth_failed(self, user_id: Optional[str], reason: str) -> int:   # FR-LOG-04
        return self.record("auth_failed", user_id=user_id, reason=reason)

    def dispense(self, user_id: str, drug: str, quantity: int, drawer: int) -> int:  # FR-LOG-05
        return self.record("dispense", user_id=user_id, component=f"drawer{drawer}",
                           drug=drug, quantity=quantity, drawer=drawer)

    def repair_action(self, user_id: str, action: str, **details: Any) -> int:      # FR-LOG-06
        return self.record("repair_action", user_id=user_id, action=action, **details)

    def user_action(self, user_id: str, action: str, **details: Any) -> int:        # NFR-AUD-01
        return self.record("user_action", user_id=user_id, action=action, **details)

    def mode_changed(self, old: Optional[str], new: str) -> int:         # NFR-AVL-01
        return self.record("mode_change", old=old, new=new)

    # --- reading (technician only) -------------------------------------------------------

    def view(self, session: Session, offset: int, limit: int) -> List[EventRecord]:
        """Newest first.  Requires VIEW_EVENT_LOG (FR-LOG-07).  Repair-mode gating is
        enforced by RepairController, which knows the mode.  Read-only: this module
        has no operation that modifies or deletes an entry (NFR-AUD-03)."""
        require_permission(session, Permission.VIEW_EVENT_LOG)
        return self._storage.read_events(offset, limit)

    def count(self) -> int:
        return self._storage.count_events()

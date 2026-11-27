"""Hospital Monitoring System simulator (the other side of the ADC <-> HMS interface).

It speaks the same messages as the real HMS and applies the same approval rule:
a dispense request is approved when the unit's last status is OK, the user is
not refused, and the quantity is no more than the stock the unit last reported.
It implements ``HmsLink`` directly, serves any number of ADCs (everything is
keyed by the ``unit_id`` carried in each message), and can be made unavailable,
or told to refuse particular users, so the TAs can trigger each case without
starting the real HMS.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Set, Tuple

from adc.clock import Clock
from adc.hms.link import HmsLink, Message


class HmsSimulator(HmsLink):
    def __init__(self, clock: Clock, echo: Optional[Callable[[str], None]] = None) -> None:
        self._clock = clock
        self._echo = echo or (lambda text: None)
        self.available = True
        self.denied_users: Set[str] = set()
        self.received: List[Tuple[float, Message]] = []      # every message that arrived, as sent
        self.status: Dict[str, str] = {}                      # unit_id -> OK / FAULT
        self.inventory: Dict[str, Dict[str, int]] = {}        # unit_id -> medicine -> quantity
        self.requests: List[Message] = []                     # every dispense request (flattened)
        self.approved: List[Message] = []                     # the approved ones

    # --- HmsLink -----------------------------------------------------------------

    def send(self, message: Message) -> Optional[Message]:
        if not self.available:
            return None
        self.received.append((self._clock.monotonic(), dict(message)))
        unit = str(message.get("unit_id"))
        kind = message.get("message_type")
        fields = dict(message.get("additional_fields") or {})
        if kind == "STATUS":
            changed = self.status.get(unit) != str(fields.get("status"))
            self.status[unit] = str(fields.get("status"))
            if changed:                                        # heartbeats that change nothing stay quiet
                self._echo(f"[HMS] {unit} status: {fields.get('status')}")
            return {}
        if kind == "INVENTORY":
            self.inventory.setdefault(unit, {})[str(fields.get("medicine"))] = int(fields.get("new_qty", 0))
            self._echo(f"[HMS] {unit} inventory: {fields.get('medicine')} = {fields.get('new_qty')}")
            return {}
        if kind == "REQUEST":
            request = {"unit_id": unit, **fields}
            self.requests.append(request)
            stock = self.inventory.get(unit, {}).get(str(fields.get("medicine")), 0)
            approved = (self.status.get(unit) == "OK"
                        and fields.get("user_id") not in self.denied_users
                        and int(fields.get("requested_qty") or 0) <= stock)
            if approved:
                self.approved.append(request)
            self._echo(f"[HMS] {unit} request: {fields.get('user_id')} wants {fields.get('requested_qty')} x "
                       f"{fields.get('medicine')} -> {'APPROVED' if approved else 'DENIED'}")
            return {"request_id": fields.get("request_id"), "approved": approved}
        return {}

    # --- controls ----------------------------------------------------------------

    def set_available(self, available: bool) -> None:
        self.available = available
        self._echo(f"[HMS] now {'AVAILABLE' if available else 'UNAVAILABLE'}")

    def messages_of(self, kind: str) -> List[Message]:
        """Messages of one type ('status', 'inventory', 'request'), flattened to
        ``{"unit_id", **additional_fields}`` for easy reading."""
        return [{"unit_id": m.get("unit_id"), **(m.get("additional_fields") or {})}
                for _, m in self.received if str(m.get("message_type")).lower() == kind.lower()]

    def describe(self) -> str:
        return "in-process HMS simulator"

    def summary(self) -> str:
        lines = [f"HMS (simulated) available: {self.available}"]
        for unit in sorted(set(self.status) | set(self.inventory)):
            lines.append(f"  {unit}: status {self.status.get(unit, '?')}, inventory {self.inventory.get(unit, {})}")
        lines.append(f"  messages received: {len(self.received)}, dispenses approved: {len(self.approved)}")
        return "\n".join(lines)

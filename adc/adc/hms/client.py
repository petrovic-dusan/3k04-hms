"""HMS Communication Manager (service layer).

Secret hidden here: the message contents and the reliability policy: the
offline queue, the retry and the loss rule.

Message shapes, as the Hospital Monitoring System (HMS) reads them.  ``unit_id``
is this ADC's ID, stamped on every message because one HMS serves many ADCs:

    {"unit_id", "message_type": "STATUS",    "additional_fields": {"status": "OK" | "FAULT"}}
    {"unit_id", "message_type": "INVENTORY", "additional_fields": {"medicine", "new_qty"}}
    {"unit_id", "message_type": "REQUEST",   "additional_fields":
                                {"request_id", "user_id", "medicine", "requested_qty"}}
    reply to a request:  {"request_id", "approved": bool}

A request asks the HMS to approve one dispense before any drawer is unlocked.
The HMS approves it when the unit's status is OK, the user is on its list of
authorized personnel, and the quantity is no more than the stock the unit last
reported.  After the dispense the new stock is sent as an inventory message.

Behaviour when the HMS is unavailable (``HmsLink.send`` returns None):
  1. the first failed send declares communication lost and publishes COMM_LOST;
  2. new logins and dispense requests are refused;
  3. status and inventory messages wait in an in-memory queue, oldest first;
  4. once a second the client retries; on the first success it publishes
     COMM_RESTORED, flushes the queue in order, then sends a full snapshot.
While online, the current status is sent every 5 s as a heartbeat (FR-COM-08).
That keeps the HMS from marking the unit SUSPECT, and it is how a loss is
noticed when nothing else is being sent.
"""
from __future__ import annotations

import uuid
from collections import deque
from typing import Deque, Optional

from adc import config
from adc.clock import Clock
from adc.event_log import EventLog
from adc.events import Event, EventBus, EventType
from adc.fault_manager import FaultManager
from adc.hms.link import HmsLink, Message
from adc.inventory import Inventory


class HmsClient:
    def __init__(self, link: HmsLink, bus: EventBus, clock: Clock, unit_id: str,
                 inventory: Inventory, faults: FaultManager, event_log: EventLog) -> None:
        self._link = link
        self._bus = bus
        self._clock = clock
        self._unit_id = unit_id
        self._inventory = inventory
        self._faults = faults
        self._log = event_log
        self._queue: Deque[Message] = deque()
        self._online = True
        self._resync_pending = False
        self._next_heartbeat = 0.0
        self._next_retry = 0.0
        # a status message follows every change that can alter OK/FAULT (FR-COM-01/02/07)
        for event_type in (EventType.FAULT_RAISED, EventType.FAULT_CLEARED,
                           EventType.CRITICALLY_LOW_SET, EventType.CRITICALLY_LOW_CLEARED):
            bus.subscribe(event_type, lambda event: self.send_status())

    # --- state -----------------------------------------------------------------------

    @property
    def unit_id(self) -> str:
        return self._unit_id

    def is_online(self) -> bool:
        return self._online

    def queued(self) -> int:
        return len(self._queue)

    # --- lifecycle --------------------------------------------------------------------

    def start(self) -> None:
        """Start-up: send the first heartbeat and a full snapshot (FR-COM-14/19)."""
        self._next_heartbeat = self._clock.monotonic() + config.HMS_HEARTBEAT_PERIOD_S
        self.send_snapshot()

    def tick(self) -> None:
        now = self._clock.monotonic()
        if self._online:
            if now >= self._next_heartbeat:
                self._next_heartbeat = now + config.HMS_HEARTBEAT_PERIOD_S
                self._transmit(self._status_message())          # heartbeat: never queued
        elif now >= self._next_retry:
            self._next_retry = now + config.HMS_RETRY_PERIOD_S
            if self._queue:
                reply = self._transmit(self._queue[0])
                if reply is not None:
                    self._queue.popleft()
            else:
                self._transmit(self._status_message())          # probe
        if self._online and self._resync_pending:
            self._flush()
            if not self._queue:
                self._resync_pending = False
                self.send_snapshot()

    # --- operations ---------------------------------------------------------------------

    def probe(self) -> bool:
        """Send the current status now and report whether the HMS took it."""
        self._transmit(self._status_message())
        return self._online

    def request_dispense(self, user_id: str, drug_name: str, quantity: int) -> Optional[bool]:
        """Ask the HMS to approve a dispense.  True: approved.  False: refused.
        None: no answer (HMS unavailable).  Never queued: a late approval is no approval."""
        request_id = self._new_request_id()
        reply = self._transmit(self._message("REQUEST", request_id=request_id, user_id=user_id,
                                             medicine=drug_name, requested_qty=quantity))
        if reply is None:
            return None
        if reply.get("request_id") != request_id:
            return False                                        # not an answer to this request
        return bool(reply.get("approved"))

    def send_status(self) -> None:
        self._send(self._status_message())

    def send_inventory(self, drug_name: str) -> None:
        self._send(self._inventory_message(drug_name))

    def send_snapshot(self) -> None:
        """Full inventory, then status (after start-up, reconnect and leaving repair)."""
        for drug in self._inventory.list_drugs():
            self._send(self._inventory_message(drug.name))
        self._send(self._status_message())

    # --- internals ------------------------------------------------------------------------

    def _new_request_id(self) -> str:
        return uuid.uuid4().hex[:8]

    def _message(self, message_type: str, **fields: object) -> Message:
        return {"unit_id": self._unit_id, "message_type": message_type, "additional_fields": fields}

    def _status_message(self) -> Message:
        bad = self._faults.has_active() or self._inventory.any_critically_low()
        return self._message("STATUS", status="FAULT" if bad else "OK")

    def _inventory_message(self, drug_name: str) -> Message:
        return self._message("INVENTORY", medicine=drug_name,
                             new_qty=self._inventory.quantity(drug_name))

    def _send(self, message: Message) -> None:
        """Send now if online; otherwise (or if it fails) keep it for later."""
        if self._online and self._transmit(message) is not None:
            return
        self._queue.append(message)

    def _flush(self) -> None:
        while self._queue and self._online:
            if self._transmit(self._queue[0]) is None:
                break
            self._queue.popleft()

    def _transmit(self, message: Message) -> Optional[Message]:
        reply = self._link.send(message)
        if reply is None:
            self._mark_offline()
        else:
            self._mark_online()
        return reply

    def _mark_offline(self) -> None:
        if self._online:
            self._online = False
            self._next_retry = self._clock.monotonic() + config.HMS_RETRY_PERIOD_S
            self._log.record("comm_lost", component="hms_link")
            self._bus.publish(Event(EventType.COMM_LOST))

    def _mark_online(self) -> None:
        if not self._online:
            self._online = True
            self._resync_pending = True
            self._log.record("comm_restored", component="hms_link")
            self._bus.publish(Event(EventType.COMM_RESTORED))

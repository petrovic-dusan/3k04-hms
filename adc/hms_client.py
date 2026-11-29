import uuid
from collections import deque

from hms.hms_enums import MessageType, Status

HEARTBEAT_PERIOD = 5.0   # status while online (the HMS marks a unit SUSPECT after 9 s of silence)
RETRY_PERIOD = 1.0       # retry while offline


class HmsClient:
    # the message contents (the HMS's adc_msgs format) and the offline policy:
    # the first failed send means offline; status and inventory queue up and are
    # resent in order, then a full snapshot, once the HMS answers again.
    def __init__(self, link, unit_id, inventory, faults, log, clock, notify):
        self.link = link
        self.unit_id = unit_id
        self.inventory = inventory
        self.faults = faults
        self.log = log
        self.clock = clock
        self.notify = notify
        self.queue = deque()
        self.online = True
        self.resync = False
        self.next_heartbeat = 0.0
        self.next_retry = 0.0

    def start(self):
        self.next_heartbeat = self.clock.monotonic() + HEARTBEAT_PERIOD
        self.send_snapshot()

    def tick(self):
        now = self.clock.monotonic()
        if self.online and now >= self.next_heartbeat:
            self.next_heartbeat = now + HEARTBEAT_PERIOD
            self.transmit(self.status_msg())
        elif not self.online and now >= self.next_retry:
            self.next_retry = now + RETRY_PERIOD
            if self.queue:
                if self.transmit(self.queue[0]) is not None:
                    self.queue.popleft()
            else:
                self.transmit(self.status_msg())
        if self.online and self.resync:
            self.flush()
            if not self.queue:
                self.resync = False
                self.send_snapshot()

    # MESSAGES -------------------------------
    def msg(self, message_type, **fields):
        return {"unit_id": self.unit_id, "message_type": message_type, "additional_fields": fields}

    def status_msg(self):
        bad = self.faults.has_active() or self.inventory.any_low()
        status = Status.FAULT if bad else Status.OK
        return self.msg(MessageType.STATUS.value, status=status.value)

    def inventory_msg(self, name):
        qty = self.inventory.quantity(name)
        return self.msg(MessageType.INVENTORY.value, medicine=name, new_qty=qty)

    def send_status(self):
        self.send(self.status_msg())

    def send_inventory(self, name):
        self.send(self.inventory_msg(name))

    def send_snapshot(self):
        for drug in self.inventory.list():
            self.send(self.inventory_msg(drug.name))
        self.send(self.status_msg())

    def probe(self):
        # used at login: is the HMS reachable right now?
        self.transmit(self.status_msg())
        return self.online

    def request_dispense(self, user_id, medicine, qty):
        # True approved, False refused, None no answer.  Never queued.
        request_id = uuid.uuid4().hex[:8]
        request = self.msg(MessageType.REQUEST.value, request_id=request_id, user_id=user_id,
                           medicine=medicine, requested_qty=qty)
        reply = self.transmit(request)
        if reply is None:
            return None
        return reply.get("request_id") == request_id and bool(reply.get("approved"))

    # SENDING -------------------------------
    def send(self, message):
        if not (self.online and self.transmit(message) is not None):
            self.queue.append(message)

    def flush(self):
        while self.queue and self.online:
            if self.transmit(self.queue[0]) is None:
                break
            self.queue.popleft()

    def transmit(self, message):
        reply = self.link.send(message)
        if reply is None and self.online:
            self.online = False
            self.next_retry = self.clock.monotonic() + RETRY_PERIOD
            self.log.record("comm_lost", component="hms_link")
            self.notify("comm_lost")
        elif reply is not None and not self.online:
            self.online = True
            self.resync = True
            self.log.record("comm_restored", component="hms_link")
            self.notify("comm_restored")
        return reply

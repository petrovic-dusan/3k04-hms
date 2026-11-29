import json
import select
import socket
import time

REPLY_TIMEOUT = 1.0    # how long a REQUEST waits for the HMS
REFUSAL_WAIT = 0.02    # how long a one-way message waits for "nobody is listening"


class HmsLink:
    # the ADC end of the HMS's udp_adc_connect: one JSON datagram per message,
    # sent from this unit's address (the HMS ignores any other sender).
    # only a REQUEST gets a reply.  The socket is connected to the HMS, so when the HMS is not
    # running the OS reports the datagram as refused: that is how the ADC notices it is offline.
    def __init__(self, unit_address, hms_address):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(unit_address)
        self.sock.connect(hms_address)
        self.sock.setblocking(False)
        self.blocked = False          # `sim hms down` cuts the link on purpose

    def send(self, message):
        # None: the HMS is unavailable.  {}: sent, no reply expected.  A REQUEST returns its reply.
        if self.blocked:
            return None
        try:
            self.sock.send(json.dumps(message).encode())
        except OSError:
            return None
        request_id = message["additional_fields"].get("request_id")
        wait = REPLY_TIMEOUT if request_id else REFUSAL_WAIT
        deadline = time.monotonic() + wait
        while True:
            left = max(0.0, deadline - time.monotonic())
            readable, _, _ = select.select([self.sock], [], [], left)
            if not readable:
                return None if request_id else {}
            try:
                reply = json.loads(self.sock.recv(4096))
            except ConnectionError:
                return None                       # refused: the HMS is not running
            except ValueError:
                continue
            if request_id and reply.get("request_id") == request_id:
                return reply

    def close(self):
        self.sock.close()

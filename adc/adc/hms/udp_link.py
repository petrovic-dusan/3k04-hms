"""UDP HMS Link: the real transport to the Hospital Monitoring System.

Secret hidden here: how a message travels to the HMS.  Each message is one JSON
datagram sent over UDP from this unit's own address to the HMS address.  The HMS
accepts a message only when it comes from the address registered for that unit,
so every ADC instance binds the address the HMS lists for its unit ID.

Only a request (a message whose ``additional_fields`` carry a ``request_id``) gets
a reply.  Status and inventory messages are one-way and are never acknowledged.

How "unavailable" is noticed without acknowledgements:
  * the socket is connected to the HMS address, so when nothing is listening there
    the operating system reports the refused datagram back on this socket
    (ConnectionRefusedError, or ConnectionResetError on Windows);
  * a request with no matching reply within the reply timeout counts as unavailable;
  * ``blocked`` set to True cuts the connection on purpose (a dropped-connection
    demonstration): nothing is sent and every send reports the HMS as unavailable.
"""
from __future__ import annotations

import json
import select
import socket
from typing import List, Optional, Tuple

from adc.hms.link import HmsLink, Message

Address = Tuple[str, int]

_SLICE_S = 0.02            # one wait for a reply or for a refusal report


class UdpHmsLink(HmsLink):
    def __init__(self, local: Address, hms: Address, reply_timeout_s: float = 1.0) -> None:
        self.local = local
        self.hms = hms
        self.blocked = False
        self._slices = max(1, int(round(reply_timeout_s / _SLICE_S)))
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._sock.bind(local)
            self._sock.connect(hms)
        except OSError:
            self._sock.close()
            raise
        self._sock.setblocking(False)

    # --- HmsLink ----------------------------------------------------------------------

    def send(self, message: Message) -> Optional[Message]:
        if self.blocked:
            return None
        refused_earlier, _ = self._drain(0.0)          # a refusal left by an earlier datagram
        try:
            self._sock.send(json.dumps(message).encode())
        except OSError:
            return None
        fields = message.get("additional_fields")
        request_id = fields.get("request_id") if isinstance(fields, dict) else None
        if request_id is None:                          # one-way: no reply will ever come
            refused_now, _ = self._drain(_SLICE_S)
            return None if (refused_earlier or refused_now) else {}
        for _ in range(self._slices):
            refused, replies = self._drain(_SLICE_S)
            if refused:
                return None
            for reply in replies:
                if reply.get("request_id") == request_id:
                    return reply
        return None                                     # no answer in time

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def describe(self) -> str:
        return (f"UDP {self.local[0]}:{self.local[1]} -> HMS {self.hms[0]}:{self.hms[1]}"
                f"{' (connection cut by the simulator)' if self.blocked else ''}")

    # --- internals -------------------------------------------------------------------------

    def _drain(self, wait: float) -> Tuple[bool, List[Message]]:
        """Read everything waiting on the socket.  Returns (refused, replies)."""
        refused, replies = False, []
        try:
            ready, _, _ = select.select([self._sock], [], [], wait)
        except (OSError, ValueError):
            return True, replies
        while ready:
            try:
                data = self._sock.recv(65536)
            except BlockingIOError:
                break
            except ConnectionError:
                refused = True
                continue
            except OSError:
                refused = True
                break
            try:
                reply = json.loads(data)
            except ValueError:
                continue
            if isinstance(reply, dict):
                replies.append(reply)
        return refused, replies

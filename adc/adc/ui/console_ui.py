"""Console implementation of the User Interface Manager.

Typed commands (one line each) become UiEvents:

    login <user id>            asks for the secret next, masked (NFR-SEC-04)
    drug <name>                select a drug to dispense
    qty <number>               quantity to dispense
    logout                     end the session
    refill <command> [args]    pharmacist menu:  unlock <d> | extend <d> | list | finish
    repair <command> [args]    technician menu:  faults | clear <id> | lock/unlock/extend <d>
                                                 | calibrate <d> <count> | reboot | log [page] | finish
    help                       list the commands

Credentials are never echoed back: the screen shows ``Secret: ********``.
"""
from __future__ import annotations

import getpass
import queue
from typing import Callable, Optional

from adc.types import AlertKind, Screen, UiEvent, UiEventKind, View
from adc.ui.interface import UserInterface

HELP_TEXT = """Commands:
  login <user id>          log in (the secret is asked next and is not shown)
  drug <name>              choose a drug to dispense          (nurse)
  qty <number>             quantity to dispense               (nurse)
  refill unlock|extend <drawer> | refill list | refill finish      (pharmacist)
  repair faults | clear <id> | lock|unlock|extend <drawer> | calibrate <drawer> <count>
         | reboot | log [page] | finish                            (repair technician)
  logout                   end the session
Simulator commands start with 'sim' (type 'sim help')."""


class ConsoleUI(UserInterface):
    def __init__(self, out: Callable[[str], None] = print,
                 secret_reader: Optional[Callable[[str], str]] = None) -> None:
        super().__init__()
        self._events: "queue.Queue[UiEvent]" = queue.Queue()
        self._out = out
        self._read_secret = secret_reader or getpass.getpass

    # --- input -----------------------------------------------------------------

    def feed_line(self, line: str) -> None:
        """Turn one typed line into a UiEvent (called from the input thread)."""
        parts = line.strip().split()
        if not parts:
            return
        word, args = parts[0].lower(), parts[1:]
        if word == "help":
            self._out(HELP_TEXT)
        elif word == "login" and args:
            user_id = args[0]
            secret = args[1] if len(args) > 1 else self._read_secret("Secret: ")
            self._out(f"User ID: {user_id}   Secret: {'*' * max(len(secret), 8)}")
            self._events.put(UiEvent(UiEventKind.CREDENTIALS, {"user_id": user_id, "secret": secret}))
        elif word == "drug" and args:
            self._events.put(UiEvent(UiEventKind.SELECT_DRUG, {"name": " ".join(args)}))
        elif word in ("qty", "quantity"):
            raw = args[0] if args else ""
            value = int(raw) if raw.lstrip("-").isdigit() else None
            self._events.put(UiEvent(UiEventKind.QUANTITY, {"value": value, "raw": raw}))
        elif word == "logout":
            self._events.put(UiEvent(UiEventKind.END_SESSION))
        elif word in ("refill", "repair"):
            command = args[0].lower() if args else ""
            self._events.put(UiEvent(UiEventKind.MENU_CHOICE,
                                     {"menu": word, "command": command, "args": args[1:]}))
        else:
            self._out("Unknown command. Type 'help' for the list of commands.")

    def prompt_secret(self, prompt: str = "Secret: ") -> str:
        """Ask for a secret without echoing it.  Called from the input thread, so the
        main loop keeps running while a person types."""
        return self._read_secret(prompt)

    def next_event(self, timeout: float) -> Optional[UiEvent]:
        try:
            if timeout and timeout > 0:
                return self._events.get(timeout=timeout)
            return self._events.get_nowait()
        except queue.Empty:
            return None

    # --- output ----------------------------------------------------------------

    def _banner(self) -> str:
        return f"{self.notice_text}\n" if self._notice_key else ""

    def _render(self, view: View, text: str) -> None:
        marker = "" if view.screen is Screen.STATUS else f"[{view.screen.value}] "
        self._out(f"\n{self._banner()}{marker}{text}")

    def _render_alert(self, kind: AlertKind, text: str) -> None:
        self._out(f"\n{self._banner()}!! ALERT: {kind.value} !!  {text}  (audible alert sounding)")

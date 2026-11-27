"""Simulator control panel: the commands a demonstrator types to play the physical
world and the monitoring system.  Every command starts with ``sim``.  The ADC
cannot tell these apart from real events: they act only on the simulated cabinet
and the simulated HMS, or through the same fault-reporting path real detections use.
"""
from __future__ import annotations

from typing import Callable, Dict, List

from adc.hardware.simulated import INJECTABLE
from adc.types import FaultKind, HardwareError
from sim.testbed import Testbed

HELP = """Simulator commands (the physical world and the monitoring system):
  sim status                         show mode, faults, inventory, LED and HMS state
  sim remove <drawer> <n>            take n items out of an OPEN drawer
  sim add <drawer> <n>               put n items into an OPEN drawer
  sim close <drawer>                 push an open drawer shut
  sim pull <drawer>                  try to pull a drawer open by hand
  sim break <lock|actuator|motor|sensor> <drawer>    hardware failure
  sim fix <lock|actuator|motor|sensor> <drawer>      the part is replaced
  sim drift <drawer> <+/-n>          count changes behind the ADC's back (sensor mismatch)
  sim softfault <component>          a software module reports an invalid state
  sim hms down | up                  cut / restore the connection to the monitoring system
  sim hms deny <user> | allow <user> simulated HMS only: refuse / accept a user's dispenses
  sim wait <seconds>                 skip time (e.g. past the 5-minute lockout or the 120 s timeout)
  sim power off | on                 cut / restore power (bolts lock; faults and records survive)
  sim restart                        restart the ADC software
  sim help                           this list"""


class ControlPanel:
    def __init__(self, rig: Testbed) -> None:
        self._rig = rig
        self._commands: Dict[str, Callable[[List[str]], str]] = {
            "status": self._status, "remove": self._remove, "add": self._add, "close": self._close,
            "pull": self._pull, "break": self._break, "fix": self._fix, "drift": self._drift,
            "softfault": self._softfault, "hms": self._hms, "wait": self._wait, "power": self._power,
            "restart": self._restart, "help": lambda args: HELP,
        }

    def execute(self, line: str) -> str:
        """Run one ``sim ...`` line and return what to print."""
        parts = line.split()
        if parts and parts[0].lower() == "sim":
            parts = parts[1:]
        if not parts:
            return HELP
        handler = self._commands.get(parts[0].lower())
        if handler is None:
            return f"Unknown simulator command '{parts[0]}'. Type 'sim help'."
        try:
            return handler(parts[1:])
        except (ValueError, IndexError):
            return f"Bad arguments for 'sim {parts[0]}'. Type 'sim help'."
        except HardwareError as exc:
            return f"Simulator: {exc}"

    # --- the physical world ---------------------------------------------------------------------

    def _remove(self, args: List[str]) -> str:
        drawer, n = int(args[0]), int(args[1])
        return "" if self._rig.hardware.remove_items(drawer, n) else f"Drawer {drawer} is not open."

    def _add(self, args: List[str]) -> str:
        drawer, n = int(args[0]), int(args[1])
        return "" if self._rig.hardware.add_items(drawer, n) else f"Drawer {drawer} is not open."

    def _close(self, args: List[str]) -> str:
        drawer = int(args[0])
        return "" if self._rig.hardware.close_drawer(drawer) else f"Drawer {drawer} is not open."

    def _pull(self, args: List[str]) -> str:
        self._rig.hardware.pull(int(args[0]))
        return ""

    def _break(self, args: List[str]) -> str:
        self._rig.hardware.inject_fault(args[0].lower(), int(args[1]))
        return ""

    def _fix(self, args: List[str]) -> str:
        if args[0].lower() not in INJECTABLE:
            raise ValueError
        self._rig.hardware.clear_injection(args[0].lower(), int(args[1]))
        return ""

    def _drift(self, args: List[str]) -> str:
        self._rig.hardware.drift(int(args[0]), int(args[1]))
        return ""

    def _softfault(self, args: List[str]) -> str:
        component = args[0]
        self._rig.app.faults.inject(FaultKind.INVALID_STATE, component)
        return ""

    # --- the monitoring system, time and power ----------------------------------------------------------

    def _hms(self, args: List[str]) -> str:
        word = args[0].lower()
        if self._rig.hms is None:                      # connected to the real HMS
            if word in ("down", "up"):
                self._rig.link.blocked = word == "down"
                return f"[LINK] connection to the HMS {'CUT' if word == 'down' else 'restored'}"
            if word in ("deny", "allow"):
                return ("The real HMS decides who may dispense (AUTHORIZED_PERSONNEL in hms/config.py). "
                        "Log in as nurse1 to see a refusal.")
            raise ValueError
        if word in ("down", "up"):
            self._rig.hms.set_available(word == "up")
        elif word == "deny":
            self._rig.hms.denied_users.add(args[1])
            return f"[HMS] will refuse {args[1]}"
        elif word == "allow":
            self._rig.hms.denied_users.discard(args[1])
            return f"[HMS] will accept {args[1]}"
        else:
            raise ValueError
        return ""

    def _wait(self, args: List[str]) -> str:
        seconds = float(args[0])
        if seconds < 0:
            raise ValueError
        self._rig.run(seconds, dt=min(1.0, max(0.1, seconds / 600)))
        return f"Skipped {seconds:g} s."

    def _power(self, args: List[str]) -> str:
        if args[0].lower() == "off":
            self._rig.power_off()
        elif args[0].lower() == "on":
            self._rig.power_on()
        else:
            raise ValueError
        return ""

    def _restart(self, args: List[str]) -> str:
        self._rig.restart()
        return ""

    # --- status -------------------------------------------------------------------------------------

    def _status(self, args: List[str]) -> str:
        rig = self._rig
        if not rig.powered:
            return "The ADC has no power."
        app = rig.app
        user = rig.session_user()
        lines = [f"Unit: {rig.unit_id}   Mode: {rig.mode.value}   Session: {user or 'none'}   "
                 f"Fault LED: {'ON' if rig.hardware.led_on else 'off'}   "
                 f"HMS link: {'online' if app.hms.is_online() else 'LOST'} "
                 f"({app.hms.queued()} message(s) queued)"]
        faults = app.faults.active()
        lines.append("Active faults: " + ("none" if not faults else "; ".join(
            f"#{f.fault_id} {f.kind.value} {f.component}" for f in faults)))
        lines.append("Drawers:")
        for drug in app.inventory.list_drugs():
            d = drug.drawer
            state = "open" if rig.hardware.is_open(d) else ("locked" if rig.hardware.is_locked(d) else "UNLOCKED")
            lines.append(f"  {d}: {drug.name:<14} recorded {drug.quantity:>3}  physically "
                         f"{rig.hardware.true_count(d):>3}  threshold {drug.threshold}  {state}"
                         f"{'  CRITICALLY LOW' if drug.critically_low else ''}")
        lines.append(rig.hms.summary() if rig.hms is not None else f"HMS link: {rig.link.describe()}")
        return "\n".join(lines)

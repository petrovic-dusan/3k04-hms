from adc.adc_types import FaultKind, HardwareError
from adc.hardware.simulated import INJECTABLE
from adc.inventory import LOW_THRESHOLD

HELP = """Simulator commands (the physical world around this ADC):
  sim status                         mode, faults, drawers, LED and HMS link
  sim remove <drawer> <n>            take n items out of an OPEN drawer
  sim add <drawer> <n>               put n items into an OPEN drawer
  sim close <drawer>                 push an open drawer shut
  sim pull <drawer>                  try to pull a drawer open by hand
  sim break <lock|actuator|motor|sensor> <drawer>    hardware failure
  sim fix <lock|actuator|motor|sensor> <drawer>      the part is replaced
  sim drift <drawer> <+/-n>          count changes behind the ADC's back (sensor mismatch)
  sim softfault <component>          a software module reports an invalid state
  sim hms down | up                  cut / restore this unit's connection to the HMS
  sim wait <seconds>                 skip time (past the 5-minute lockout or the 120 s timeout)
  sim power off | on                 cut / restore power (bolts lock; faults and records survive)
  sim restart                        restart the ADC software
  sim help                           this list"""


class ControlPanel:
    # the `sim` commands: they act on the simulated cabinet and the link, never on the ADC's logic
    def __init__(self, cabinet):
        self.cabinet = cabinet
        self.hw = cabinet.hardware

    def execute(self, words):
        if not words or words[0].lower() == "help":
            return HELP
        command, args = words[0].lower(), words[1:]
        handler = getattr(self, f"cmd_{command}", None)
        if handler is None:
            return f"Unknown simulator command '{command}'. Type 'sim help'."
        try:
            return handler(args)
        except (ValueError, IndexError):
            return f"Bad arguments for 'sim {command}'. Type 'sim help'."
        except HardwareError as e:
            return f"Simulator: {e}"

    # THE PHYSICAL WORLD -------------------------------
    def cmd_remove(self, args):
        drawer = int(args[0])
        return "" if self.hw.remove_items(drawer, int(args[1])) else f"Drawer {drawer} is not open."

    def cmd_add(self, args):
        drawer = int(args[0])
        return "" if self.hw.add_items(drawer, int(args[1])) else f"Drawer {drawer} is not open."

    def cmd_close(self, args):
        drawer = int(args[0])
        return "" if self.hw.close_drawer(drawer) else f"Drawer {drawer} is not open."

    def cmd_pull(self, args):
        self.hw.pull(int(args[0]))
        return ""

    def cmd_break(self, args):
        self.hw.inject_fault(args[0].lower(), int(args[1]))
        return ""

    def cmd_fix(self, args):
        if args[0].lower() not in INJECTABLE:
            raise ValueError
        self.hw.clear_injection(args[0].lower(), int(args[1]))
        return ""

    def cmd_drift(self, args):
        self.hw.drift(int(args[0]), int(args[1]))
        return ""

    def cmd_softfault(self, args):
        self.cabinet.adc.faults.report(FaultKind.INVALID_STATE, args[0])
        return ""

    # LINK, TIME AND POWER -------------------------------
    def cmd_hms(self, args):
        if args[0].lower() not in ("down", "up"):
            raise ValueError
        self.cabinet.link.blocked = args[0].lower() == "down"
        if self.cabinet.link.blocked:
            return "[LINK] connection to the HMS CUT"
        return "[LINK] connection to the HMS restored"

    def cmd_wait(self, args):
        seconds = float(args[0])
        if seconds < 0:
            raise ValueError
        self.cabinet.skip(seconds)
        return f"Skipped {seconds:g} s."

    def cmd_power(self, args):
        if args[0].lower() == "off":
            self.cabinet.power_off()
        elif args[0].lower() == "on":
            self.cabinet.power_on()
        else:
            raise ValueError
        return ""

    def cmd_restart(self, args):
        self.cabinet.restart()
        return ""

    def cmd_status(self, args):
        cabinet = self.cabinet
        if not cabinet.powered:
            return "The ADC has no power."
        adc = cabinet.adc
        session = adc.auth.session
        lines = [f"Unit: {cabinet.unit_id}   Mode: {adc.mode.mode.value}   "
                 f"Session: {session.user_id if session else 'none'}   "
                 f"Fault LED: {'ON' if self.hw.led_on else 'off'}   "
                 f"HMS link: {'online' if adc.hms.online else 'LOST'} ({len(adc.hms.queue)} queued)"
                 f"{'  (cut by sim)' if cabinet.link.blocked else ''}"]
        faults = adc.faults.active()
        lines.append("Active faults: " + ("none" if not faults else "; ".join(
            f"#{f.fault_id} {f.kind.value} {f.component}" for f in faults)))
        lines.append(f"Drawers (critically low below {LOW_THRESHOLD}):")
        for drug in adc.inventory.list():
            d = drug.drawer
            if self.hw.is_open(d):
                state = "open"
            elif self.hw.is_locked(d):
                state = "locked"
            else:
                state = "UNLOCKED"
            if drug.critically_low:
                state += "  CRITICALLY LOW"
            lines.append(f"  {d}: {drug.name:<14} recorded {drug.quantity:>3}  "
                         f"physically {self.hw.true_count(d):>3}  {state}")
        return "\n".join(lines)

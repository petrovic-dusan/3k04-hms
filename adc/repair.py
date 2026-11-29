from adc.adc_types import FaultKind, HardwareError, Mode, Role
from adc.auth_manager import require
from adc.drawer_control import RELOCK_DEADLINE, parse_drawer


class RepairController:
    # the repair menu (technician).  Every action is logged with the technician's ID.
    #   repair faults | clear <id> | lock|unlock|extend <d> | calibrate <d> <count>
    #          | reboot | log [page] | finish
    def __init__(self, hardware, drawers, faults, inventory, hms, log, mode, auth, ui, clock,
                 reboot):
        self.hw = hardware
        self.drawers = drawers
        self.faults = faults
        self.inventory = inventory
        self.hms = hms
        self.log = log
        self.mode = mode
        self.auth = auth
        self.ui = ui
        self.clock = clock
        self.reboot = reboot             # asks the app to restart the ADC software
        self.finish_by = None

    def show(self, key, **params):
        self.ui.show(key, tag="REPAIR", private=True, **params)

    def begin(self, session):
        self.finish_by = None
        self.show("REPAIR_MENU", user_id=session.user_id, faults=self.fault_rows())

    def end(self):
        self.drawers.stop()
        self.finish_by = None

    def fault_rows(self):
        return [{"fault_id": f.fault_id, "kind": f.kind.value, "component": f.component}
                for f in self.faults.active()]

    def record(self, user_id, action, **details):
        self.log.record("repair_action", user_id=user_id, action=action, **details)

    # INPUT -------------------------------
    def handle(self, session, command, args):
        require(session, Role.TECHNICIAN)
        user = session.user_id
        if self.mode.mode != Mode.REPAIR:
            self.show("NOT_AVAILABLE_IN_MODE", function="the repair menu",
                      mode=self.mode.mode.value)
        elif command == "faults":
            self.show("REPAIR_FAULTS", faults=self.fault_rows())
        elif command == "clear":
            self.clear(user, args)
        elif command in ("lock", "unlock", "extend"):
            self.drive(user, command, args)
        elif command == "calibrate":
            self.calibrate(user, args)
        elif command == "reboot":
            self.record(user, "reboot")
            self.show("REPAIR_REBOOTING")
            self.hw.reboot()
            self.auth.logout("reboot")
            self.reboot()
        elif command == "log":
            self.view_log(user, args)
        elif command == "finish":
            self.finish()
        else:
            self.show("REPAIR_USAGE", command=command)

    def drawer_from(self, args):
        drawer = parse_drawer(args, self.hw.drawers())
        if drawer is None:
            self.show("BAD_DRAWER", drawer=args[0] if args else "?", last=max(self.hw.drawers()))
        return drawer

    def clear(self, user, args):
        if not args or not args[0].isdigit():
            self.show("REPAIR_BAD_ARGS", usage="repair clear <fault id>")
            return
        fault = self.faults.clear(int(args[0]), user)
        if fault is None:
            self.show("REPAIR_NO_SUCH_FAULT", fault_id=args[0])
            return
        self.record(user, "clear_fault", fault_id=fault.fault_id)
        self.show("REPAIR_FAULT_CLEARED", fault_id=fault.fault_id, kind=fault.kind.value,
                  component=fault.component, user_id=user, remaining=len(self.faults.active()))

    def drive(self, user, action, args):
        drawer = self.drawer_from(args)
        if drawer is None:
            return
        if action == "lock" and self.hw.is_open(drawer):
            self.show("DRAWER_STILL_OPEN", drawer=drawer)
            return
        if action == "extend" and self.hw.is_locked(drawer):
            self.show("REPAIR_UNLOCK_FIRST", drawer=drawer)
            return

        commands = {"unlock": self.drawers.unlock, "lock": self.drawers.lock,
                    "extend": self.drawers.extend}
        if not commands[action](drawer):
            self.record(user, action, drawer=drawer, result="hardware error")
            return
        self.record(user, action, drawer=drawer)
        self.show("REPAIR_DRAWER_ACTION", drawer=drawer, action=action)

    def calibrate(self, user, args):
        if len(args) != 2 or not args[1].isdigit():
            self.show("REPAIR_BAD_ARGS", usage="repair calibrate <drawer> <count>")
            return
        drawer = self.drawer_from(args)
        if drawer is None:
            return
        if self.hw.is_open(drawer):
            self.show("DRAWER_STILL_OPEN", drawer=drawer)
            return
        reference = int(args[1])
        try:
            self.hw.calibrate(drawer, reference)
            reading = self.hw.read_quantity(drawer)
        except HardwareError as e:
            self.faults.report_hardware_error(e)
            reading = None

        if reading != reference:
            result = "hardware error" if reading is None else "failed"
            self.record(user, "calibrate", drawer=drawer, reference=reference,
                        reading=reading, result=result)
            if reading is not None:
                self.faults.report(FaultKind.INACCURATE_SENSOR, f"drawer{drawer}.sensor")
            self.show("REPAIR_CALIBRATION_FAILED", drawer=drawer, reference=reference,
                      reading="no reading" if reading is None else reading)
            return

        drug = self.inventory.in_drawer(drawer)
        if drug is not None:
            self.inventory.recount(drawer, reference)
            self.hms.send_inventory(drug.name)
        self.record(user, "calibrate", drawer=drawer, reference=reference, result="ok")
        self.show("REPAIR_CALIBRATED", drawer=drawer, reading=reading, reference=reference)

    def view_log(self, user, args):
        page = 1
        if args and args[0].isdigit() and int(args[0]) > 0:
            page = int(args[0])
        entries, offset, total = self.log.page(page)
        self.ui.show("EVENT_LOG_PAGE", tag="EVENT LOG", private=True,
                     entries=entries, offset=offset, total=total)
        self.log.record("view_log", user_id=user, page=page)

    def finish(self):
        if self.finish_by is not None:
            return
        opened = self.drawers.open_drawer()
        if opened is not None:
            self.show("DRAWER_STILL_OPEN", drawer=opened)
            return
        for drawer in self.hw.drawers():
            if not self.hw.is_locked(drawer):
                self.drawers.lock(drawer)
        self.finish_by = self.clock.monotonic() + RELOCK_DEADLINE

    # PROGRESS (every tick) -------------------------------
    def tick(self):
        if self.finish_by is None:
            return
        all_locked = all(self.hw.is_locked(d) for d in self.hw.drawers())
        if all_locked or self.clock.monotonic() >= self.finish_by:
            self.finish_by = None
            self.record(self.auth.session.user_id, "finish")
            self.show("REPAIR_FINISHED")
            self.hms.send_snapshot()
            self.auth.logout("complete")

    def drawer_closed(self, session, drawer):
        pass                                     # `finish` locks every drawer

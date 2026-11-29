from adc.adc_types import FaultKind, HardwareError, Mode, Role
from adc.auth_manager import AuthManager
from adc.dispensing import DispensingController
from adc.drawer_control import DrawerControl
from adc.event_log import EventLog
from adc.fault_manager import FaultManager
from adc.hms_client import HmsClient
from adc.inventory import Inventory
from adc.mode_manager import ModeManager
from adc.refill import RefillController
from adc.repair import RepairController

TONES = {"FAULT": "triple-beep", "CRITICALLY LOW": "double-beep", "COMMUNICATION LOST": "long-beep"}
END_MESSAGES = {"timeout": "SESSION_TIMEOUT", "user": "SESSION_ENDED"}


class Adc:
    # builds the modules, routes input, and reacts to what they report (notify).
    # everything runs on one thread, one tick at a time.
    def __init__(self, unit_id, personnel, hardware, storage, ui, link, clock):
        self.hardware = hardware
        self.ui = ui
        self.clock = clock
        self.reboot_requested = False
        self.closed_drawers = []

        notify = self.notify
        self.log = EventLog(storage, clock)
        self.inventory = Inventory(storage, notify)
        self.faults = FaultManager(hardware, storage, self.inventory, self.log, clock, notify)
        self.hms = HmsClient(link, unit_id, self.inventory, self.faults, self.log, clock,
                             notify)
        self.auth = AuthManager(personnel, self.hms, self.faults, self.log, clock, notify)
        self.mode = ModeManager(self.faults, self.inventory, self.hms, self.log, notify)

        self.dispensing = DispensingController(
            hardware, DrawerControl(hardware, self.faults), self.inventory, self.hms,
            self.log, self.mode, self.auth, ui)
        self.refill = RefillController(
            hardware, DrawerControl(hardware, self.faults), self.inventory, self.hms,
            self.log, self.mode, self.auth, ui, clock)
        self.repair = RepairController(
            hardware, DrawerControl(hardware, self.faults), self.faults, self.inventory, self.hms,
            self.log, self.mode, self.auth, ui, clock, reboot=self.request_reboot)
        self.controllers = {Role.NURSE: self.dispensing, Role.PHARMACIST: self.refill,
                            Role.TECHNICIAN: self.repair}

        self.reactions = {
            "fault_raised": self.on_fault_raised,
            "fault_cleared": self.on_problem_cleared,
            "low_set": self.on_low_set,
            "low_cleared": self.on_problem_cleared,
            "comm_lost": self.on_comm_lost,
            "comm_restored": self.on_comm_restored,
            "mode_changed": self.on_mode_changed,
            "session_started": self.on_session_started,
            "session_ended": self.on_session_ended,
        }
        hardware.on_drawer_closed(self.on_drawer_closed)

    def start(self):
        self.faults.start()
        self.refresh_led()
        self.hms.start()
        self.mode.start()
        self.ui.show("LOGIN_PROMPT")

    def tick(self):
        self.guard(self.handle_closed_drawers)
        session = self.auth.session
        if session is not None:
            self.guard(self.controllers[session.role].tick)
            if self.any_drawer_open():
                self.auth.touch()                # a drawer left open is not idleness
        self.guard(self.faults.tick)
        self.guard(self.hms.tick)
        self.guard(self.auth.tick)

    def guard(self, step, *args):
        # a failure never stops the loop: it becomes a fault
        try:
            step(*args)
        except HardwareError as e:
            self.faults.report_hardware_error(e)
        except Exception as e:
            self.ui.out(f"internal error: {e!r}")
            self.faults.report(FaultKind.INVALID_STATE, "adc.app")

    def request_reboot(self):
        self.reboot_requested = True

    def any_drawer_open(self):
        return any(self.hardware.is_open(d) for d in self.hardware.drawers())

    # INPUT -------------------------------
    def handle(self, command, args):
        self.guard(self.route, command, args)

    def route(self, command, args):
        session = self.auth.session
        if command == "login":
            if session is not None:
                self.ui.show("SESSION_BUSY")
            else:
                self.login(args[0], args[1])
            return
        if session is None:
            self.ui.show("LOGIN_REQUIRED")
            return

        self.auth.touch()
        if command == "logout":
            self.logout()
            return
        try:
            if command in ("drug", "qty"):
                self.dispensing.handle(session, command, args)
            else:
                controller = self.refill if command == "refill" else self.repair
                subcommand = args[0].lower() if args else ""
                controller.handle(session, subcommand, args[1:])
        except PermissionError:
            self.ui.show("PERMISSION_DENIED", role=session.role.value)

    def login(self, user_id, secret):
        denial = self.auth.login(user_id, secret)
        if denial is not None:
            self.ui.show(denial, remaining=self.auth.attempts_left(user_id),
                         minutes=self.auth.minutes_locked(user_id))

    def logout(self):
        for drawer in self.hardware.drawers():
            if self.hardware.is_open(drawer):
                self.ui.show("DRAWER_STILL_OPEN", drawer=drawer)
                return
        self.auth.logout("user")

    def on_drawer_closed(self, drawer):
        # called by the hardware; handled on the next tick
        self.closed_drawers.append(drawer)

    def handle_closed_drawers(self):
        closed = self.closed_drawers
        self.closed_drawers = []
        session = self.auth.session
        if session is None:
            return
        for drawer in closed:
            self.auth.touch()
            self.controllers[session.role].drawer_closed(session, drawer)

    # WHAT THE MODULES REPORT -------------------------------
    def notify(self, event, **data):
        self.reactions[event](**data)

    def on_fault_raised(self, fault):
        self.hms.send_status()
        self.refresh_led()
        self.alert("FAULT", "ALERT_FAULT", component=fault.component, fault_kind=fault.kind.value)
        self.mode.on_fault()

    def on_low_set(self, drug):
        self.hms.send_status()
        self.refresh_led()
        self.alert("CRITICALLY LOW", "ALERT_CRITICALLY_LOW")
        self.mode.on_deferred_problem()

    def on_problem_cleared(self, **data):
        self.hms.send_status()
        self.refresh_led()

    def on_comm_lost(self):
        self.ui.notice = "NOTICE_COMM_LOST"
        self.alert("COMMUNICATION LOST", "ALERT_COMM_LOST")
        self.mode.on_deferred_problem()

    def on_comm_restored(self):
        self.ui.notice = None
        self.ui.show("COMM_RESTORED")
        self.mode.on_comm_restored()

    def on_mode_changed(self, old, new, causes):
        old_name = old.value if old else "OFF"
        self.ui.show("MODE_CHANGED", old=old_name, new=new.value, causes=causes)
        session = self.auth.session
        if new == Mode.FAULT and session is not None and session.role == Role.NURSE:
            # a fault stops dispensing, even mid-session
            self.dispensing.show("DISPENSE_UNAVAILABLE", cause=self.mode.main_cause())
            self.auth.logout("fault")

    def on_session_started(self, session):
        self.ui.session_open = True
        if self.mode.on_session_started(session):
            self.controllers[session.role].begin(session)
        else:
            self.ui.show("REFILL_UNAVAILABLE")
            self.auth.logout("denied")

    def on_session_ended(self, session, reason):
        for controller in self.controllers.values():
            controller.end()
        self.ui.session_open = False
        self.mode.on_session_ended()
        self.ui.show(END_MESSAGES.get(reason, "LOGIN_PROMPT"))

    def refresh_led(self):
        # on if and only if a fault is active or a drug is critically low
        self.hardware.set_fault_led(self.faults.has_active() or self.inventory.any_low())

    def alert(self, title, key, **params):
        self.ui.alert(title, key, **params)
        self.hardware.sound_alert(TONES[title])

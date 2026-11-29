from adc.adc_types import Mode, Role

# the mode-transition rules (numbers match the D1 state diagram):
#  1 NORMAL -> REFILL   pharmacist logs in, no hardware/software fault
#  2 NORMAL -> REPAIR   technician logs in
#  3 NORMAL -> FAULT    a fault: at once; critically low or offline: when the session ends
#  4 FAULT  -> REFILL   pharmacist logs in and the only problem is critically low
#  5 FAULT  -> REPAIR   technician logs in
#  6-9 REFILL/REPAIR -> NORMAL or FAULT when the session ends
#  10 FAULT -> NORMAL   communication restored and nothing else is wrong
# a fault during REFILL or REPAIR changes the mode only when that session ends.


class ModeManager:
    def __init__(self, faults, inventory, hms, log, notify):
        self.faults = faults
        self.inventory = inventory
        self.hms = hms
        self.log = log
        self.notify = notify
        self.mode = Mode.NORMAL
        self.started = False
        self.session_role = None

    def causes(self):
        # why the ADC is (or would be) in FAULT mode, most important first
        causes = []
        if self.faults.has_active():
            causes.append("fault")
        if self.inventory.any_low():
            causes.append("critically_low")
        if not self.hms.online:
            causes.append("offline")
        return causes

    def main_cause(self):
        causes = self.causes()
        if causes:
            return causes[0]
        return "mode"

    def start(self):
        self.started = True
        self.mode = Mode.FAULT if self.causes() else Mode.NORMAL
        self.log.record("mode_change", old=None, new=self.mode.value)
        self.notify("mode_changed", old=None, new=self.mode, causes=self.causes())

    def on_session_started(self, session):
        # False: the pharmacist may not refill now
        if session.role == Role.PHARMACIST:
            if self.faults.has_active():
                return False
            self.set(Mode.REFILL)
        elif session.role == Role.TECHNICIAN:
            self.set(Mode.REPAIR)
        self.session_role = session.role
        return True

    def on_session_ended(self):
        self.session_role = None
        self.settle()

    def on_fault(self):
        if self.started and self.mode == Mode.NORMAL:
            self.set(Mode.FAULT)

    def on_deferred_problem(self):
        # critically low or offline: act now only if nobody is logged in
        if self.started and self.mode == Mode.NORMAL and self.session_role is None:
            self.set(Mode.FAULT)

    def on_comm_restored(self):
        if self.started and self.mode == Mode.FAULT and self.session_role is None:
            self.settle()

    def settle(self):
        if self.started:
            self.set(Mode.FAULT if self.causes() else Mode.NORMAL)

    def set(self, new):
        old = self.mode
        if new != old:
            self.mode = new
            self.log.record("mode_change", old=old.value, new=new.value)
            self.notify("mode_changed", old=old, new=new, causes=self.causes())

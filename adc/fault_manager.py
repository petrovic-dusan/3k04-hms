from adc.adc_types import Fault, FaultKind, HardwareError

SELF_CHECK_PERIOD = 2.0     # every closed drawer's sensor is checked this often

SUFFIX_TO_KIND = {
    ".lock": FaultKind.BROKEN_LOCK,
    ".actuator": FaultKind.BROKEN_ACTUATOR,
    ".motor": FaultKind.UNRESPONSIVE_MOTOR,
    ".sensor": FaultKind.INACCURATE_SENSOR,
}


class Watch:
    def __init__(self, check, deadline, kind, component):
        self.check = check
        self.deadline = deadline
        self.kind = kind
        self.component = component


class FaultManager:
    # the detection rules and the active-fault list.
    # controllers say what must be true by when (watch); a missed deadline becomes a fault.
    def __init__(self, hardware, storage, inventory, log, clock, notify):
        self.hardware = hardware
        self.storage = storage
        self.inventory = inventory
        self.log = log
        self.clock = clock
        self.notify = notify
        self.faults = {}
        self.watches = []
        self.next_self_check = 0.0

    def start(self):
        # faults survive a reboot or power cut; only a technician clears them
        self.faults = {f.fault_id: f for f in self.storage.load_faults()}

    # REPORTING -------------------------------
    def report(self, kind, component):
        for fault in self.faults.values():
            if fault.kind == kind and fault.component == component:
                return fault
        raised_at = self.clock.now()
        fault_id = self.storage.save_fault(kind, component, raised_at)
        fault = Fault(fault_id, kind, component, raised_at)
        self.faults[fault_id] = fault
        self.log.record("fault_detected", component=component, fault_id=fault_id,
                        fault_kind=kind.value)
        self.notify("fault_raised", fault=fault)
        return fault

    def report_hardware_error(self, error):
        for suffix, kind in SUFFIX_TO_KIND.items():
            if error.component.endswith(suffix):
                return self.report(kind, error.component)
        return self.report(FaultKind.INVALID_STATE, error.component)

    # DETECTION -------------------------------
    def watch(self, check, seconds, kind, component):
        watch = Watch(check, self.clock.monotonic() + seconds, kind, component)
        self.watches.append(watch)
        return watch

    def cancel(self, watch):
        if watch in self.watches:
            self.watches.remove(watch)

    def tick(self):
        now = self.clock.monotonic()
        for watch in list(self.watches):
            try:
                done = watch.check()
            except HardwareError as e:
                self.cancel(watch)
                self.report_hardware_error(e)
                continue
            if done:
                self.cancel(watch)
            elif now >= watch.deadline:
                self.cancel(watch)
                self.report(watch.kind, watch.component)
        if now >= self.next_self_check:
            self.next_self_check = now + SELF_CHECK_PERIOD
            self.sensor_self_check()

    def sensor_self_check(self):
        # a locked, closed drawer must read the quantity on record
        for drug in self.inventory.list():
            drawer = drug.drawer
            try:
                if self.hardware.is_open(drawer) or not self.hardware.is_locked(drawer):
                    continue
                reading = self.hardware.read_quantity(drawer)
            except HardwareError as e:
                self.report_hardware_error(e)
                continue
            if reading != drug.quantity:
                self.report(FaultKind.INACCURATE_SENSOR, f"drawer{drawer}.sensor")

    # ACTIVE LIST -------------------------------
    def active(self):
        return [self.faults[i] for i in sorted(self.faults)]

    def has_active(self):
        return bool(self.faults)

    def clear(self, fault_id, user_id):
        fault = self.faults.pop(fault_id, None)
        if fault is None:
            return None
        self.storage.delete_fault(fault_id)
        self.log.record("fault_cleared", user_id=user_id, component=fault.component,
                        fault_id=fault_id, fault_kind=fault.kind.value)
        self.notify("fault_cleared", fault=fault)
        return fault

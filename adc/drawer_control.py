from adc.adc_types import FaultKind, HardwareError

UNLOCK_DEADLINE = 1.0   # seconds for the bolt to release
EXTEND_DEADLINE = 2.0   # seconds for the drawer to come out
RELOCK_DEADLINE = 1.0   # seconds for the bolt to engage


class DrawerControl:
    # drives the drawers for one controller and watches for each result:
    # a refused command or a missed deadline becomes a fault
    def __init__(self, hardware, faults):
        self.hw = hardware
        self.faults = faults
        self.watches = []

    def unlock(self, drawer):
        is_unlocked = lambda: not self.hw.is_locked(drawer)
        return self.run(self.hw.unlock, drawer, is_unlocked, UNLOCK_DEADLINE,
                        FaultKind.BROKEN_LOCK, "lock")

    def lock(self, drawer):
        is_locked = lambda: self.hw.is_locked(drawer)
        return self.run(self.hw.lock, drawer, is_locked, RELOCK_DEADLINE,
                        FaultKind.BROKEN_LOCK, "lock")

    def extend(self, drawer):
        is_open = lambda: self.hw.is_open(drawer)
        return self.run(self.hw.extend, drawer, is_open, EXTEND_DEADLINE,
                        FaultKind.BROKEN_ACTUATOR, "actuator")

    def count(self, drawer):
        # the sensor reading, or None (reported as a fault) when the sensor fails
        try:
            return self.hw.read_quantity(drawer)
        except HardwareError as e:
            self.faults.report_hardware_error(e)
            return None

    def run(self, command, drawer, done, seconds, kind, part):
        try:
            command(drawer)
        except HardwareError as e:
            self.faults.report_hardware_error(e)
            return False
        watch = self.faults.watch(done, seconds, kind, f"drawer{drawer}.{part}")
        self.watches.append(watch)
        return True

    def stop(self):
        # forget what was being watched (the session ended)
        for watch in self.watches:
            self.faults.cancel(watch)
        self.watches = []

    def lock_quietly(self, drawer):
        # used when a session ends mid-procedure; a failure was already reported
        try:
            self.hw.lock(drawer)
        except HardwareError:
            pass

    def open_drawer(self):
        for drawer in self.hw.drawers():
            if self.hw.is_open(drawer):
                return drawer
        return None


def parse_drawer(args, drawers):
    # the drawer number in args[0], or None when it is not one of drawers
    if args and args[0].isdigit() and int(args[0]) in drawers:
        return int(args[0])
    return None

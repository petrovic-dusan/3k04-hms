from adc.adc_types import Mode, Role
from adc.auth_manager import require
from adc.drawer_control import RELOCK_DEADLINE, parse_drawer
from adc.inventory import LOW_THRESHOLD


class RefillController:
    # the refill procedure (pharmacist):
    #   refill unlock <d> -> refill extend <d> -> pharmacist adds items -> drawer closed:
    #   the sensor count becomes the record, logged, sent to the HMS, drawer relocked
    #   ... another drawer ... -> refill finish (clears the flags of drugs no longer low)
    # only one drawer is unlocked at a time.
    def __init__(self, hardware, drawers, inventory, hms, log, mode, auth, ui, clock):
        self.hw = hardware
        self.drawers = drawers
        self.inventory = inventory
        self.hms = hms
        self.log = log
        self.mode = mode
        self.auth = auth
        self.ui = ui
        self.clock = clock
        self.reset()

    def reset(self):
        self.drawers.stop()
        self.phase = "none"          # none, unlocking, unlocked, extending, open, relocking
        self.drawer = 0
        self.updated = None          # (drug, new count) to report once the drawer is locked
        self.finish_by = None

    def show(self, key, **params):
        self.ui.show(key, tag="REFILL", private=True, **params)

    def begin(self, session):
        self.reset()
        flagged = [self.row(d) for d in self.inventory.list() if d.critically_low]
        self.show("REFILL_LIST", user_id=session.user_id, flagged=flagged)

    def end(self):
        if self.phase != "none":
            self.drawers.lock_quietly(self.drawer)
        self.reset()

    def row(self, drug):
        return {"drawer": drug.drawer, "drug": drug.name, "quantity": drug.quantity,
                "threshold": LOW_THRESHOLD, "low": drug.critically_low}

    # INPUT -------------------------------
    def handle(self, session, command, args):
        require(session, Role.PHARMACIST)
        if self.mode.mode != Mode.REFILL:
            self.show("NOT_AVAILABLE_IN_MODE", function="refilling", mode=self.mode.mode.value)
        elif command == "list":
            self.show("REFILL_ALL", drugs=[self.row(d) for d in self.inventory.list()])
        elif command == "unlock":
            drawer = self.drawer_from(args)
            if drawer is not None:
                self.unlock(drawer)
        elif command == "extend":
            drawer = self.drawer_from(args)
            if drawer is not None:
                self.extend(drawer)
        elif command == "finish":
            self.finish()
        else:
            self.show("REFILL_USAGE", command=command)

    def drawer_from(self, args):
        drawers = [d.drawer for d in self.inventory.list()]
        drawer = parse_drawer(args, drawers)
        if drawer is None:
            self.show("BAD_DRAWER", drawer=args[0] if args else "?", last=max(drawers))
        return drawer

    def drug_name(self, drawer):
        return self.inventory.in_drawer(drawer).name

    def unlock(self, drawer):
        if self.phase != "none" and self.drawer != drawer:
            self.show("REFILL_CLOSE_FIRST", drawer=self.drawer)
            return
        if self.phase == "none":
            if not self.drawers.unlock(drawer):
                return
            self.drawer = drawer
            self.phase = "unlocking"
        self.show("REFILL_UNLOCKED", drawer=drawer, drug=self.drug_name(drawer))

    def extend(self, drawer):
        if self.phase == "none" or drawer != self.drawer:
            self.show("REFILL_UNLOCK_FIRST", drawer=drawer)
        elif self.phase == "unlocking":
            self.show("REFILL_UNLOCKED", drawer=drawer, drug=self.drug_name(drawer))
        elif self.phase == "unlocked":
            self.phase = "extending"
            self.drawers.extend(drawer)

    def finish(self):
        if self.finish_by is not None:
            return
        opened = self.drawers.open_drawer()
        if opened is not None:
            self.show("DRAWER_STILL_OPEN", drawer=opened)
            return
        if self.phase in ("unlocking", "unlocked", "extending"):
            self.phase = "relocking"                  # unlocked but never opened
            self.drawers.lock(self.drawer)
        self.finish_by = self.clock.monotonic() + RELOCK_DEADLINE

    # PROGRESS (every tick) -------------------------------
    def tick(self):
        if self.phase == "unlocking" and not self.hw.is_locked(self.drawer):
            self.phase = "unlocked"
        elif self.phase == "extending" and self.hw.is_open(self.drawer):
            self.phase = "open"
            self.show("REFILL_DRAWER_OPEN", drawer=self.drawer, drug=self.drug_name(self.drawer))
        elif self.phase == "relocking" and self.hw.is_locked(self.drawer):
            if self.updated is not None:
                name, quantity = self.updated
                self.show("REFILL_UPDATED", drawer=self.drawer, drug=name, quantity=quantity)
            self.phase = "none"
            self.drawer = 0
            self.updated = None

        if self.finish_by is None:
            return
        if self.phase == "none" or self.clock.monotonic() >= self.finish_by:
            self.finish_by = None
            self.inventory.finish_refill()
            self.show("REFILL_DONE", still_low=self.inventory.low_names())
            self.auth.logout("complete")

    def drawer_closed(self, session, drawer):
        if drawer != self.drawer or self.phase not in ("unlocked", "extending", "open"):
            return
        counted = self.drawers.count(drawer)
        if counted is None:
            return
        name = self.drug_name(drawer)
        self.inventory.refill(drawer, counted)
        self.log.record("refill", user_id=session.user_id, component=f"drawer{drawer}",
                        drug=name, quantity=counted)
        self.hms.send_inventory(name)
        self.updated = (name, counted)
        self.phase = "relocking"
        self.drawers.lock(drawer)

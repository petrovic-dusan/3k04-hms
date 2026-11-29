from adc.adc_types import Mode, Role
from adc.auth_manager import require


class DispensingController:
    # the dispense procedure (nurse):
    #   drug <name> -> qty <n> -> HMS approves -> unlock -> extend -> nurse removes items
    #   -> drawer closed -> count checked -> record, log, new stock to the HMS
    #   -> relock -> session ends
    # a wrong count reopens the drawer.  A refusal or no answer from the HMS moves nothing.
    def __init__(self, hardware, drawers, inventory, hms, log, mode, auth, ui):
        self.hw = hardware
        self.drawers = drawers
        self.inventory = inventory
        self.hms = hms
        self.log = log
        self.mode = mode
        self.auth = auth
        self.ui = ui
        self.reset()

    def reset(self):
        self.drawers.stop()
        self.phase = "idle"          # idle, unlocking, extending, open, relocking
        self.drug = None
        self.qty = 0
        self.drawer = 0
        self.baseline = 0

    def show(self, key, **params):
        self.ui.show(key, tag="DISPENSE", private=True, **params)

    def begin(self, session):
        self.reset()
        if self.mode.mode == Mode.NORMAL:
            names = [d.name for d in self.inventory.list()]
            self.show("NURSE_MENU", user_id=session.user_id, drugs=names)
        else:
            self.show("DISPENSE_UNAVAILABLE", cause=self.mode.main_cause())

    def end(self):
        if self.phase != "idle":
            self.drawers.lock_quietly(self.drawer)
        self.reset()

    # INPUT -------------------------------
    def handle(self, session, command, args):
        require(session, Role.NURSE)
        if self.phase != "idle":
            self.show("DISPENSE_BUSY", drawer=self.drawer)
        elif self.mode.mode != Mode.NORMAL:
            self.show("DISPENSE_UNAVAILABLE", cause=self.mode.main_cause())
        elif command == "drug":
            self.select(" ".join(args))
        else:
            self.request(session, args[0] if args else "")

    def select(self, name):
        drug = self.inventory.find(name)
        if drug is None:
            names = ", ".join(d.name for d in self.inventory.list())
            self.show("DRUG_UNKNOWN", name=name, drugs=names)
            return
        self.drug = drug.name
        self.show("DRUG_SELECTED", drug=drug.name, available=drug.quantity)

    def request(self, session, raw):
        if self.drug is None:
            self.show("NO_DRUG_SELECTED")
            return
        if not raw.isdigit() or int(raw) <= 0:
            self.show("QTY_INVALID", value=raw)
            return
        qty = int(raw)
        drug = self.inventory.find(self.drug)
        if qty > drug.quantity:
            self.show("QTY_INSUFFICIENT", quantity=qty, drug=drug.name, available=drug.quantity)
            return

        approved = self.hms.request_dispense(session.user_id, drug.name, qty)
        if approved is None:
            self.not_approved(session, drug.name, qty, "no reply", "HMS_NO_REPLY")
            return
        if not approved:
            self.not_approved(session, drug.name, qty, "refused", "HMS_DENIED")
            return

        baseline = self.drawers.count(drug.drawer)
        if baseline is None or not self.drawers.unlock(drug.drawer):
            return
        self.qty = qty
        self.drawer = drug.drawer
        self.baseline = baseline
        self.phase = "unlocking"
        self.show("QTY_ACCEPTED", quantity=qty, drug=drug.name, drawer=drug.drawer)

    def not_approved(self, session, drug, qty, reason, key):
        self.log.record("dispense_not_approved", user_id=session.user_id, drug=drug,
                        quantity=qty, reason=reason)
        self.show(key, quantity=qty, drug=drug)

    # PROGRESS (every tick) -------------------------------
    def tick(self):
        if self.phase == "unlocking" and not self.hw.is_locked(self.drawer):
            self.phase = "extending"
            self.drawers.extend(self.drawer)
        elif self.phase == "extending" and self.hw.is_open(self.drawer):
            self.phase = "open"
            self.show("DISPENSE_PROMPT", drawer=self.drawer, quantity=self.qty, drug=self.drug)
        elif self.phase == "relocking" and self.hw.is_locked(self.drawer):
            self.show("DISPENSE_DONE", quantity=self.qty, drug=self.drug, drawer=self.drawer)
            self.phase = "idle"
            self.auth.logout("complete")

    def drawer_closed(self, session, drawer):
        if self.phase != "open" or drawer != self.drawer:
            return
        reading = self.drawers.count(drawer)
        if reading is None:
            return
        removed = self.baseline - reading
        if removed != self.qty:
            self.show("QTY_INCORRECT", removed=removed, quantity=self.qty, drawer=drawer)
            self.phase = "extending"
            self.drawers.extend(drawer)
            return

        self.inventory.dispense(self.drug, self.qty)
        self.log.record("dispense", user_id=session.user_id, component=f"drawer{drawer}",
                        drug=self.drug, quantity=self.qty)
        self.hms.send_inventory(self.drug)
        self.phase = "relocking"
        self.drawers.lock(drawer)

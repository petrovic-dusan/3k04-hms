START_QTY = 20        # stock of each drug in a new cabinet
LOW_THRESHOLD = 5     # critically low below this (the HMS's MED_THRESHOLDS are ignored)


class Inventory:
    # the quantities and the critically-low rule
    def __init__(self, storage, notify):
        self.storage = storage
        self.notify = notify
        self.drugs = {d.name: d for d in storage.load_drugs()}

    def is_low(self, drug):
        return drug.quantity < LOW_THRESHOLD

    # GET -------------------------------
    def list(self):
        return sorted(self.drugs.values(), key=lambda d: d.drawer)

    def find(self, name):
        for drug in self.drugs.values():
            if drug.name.lower() == name.strip().lower():
                return drug
        return None

    def in_drawer(self, drawer):
        for drug in self.drugs.values():
            if drug.drawer == drawer:
                return drug
        return None

    def quantity(self, name):
        return self.drugs[name].quantity

    def any_low(self):
        return any(d.critically_low for d in self.drugs.values())

    def low_names(self):
        return [d.name for d in self.list() if d.critically_low]

    # CHANGES -------------------------------
    def dispense(self, name, removed):
        drug = self.drugs[name]
        drug.quantity -= removed
        self._flag_if_low(drug)
        self.storage.save_drug(drug)

    def refill(self, drawer, counted):
        # the count becomes the record; flags are cleared only by finish_refill
        drug = self.in_drawer(drawer)
        drug.quantity = counted
        self.storage.save_drug(drug)

    def recount(self, drawer, counted):
        # a technician's calibration: the record follows the true count
        drug = self.in_drawer(drawer)
        drug.quantity = counted
        self._flag_if_low(drug)
        self.storage.save_drug(drug)

    def finish_refill(self):
        for drug in self.drugs.values():
            if drug.critically_low and not self.is_low(drug):
                drug.critically_low = False
                self.storage.save_drug(drug)
                self.notify("low_cleared", drug=drug.name)

    def _flag_if_low(self, drug):
        if self.is_low(drug) and not drug.critically_low:
            drug.critically_low = True
            self.storage.save_drug(drug)
            self.notify("low_set", drug=drug.name)

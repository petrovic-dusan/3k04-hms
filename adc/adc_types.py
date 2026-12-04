from dataclasses import dataclass
from enum import Enum


class Role(str, Enum):
    NURSE = "nurse"
    PHARMACIST = "pharmacist"
    TECHNICIAN = "repair technician"


class Mode(str, Enum):
    NORMAL = "NORMAL"
    REFILL = "REFILL"
    REPAIR = "REPAIR"
    FAULT = "FAULT"


class FaultKind(str, Enum):
    # hardware
    BROKEN_ACTUATOR = "BROKEN_ACTUATOR"
    BROKEN_LOCK = "BROKEN_LOCK"
    INACCURATE_SENSOR = "INACCURATE_SENSOR"
    # software
    UNRESPONSIVE_MOTOR = "UNRESPONSIVE_MOTOR"
    INVALID_STATE = "INVALID_STATE"


@dataclass
class Drug:
    name: str
    drawer: int
    quantity: int
    critically_low: bool = False


@dataclass
class Fault:
    fault_id: int
    kind: FaultKind
    component: str
    raised_at: float


@dataclass
class Session:
    user_id: str
    role: Role
    last_input: float


class HardwareError(Exception):
    # component ends in .lock, .actuator, .motor or .sensor (used to classify the fault)
    def __init__(self, component, message=""):
        super().__init__(f"{component}: {message}" if message else component)
        self.component = component

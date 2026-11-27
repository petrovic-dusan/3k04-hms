"""Scripted scenarios: the six stories the demo and the tests both run.

Each scenario is a function ``(rig, say)`` that drives a Testbed through one story.
``say`` prints a narration line (the tests pass a function that ignores it).  The
user interface echoes every screen, so a run reads like a transcript of the demo.

  1  normal_dispense       authenticate -> dispense -> the technician finds it in the log
  2  failed_logins         unknown ID, wrong secrets, 5-minute lockout, recovery
  3  hardware_fault        a stuck bolt: fault mode within seconds, repair, back to normal
  4  communication_loss    the monitoring system disappears: offline mode, then recovery
  5  critically_low        stock falls below the threshold: fault mode, pharmacist refill
  6  power_loss            power cut with a fault active: it is still there after restart
"""
from __future__ import annotations

from typing import Callable, Dict

from adc.types import FaultKind
from sim.testbed import Testbed

Say = Callable[[str], None]


def normal_dispense(rig: Testbed, say: Say) -> None:
    say("Nurse nurse1 logs in and takes 2 x Morphine.")
    rig.dispense("nurse1", "nurse1pw", "Morphine", 2)
    say("Technician tech1 logs in and reads the event log.")
    rig.login("tech1", "tech1pw")
    rig.repair("log")
    rig.repair("finish", wait=1.5)


def failed_logins(rig: Testbed, say: Say) -> None:
    say("An unknown user ID is refused immediately, with no request to the monitoring system.")
    rig.login("intruder", "guess")
    say("nurse2 enters a wrong secret three times.")
    for _ in range(3):
        rig.login("nurse2", "wrong")
    say("The ID is now locked, even with the right secret.")
    rig.login("nurse2", "nurse2pw")
    say("Five minutes pass.")
    rig.run(301, dt=1.0)
    rig.login("nurse2", "nurse2pw")
    rig.logout()
    say("An account with two roles is refused.")
    rig.login("dual1", "dual1pw")


def hardware_fault(rig: Testbed, say: Say) -> None:
    say("The bolt on drawer 2 sticks.")
    rig.hardware.inject_fault("lock", 2)
    say("nurse1 asks for Hydromorphone; the drawer never unlocks.")
    rig.login("nurse1", "nurse1pw")
    rig.drug("Hydromorphone")
    rig.qty(1, wait=3.0)
    say("The ADC is in fault mode; nurses are refused.")
    rig.login("nurse1", "nurse1pw")
    say("The part is replaced; tech1 clears the fault.")
    rig.hardware.clear_injection("lock", 2)
    rig.login("tech1", "tech1pw")
    rig.repair("faults")
    for fault in rig.app.faults.active():
        rig.repair("clear", fault.fault_id)
    rig.repair("finish", wait=2.0)


def communication_loss(rig: Testbed, say: Say) -> None:
    say("The monitoring system becomes unreachable.")
    rig.hms.set_available(False)
    rig.run(6.0)
    say("A nurse tries to log in and is refused: the ADC is offline and does not dispense.")
    rig.login("nurse1", "nurse1pw")
    say("The monitoring system returns.")
    rig.hms.set_available(True)
    rig.run(4.0)
    say("Back to normal; the messages that were waiting have been delivered.")
    rig.dispense("nurse1", "nurse1pw", "Lorazepam", 1)


def critically_low(rig: Testbed, say: Say) -> None:
    say("Two large withdrawals take Morphine below its threshold of 5.")
    rig.dispense("nurse1", "nurse1pw", "Morphine", 8)
    rig.dispense("nurse1", "nurse1pw", "Morphine", 8)
    say("The ADC is in fault mode: critically low.")
    rig.run(1.0)
    say("The pharmacist refills drawer 1.")
    rig.login("pharm1", "pharm1pw")
    rig.refill_drawer(1, add=12)
    rig.refill("finish", wait=2.0)


def power_loss(rig: Testbed, say: Say) -> None:
    say("A software fault is detected, then power is cut.")
    rig.app.faults.inject(FaultKind.INVALID_STATE, "scenario.module")
    rig.run(1.0)
    rig.power_off()
    rig.run(5.0)
    say("Power returns; the fault was remembered, so the ADC starts in fault mode.")
    rig.power_on()
    rig.run(1.0)


SCENARIOS: Dict[str, Callable[[Testbed, Say], None]] = {
    "normal_dispense": normal_dispense,
    "failed_logins": failed_logins,
    "hardware_fault": hardware_fault,
    "communication_loss": communication_loss,
    "critically_low": critically_low,
    "power_loss": power_loss,
}


def run_scenario(name: str, db_path: str, say: Say = lambda text: None, narrate: bool = False) -> Testbed:
    """Build a fresh Testbed on ``db_path`` (a file, so restarts keep their data), run one
    scenario and return the rig so the caller can inspect the outcome.  With
    ``narrate`` every screen, buzzer, HMS message and cabinet movement is printed."""
    echo = say if narrate else None
    rig = Testbed(db_path=db_path, hms_echo=echo, hw_echo=echo)
    if narrate:
        rig.ui.echo = say
    SCENARIOS[name](rig, lambda text: say(f"\n=== {text}"))
    return rig


def run_demo(names, say: Say = print) -> None:
    """The narrated demo: every scenario on its own fresh database."""
    import os
    import tempfile
    for name in names:
        say(f"\n{'#' * 70}\n# Scenario: {name}\n{'#' * 70}")
        with tempfile.TemporaryDirectory() as folder:
            rig = run_scenario(name, os.path.join(folder, "demo.sqlite3"), say, narrate=True)
            say(f"\n--- end of '{name}': mode {rig.mode.value}, "
                f"{len(rig.app.faults.active())} active fault(s) ---")
            rig.close()

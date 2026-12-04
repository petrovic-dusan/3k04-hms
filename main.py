"""Start the HMS and every ADC unit, or run one of them.

    python main.py                 the HMS and each unit in ADC_UNITS, each in its own window
    python main.py --reset         the same, every unit starting with a fresh cabinet
    python -m hms                  run the HMS here (what the HMS window runs)
    python main.py adc_01          run one unit here (what each ADC window runs)

Everything the ADC units and the HMS share is in config.py, next to this file: the unit IDs
and their addresses (ADC_UNITS), the HMS address, the users (AUTHORIZED_PERSONNEL) and the
drugs (the names in MED_THRESHOLDS; the ADC ignores the HMS's thresholds).
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

from config import ADC_UNITS, AUTHORIZED_PERSONNEL, HMS_ADDRESS, MED_THRESHOLDS, WEB_ADDRESS

from adc.app import Adc
from adc.auth_manager import role_of, secret_of
from adc.clock import Clock
from adc.console_ui import ConsoleUI
from adc.hms_link import HmsLink
from adc.hardware.simulated import SimulatedHardware
from adc.inventory import START_QTY
from adc.storage import Storage
from sim.control_panel import ControlPanel

TICK = 0.1


class Cabinet:
    # one ADC unit and its simulated cabinet: power, restarts and skipping time
    def __init__(self, unit_id, db_path):
        self.unit_id = unit_id
        self.db_path = db_path
        self.clock = Clock()
        self.ui = ConsoleUI()
        self.link = HmsLink(ADC_UNITS[unit_id], HMS_ADDRESS)
        storage = Storage(db_path)
        storage.seed_drugs(list(MED_THRESHOLDS), START_QTY)
        counts = {d.drawer: d.quantity for d in storage.load_drugs()}    # what is physically inside
        storage.close()
        self.hardware = SimulatedHardware(self.clock, counts, on_event=print)
        self.storage = None
        self.adc = None
        self.powered = False

    def boot(self):
        self.storage = Storage(self.db_path)
        self.ui.notice = None
        self.adc = Adc(self.unit_id, AUTHORIZED_PERSONNEL, self.hardware, self.storage,
                       self.ui, self.link, self.clock)
        self.powered = True
        self.adc.start()

    def restart(self):
        self.storage.close()
        self.boot()

    def power_off(self):
        self.hardware.drop_power()
        self.powered = False
        self.storage.close()

    def power_on(self):
        self.hardware.restore_power()
        self.boot()

    def tick(self):
        if self.powered:
            self.adc.tick()
            if self.adc.reboot_requested:
                self.restart()

    def skip(self, seconds):
        step = min(1.0, max(TICK, seconds / 600))
        for _ in range(max(1, round(seconds / step))):
            self.clock.advance(step)
            self.tick()

    def close(self):
        if self.powered:
            self.storage.close()
        self.link.close()


def open_window(title, folder, command):
    # a new console window that stays open, so an error can still be read
    inner = " ".join(f'"{part}"' for part in command)
    subprocess.Popen(f'cmd /s /k "title {title} && {inner}"', cwd=folder,
                     creationflags=subprocess.CREATE_NEW_CONSOLE)


def start_all(reset):
    python = sys.executable
    programs = [("HMS", HERE, [python, "-m", "hms"])]
    for unit_id in ADC_UNITS:
        command = [python, "main.py", unit_id] + (["--reset"] if reset else [])
        programs.append((f"ADC {unit_id}", HERE, command))
    if os.name != "nt":
        print("Run each of these in its own terminal:")
        for title, folder, command in programs:
            print(f'  cd "{folder}" && {" ".join(command)}')
        return 0
    for title, folder, command in programs:
        open_window(title, folder, command)
        print(f"started {title}")
        if title == "HMS":
            time.sleep(1.0)                     # the HMS takes its port before the units start
    print(f"HMS dashboard: http://{WEB_ADDRESS[0]}:{WEB_ADDRESS[1]}/")
    return 0


def main():
    units = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not units:
        return start_all("--reset" in sys.argv)
    if len(units) != 1 or units[0] not in ADC_UNITS:
        print("usage: python main.py [<unit>] [--reset]")
        print(f"units in config.py: {', '.join(ADC_UNITS)}")
        return 2
    unit_id = units[0]
    db_path = f"{unit_id}.sqlite3"
    if "--reset" in sys.argv and os.path.exists(db_path):
        os.remove(db_path)
    try:
        cabinet = Cabinet(unit_id, db_path)
    except OSError as e:
        print(f"Cannot use {ADC_UNITS[unit_id]} for {unit_id} ({e}).")
        print("Is this unit already running in another terminal?")
        return 1
    if os.name == "nt":
        os.system(f"title ADC {unit_id}")
    drawers = ", ".join(f"{d} {name}" for d, name in enumerate(MED_THRESHOLDS, 1))
    users = ", ".join(f"{u}/{secret_of(u)} ({role_of(u).value if role_of(u) else 'no role'})"
                      for u in AUTHORIZED_PERSONNEL)
    print(f"ADC {unit_id} -> HMS {HMS_ADDRESS[0]}:{HMS_ADDRESS[1]}   drawers: {drawers}\n"
          f"users: {users}\n"
          "Type 'help' for the cabinet commands, 'sim help' for the simulator, 'quit' to stop.")

    cabinet.boot()
    panel = ControlPanel(cabinet)
    cabinet.ui.start()
    input_ended_at = None
    try:
        while True:
            line = cabinet.ui.next_line()
            while line:
                words = line.split()
                if words and words[0].lower() in ("quit", "exit"):
                    return 0
                if words and words[0].lower() == "sim":
                    print(panel.execute(words[1:]))
                elif words and not cabinet.powered:
                    print("The ADC has no power.")
                elif words:
                    command = cabinet.ui.parse(line)
                    if command is not None:
                        cabinet.adc.handle(*command)
                        cabinet.tick()
                line = cabinet.ui.next_line()
            if line is None and input_ended_at is None:
                input_ended_at = time.monotonic()              # piped input ran out: let it settle
            if input_ended_at is not None and time.monotonic() - input_ended_at > 3:
                return 0
            cabinet.tick()
            time.sleep(TICK)
    except KeyboardInterrupt:
        return 0
    finally:
        cabinet.close()
        print("\nADC stopped.")


if __name__ == "__main__":
    sys.exit(main())

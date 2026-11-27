"""Entry point of the Automated Dispensing Cabinet (ADC) proof of concept.

    python main.py                 interactive console with the in-process HMS simulator
    python main.py --unit adc_01   one ADC unit connected to the real HMS over UDP
                                   (start the HMS first: python -m hms in 3k04-hms-main)
    python main.py --list-units    the unit IDs the HMS knows (one ADC instance per unit)
    python main.py --reset         start with a fresh database (removes the old file)
    python main.py --demo          play the six narrated scenarios and exit
    python main.py --demo hardware_fault communication_loss      only those scenarios
    python main.py --db other.sqlite3     use another database file

Typed lines go to the ADC's console user interface, except lines that start
with ``sim``, which control the simulated cabinet and the simulated monitoring
system (or, with --unit, cut and restore the connection to the real HMS).

Each ``--unit`` instance is a separate process with its own database
(<unit>.sqlite3, e.g. adc_01.sqlite3), its own UDP address from the HMS's hms/config.py, and its
starting stock from the HMS's fake_adcs.yaml.  ``python launch.py`` starts the
HMS and every unit at once.  The interface, the cabinet and the monitoring system are all replaceable
parts: this file is the only place that picks the console and the simulators.
"""
from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
import time
from typing import List, Optional

from adc import config
from adc.clock import SystemClock
from adc.hms.udp_link import UdpHmsLink
from hms_setup import DEFAULT_HMS_DIR, HmsSetupError, UnitSetup, load_unit, unit_ids
from adc.ui.console_ui import ConsoleUI
from sim.control_panel import ControlPanel
from sim.scenarios import SCENARIOS, run_demo
from sim.testbed import Testbed

BANNER = """Automated Dispensing Cabinet ADC-82 (proof of concept)
Type 'help' for the cabinet commands, 'sim help' for the simulator, 'quit' to exit.
Demo users: nurse1/nurse1pw  pharm1/pharm1pw  tech1/tech1pw   (also nurse2, norole1, dual1)"""


def _read_input(ui: ConsoleUI, lines: "queue.Queue[Optional[str]]", stop: threading.Event) -> None:
    """Input thread: the only place that blocks.  Every typed line goes into one queue, in
    the order typed, and the main loop runs them in that order.  A bare ``login <id>``
    has its secret read here (masked), so the main loop never waits on a person typing."""
    while not stop.is_set():
        try:
            line = input()
        except EOFError:
            lines.put(None)
            return
        words = line.split()
        if words and words[0].lower() in ("quit", "exit"):
            stop.set()
        elif len(words) == 2 and words[0].lower() == "login":
            lines.put(f"login {words[1]} {ui.prompt_secret('Secret: ')}")
        else:
            lines.put(line)


def _unit_banner(setup: UnitSetup) -> str:
    drugs = ", ".join(f"{name} (drawer {drawer})" for name, drawer, _q, _t in setup.drugs)
    users = "  ".join(f"{u}/{u.replace('_', '')}pw" for u in setup.authorized)
    return (f"Automated Dispensing Cabinet {setup.unit_id}, connected to the HMS at "
            f"{setup.hms_address[0]}:{setup.hms_address[1]} from {setup.address[0]}:{setup.address[1]}\n"
            f"Drawers: {drugs}\n"
            f"Type 'help' for the cabinet commands, 'sim help' for the simulator, 'quit' to exit.\n"
            f"Users the HMS lets dispense: {users}\n"
            f"Other demo users: pharm1/pharm1pw  tech1/tech1pw  nurse1/nurse1pw (the HMS refuses nurse1)")


def interactive(db_path: str, setup: Optional[UnitSetup] = None) -> None:
    ui = ConsoleUI(out=print)
    if setup is None:
        rig = Testbed(db_path=db_path, clock=SystemClock(), ui=ui, hms_echo=print, hw_echo=print, start=False)
        print(BANNER)
    else:
        try:
            link = UdpHmsLink(setup.address, setup.hms_address, config.HMS_REPLY_TIMEOUT_S)
        except OSError as exc:
            print(f"Cannot use {setup.address[0]}:{setup.address[1]} for {setup.unit_id}: {exc}\n"
                  f"Is another copy of {setup.unit_id}, or fake_adcs.py, already running?")
            return
        rig = Testbed(db_path=db_path, clock=SystemClock(), ui=ui, hw_echo=print, start=False,
                      link=link, unit_id=setup.unit_id, seed_drugs=setup.drugs)
        if os.name == "nt":
            os.system(f"title ADC {setup.unit_id}")
        print(_unit_banner(setup))
        for note in setup.notes:
            print(f"Note: {note}")
    rig._boot()
    panel = ControlPanel(rig)
    lines: "queue.Queue[Optional[str]]" = queue.Queue()
    stop = threading.Event()
    threading.Thread(target=_read_input, args=(ui, lines, stop), daemon=True).start()
    eof_at: Optional[float] = None
    try:
        while not stop.is_set():
            try:
                while True:
                    line = lines.get_nowait()
                    if line is None:
                        eof_at = time.monotonic() + 3.0         # piped input ended: let it settle
                    elif line.split()[:1] == ["sim"]:
                        text = panel.execute(line)
                        if text:
                            print(text)
                    else:
                        ui.feed_line(line)                       # a cabinet command ...
                        if rig.powered:
                            rig.app.tick()                       # ... is acted on before the next line runs
            except queue.Empty:
                pass
            if rig.powered:
                rig.app.tick(wait=config.TICK_PERIOD_S)
                if rig.app.reboot_requested:
                    rig.restart()
            else:
                time.sleep(config.TICK_PERIOD_S)
            if eof_at is not None and time.monotonic() >= eof_at:
                break
    except KeyboardInterrupt:
        pass
    finally:
        rig.close()
        print("\nADC stopped.")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Automated Dispensing Cabinet (proof of concept)")
    parser.add_argument("--db", default=None,
                        help=f"local database file (default {config.DB_PATH_DEFAULT}, or <unit>.sqlite3)")
    parser.add_argument("--unit", metavar="UNIT_ID",
                        help="run as this ADC unit, connected to the real HMS (e.g. adc_01)")
    parser.add_argument("--list-units", action="store_true", help="list the units the HMS knows and exit")
    parser.add_argument("--hms-dir", default=DEFAULT_HMS_DIR,
                        help="the HMS folder (default: 3k04-hms-main next to this file)")
    parser.add_argument("--yaml", default=None,
                        help="stock file for --unit (default: fake_adcs.yaml in the HMS folder)")
    parser.add_argument("--reset", action="store_true", help="delete the database before starting")
    parser.add_argument("--demo", nargs="*", metavar="SCENARIO",
                        help="play narrated scenarios (default: all); choices: " + ", ".join(SCENARIOS))
    args = parser.parse_args(argv)
    if args.demo is not None:
        names = args.demo or list(SCENARIOS)
        unknown = [n for n in names if n not in SCENARIOS]
        if unknown:
            parser.error(f"unknown scenario(s): {', '.join(unknown)}")
        run_demo(names)
        return 0
    setup = None
    if args.list_units or args.unit:
        try:
            if args.list_units:
                print("\n".join(unit_ids(args.hms_dir)))
                return 0
            setup = load_unit(args.unit, args.hms_dir, args.yaml)
        except HmsSetupError as exc:
            parser.error(str(exc))
    db_path = args.db or (f"{args.unit}.sqlite3" if args.unit else config.DB_PATH_DEFAULT)
    if args.reset and os.path.exists(db_path):
        os.remove(db_path)
    interactive(db_path, setup)
    return 0


if __name__ == "__main__":
    sys.exit(main())

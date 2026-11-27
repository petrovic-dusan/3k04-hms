"""Start the Hospital Monitoring System and one ADC instance per unit.

    python launch.py                    HMS + every unit in ADC_UNITS (hms/config.py)
    python launch.py adc_01 adc_02      HMS + only these units
    python launch.py --no-hms           units only (the HMS is already running)
    python launch.py --reset            start every unit with a fresh database

Windows: each program opens in its own console window, ready to type into.
macOS: each program opens in its own Terminal window.
Other systems: the commands are printed; run each one in its own terminal.

The HMS is started exactly as its README says (python -m hms, inside its folder)
and is not modified.  Do not run its fake_adcs.py at the same time: the fake
units use the same UDP ports as the real ADC units.
"""
from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import time
from typing import List

from hms_setup import DEFAULT_HMS_DIR, HmsSetupError, unit_ids

APP_DIR = os.path.dirname(os.path.abspath(__file__))


def _commands(units: List[str], hms_dir: str, with_hms: bool, reset: bool):
    """(title, working folder, argument list) for each program to start."""
    programs = []
    if with_hms:
        programs.append(("HMS", hms_dir, [sys.executable, "-m", "hms"]))
    for unit in units:
        args = [sys.executable, os.path.join(APP_DIR, "main.py"), "--unit", unit, "--hms-dir", hms_dir]
        if reset:
            args.append("--reset")
        programs.append((f"ADC {unit}", APP_DIR, args))
    return programs


def _open_window(title: str, folder: str, args: List[str]) -> None:
    if os.name == "nt":
        subprocess.Popen(args, cwd=folder, creationflags=subprocess.CREATE_NEW_CONSOLE)
    elif sys.platform == "darwin":
        line = f"cd {shlex.quote(folder)} && {' '.join(shlex.quote(a) for a in args)}"
        script = f'tell application "Terminal" to do script "{line.replace(chr(34), chr(92) + chr(34))}"'
        subprocess.Popen(["osascript", "-e", script])
    else:
        raise OSError("no window launcher for this system")


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description="Start the HMS and the ADC units")
    parser.add_argument("units", nargs="*", help="unit IDs to start (default: every unit the HMS knows)")
    parser.add_argument("--no-hms", action="store_true", help="do not start the HMS")
    parser.add_argument("--reset", action="store_true", help="give every unit a fresh database")
    parser.add_argument("--hms-dir", default=DEFAULT_HMS_DIR, help="the HMS folder (3k04-hms-main)")
    args = parser.parse_args(argv)
    hms_dir = os.path.abspath(args.hms_dir)
    try:
        known = unit_ids(hms_dir)
    except HmsSetupError as exc:
        parser.error(str(exc))
    units = args.units or known
    unknown = [u for u in units if u not in known]
    if unknown:
        parser.error(f"unknown unit(s): {', '.join(unknown)}; the HMS knows {', '.join(known)}")

    programs = _commands(units, hms_dir, not args.no_hms, args.reset)
    try:
        for index, (title, folder, command) in enumerate(programs):
            _open_window(title, folder, command)
            print(f"started {title}")
            if index == 0 and not args.no_hms:
                time.sleep(1.0)                  # let the HMS bind its port before the units report in
    except OSError:
        print("Open one terminal per line below and run it there:\n")
        for title, folder, command in programs:
            print(f"# {title}\ncd {shlex.quote(folder)} && {' '.join(shlex.quote(a) for a in command)}\n")
        return 0
    print("Dashboard: http://127.0.0.1:8080/  (the HMS web page)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

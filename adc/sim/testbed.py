"""Testbed: the simulated world around one ADC.

It owns the clock, the simulated cabinet, the HMS link, the user interface and
the database, builds an ``AdcApp`` on top of them, and can restart it
(power cycle) over the same database and the same physical cabinet.  The tests,
the narrated demo and the interactive console all use it.

HMS: by default an in-process ``HmsSimulator`` (``self.hms``).  Pass ``link`` (a
``UdpHmsLink``) to talk to the real HMS instead; ``self.hms`` is then None.

Time: with a ``FakeClock`` (tests, demo) ``run`` advances time without waiting;
with a ``SystemClock`` (interactive) ``run`` is used to skip time on purpose.
"""
from __future__ import annotations

import os
from typing import Callable, Optional, Sequence, Tuple

from adc import config
from adc.app import AdcApp
from adc.clock import Clock, FakeClock
from adc.hardware.simulated import SimulatedHardware
from adc.hms.link import HmsLink
from adc.storage.store import Storage
from adc.types import Mode, UiEvent, UiEventKind
from adc.ui.interface import UserInterface
from adc.ui.scripted_ui import ScriptedUI
from sim.hms_simulator import HmsSimulator

Echo = Optional[Callable[[str], None]]


class Testbed:
    def __init__(self, db_path: str = ":memory:", clock: Optional[Clock] = None,
                 ui: Optional[UserInterface] = None, hms_echo: Echo = None, hw_echo: Echo = None,
                 start: bool = True, link: Optional[HmsLink] = None,
                 unit_id: str = config.ADC_UNIT_ID,
                 seed_drugs: Optional[Sequence[Tuple[str, int, int, int]]] = None) -> None:
        self.db_path = db_path
        self.clock = clock or FakeClock()
        self.ui = ui or ScriptedUI(self.clock.now)
        self.unit_id = unit_id
        self.seed_drugs = list(seed_drugs or config.SEED_DRUGS)
        self.hms: Optional[HmsSimulator] = HmsSimulator(self.clock, echo=hms_echo) if link is None else None
        self.link: HmsLink = link if link is not None else self.hms
        self.hardware = SimulatedHardware(self.clock, self._physical_counts(), on_event=hw_echo)
        self.powered = True
        self.storage: Optional[Storage] = None
        self.app: Optional[AdcApp] = None
        if start:
            self._boot()

    # --- power and restarts -----------------------------------------------------------------

    def _physical_counts(self):
        """What is physically in each drawer at power-up: the seed counts for a new
        database, otherwise the counts the database recorded last time."""
        counts = {drawer: quantity for _name, drawer, quantity, _t in self.seed_drugs}
        if self.db_path != ":memory:" and os.path.exists(self.db_path):
            storage = Storage(self.db_path)
            try:
                drugs = storage.load_drugs()
            finally:
                storage.close()
            if drugs:
                counts = {drug.drawer: drug.quantity for drug in drugs}
        return counts

    def _boot(self) -> None:
        self.storage = Storage(self.db_path)
        self.ui.set_notice(None)
        self.app = AdcApp(self.hardware, self.storage, self.ui, self.link, self.clock,
                          unit_id=self.unit_id, seed_drugs=self.seed_drugs)
        self.app.start()

    def restart(self) -> None:
        """Power-cycle the ADC software.  The database file and the cabinet survive."""
        if self.db_path == ":memory:":
            raise RuntimeError("restart needs a database file, not :memory:")
        self.storage.close()
        self._boot()

    def power_off(self) -> None:
        self.hardware.drop_power()
        self.powered = False
        self.storage.close()

    def power_on(self) -> None:
        self.hardware.restore_power()
        self.powered = True
        self._boot()

    def close(self) -> None:
        if self.storage is not None:
            self.storage.close()
        self.link.close()

    # --- time ------------------------------------------------------------------------------------

    def step(self, dt: float = config.TICK_PERIOD_S) -> None:
        self.clock.advance(dt)
        if self.powered:
            self.app.tick()
            if self.app.reboot_requested:
                self.restart()

    def run(self, seconds: float, dt: float = config.TICK_PERIOD_S) -> None:
        steps = max(1, int(round(seconds / dt)))
        for _ in range(steps):
            self.step(dt)

    def run_until(self, condition: Callable[[], bool], timeout: float = 10.0,
                  dt: float = config.TICK_PERIOD_S) -> bool:
        """Step until ``condition()`` holds; False if ``timeout`` seconds pass first."""
        waited = 0.0
        while not condition():
            if waited >= timeout:
                return False
            self.step(dt)
            waited += dt
        return True

    # --- what a user does (ScriptedUI only) -----------------------------------------------------------

    def login(self, user: str, secret: str) -> None:
        self.ui.push(UiEvent(UiEventKind.CREDENTIALS, {"user_id": user, "secret": secret}))
        self.run(0.2)

    def drug(self, name: str) -> None:
        self.ui.push(UiEvent(UiEventKind.SELECT_DRUG, {"name": name}))
        self.run(0.2)

    def qty(self, value: Optional[int], wait: float = 0.2) -> None:
        self.ui.push(UiEvent(UiEventKind.QUANTITY, {"value": value, "raw": "" if value is None else str(value)}))
        self.run(wait)

    def logout(self) -> None:
        self.ui.push(UiEvent(UiEventKind.END_SESSION))
        self.run(0.2)

    def menu(self, menu: str, command: str, *args: object, wait: float = 0.2) -> None:
        self.ui.push(UiEvent(UiEventKind.MENU_CHOICE,
                             {"menu": menu, "command": command, "args": [str(a) for a in args]}))
        self.run(wait)

    def refill(self, command: str, *args: object, wait: float = 0.2) -> None:
        self.menu("refill", command, *args, wait=wait)

    def repair(self, command: str, *args: object, wait: float = 0.2) -> None:
        self.menu("repair", command, *args, wait=wait)

    # --- compound actions ---------------------------------------------------------------------------

    def dispense(self, user: str, secret: str, drug: str, quantity: int,
                 remove: Optional[int] = None) -> bool:
        """A complete nurse transaction.  True when the drawer opened and the session ended."""
        self.login(user, secret)
        self.drug(drug)
        self.qty(quantity, wait=0.1)
        drawer = self.app.inventory.drawer_for(self.app.inventory.find(drug).name)
        if not self.run_until(lambda: drawer in self.hardware.open_drawers(), 6.0):
            return False
        self.hardware.remove_items(drawer, quantity if remove is None else remove)
        self.hardware.close_drawer(drawer)
        return self.run_until(lambda: self.app.auth.current_session() is None, 6.0)

    def refill_drawer(self, drawer: int, add: int) -> bool:
        """Unlock, open, add items, close one drawer in an open pharmacist session."""
        self.refill("unlock", drawer, wait=1.0)
        self.refill("extend", drawer, wait=0.1)
        if not self.run_until(lambda: drawer in self.hardware.open_drawers(), 6.0):
            return False
        self.hardware.add_items(drawer, add)
        self.hardware.close_drawer(drawer)
        self.run(1.0)
        return True

    # --- observation ------------------------------------------------------------------------------------

    @property
    def mode(self) -> Mode:
        return self.app.mode.mode()

    def session_user(self) -> Optional[str]:
        session = self.app.auth.current_session()
        return session.user_id if session else None

    def events(self, kind: Optional[str] = None, limit: int = 1000):
        rows = self.storage.read_events(0, limit)
        return [r for r in rows if kind is None or r.kind == kind]

"""Shared test fixture: a fresh simulated world per test."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

from sim.testbed import Testbed


class RigCase(unittest.TestCase):
    """Each test gets its own Testbed.  ``use_file = True`` gives it a database file so
    that ``restart`` and ``power_on`` keep their data (the default is in memory)."""

    use_file = False

    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.rig = self.make_rig()

    def make_rig(self, **kwargs) -> Testbed:
        path = os.path.join(self.folder, "test.sqlite3") if self.use_file else ":memory:"
        rig = Testbed(db_path=path, **kwargs)
        self.addCleanup(lambda: rig.close())
        return rig

    def tearDown(self) -> None:
        # _guard turns an unexpected exception into a fault; no test may trigger one by accident
        if self.rig.powered and self.rig.app is not None:
            self.assertEqual(self.rig.app.errors, [], "unexpected exception inside the ADC")

    # --- shortcuts ---------------------------------------------------------------------------

    @property
    def app(self):
        return self.rig.app

    @property
    def ui(self):
        return self.rig.ui

    @property
    def hw(self):
        return self.rig.hardware

    @property
    def hms(self):
        return self.rig.hms

    def shown(self, key: str):
        return self.ui.find(key)

    def assertShown(self, key: str, msg: str = "") -> None:
        self.assertTrue(self.shown(key), msg or f"expected the screen {key}; saw {self.ui.keys()}")

    def assertNotShown(self, key: str) -> None:
        self.assertFalse(self.shown(key), f"{key} should not have been shown")

    def kinds(self, kind: str):
        return self.rig.events(kind)

    def all_locked(self) -> bool:
        return all(self.hw.is_locked(d) for d in self.hw.drawers())

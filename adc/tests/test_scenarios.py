"""The six demo scenarios, run end to end exactly as the narrated demo runs them."""
import os
import shutil
import tempfile
import unittest

from adc.types import FaultKind, Mode
from sim.scenarios import SCENARIOS, run_scenario


class ScenarioTests(unittest.TestCase):
    def run_one(self, name):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        rig = run_scenario(name, os.path.join(folder, "s.sqlite3"))
        self.addCleanup(rig.close)
        self.assertEqual(rig.app.errors, [])
        text = rig.ui.all_text()
        self.assertNotIn("[missing message", text)
        self.assertNotIn("bad parameter", text)
        return rig

    def kinds(self, rig, kind):
        return rig.events(kind)

    def test_every_scenario_is_covered_here(self):
        self.assertEqual(set(SCENARIOS), {"normal_dispense", "failed_logins", "hardware_fault",
                                          "communication_loss", "critically_low", "power_loss"})

    def test_1_normal_dispense(self):
        rig = self.run_one("normal_dispense")
        self.assertEqual(rig.app.inventory.quantity("Morphine"), 18)
        self.assertEqual(len(self.kinds(rig, "dispense")), 1)
        self.assertEqual(len(rig.hms.approved), 1)
        page = rig.ui.find("EVENT_LOG_PAGE")[-1].view.params["entries"]
        self.assertIn("dispense", [e["kind"] for e in page])
        self.assertIs(rig.mode, Mode.NORMAL)

    def test_2_failed_logins(self):
        rig = self.run_one("failed_logins")
        reasons = [e.details["reason"] for e in self.kinds(rig, "auth_failed")]
        self.assertEqual(reasons.count("unknown user"), 1)
        self.assertEqual(reasons.count("bad credentials"), 3)
        self.assertEqual(reasons.count("locked out"), 1)
        self.assertEqual(reasons.count("role invalid"), 1)
        self.assertTrue(any(e.user_id == "nurse2" and e.details["action"] == "login"
                            for e in self.kinds(rig, "user_action")))
        self.assertTrue(rig.ui.find("AUTH_DENIED_LOCKED_OUT"))

    def test_3_hardware_fault(self):
        rig = self.run_one("hardware_fault")
        detected = self.kinds(rig, "fault_detected")
        self.assertEqual([(e.component, e.details["fault_kind"]) for e in detected],
                         [("drawer2.lock", "BROKEN_LOCK")])
        cleared = self.kinds(rig, "fault_cleared")
        self.assertEqual([e.user_id for e in cleared], ["tech1"])
        self.assertTrue(rig.ui.find("AUTH_DENIED_FAULT_ACTIVE"))
        self.assertIs(rig.mode, Mode.NORMAL)
        self.assertEqual(rig.hms.status["ADC-82"], "OK")
        self.assertFalse(rig.hardware.led_on)

    def test_4_communication_loss(self):
        rig = self.run_one("communication_loss")
        self.assertEqual(len(self.kinds(rig, "comm_lost")), 1)
        self.assertEqual(len(self.kinds(rig, "comm_restored")), 1)
        self.assertTrue(rig.ui.find("AUTH_DENIED_HMS_TIMEOUT"))
        self.assertEqual(len(rig.hms.approved), 1)
        self.assertIs(rig.mode, Mode.NORMAL)

    def test_5_critically_low(self):
        rig = self.run_one("critically_low")
        self.assertEqual(rig.app.inventory.quantity("Morphine"), 16)
        self.assertEqual(len(self.kinds(rig, "refill")), 1)
        self.assertIs(rig.mode, Mode.NORMAL)
        self.assertFalse(rig.app.inventory.any_critically_low())
        modes = [(e.details["old"], e.details["new"]) for e in reversed(self.kinds(rig, "mode_change"))]
        self.assertIn(("NORMAL", "FAULT"), modes)
        self.assertIn(("FAULT", "REFILL"), modes)
        self.assertIn(("REFILL", "NORMAL"), modes)

    def test_6_power_loss(self):
        rig = self.run_one("power_loss")
        self.assertIs(rig.mode, Mode.FAULT)
        self.assertEqual([f.kind for f in rig.app.faults.active()], [FaultKind.INVALID_STATE])
        self.assertTrue(all(rig.hardware.is_locked(d) for d in rig.hardware.drawers()))
        self.assertTrue(rig.hardware.led_on)


if __name__ == "__main__":
    unittest.main()

"""Pharmacist refill and technician repair menus, and the event-log view."""
import unittest

from adc import config
from adc.types import FaultKind, Mode
from tests.support import RigCase


class RefillTests(RigCase):
    def test_only_the_chosen_drawer_is_unlocked(self):
        self.rig.login("pharm1", "pharm1pw")
        self.rig.refill("unlock", 2, wait=1.0)
        self.assertEqual([d for d in self.hw.drawers() if not self.hw.is_locked(d)], [2])
        self.rig.refill("unlock", 3)
        self.assertShown("REFILL_CLOSE_FIRST")
        self.assertTrue(self.hw.is_locked(3))

    def test_argument_errors(self):
        self.rig.login("pharm1", "pharm1pw")
        self.rig.refill("extend", 2)
        self.assertShown("REFILL_UNLOCK_FIRST")
        self.rig.refill("unlock", 9)
        self.rig.refill("unlock", "x")
        self.assertEqual(len(self.shown("REFILL_BAD_DRAWER")), 2)
        self.rig.refill("dance")
        self.assertShown("REFILL_USAGE")
        self.assertTrue(self.all_locked())

    def test_refilling_sets_the_recorded_quantity_to_the_sensor_count(self):     # FR-INV-07
        self.rig.login("pharm1", "pharm1pw")
        self.assertTrue(self.rig.refill_drawer(2, add=5))
        self.assertTrue(self.hw.is_locked(2))
        self.assertEqual(self.app.inventory.quantity("Hydromorphone"), 20)
        self.assertEqual(self.hms.inventory["ADC-82"]["Hydromorphone"], 20)
        record = self.kinds("refill")[0]                                           # FR-LOG-03
        self.assertEqual((record.user_id, record.details["drawer"], record.details["drug"],
                          record.details["quantity"]), ("pharm1", 2, "Hydromorphone", 20))
        self.assertShown("REFILL_UPDATED")

    def test_finish_clears_only_the_drugs_that_are_no_longer_low(self):          # FR-INV-08
        self.app.inventory.set_threshold("Morphine", 30)
        self.app.inventory.set_threshold("Hydromorphone", 30)
        self.assertEqual(self.app.inventory.critically_low(), ["Morphine", "Hydromorphone"])
        self.rig.login("pharm1", "pharm1pw")
        self.assertTrue(self.rig.refill_drawer(1, add=15))                         # 35 >= 30
        self.rig.refill("finish", wait=2.0)
        self.assertEqual(self.app.inventory.critically_low(), ["Hydromorphone"])
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.assertIsNone(self.rig.session_user())

    def test_full_refill_returns_to_normal_and_clears_the_hms_status(self):
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 16)
        self.assertEqual(self.hms.status["ADC-82"], "FAULT")
        self.rig.login("pharm1", "pharm1pw")
        self.assertTrue(self.rig.refill_drawer(1, add=10))
        self.rig.refill("finish", wait=2.0)
        self.assertIs(self.rig.mode, Mode.NORMAL)
        self.assertEqual(self.hms.status["ADC-82"], "OK")
        self.assertFalse(self.hw.led_on)

    def test_cannot_finish_with_a_drawer_open(self):
        self.rig.login("pharm1", "pharm1pw")
        self.rig.refill("unlock", 1, wait=1.0)
        self.rig.refill("extend", 1, wait=3.0)
        self.assertEqual(self.hw.open_drawers(), [1])
        self.rig.refill("finish")
        self.assertShown("DRAWER_STILL_OPEN")
        self.assertEqual(self.rig.session_user(), "pharm1")

    def test_a_drawer_unlocked_but_never_opened_is_locked_again_at_finish(self):
        self.rig.login("pharm1", "pharm1pw")
        self.rig.refill("unlock", 3, wait=1.0)
        self.rig.refill("finish", wait=3.0)
        self.assertTrue(self.all_locked())
        self.assertIsNone(self.rig.session_user())
        self.assertFalse(self.app.faults.has_active())

    def test_the_list_command_shows_every_drawer(self):
        self.rig.login("pharm1", "pharm1pw")
        self.rig.refill("list")
        self.assertEqual(self.shown("REFILL_ALL")[0].text.count("drawer"), 5)       # heading + 4 rows


class RepairTests(RigCase):
    use_file = True

    def test_drawer_actions(self):
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("extend", 3)
        self.assertShown("REPAIR_UNLOCK_FIRST")
        self.rig.repair("unlock", 3, wait=1.0)
        self.assertFalse(self.hw.is_locked(3))
        self.rig.repair("extend", 3, wait=2.5)
        self.assertEqual(self.hw.open_drawers(), [3])
        self.rig.repair("lock", 3)
        self.assertShown("DRAWER_STILL_OPEN")
        self.hw.close_drawer(3)
        self.rig.repair("lock", 3, wait=1.0)
        self.assertTrue(self.hw.is_locked(3))
        actions = [r.details["action"] for r in self.kinds("repair_action")]
        self.assertEqual(sorted(actions), ["extend", "lock", "unlock"])              # FR-LOG-06
        self.assertTrue(all(r.user_id == "tech1" for r in self.kinds("repair_action")))

    def test_repair_arguments_are_checked(self):
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("unlock", 9)
        self.rig.repair("calibrate", 1)
        self.rig.repair("clear", "x")
        self.rig.repair("bogus")
        self.assertShown("REPAIR_BAD_DRAWER")
        self.assertEqual(len(self.shown("REPAIR_BAD_ARGS")), 2)
        self.assertShown("REPAIR_USAGE")
        self.assertTrue(self.all_locked())

    def test_calibration_fixes_a_drifting_sensor_and_the_record(self):
        self.hw.drift(1, -2)                                         # 18 on the shelf, 20 on record
        self.assertTrue(self.rig.run_until(self.app.faults.has_active, 10))
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("calibrate", 1, 18)
        self.assertShown("REPAIR_CALIBRATED")
        self.assertEqual(self.app.inventory.quantity("Morphine"), 18)
        self.assertEqual(self.hms.inventory["ADC-82"]["Morphine"], 18)
        self.rig.repair("clear", self.app.faults.active()[0].fault_id)
        self.rig.repair("finish", wait=2.0)
        self.rig.run(10.0)
        self.assertFalse(self.app.faults.has_active(), "no mismatch is left to find")
        self.assertIs(self.rig.mode, Mode.NORMAL)

    def test_failed_calibration_reports_the_sensor_as_faulty(self):
        self.rig.login("tech1", "tech1pw")
        self.hw.inject_fault("sensor", 2)
        self.rig.repair("calibrate", 2, 15)
        self.assertShown("REPAIR_CALIBRATION_FAILED")
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.INACCURATE_SENSOR)

    def test_finishing_locks_everything_and_resends_the_state(self):
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("unlock", 2, wait=1.0)
        sent = len(self.hms.received)
        self.rig.repair("finish", wait=2.0)
        self.assertTrue(self.all_locked())
        self.assertGreaterEqual(len([m for _, m in self.hms.received[sent:] if m["message_type"] == "INVENTORY"]), 4)
        self.assertIsNone(self.rig.session_user())

    def test_cannot_finish_with_a_drawer_open(self):
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("unlock", 2, wait=1.0)
        self.rig.repair("extend", 2, wait=2.5)
        self.rig.repair("finish")
        self.assertShown("DRAWER_STILL_OPEN")
        self.assertEqual(self.rig.session_user(), "tech1")

    def test_reboot_restarts_the_cabinet_and_keeps_faults_and_records(self):
        fault = self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.login("tech1", "tech1pw")
        old_app = self.app
        self.rig.repair("reboot", wait=0.5)
        self.assertIsNot(self.app, old_app, "the application was rebuilt")
        self.assertEqual(self.hw.reboots, 1)
        self.assertIsNone(self.rig.session_user())
        self.assertEqual([f.fault_id for f in self.app.faults.active()], [fault.fault_id])
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.assertTrue(any(r.details.get("action") == "reboot" for r in self.kinds("repair_action")))


class EventLogViewTests(RigCase):
    def _make_entries(self, count):
        for i in range(count):
            self.rig.login(f"nobody{i}", "x")                       # one auth_failed record each

    def test_pages_are_twenty_entries_newest_first(self):                       # FR-LOG-07
        self._make_entries(45)
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("log")
        page1 = self.shown("EVENT_LOG_PAGE")[-1].view.params
        self.assertEqual(len(page1["entries"]), config.EVENT_LOG_PAGE_SIZE)
        seqs = [e["seq"] for e in page1["entries"]]
        self.assertEqual(seqs, sorted(seqs, reverse=True))
        self.rig.repair("log", 2)
        page2 = self.shown("EVENT_LOG_PAGE")[-1].view.params
        self.assertEqual(page2["offset"], 20)
        self.assertLess(page2["entries"][0]["seq"], page1["entries"][-1]["seq"])
        self.rig.repair("log", 99)
        self.assertEqual(self.shown("EVENT_LOG_PAGE")[-1].view.params["entries"], [])

    def test_log_view_is_only_for_a_technician_in_repair_mode(self):
        self.rig.login("pharm1", "pharm1pw")
        self.rig.repair("log")
        self.assertShown("PERMISSION_DENIED")
        self.assertNotShown("EVENT_LOG_PAGE")

    def test_the_log_cannot_be_edited_through_the_log_module(self):              # NFR-AUD-03
        public = [n for n in dir(self.app.event_log) if not n.startswith("_")]
        verbs = ("delete", "update", "remove", "edit", "erase", "truncate", "purge", "modify")
        self.assertFalse([n for n in public if any(v in n for v in verbs)])


if __name__ == "__main__":
    unittest.main()

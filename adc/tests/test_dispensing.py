"""Nurse dispensing: the happy path, every refusal, and the timing limits."""
import unittest

from adc.types import FaultKind, Mode, Screen, View
from tests.support import RigCase


class DispensingTests(RigCase):
    def test_complete_dispense_updates_everything(self):
        self.assertTrue(self.rig.dispense("nurse1", "nurse1pw", "Morphine", 2))
        self.assertEqual(self.app.inventory.quantity("Morphine"), 18)
        self.assertTrue(self.all_locked())
        self.assertIsNone(self.rig.session_user())
        self.assertIs(self.rig.mode, Mode.NORMAL)
        record = self.kinds("dispense")[0]                       # FR-LOG-05
        self.assertEqual((record.user_id, record.details["drug"], record.details["quantity"]),
                         ("nurse1", "Morphine", 2))
        self.assertGreater(record.ts, 0)
        sent = self.hms.approved[0]                              # approved before the drawer moved
        self.assertEqual((sent["unit_id"], sent["medicine"], sent["requested_qty"], sent["user_id"]),
                         ("ADC-82", "Morphine", 2, "nurse1"))
        self.assertEqual(self.hms.inventory["ADC-82"]["Morphine"], 18)

    def test_recorded_quantity_is_unchanged_until_the_drawer_is_closed(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(3, wait=0.1)
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 6))
        self.hw.remove_items(1, 3)
        self.rig.run(1.0)
        self.assertEqual(self.app.inventory.quantity("Morphine"), 20)
        self.assertEqual(self.hms.inventory["ADC-82"]["Morphine"], 20)
        self.hw.close_drawer(1)
        self.rig.run(1.0)
        self.assertEqual(self.app.inventory.quantity("Morphine"), 17)

    def test_insufficient_quantity_is_refused_and_nothing_moves(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Oxycodone")
        self.rig.qty(13)
        self.assertShown("QTY_INSUFFICIENT")
        self.assertIn("only 12 recorded", self.shown("QTY_INSUFFICIENT")[0].text)
        self.rig.run(3.0)
        self.assertTrue(self.all_locked())
        self.assertEqual(self.app.inventory.quantity("Oxycodone"), 12)

    def test_invalid_quantities(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Lorazepam")
        for bad in (0, -3, None):
            self.rig.qty(bad)
        self.assertEqual(len(self.shown("QTY_INVALID")), 3)
        self.assertTrue(self.all_locked())

    def test_unknown_drug_and_quantity_without_drug(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.qty(1)
        self.assertShown("NO_DRUG_SELECTED")
        self.rig.drug("Aspirin")
        self.assertShown("DRUG_UNKNOWN")

    def test_drug_names_are_case_insensitive(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("mORPHine")
        self.assertShown("DRUG_SELECTED")

    def test_wrong_count_reopens_the_drawer_until_it_is_right(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(2, wait=0.1)
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 6))
        self.hw.remove_items(1, 1)                                # one too few
        self.hw.close_drawer(1)
        self.rig.run(0.3)
        self.assertShown("QTY_INCORRECT")
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 6), "drawer must re-open")
        self.assertEqual(self.app.inventory.quantity("Morphine"), 20)
        self.hw.remove_items(1, 2)                                # now three gone: one too many
        self.hw.close_drawer(1)
        self.rig.run(0.3)
        self.assertEqual(len(self.shown("QTY_INCORRECT")), 2)
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 6))
        self.hw.add_items(1, 1)                                   # put one back: exactly two gone
        self.hw.close_drawer(1)
        self.assertTrue(self.rig.run_until(lambda: self.rig.session_user() is None, 6))
        self.assertEqual(self.app.inventory.quantity("Morphine"), 18)
        self.assertEqual(len(self.kinds("dispense")), 1)

    def test_cannot_end_the_session_while_a_drawer_is_open(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(1, wait=0.1)
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 6))
        self.rig.logout()
        self.assertShown("DRAWER_STILL_OPEN")
        self.assertEqual(self.rig.session_user(), "nurse1")

    def test_cancelling_before_the_drawer_opens_raises_no_false_fault(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(1, wait=0.1)
        self.rig.logout()                                         # abandon while the bolt is moving
        self.rig.run(6.0)
        self.assertFalse(self.app.faults.has_active())
        self.assertTrue(self.all_locked())
        self.assertEqual(self.hw.open_drawers(), [])

    def test_one_transaction_at_a_time(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(1, wait=0.1)
        self.rig.qty(1)
        self.assertShown("DISPENSE_BUSY")

    def test_nothing_about_medication_is_shown_before_login(self):
        self.rig.drug("Morphine")
        self.rig.qty(1)
        self.rig.login("nurse1", "wrong")
        self.assertShown("LOGIN_REQUIRED")
        names = [d.name.lower() for d in self.app.inventory.list_drugs()]
        text = self.ui.all_text().lower()
        self.assertFalse([n for n in names if n in text], "a drug name was shown before login")

    def test_ui_itself_refuses_a_session_screen_with_no_session(self):          # NFR-SEC-01
        shown = self.ui.show(View(Screen.NURSE, "NURSE_MENU", {"user_id": "x", "drugs": ["Morphine"]},
                                  requires_session=True))
        self.assertFalse(shown)
        self.assertEqual(self.ui.refused_views, 1)

    def test_critically_low_is_flagged_when_the_session_ends(self):
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 16)       # 4 left, threshold 5
        self.assertTrue(self.app.inventory.any_critically_low())
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.assertTrue(self.hw.led_on)
        self.assertEqual(self.hms.status["ADC-82"], "FAULT")
        self.assertTrue(self.ui.alerts and self.hw.alerts)               # on screen and audible
        self.rig.login("nurse1", "nurse1pw")                             # a nurse may still log in ...
        self.rig.drug("Lorazepam")
        self.rig.qty(1)
        self.assertShown("DISPENSE_UNAVAILABLE")                         # ... but cannot dispense
        self.assertIn("critically low", self.shown("DISPENSE_UNAVAILABLE")[-1].text)
        self.assertTrue(self.all_locked())

    def test_threshold_is_strictly_below(self):
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 15)       # exactly 5 left
        self.assertFalse(self.app.inventory.any_critically_low())
        self.assertIs(self.rig.mode, Mode.NORMAL)


class DispensingTimingTests(RigCase):
    """FR-DSP-04/06 deadlines and FR-FLT-01..03: detection well inside 10 s, mode change at once."""

    def _start_request(self, drug="Hydromorphone"):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug(drug)
        t0 = self.rig.clock.monotonic()
        self.rig.qty(1, wait=0.1)
        return t0

    def test_normal_unlock_and_extend_meet_their_limits(self):
        t0 = self._start_request("Morphine")
        self.assertTrue(self.rig.run_until(lambda: not self.hw.is_locked(1), 3))
        self.assertLessEqual(self.rig.clock.monotonic() - t0, 1.0)
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 5))
        self.assertLessEqual(self.rig.clock.monotonic() - t0,
                             1.0 + 2.0 + 0.2)
        self.assertFalse(self.app.faults.has_active())

    def test_stuck_bolt_is_a_fault_within_the_unlock_limit(self):
        self.hw.inject_fault("lock", 2)
        t0 = self._start_request()
        self.assertTrue(self.rig.run_until(self.app.faults.has_active, 5))
        self.assertLessEqual(self.rig.clock.monotonic() - t0, 1.0 + 0.3)
        self.assertLess(self.rig.clock.monotonic() - t0, 10.0)
        fault = self.app.faults.active()[0]
        self.assertEqual((fault.kind, fault.component), (FaultKind.BROKEN_LOCK, "drawer2.lock"))
        self.assertIs(self.rig.mode, Mode.FAULT)                      # same instant: well inside 1 s
        self.assertIsNone(self.rig.session_user())                    # the nurse's session was ended
        self.assertTrue(self.all_locked())

    def test_broken_actuator_is_a_fault_after_the_extend_limit(self):
        self.hw.inject_fault("actuator", 2)
        t0 = self._start_request()
        self.assertTrue(self.rig.run_until(self.app.faults.has_active, 8))
        elapsed = self.rig.clock.monotonic() - t0
        self.assertGreaterEqual(elapsed, 2.0)
        self.assertLess(elapsed, 10.0)
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.BROKEN_ACTUATOR)
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_unresponsive_motor_is_reported_at_once(self):
        self.hw.inject_fault("motor", 2)
        t0 = self._start_request()
        self.assertTrue(self.rig.run_until(self.app.faults.has_active, 5))
        self.assertLess(self.rig.clock.monotonic() - t0, 10.0)
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.UNRESPONSIVE_MOTOR)

    def test_invalid_sensor_reading_blocks_the_dispense(self):
        self.hw.inject_fault("sensor", 2)
        self._start_request()
        self.rig.run(1.0)
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.INACCURATE_SENSOR)
        self.assertTrue(self.all_locked())
        self.assertEqual(self.hms.inventory["ADC-82"]["Hydromorphone"], 15)

    def test_bolt_that_will_not_relock_is_a_fault(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(1, wait=0.1)
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 6))
        self.hw.remove_items(1, 1)
        self.hw.inject_fault("lock", 1)                               # the bolt jams as it is used
        self.hw.close_drawer(1)
        self.assertTrue(self.rig.run_until(self.app.faults.has_active, 5))
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.BROKEN_LOCK)
        self.assertEqual(self.app.inventory.quantity("Morphine"), 19)  # the removal itself was recorded


if __name__ == "__main__":
    unittest.main()

"""Operational modes (all ten transitions) and fault detection / handling."""
import unittest

from adc.types import FaultClass, FaultKind, Mode
from tests.support import RigCase


class ModeTransitionTests(RigCase):
    def test_start_up_is_normal_when_nothing_is_wrong(self):                    # FR-MOD-02
        self.assertIs(self.rig.mode, Mode.NORMAL)
        self.assertFalse(self.hw.led_on)

    def test_1_normal_to_refill(self):
        self.rig.login("pharm1", "pharm1pw")
        self.assertIs(self.rig.mode, Mode.REFILL)

    def test_2_normal_to_repair(self):
        self.rig.login("tech1", "tech1pw")
        self.assertIs(self.rig.mode, Mode.REPAIR)

    def test_3_normal_to_fault_at_once_even_mid_session(self):
        self.rig.login("nurse1", "nurse1pw")
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.assertIs(self.rig.mode, Mode.FAULT)                       # same instant, far inside 1 s
        self.assertIsNone(self.rig.session_user())

    def test_3_critically_low_waits_for_the_session_to_end(self):
        self.rig.login("nurse1", "nurse1pw")
        self.app.inventory.set_threshold("Morphine", 25)               # 20 < 25: newly low
        self.assertIs(self.rig.mode, Mode.NORMAL)
        self.rig.logout()
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_3_communication_loss_waits_for_the_session_to_end(self):
        self.rig.login("nurse1", "nurse1pw")
        self.hms.set_available(False)
        self.rig.run(7.0)
        self.assertFalse(self.app.hms.is_online())
        self.assertIs(self.rig.mode, Mode.NORMAL)
        self.rig.logout()
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_4_fault_to_refill_when_only_critically_low(self):
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 16)
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.rig.login("pharm1", "pharm1pw")
        self.assertIs(self.rig.mode, Mode.REFILL)

    def test_4_refill_is_refused_when_a_fault_is_active(self):                  # FR-MOD-05/06
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.login("pharm1", "pharm1pw")
        self.assertIsNone(self.rig.session_user())
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_5_fault_to_repair(self):
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.login("tech1", "tech1pw")
        self.assertIs(self.rig.mode, Mode.REPAIR)

    def test_6_refill_to_normal(self):
        self.rig.login("pharm1", "pharm1pw")
        self.rig.refill("finish", wait=2.0)
        self.assertIs(self.rig.mode, Mode.NORMAL)

    def test_7_refill_to_fault_when_a_fault_appears_during_the_session(self):
        self.rig.login("pharm1", "pharm1pw")
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.assertIs(self.rig.mode, Mode.REFILL, "the mode changes only when the session ends")
        self.rig.refill("finish", wait=2.0)
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_7_refill_to_fault_when_a_drug_is_still_low(self):
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 16)
        self.rig.login("pharm1", "pharm1pw")
        self.rig.refill("finish", wait=2.0)                            # nothing was added
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.assertIn("Still critically low", self.shown("REFILL_DONE")[0].text)

    def test_8_repair_to_normal(self):
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("finish", wait=2.0)
        self.assertIs(self.rig.mode, Mode.NORMAL)

    def test_9_repair_to_fault_when_a_fault_is_left_uncleared(self):
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("finish", wait=2.0)
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_10_fault_to_normal_when_communication_returns(self):
        self.hms.set_available(False)
        self.rig.run(7.0)
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.hms.set_available(True)
        self.assertTrue(self.rig.run_until(lambda: self.rig.mode is Mode.NORMAL, 5.0))

    def test_communication_returning_does_not_hide_another_problem(self):
        self.hms.set_available(False)
        self.rig.run(7.0)
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.hms.set_available(True)
        self.rig.run(5.0)
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_dispensing_is_available_only_in_normal_mode(self):                # FR-MOD-04
        for setup in (lambda: self.app.faults.inject(FaultKind.INVALID_STATE, "x"),):
            setup()
        self.assertFalse(self.app.mode.can_dispense())
        self.assertFalse(self.app.mode.refill_available())
        self.assertFalse(self.app.mode.repair_menu_available())


class FaultTests(RigCase):
    use_file = True

    def test_fault_classes(self):
        for kind in (FaultKind.BROKEN_ACTUATOR, FaultKind.BROKEN_LOCK, FaultKind.INACCURATE_SENSOR):
            self.assertIs(kind.fault_class, FaultClass.HARDWARE)
        for kind in (FaultKind.UNRESPONSIVE_MOTOR, FaultKind.FALSE_ALARM, FaultKind.INVALID_STATE,
                     FaultKind.UNRESPONSIVE_MODULE):
            self.assertIs(kind.fault_class, FaultClass.SOFTWARE)

    def test_idle_sensor_mismatch_is_found_within_the_limit(self):
        self.rig.run(7.0)                                              # let the periodic check settle into its cycle
        t0 = self.rig.clock.monotonic()
        self.hw.drift(1, -2)                                           # two items vanish
        self.assertTrue(self.rig.run_until(self.app.faults.has_active, 10))
        self.assertLess(self.rig.clock.monotonic() - t0, 10.0)
        fault = self.app.faults.active()[0]
        self.assertEqual((fault.kind, fault.component), (FaultKind.INACCURATE_SENSOR, "drawer1.sensor"))
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_unreadable_sensor_is_found_within_the_limit(self):
        self.rig.run(7.0)
        self.hw.inject_fault("sensor", 3)
        self.assertTrue(self.rig.run_until(self.app.faults.has_active, 10))
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.INACCURATE_SENSOR)

    def test_a_raising_subscriber_becomes_a_software_fault_not_a_crash(self):
        from adc.events import Event, EventType
        self.app.bus.subscribe(EventType.COMM_RESTORED, lambda e: 1 / 0)
        self.app.bus.publish(Event(EventType.COMM_RESTORED))
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.INVALID_STATE)

    def test_a_dead_module_is_reported_by_its_watchdog(self):
        self.app.faults.register_watchdog("pharmacy_link", lambda: False)
        self.rig.run(0.5)
        self.assertEqual(self.app.faults.active()[0].kind, FaultKind.UNRESPONSIVE_MODULE)

    def test_repeated_detection_of_the_same_fault_is_one_fault(self):
        for _ in range(5):
            self.app.faults.inject(FaultKind.BROKEN_LOCK, "drawer2.lock")
        self.assertEqual(len(self.app.faults.active()), 1)
        self.assertEqual(len(self.kinds("fault_detected")), 1)

    def test_detection_is_logged_shown_sounded_and_sent(self):
        self.app.faults.inject(FaultKind.BROKEN_LOCK, "drawer2.lock")
        record = self.kinds("fault_detected")[0]                               # FR-LOG-01
        self.assertEqual((record.component, record.details["fault_kind"], record.details["fault_class"]),
                         ("drawer2.lock", "BROKEN_LOCK", "hardware"))
        self.assertTrue(self.hw.led_on)                                         # FR-IND-01
        self.assertTrue(self.ui.alerts)                                         # icon + text on screen
        self.assertTrue(self.hw.alerts)                                         # and a sound (NFR-USA-01)
        self.assertEqual(self.hms.status["ADC-82"], "FAULT")                    # FR-COM-02

    def test_faults_are_never_cleared_automatically(self):
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.run(600, dt=1.0)
        self.assertTrue(self.app.faults.has_active())
        self.assertTrue(self.hw.led_on)

    def test_only_a_technician_clears_a_fault_and_it_is_logged(self):
        fault = self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("clear", fault.fault_id)
        self.assertFalse(self.app.faults.has_active())
        record = self.kinds("fault_cleared")[0]                                 # FR-LOG-02
        self.assertEqual((record.user_id, record.details["fault_id"]), ("tech1", fault.fault_id))
        self.assertFalse(self.hw.led_on)
        self.assertEqual(self.hms.status["ADC-82"], "OK")

    def test_unknown_fault_id_is_reported_not_cleared(self):
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("clear", 99)
        self.assertShown("REPAIR_NO_SUCH_FAULT")

    def test_led_follows_faults_and_low_stock(self):
        fault = self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.app.inventory.set_threshold("Morphine", 25)
        self.assertTrue(self.hw.led_on)
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("clear", fault.fault_id)
        self.assertTrue(self.hw.led_on, "still on: a drug is critically low")
        self.app.inventory.set_threshold("Morphine", 5)
        self.app.inventory.complete_refill()
        self.assertFalse(self.hw.led_on)

    def test_faults_survive_a_restart_and_the_adc_starts_in_fault_mode(self):    # FR-MOD-03
        self.app.faults.inject(FaultKind.BROKEN_LOCK, "drawer2.lock")
        self.rig.restart()
        self.assertEqual([f.component for f in self.app.faults.active()], ["drawer2.lock"])
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.assertTrue(self.hw.led_on)

    def test_critically_low_survives_a_restart(self):
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 16)
        self.rig.restart()
        self.assertTrue(self.app.inventory.any_critically_low())
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.assertEqual(self.app.inventory.quantity("Morphine"), 4)

    def test_power_loss_locks_every_drawer_and_keeps_the_records(self):        # NFR-SAF-01
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(1, wait=0.1)
        self.assertTrue(self.rig.run_until(lambda: not self.hw.is_locked(1), 3))
        self.rig.power_off()
        self.assertTrue(self.all_locked())
        self.rig.run(10)
        self.rig.power_on()
        self.assertIsNone(self.rig.session_user())
        self.assertTrue(self.all_locked())
        self.assertEqual(self.app.inventory.quantity("Morphine"), 20)

    def test_a_locked_drawer_cannot_be_pulled_open(self):
        self.assertFalse(self.hw.pull(1))


if __name__ == "__main__":
    unittest.main()

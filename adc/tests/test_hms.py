"""ADC <-> HMS messages and offline behaviour."""
import unittest

from adc import config
from adc.app import AdcApp
from adc.storage.store import Storage
from adc.types import FaultKind, Mode
from adc.hardware.simulated import SimulatedHardware
from adc.ui.scripted_ui import ScriptedUI
from tests.support import RigCase


class HmsMessageTests(RigCase):
    def test_start_up_sends_a_full_snapshot(self):
        names = {m["medicine"]: m["new_qty"] for m in self.hms.messages_of("inventory")}
        self.assertEqual(names, {"Morphine": 20, "Hydromorphone": 15, "Oxycodone": 12, "Lorazepam": 10})
        self.assertEqual(self.hms.messages_of("status")[0]["status"], "OK")

    def test_every_message_carries_the_adc_id(self):
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 1)
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.run(12.0)
        self.assertGreater(len(self.hms.received), 8)
        self.assertEqual({m["unit_id"] for _, m in self.hms.received}, {config.ADC_UNIT_ID})

    def test_message_shapes_follow_the_hms(self):
        """The envelope the real HMS parses (hms/adc_msgs.py): unit_id, message_type, additional_fields."""
        self.rig.dispense("nurse1", "nurse1pw", "Morphine", 2)
        raw = [m for _, m in self.hms.received]
        for message in raw:
            self.assertEqual(set(message), {"unit_id", "message_type", "additional_fields"})
        by_type = {}
        for message in raw:
            by_type.setdefault(message["message_type"], []).append(message["additional_fields"])
        self.assertEqual(set(by_type), {"STATUS", "INVENTORY", "REQUEST"})
        self.assertEqual(set(by_type["STATUS"][-1]), {"status"})
        self.assertEqual(set(by_type["INVENTORY"][-1]), {"medicine", "new_qty"})
        self.assertEqual(by_type["INVENTORY"][-1], {"medicine": "Morphine", "new_qty": 18})
        self.assertEqual(set(by_type["REQUEST"][0]), {"request_id", "user_id", "medicine", "requested_qty"})
        self.assertEqual(len(by_type["REQUEST"]), 1)                       # no report after the dispense

    def test_the_request_comes_before_the_drawer_moves(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.hms.set_available(False)
        self.rig.qty(1)
        self.assertShown("DISPENSE_HMS_NO_REPLY")
        self.assertTrue(self.all_locked())
        self.assertFalse(self.app.hms.is_online())

    def test_hms_refuses_more_than_the_reported_stock(self):
        self.hms.inventory["ADC-82"]["Morphine"] = 1                       # the HMS believes 1 is left
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(2)
        self.assertShown("DISPENSE_HMS_DENIED")
        self.assertTrue(self.all_locked())

    def test_status_follows_fault_and_recovery_immediately(self):
        fault = self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.assertEqual(self.hms.status["ADC-82"], "FAULT")
        self.rig.login("tech1", "tech1pw")
        self.rig.repair("clear", fault.fault_id)
        self.assertEqual(self.hms.status["ADC-82"], "OK")

    def test_status_is_repeated_at_least_every_five_seconds(self):
        self.rig.run(40.0)
        times = [t for t, m in self.hms.received if m["message_type"] == "STATUS"]
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreaterEqual(len(times), 8)
        self.assertLessEqual(max(gaps), 5.0 + 0.2)

    def test_two_adcs_share_one_hms(self):
        clock = self.rig.clock
        other_storage = Storage(":memory:")
        self.addCleanup(other_storage.close)
        other = AdcApp(SimulatedHardware(clock, {1: 5, 2: 5, 3: 5, 4: 5}), other_storage,
                       ScriptedUI(clock.now), self.hms, clock, unit_id="ADC-99")
        other.start()
        self.assertEqual(set(self.hms.status), {"ADC-82", "ADC-99"})
        other.faults.inject(FaultKind.INVALID_STATE, "other.module")
        self.assertEqual((self.hms.status["ADC-82"], self.hms.status["ADC-99"]), ("OK", "FAULT"))


class OfflineTests(RigCase):
    def test_loss_is_noticed_within_one_heartbeat_even_when_idle(self):
        self.hms.set_available(False)
        t0 = self.rig.clock.monotonic()
        self.assertTrue(self.rig.run_until(lambda: not self.app.hms.is_online(), 10))
        self.assertLessEqual(self.rig.clock.monotonic() - t0, 5.0 + 0.2)
        self.assertIs(self.rig.mode, Mode.FAULT)
        self.assertTrue(self.ui.alerts)
        self.assertTrue(self.ui.notice_text)                          # banner stays on screen (FR-COM-10)

    def test_offline_means_no_dispensing_and_no_login(self):
        self.hms.set_available(False)
        self.rig.run(7.0)
        self.rig.login("nurse1", "nurse1pw")
        self.assertIsNone(self.rig.session_user())
        self.assertShown("AUTH_DENIED_HMS_TIMEOUT")
        self.assertTrue(self.all_locked())

    def test_a_login_attempt_discovers_the_loss_at_once(self):
        self.hms.set_available(False)
        self.rig.login("nurse1", "nurse1pw")
        self.assertFalse(self.app.hms.is_online())
        self.assertIs(self.rig.mode, Mode.FAULT)

    def test_logging_continues_while_offline(self):                       # NFR-AVL-02
        self.hms.set_available(False)
        self.rig.run(7.0)
        before = len(self.rig.events())
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.assertGreater(len(self.rig.events()), before)
        self.assertEqual([r.kind for r in self.kinds("comm_lost")], ["comm_lost"])

    def test_queued_messages_are_delivered_in_order_after_recovery(self):
        self.hms.set_available(False)
        self.rig.run(7.0)
        self.app.hms.send_inventory("Morphine")
        self.app.hms.send_inventory("Oxycodone")
        self.assertEqual(self.app.hms.queued(), 2)                        # a missed heartbeat is not queued
        self.hms.set_available(True)
        before = len(self.hms.received)
        self.assertTrue(self.rig.run_until(lambda: self.app.hms.queued() == 0, 10))
        after = [m for _, m in self.hms.received[before:]]
        medicines = [m["additional_fields"].get("medicine") for m in after]
        self.assertEqual(medicines[:2], ["Morphine", "Oxycodone"], "oldest first")
        self.assertEqual(after[-1]["message_type"], "STATUS")             # full snapshot ends with status

    def test_recovery_is_fast(self):                                       # NFR-AVL-03
        self.hms.set_available(False)
        self.rig.run(7.0)
        self.hms.set_available(True)
        t0 = self.rig.clock.monotonic()
        self.assertTrue(self.rig.run_until(lambda: self.app.hms.is_online(), 30))
        self.assertLess(self.rig.clock.monotonic() - t0, 5.0)
        self.assertTrue(self.rig.run_until(lambda: self.rig.mode is Mode.NORMAL, 5))
        self.assertEqual([r.kind for r in self.kinds("comm_restored")], ["comm_restored"])

    def test_the_offline_banner_is_cleared_on_restore(self):
        self.hms.set_available(False)
        self.rig.run(7.0)
        self.hms.set_available(True)
        self.rig.run(5.0)
        self.assertEqual(self.ui.notice_text, "")
        self.assertShown("COMM_RESTORED")


if __name__ == "__main__":
    unittest.main()

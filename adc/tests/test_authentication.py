"""Authentication, lockout, session timeout, permissions and secret handling."""
import json
import unittest

from adc.types import FaultKind
from adc.ui.console_ui import ConsoleUI
from sim.testbed import Testbed
from tests.support import RigCase


class AuthenticationTests(RigCase):
    def test_good_login_opens_one_session_and_is_logged(self):
        self.rig.login("nurse1", "nurse1pw")
        self.assertEqual(self.rig.session_user(), "nurse1")
        self.assertTrue(any(r.details.get("action") == "login" for r in self.kinds("user_action")))

    def test_unknown_id_is_denied_without_asking_the_hms(self):
        self.rig.login("intruder", "x")
        self.assertShown("AUTH_DENIED_UNKNOWN_USER")
        self.assertEqual(self.hms.requests, [])
        record = self.kinds("auth_failed")[0]                             # FR-LOG-04
        self.assertEqual(record.user_id, "intruder")
        self.assertGreater(record.ts, 0)

    def test_unknown_id_and_wrong_secret_look_identical(self):
        self.rig.login("intruder", "x")
        self.rig.login("nurse1", "wrong")
        first, second = self.shown("AUTH_DENIED_UNKNOWN_USER")[0], self.shown("AUTH_DENIED_BAD_CREDENTIALS")[0]
        self.assertEqual(first.text, second.text)

    def test_three_failures_lock_the_id_for_five_minutes(self):
        for _ in range(3):
            self.rig.login("nurse2", "wrong")
        self.rig.login("nurse2", "nurse2pw")                              # right secret, still locked
        self.assertIsNone(self.rig.session_user())
        self.assertShown("AUTH_DENIED_LOCKED_OUT")
        self.rig.run(300 - 10, dt=1.0)
        self.rig.login("nurse2", "nurse2pw")
        self.assertIsNone(self.rig.session_user(), "still locked just before five minutes")
        self.rig.run(15, dt=1.0)
        self.rig.login("nurse2", "nurse2pw")
        self.assertEqual(self.rig.session_user(), "nurse2")

    def test_lockout_applies_to_one_id_only(self):
        for _ in range(3):
            self.rig.login("nurse2", "wrong")
        self.rig.login("nurse1", "nurse1pw")
        self.assertEqual(self.rig.session_user(), "nurse1")

    def test_a_successful_login_resets_the_failure_count(self):
        self.rig.login("nurse1", "bad")
        self.rig.login("nurse1", "bad")
        self.rig.login("nurse1", "nurse1pw")
        self.rig.logout()
        self.rig.login("nurse1", "bad")
        self.rig.login("nurse1", "bad")
        self.rig.login("nurse1", "nurse1pw")
        self.assertEqual(self.rig.session_user(), "nurse1")

    def test_accounts_without_exactly_one_valid_role_are_denied(self):
        for user in ("norole1", "dual1"):
            self.rig.login(user, f"{user}pw")
            self.assertIsNone(self.rig.session_user())
        self.assertEqual(len(self.shown("AUTH_DENIED_ROLE_INVALID")), 2)
        self.assertEqual(self.hms.requests, [])

    def test_hms_can_refuse_a_users_dispense(self):
        self.hms.denied_users.add("nurse1")
        self.rig.login("nurse1", "nurse1pw")
        self.assertEqual(self.rig.session_user(), "nurse1")                # login needs only a reachable HMS
        self.rig.drug("Morphine")
        self.rig.qty(2)
        self.assertShown("DISPENSE_HMS_DENIED")
        self.assertTrue(self.all_locked())
        self.assertEqual(self.app.inventory.quantity("Morphine"), 20)
        self.assertEqual(self.rig.session_user(), "nurse1")                # may try again or log out
        self.assertEqual(self.kinds("dispense_not_approved")[0].details["reason"], "refused")

    def test_fault_blocks_nurses_and_pharmacists_but_not_technicians(self):
        self.app.faults.inject(FaultKind.INVALID_STATE, "test.module")
        self.rig.login("nurse1", "nurse1pw")
        self.rig.login("pharm1", "pharm1pw")
        self.assertIsNone(self.rig.session_user())
        self.assertEqual(len(self.shown("AUTH_DENIED_FAULT_ACTIVE")), 2)
        self.rig.login("tech1", "tech1pw")
        self.assertEqual(self.rig.session_user(), "tech1")

    def test_only_one_session_at_a_time(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.login("nurse2", "nurse2pw")
        self.assertEqual(self.rig.session_user(), "nurse1")
        self.assertShown("SESSION_BUSY")

    def test_session_ends_after_120_seconds_without_input(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.run(120 - 5, dt=1.0)
        self.assertEqual(self.rig.session_user(), "nurse1")
        self.rig.run(10, dt=1.0)
        self.assertIsNone(self.rig.session_user())
        self.assertShown("SESSION_TIMEOUT")
        self.assertTrue(any(r.details.get("reason") == "timeout" for r in self.kinds("user_action")))

    def test_input_restarts_the_idle_timer(self):
        self.rig.login("nurse1", "nurse1pw")
        for _ in range(3):
            self.rig.run(100, dt=1.0)
            self.rig.drug("Morphine")
        self.assertEqual(self.rig.session_user(), "nurse1")

    def test_a_drawer_left_open_does_not_time_the_session_out(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.drug("Morphine")
        self.rig.qty(1, wait=0.1)
        self.assertTrue(self.rig.run_until(lambda: 1 in self.hw.open_drawers(), 6))
        self.rig.run(120 + 30, dt=1.0)
        self.assertEqual(self.rig.session_user(), "nurse1")


class PermissionTests(RigCase):
    def test_each_role_can_use_only_its_own_functions(self):
        self.rig.login("nurse1", "nurse1pw")
        self.rig.refill("unlock", 1)
        self.rig.repair("faults")
        self.assertEqual(len(self.shown("PERMISSION_DENIED")), 2)
        self.assertTrue(self.all_locked())
        self.rig.logout()
        self.rig.login("pharm1", "pharm1pw")
        self.rig.drug("Morphine")
        self.rig.qty(1)
        self.rig.repair("clear", 1)
        self.assertEqual(len(self.shown("PERMISSION_DENIED")), 5)
        self.rig.refill("finish", wait=2.0)
        self.rig.login("tech1", "tech1pw")
        self.rig.drug("Morphine")
        self.rig.refill("unlock", 1)
        self.assertEqual(len(self.shown("PERMISSION_DENIED")), 7)

    def test_only_a_technician_can_read_the_log(self):
        from adc.auth.access_control import require_permission
        from adc.types import PermissionDenied, Permission, Session, Role
        nurse = Session("S0", "nurse1", Role.NURSE, 0.0, 0.0)
        with self.assertRaises(PermissionDenied):
            self.app.event_log.view(nurse, 0, 20)
        with self.assertRaises(PermissionDenied):
            require_permission(nurse, Permission.CLEAR_FAULT)


class SecretHandlingTests(unittest.TestCase):
    def test_the_secret_is_never_displayed_or_stored_in_the_log(self):
        lines = []
        secret = "nurse1pw"
        rig = Testbed(ui=ConsoleUI(out=lines.append, secret_reader=lambda prompt: secret))
        try:
            rig.ui.feed_line("login nurse1")                   # secret asked for separately
            rig.run(0.5)
            rig.ui.feed_line("logout")
            rig.run(0.5)
            rig.ui.feed_line("login nurse1 nurse1pw")           # even typed inline it is masked
            rig.run(0.5)
            rig.ui.feed_line("login nurse1 wrongsecret")
            rig.run(0.5)
            screen = "\n".join(lines)
            self.assertIn("Logged in as nurse1", screen)
            self.assertNotIn(secret, screen)
            self.assertIn("********", screen)
            stored = json.dumps([[e.user_id, e.component, e.details] for e in rig.events()])
            self.assertNotIn(secret, stored)
            self.assertNotIn("wrongsecret", stored + screen)
        finally:
            rig.close()


if __name__ == "__main__":
    unittest.main()

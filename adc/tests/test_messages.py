"""Every message key used anywhere exists, and no screen ever shows a placeholder marker."""
import ast
import os
import re
import unittest

from adc import messages
from adc.types import AuthResult

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = re.compile(r"^[A-Z][A-Z0-9_]{3,}$")
KEY_CALLS = {"_show", "View", "alert", "set_notice", "_unavailable", "text"}


def used_keys():
    found = {}
    for folder, _dirs, files in os.walk(os.path.join(ROOT, "adc")):
        for name in files:
            if not name.endswith(".py") or name == "messages.py":
                continue
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                    if func in KEY_CALLS:
                        for arg in node.args[:2]:
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and KEY.match(arg.value):
                                found.setdefault(arg.value, []).append(f"{name}:{node.lineno}")
    return found


class MessageCatalogueTests(unittest.TestCase):
    def test_every_key_in_the_code_has_wording(self):
        keys = used_keys()
        self.assertGreater(len(keys), 40)
        missing = {k: v for k, v in keys.items() if not messages.has_key(k)}
        self.assertEqual(missing, {})

    def test_every_authentication_outcome_has_wording(self):
        for result in AuthResult:
            if result is not AuthResult.GRANTED:
                key = "AUTH_DENIED_" + result.name[len("DENIED_"):]
                self.assertTrue(messages.has_key(key), key)

    def test_errors_state_a_cause_and_a_next_action(self):                       # NFR-USA-05
        remaining = messages.text("AUTH_DENIED_BAD_CREDENTIALS", remaining=2)
        self.assertIn("Re-enter", remaining)
        self.assertIn("2 attempt", remaining)
        for key in ("AUTH_DENIED_FAULT_ACTIVE", "AUTH_DENIED_ROLE_INVALID", "AUTH_DENIED_HMS_TIMEOUT",
                    "DISPENSE_HMS_DENIED", "DISPENSE_HMS_NO_REPLY", "REFILL_UNAVAILABLE", "ALERT_FAULT",
                    "ALERT_CRITICALLY_LOW", "ALERT_COMM_LOST"):
            text = messages.text(key, component="c", fault_kind="k", quantity=1, drug="d", user="u")
            self.assertTrue(re.search(r"(Call|Contact|Try|Wait|Ask|must|Log in|Re-enter)", text), key)

    def test_a_missing_key_is_visible_not_fatal(self):
        self.assertIn("missing message", messages.text("NO_SUCH_KEY"))


if __name__ == "__main__":
    unittest.main()

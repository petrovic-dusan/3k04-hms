"""Information hiding, checked mechanically from the source.

If a design decision is meant to be hidden in one module, these tests fail when
another module starts depending on it.  They read the import statements and calls
of every file, so they cannot be satisfied by luck.
"""
import ast
import os
import unittest
from typing import Dict, List, Set

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# layer numbers: a module may import only from its own or a lower layer
SHARED, ENVIRONMENT, SERVICES, BEHAVIOUR, APPLICATION = 0, 1, 2, 3, 4

LAYER = {
    "adc.types": SHARED, "adc.config": SHARED, "adc.events": SHARED, "adc.messages": SHARED,
    "adc.auth.access_control": SHARED,                      # a pure function of the role
    "adc.clock": ENVIRONMENT, "adc.storage.store": ENVIRONMENT,
    "adc.hardware.interface": ENVIRONMENT, "adc.hardware.simulated": ENVIRONMENT,
    "adc.ui.interface": ENVIRONMENT, "adc.ui.console_ui": ENVIRONMENT, "adc.ui.scripted_ui": ENVIRONMENT,
    "adc.hms.link": ENVIRONMENT, "adc.hms.udp_link": ENVIRONMENT,
    "adc.event_log": SERVICES, "adc.inventory": SERVICES, "adc.fault_manager": SERVICES,
    "adc.status_indicator": SERVICES, "adc.hms.client": SERVICES,
    "adc.auth.user_directory": BEHAVIOUR, "adc.auth.auth_manager": BEHAVIOUR,
    "adc.mode_manager": BEHAVIOUR, "adc.controllers.dispensing": BEHAVIOUR,
    "adc.controllers.refill": BEHAVIOUR, "adc.controllers.repair": BEHAVIOUR,
    "adc.app": APPLICATION,
}


def _modules() -> Dict[str, ast.Module]:
    found = {}
    for folder, _dirs, files in os.walk(os.path.join(ROOT, "adc")):
        for name in files:
            if name.endswith(".py") and name != "__init__.py":
                path = os.path.join(folder, name)
                dotted = os.path.relpath(path, ROOT)[:-3].replace(os.sep, ".")
                with open(path, encoding="utf-8") as handle:
                    found[dotted] = ast.parse(handle.read(), path)
    return found


def _imports(tree: ast.Module) -> Set[str]:
    names: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


class ArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = _modules()
        cls.imports = {name: _imports(tree) for name, tree in cls.modules.items()}

    def importers_of(self, target: str) -> List[str]:
        return sorted(m for m, imps in self.imports.items()
                      if any(i == target or i.startswith(target + ".") for i in imps))

    def test_every_module_is_classified_and_documents_what_it_hides(self):
        self.assertEqual(sorted(set(self.modules) - set(LAYER)), [],
                         "a new module must be given a layer in this test")
        for name, tree in self.modules.items():
            doc = ast.get_docstring(tree) or ""
            self.assertGreater(len(doc.split()), 8, f"{name} has no module docstring")

    def test_calls_go_down_the_layers_only(self):
        problems = []
        for name, imps in self.imports.items():
            for target in imps:
                if target in LAYER and LAYER[target] > LAYER[name]:
                    problems.append(f"{name} (layer {LAYER[name]}) imports {target} (layer {LAYER[target]})")
        self.assertEqual(problems, [])

    def test_the_database_is_known_only_to_the_storage_module(self):
        self.assertEqual(self.importers_of("sqlite3"), ["adc.storage.store"])

    def test_only_the_modules_that_persist_things_import_storage(self):
        allowed = {"adc.app", "adc.event_log", "adc.inventory", "adc.fault_manager", "adc.auth.user_directory"}
        self.assertEqual(set(self.importers_of("adc.storage")) - allowed, set())
        # controllers, the mode manager, the HMS client and the UI never touch it
        for forbidden in ("adc.controllers.dispensing", "adc.controllers.refill", "adc.controllers.repair",
                          "adc.mode_manager", "adc.hms.client", "adc.status_indicator"):
            self.assertNotIn(forbidden, self.importers_of("adc.storage"))

    def test_the_simulated_cabinet_and_the_console_are_chosen_outside_the_application(self):
        self.assertEqual(self.importers_of("adc.hardware.simulated"), [])
        self.assertEqual(self.importers_of("adc.ui.console_ui"), [])
        self.assertEqual(self.importers_of("adc.ui.scripted_ui"), [])

    def test_the_application_never_depends_on_the_simulator_or_the_entry_point(self):
        self.assertEqual(self.importers_of("sim"), [])
        self.assertEqual(self.importers_of("main"), [])

    def test_the_clock_is_the_only_source_of_time(self):
        self.assertEqual(self.importers_of("time"), ["adc.clock", "adc.messages"])   # messages only formats stamps
        for name, tree in self.modules.items():
            if name in ("adc.clock",):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                        and node.value.id == "time" and node.attr in ("time", "monotonic", "sleep"):
                    self.fail(f"{name} reads the system clock directly")

    def test_the_user_interface_is_the_only_way_out(self):
        for name, tree in self.modules.items():
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                        and node.func.id in ("print", "input"):
                    self.fail(f"{name} calls {node.func.id}() instead of going through the UI")
        for module in ("getpass", "queue", "threading", "tkinter"):
            self.assertLessEqual(set(self.importers_of(module)), {"adc.ui.console_ui"})

    def test_hardware_details_stay_in_the_hardware_package(self):
        # only the hardware package and the fault classifier know the component naming scheme
        for name, tree in self.modules.items():
            if name.startswith("adc.hardware"):
                continue
            source = ast.dump(tree)
            for word in ("pending_lock", "pending_extend", "unlock_delay"):
                self.assertNotIn(word, source, f"{name} knows a simulator detail")

    def test_wording_lives_in_the_message_catalogue(self):
        """No module other than adc.messages builds a sentence for the user."""
        for name, tree in self.modules.items():
            if name in ("adc.messages", "adc.config", "adc.ui.console_ui"):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    text = node.value
                    if len(text.split()) >= 6 and text[:1].isupper() and text.rstrip().endswith("."):
                        # sentences are allowed only inside docstrings / exception messages
                        parent_ok = False
                        for container in ast.walk(tree):
                            for field in ("body",):
                                body = getattr(container, field, None)
                                if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                                        and body[0].value is node:
                                    parent_ok = True
                        self.assertTrue(parent_ok, f"{name} contains user-facing wording: {text[:50]!r}")


if __name__ == "__main__":
    unittest.main()

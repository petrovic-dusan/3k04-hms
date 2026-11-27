"""The UDP link to the real HMS, checked against a stand-in socket on this machine,
and the reading of the HMS's own config and stock file."""
import json
import os
import shutil
import socket
import tempfile
import threading
import unittest

from adc.hms.udp_link import UdpHmsLink


def _status():
    return {"unit_id": "adc_01", "message_type": "STATUS", "additional_fields": {"status": "OK"}}


def _request(request_id="abc"):
    return {"unit_id": "adc_01", "message_type": "REQUEST",
            "additional_fields": {"request_id": request_id, "user_id": "nurse_001",
                                  "medicine": "morphine", "requested_qty": 1}}


class UdpLinkTests(unittest.TestCase):
    def setUp(self):
        self.hms = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.hms.bind(("127.0.0.1", 0))
        self.hms.settimeout(2.0)
        self.link = UdpHmsLink(("127.0.0.1", 0), self.hms.getsockname(), reply_timeout_s=0.5)
        self.addCleanup(self.link.close)
        self.addCleanup(self.hms.close)

    def test_a_one_way_message_arrives_in_the_hms_format(self):
        self.assertEqual(self.link.send(_status()), {})
        data, _sender = self.hms.recvfrom(4096)
        self.assertEqual(json.loads(data), _status())

    def test_a_request_returns_the_matching_reply(self):
        def answer():
            data, sender = self.hms.recvfrom(4096)
            request_id = json.loads(data)["additional_fields"]["request_id"]
            self.hms.sendto(json.dumps({"request_id": "stale", "approved": True}).encode(), sender)
            self.hms.sendto(json.dumps({"request_id": request_id, "approved": False}).encode(), sender)
        threading.Thread(target=answer, daemon=True).start()
        self.assertEqual(self.link.send(_request("abc")), {"request_id": "abc", "approved": False})

    def test_no_reply_means_unavailable(self):
        self.assertIsNone(self.link.send(_request()))

    def test_a_closed_hms_port_is_noticed(self):
        self.hms.close()
        results = [self.link.send(_status()) for _ in range(2)]
        self.assertIn(None, results)

    def test_a_cut_connection_sends_nothing(self):
        self.link.blocked = True
        self.assertIsNone(self.link.send(_status()))
        self.hms.settimeout(0.2)
        with self.assertRaises(socket.timeout):
            self.hms.recvfrom(4096)


class HmsSetupTests(unittest.TestCase):
    def test_a_unit_is_built_from_the_hms_files(self):
        import importlib
        import sys
        import hms_setup
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        os.makedirs(os.path.join(folder, "hms"))
        open(os.path.join(folder, "hms", "__init__.py"), "w").close()
        with open(os.path.join(folder, "hms", "config.py"), "w") as f:
            f.write('HMS_ADDRESS = ("127.0.0.1", 5000)\nAUTHORIZED_PERSONNEL = ["nurse_001"]\n'
                    'ADC_UNITS = {"adc_01": ("127.0.0.1", 5001), "adc_02": ("127.0.0.1", 5002)}\n')
        with open(os.path.join(folder, "fake_adcs.yaml"), "w") as f:
            f.write("inventory:\n  units:\n    adc_02:\n      morphine: 8\n      insulin: 30\n")
        for name in ("hms.config", "hms"):
            sys.modules.pop(name, None)
        self.addCleanup(lambda: [sys.modules.pop(n, None) for n in ("hms.config", "hms")])
        self.addCleanup(lambda: folder in sys.path and sys.path.remove(folder))
        try:
            importlib.import_module("yaml")
        except ImportError:
            self.skipTest("PyYAML is not installed")
        unit = hms_setup.load_unit("adc_02", folder)
        self.assertEqual(unit.address, ("127.0.0.1", 5002))
        self.assertEqual(unit.hms_address, ("127.0.0.1", 5000))
        self.assertEqual([(n, d, q) for n, d, q, _t in unit.drugs], [("morphine", 1, 8), ("insulin", 2, 30)])
        self.assertEqual(unit.authorized, ["nurse_001"])
        with self.assertRaises(hms_setup.HmsSetupError):
            hms_setup.load_unit("adc_09", folder)


if __name__ == "__main__":
    unittest.main()

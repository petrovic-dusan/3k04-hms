"""Settings shared with the Hospital Monitoring System (HMS), read without changing it.

The HMS lives in its own folder (``3k04-hms-main`` next to this file) and is used
as delivered.  Two of its files decide how an ADC unit must behave:

* ``hms/config.py``: ``HMS_ADDRESS`` (where the HMS listens) and ``ADC_UNITS``
  (the address each unit must send from; the HMS ignores any other sender).
* ``fake_adcs.yaml``: each unit's stock under ``inventory: units:``.  A new ADC
  database is seeded from it, one drawer per medicine in the order listed.

Only the entry points (``main.py`` and ``launch.py``) use this module; the ADC
package itself never imports anything from the HMS.
"""
from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from adc import config

DEFAULT_HMS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "3k04-hms-main")

Address = Tuple[str, int]


@dataclass
class UnitSetup:
    unit_id: str
    address: Address                     # this unit's own UDP address
    hms_address: Address                 # where the HMS listens
    drugs: List[Tuple[str, int, int, int]] = field(default_factory=list)   # (name, drawer, qty, threshold)
    authorized: List[str] = field(default_factory=list)                    # who the HMS lets dispense
    notes: List[str] = field(default_factory=list)                         # anything worth printing


class HmsSetupError(Exception):
    """The HMS folder or its configuration cannot be used."""


def hms_config(hms_dir: str = DEFAULT_HMS_DIR):
    """Import the HMS's own ``hms/config.py`` (read-only)."""
    if not os.path.isfile(os.path.join(hms_dir, "hms", "config.py")):
        raise HmsSetupError(f"no HMS found at {hms_dir} (expected hms/config.py inside it); "
                            f"use --hms-dir to point at the 3k04-hms-main folder")
    if hms_dir not in sys.path:
        sys.path.insert(0, hms_dir)
    return importlib.import_module("hms.config")


def unit_ids(hms_dir: str = DEFAULT_HMS_DIR) -> List[str]:
    return list(hms_config(hms_dir).ADC_UNITS)


def load_unit(unit_id: str, hms_dir: str = DEFAULT_HMS_DIR, yaml_path: Optional[str] = None) -> UnitSetup:
    cfg = hms_config(hms_dir)
    if unit_id not in cfg.ADC_UNITS:
        raise HmsSetupError(f"unit '{unit_id}' is not in ADC_UNITS in {hms_dir}/hms/config.py "
                            f"(known units: {', '.join(cfg.ADC_UNITS)})")
    setup = UnitSetup(unit_id, tuple(cfg.ADC_UNITS[unit_id]), tuple(cfg.HMS_ADDRESS),
                      authorized=list(getattr(cfg, "AUTHORIZED_PERSONNEL", [])))
    stock, note = _stock_from_yaml(unit_id, yaml_path or os.path.join(hms_dir, "fake_adcs.yaml"))
    if note:
        setup.notes.append(note)
    if stock:
        setup.drugs = [(name, drawer, int(qty), config.UNIT_DRUG_THRESHOLDS.get(
                            name.lower(), config.UNIT_DRUG_THRESHOLD_DEFAULT))
                       for drawer, (name, qty) in enumerate(stock.items(), start=1)]
    else:
        setup.drugs = list(config.SEED_DRUGS)
    return setup


def _stock_from_yaml(unit_id: str, path: str) -> Tuple[Dict[str, int], Optional[str]]:
    try:
        import yaml                                      # PyYAML, which the HMS needs too
    except ImportError:
        return {}, "PyYAML is not installed (pip install pyyaml), so the default drug list is used"
    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError) as exc:
        return {}, f"cannot read {path} ({exc}), so the default drug list is used"
    units = ((data.get("inventory") or {}).get("units") or {})
    stock = units.get(unit_id) or {}
    if not stock:
        return {}, f"{os.path.basename(path)} lists no stock for {unit_id}, so the default drug list is used"
    return {str(name): int(qty) for name, qty in stock.items()}, None

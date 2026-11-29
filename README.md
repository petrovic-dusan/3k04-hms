
`python main.py` starts the HMS and the three ADC units (adc_01, adc_02, adc_03), each in its own window.
`python main.py --reset` does the same with every unit starting from a fresh cabinet.
`python -m hms` runs just the HMS in the current terminal, and `python main.py adc_01` runs one unit
(start the HMS first).
On macOS or Linux, `python main.py` prints the commands to run, one per terminal.

Everything the ADC units and the HMS share is in one file, `config.py`, at the top of this folder:
- `ADC_UNITS`: the unit IDs and the address each unit sends from
- `HMS_ADDRESS`: where the HMS listens (its dashboard is at `WEB_ADDRESS`, http://127.0.0.1:8080/)
- `AUTHORIZED_PERSONNEL`: the users. The ADC gives the role from the ID: `nurse_...` and `doctor_...` dispense,
  `pharm_...` refills, `tech_...` repairs. The secret is the ID followed by `pw` (e.g. `nurse_001pw`).
- `MED_THRESHOLDS`: the drugs, one drawer each in that order. The ADC ignores these thresholds; its own
  critically-low level and starting stock are at the top of `adc/inventory.py`.

The HMS (`hms/`) reads the same file. Its log is `hms_event_log.log` in this folder.

The HMS approves every dispense before a drawer unlocks. Type `help` in an ADC window for its commands and
`sim help` for the simulated cabinet (remove/add items, close drawers, break parts, cut the HMS link,
skip time, power off). Each unit keeps its data in `<unit>.sqlite3`.

# Automated Dispensing Cabinet (ADC) — Deliverable 2

Python proof of concept of the ADC, built to the modular design plan.  There is no physical
interface: the cabinet is simulated and the user interface is a console.  Each ADC instance talks
to the course's hospital monitoring system (HMS, in `3k04-hms-main/`, used unchanged) over UDP,
or to an in-process HMS simulator for the tests and the narrated demo.  Python 3.9+; PyYAML (which
the HMS needs anyway) is used only to read the HMS's `fake_adcs.yaml`.

## Run it with the real HMS (several ADCs)

```
python launch.py               the HMS + one ADC window per unit (adc_01, adc_02, adc_03)
python launch.py --reset       the same, every unit starting from a fresh database
```

`launch.py` opens a console window per program on Windows (a Terminal window on macOS; elsewhere
it prints the commands).  By hand, in separate terminals:

```
cd 3k04-hms-main  &&  python -m hms         the HMS (dashboard at http://127.0.0.1:8080/)
python main.py --unit adc_01                 one ADC instance per unit the HMS knows
python main.py --unit adc_02
python main.py --unit adc_03
python main.py --list-units                  the unit IDs in the HMS's hms/config.py
```

* Do not run the HMS's `fake_adcs.py` at the same time: its fake units use the same ports.
* Each unit sends from the address `ADC_UNITS` gives it in `hms/config.py` (the HMS ignores any
  other sender), keeps its own database (`adc_01.sqlite3`, …), and starts with the stock that
  `fake_adcs.yaml` lists for it (`inventory: units:`), one drawer per medicine in the order listed.
* The HMS approves each **dispense**, not the login.  It approves when the unit's status is OK,
  the user is in `AUTHORIZED_PERSONNEL` (`nurse_001`, `doctor_001`) and the quantity is no more than
  the stock the unit reported.  Log in as `nurse_001/nurse001pw` to dispense; `nurse1` is refused.
* `sim hms down | up` cuts and restores the unit's own connection (a dropped connection).  Stopping
  the HMS with Ctrl+C does the same for every unit; restarting it brings them all back.

## Run it

```
python main.py                 interactive console with the HMS simulator   (type  help  and  sim help)
python main.py --reset         start from a fresh database
python main.py --demo          narrated run of the six scenarios (no typing, no waiting)
python main.py --demo hardware_fault communication_loss      only those scenarios
python -m unittest             134 tests, about 2 seconds
```

Demo users (plain text on purpose, see *Assumptions*): `nurse_001/nurse001pw`,
`doctor_001/doctor001pw` (the two IDs the real HMS authorizes), `nurse1/nurse1pw`, `nurse2/nurse2pw`,
`pharm1/pharm1pw`, `tech1/tech1pw`; `norole1` (no role) and `dual1` (two roles) exist to show the
role check.

### A first session

```
login nurse1                 (secret is asked next and is never shown)
drug morphine
qty 2                        (drawer unlocks, then extends)
sim remove 1 2               (you play the nurse: take 2 items out ...)
sim close 1                  (... and push the drawer shut)
```

Then `login tech1`, `repair log` to see the dispense in the event log.

**Cabinet commands** — `login <id>`, `drug <name>`, `qty <n>`, `logout`,
`refill unlock|extend <drawer> | list | finish`,
`repair faults | clear <id> | lock|unlock|extend <d> | calibrate <d> <count> | reboot | log [page] | finish`.

**Simulator commands** (the physical world and the HMS, `sim help` for all) —
`sim status`, `sim remove|add|close|pull`, `sim break lock|actuator|motor|sensor <drawer>`,
`sim fix …`, `sim drift <drawer> <±n>`, `sim softfault <name>`, `sim hms down|up|deny|allow`,
`sim wait <seconds>` (skips time: past the 5-minute lockout or the 120 s timeout),
`sim power off|on`, `sim restart`.

## Layout and what each module hides (Parnas)

```
adc/
  config.py            every tunable number and the seed data            (change a limit here only)
  types.py  events.py  shared vocabulary and the in-process event bus
  messages.py          all wording the user sees                         (reword / translate here only)
  clock.py             where time comes from (real, skippable, fake)
  hardware/            HardwareInterface (abstract) + SimulatedHardware  -> device protocols, delays
  ui/                  UserInterface (abstract) + ConsoleUI + ScriptedUI -> screens, input device
  hms/link.py          HmsLink (abstract)                                -> how a message gets across
  hms/udp_link.py      UdpHmsLink: JSON datagrams to the real HMS        -> sockets, ports, reply wait
  hms/client.py        message contents, offline queue, retry, heartbeat
  storage/store.py     SQLite; the only module that knows it exists
  event_log.py         record format; the log is append-only
  inventory.py         quantities, thresholds, the critically-low rule (_is_low)
  fault_manager.py     fault catalogue, detection rules, deadlines (watch), active-fault list
  status_indicator.py  when the LED and alerts are on
  auth/                access_control (role matrix), user_directory, auth_manager (lockout, timeout)
  mode_manager.py      the mode transition table
  controllers/         dispensing, refill, repair procedures
  app.py               wiring + main loop; the only module that knows all the others
sim/                   simulated HMS, testbed, control panel, scenarios (not part of the ADC)
main.py                chooses the console and the simulators
tests/                 unit, scenario and architecture tests
```

Calls go **down** the layers (controllers → services → environment); things that happen go **up**
as events on the bus, so no module imports a module above it.  `tests/test_architecture.py`
checks this from the source: only `storage/store.py` imports `sqlite3`, only `clock.py` reads the
system clock, nothing prints except through the UI, no wording outside `messages.py`, no
upward imports, nothing in `adc/` imports the simulator or `main.py`.

## If you are asked to change something on the spot

| Change | Edit |
|---|---|
| Critically low: "at or below" instead of "below"; two thresholds | `Inventory._is_low` (one line) |
| Lockout attempts / duration, session timeout, heartbeat, any deadline | `config.py` |
| Who may do what; a fourth role | `auth/access_control.py` `_MATRIX` (and `Role` in `types.py`) |
| Wording, another language | `messages.py` |
| A new fault kind or detection rule | `FaultKind` in `types.py`, rule in `fault_manager.py` |
| A different HMS message format | `hms/client.py` (message builders) |
| A different transport to the HMS | new `HmsLink` subclass (as `hms/udp_link.py`), one line in `main.py` |
| A GUI instead of the console | new `UserInterface` subclass, one line in `main.py` |
| Real hardware | new `HardwareInterface` subclass, one line in `sim/testbed.py` / `main.py` |
| New mode rule (e.g. nurses allowed in REFILL) | `mode_manager.py` transition table |
| Different drugs, drawers, users | `config.py` seed lists (new database) |

## Behaviour worth knowing

* **Modes** — NORMAL, REFILL, REPAIR, FAULT; the ten transitions are documented at the top of
  `mode_manager.py` and each is a test.  A hardware/software fault moves NORMAL → FAULT at once,
  even mid-session.  *Critically low* and *communication lost* wait until the user's session ends.
* **Dispensing needs the HMS's approval.**  After `qty`, the ADC sends a REQUEST and waits up to
  1 s; only an approval unlocks the drawer.  After the drawer closes, the new stock goes to the HMS
  as an INVENTORY message.  A refusal or no answer leaves every drawer locked.
* **HMS unavailable = offline mode = fault mode, no dispensing.**  Logins are refused, messages queue,
  the ADC retries every second, and on reconnect it flushes the queue, sends a full snapshot and
  returns to NORMAL if nothing else is wrong.  A 5-second status heartbeat is how a loss is noticed
  while idle.  Every message carries the ADC's `unit_id` so one HMS can serve many ADCs.
* **Faults** are persisted and cleared only by a repair technician.  A restart (or power cut) never
  hides one.  Detection: 1 s lock / 2 s extend deadlines, a 2 s idle sensor self-check; all far
  inside the 10 s limit.
* **Time** — everything uses an injected clock and `tick(now)`; there are no sleeps and no timer
  threads in the ADC, so the timing requirements are tested with a fake clock.

## Assumptions and simplifications (proof of concept)

* Credentials are stored and compared as plain text; the secret is masked on entry and never
  logged.  Replacing the check with salted hashes is a change to `auth/user_directory.py` only.
* Messages use the HMS's own format: `{"unit_id", "message_type", "additional_fields"}`, sent
  as JSON over UDP with no security, as instructed.  The HMS never acknowledges status or inventory
  messages, so a loss is noticed when the operating system reports the HMS port closed, or when a
  request gets no reply.  `HmsLink.send` returns the reply, or `None` when the HMS is unavailable.
* One threshold per drug; "critically low" means strictly below it (FR-INV-09).
* Deliverable 1 wording differences handled in code: FR-AUT-04 and FR-MOD-06 overlap (one denial
  message covers both); D1 assumed the ADC keeps working offline, but the D2 scope says offline means
  fault mode, so that is what is implemented.
* A drawer left open does not time the session out; closing it (or a fault) ends the transaction.

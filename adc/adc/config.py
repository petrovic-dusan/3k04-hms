"""Every tunable constant of the ADC in one place.

Changing a time limit, a count or the seed data is a change to this file only.
Each constant cites the Deliverable 1 requirement it comes from.
"""

ADC_UNIT_ID = "ADC-82"            # unit_id of the stand-alone simulator build; a unit started
                                  # with --unit uses the ID the HMS lists for it (adc_01, ...)
DB_PATH_DEFAULT = "adc_data.sqlite3"

# --- Timing limits (seconds) -------------------------------------------------
UNLOCK_DEADLINE_S = 1.0           # FR-DSP-04: drawer unlocks within 1 s
EXTEND_DEADLINE_S = 2.0           # FR-DSP-06: drawer extends within 2 s of unlocking
DISPLAY_DEADLINE_S = 1.0          # FR-DSP-07: drug name and quantity shown within 1 s
RELOCK_DEADLINE_S = 1.0           # FR-DSP-09: drawer locks within 1 s of closure
FAULT_DETECT_MAX_S = 10.0         # FR-FLT-01/02: every fault detected within 10 s
MODE_CHANGE_MAX_S = 1.0           # FR-FLT-03: fault mode within 1 s of detection
SESSION_IDLE_TIMEOUT_S = 120.0    # NFR-SEC-03
LOCKOUT_MAX_FAILURES = 3          # NFR-SEC-02
LOCKOUT_DURATION_S = 300.0        # NFR-SEC-02: 5 minutes

HMS_HEARTBEAT_PERIOD_S = 5.0      # FR-COM-08: status every 5 s while online
HMS_REPLY_TIMEOUT_S = 1.0         # a dispense request with no reply in 1 s is not approved
HMS_RETRY_PERIOD_S = 1.0          # offline: retry once a second (NFR-AVL-03: back within 30 s)
SENSOR_SELF_CHECK_PERIOD_S = 2.0  # idle sensor check, well inside FAULT_DETECT_MAX_S
TICK_PERIOD_S = 0.1               # main loop period (about 10 Hz)

EVENT_LOG_PAGE_SIZE = 20          # rows shown per page in the technician's log view

# --- Simulated cabinet behaviour (NAT-4: assumed device delays) --------------
SIM_UNLOCK_DELAY_S = 0.5
SIM_LOCK_DELAY_S = 0.3
SIM_EXTEND_DELAY_S = 1.5

# --- Seed data, loaded only when the local database is empty -----------------
# (name, drawer, recorded quantity, critically-low threshold)
SEED_DRUGS = [
    ("Morphine", 1, 20, 5),
    ("Hydromorphone", 2, 15, 5),
    ("Oxycodone", 3, 12, 4),
    ("Lorazepam", 4, 10, 3),
]

# Critically-low thresholds for drugs loaded from the HMS's fake_adcs.yaml (one
# ADC unit per entry there); a drug not listed here uses the default.
UNIT_DRUG_THRESHOLDS = {"morphine": 2, "insulin": 2, "amoxicillin": 5}
UNIT_DRUG_THRESHOLD_DEFAULT = 2

# (user id, secret, roles).  Two deliberately invalid records exercise FR-AUT-02:
# "norole1" has no role and "dual1" has two conflicting roles.  nurse_001 and
# doctor_001 are the IDs the real HMS authorizes to dispense; the other IDs are
# not on its list, so the real HMS refuses their dispense requests.
SEED_USERS = [
    ("nurse_001", "nurse001pw", ("nurse",)),
    ("doctor_001", "doctor001pw", ("nurse",)),
    ("nurse1", "nurse1pw", ("nurse",)),
    ("nurse2", "nurse2pw", ("nurse",)),
    ("pharm1", "pharm1pw", ("pharmacist",)),
    ("tech1", "tech1pw", ("repair technician",)),
    ("norole1", "norole1pw", ()),
    ("dual1", "dual1pw", ("nurse", "pharmacist")),
]

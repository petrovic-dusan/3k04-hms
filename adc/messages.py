import time

# every word the ADC shows.  Each error says what went wrong and what to do next,
# and nothing shown before login names a drug.

CAUSES = {
    "fault": "a hardware or software fault is active",
    "critically_low": "a drug is critically low",
    "offline": "communication with the monitoring system is lost",
    "mode": "the ADC is not in normal mode",
}
ACTIONS = {
    "fault": "Call a repair technician to clear the fault.",
    "critically_low": "Ask a pharmacist to refill the cabinet.",
    "offline": "Wait for communication to be restored, or contact hospital IT.",
    "mode": "Wait until the current session ends.",
}
MODE_NOTES = {
    "NORMAL": "Dispensing is available.",
    "REFILL": "Refill functions are available.",
    "REPAIR": "The repair menu is available.",
}


def unavailable(cause, **_):
    return f"Dispensing unavailable: {CAUSES[cause]}. {ACTIONS[cause]}"


def nurse_menu(user_id, drugs, **_):
    return (f"Logged in as {user_id} (nurse). Choose a drug with: drug <name>. "
            f"Available: {', '.join(drugs)}. Then enter: qty <number>. End with: logout.")


def drawer_rows(drugs):
    rows = []
    for d in drugs:
        low = "  CRITICALLY LOW" if d["low"] else ""
        rows.append(f"  drawer {d['drawer']}: {d['drug']}  quantity {d['quantity']} "
                    f"(threshold {d['threshold']}){low}")
    return "\n".join(rows)


def refill_list(user_id, flagged, **_):
    if flagged:
        body = f"Drugs that need a refill:\n{drawer_rows(flagged)}"
    else:
        body = "No drug is critically low. Any drawer can still be refilled."
    return (f"Refill mode ({user_id}).\n{body}\n"
            "Commands: refill unlock <drawer> | refill extend <drawer> | "
            "refill list | refill finish")


def refill_all(drugs, **_):
    return f"All drawers:\n{drawer_rows(drugs)}"


def refill_done(still_low, **_):
    if still_low:
        return (f"Refill ended. Still critically low: {', '.join(still_low)}. "
                "The ADC stays in fault mode until they are refilled.")
    return "Refill complete. All critically low flags are cleared."


def fault_rows(faults):
    if not faults:
        return "Active faults: none"
    rows = [f"  #{f['fault_id']} {f['kind']} ({f['component']})" for f in faults]
    return "Active faults:\n" + "\n".join(rows)


def repair_faults(faults, **_):
    return fault_rows(faults)


def repair_menu(user_id, faults, **_):
    return (f"Repair mode ({user_id}).\n{fault_rows(faults)}\n"
            "Commands: repair faults | repair clear <id> | repair lock|unlock|extend <d> | "
            "repair calibrate <d> <count> | repair reboot | repair log [page] | repair finish")


def mode_changed(old, new, causes, **_):
    if new in MODE_NOTES:
        note = MODE_NOTES[new]
    elif causes:
        note = "Dispensing is unavailable because " + "; ".join(CAUSES[c] for c in causes) + "."
    else:
        note = "Dispensing is unavailable."
    return f"ADC mode: {old} -> {new}. {note}"


def event_log_page(entries, offset, total, **_):
    if not entries:
        return "Event log: no entries on this page."
    lines = []
    for e in entries:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["ts"]))
        extra = ", ".join(f"{k}={v}" for k, v in e["details"].items())
        lines.append(f"  {stamp} #{e['seq']} {e['kind']} user={e['user_id'] or '-'} "
                     f"component={e['component'] or '-'} {extra}".rstrip())
    first, last = offset + 1, offset + len(entries)
    return f"Event log, newest first ({first}-{last} of {total}):\n" + "\n".join(lines)


MESSAGES = {
    # login and session
    "LOGIN_PROMPT":
        "ADC ready. Log in with: login <user id>. The secret is requested next and is never "
        "displayed.",
    "LOGIN_REQUIRED": "Please log in first with: login <user id>.",
    "SESSION_BUSY": "A session is already open. End it with 'logout' before logging in again.",
    "SESSION_ENDED": "Session ended. Log in again to continue.",
    "SESSION_TIMEOUT": "Session ended after 120 seconds without input. Log in again to continue.",
    "AUTH_DENIED_CREDENTIALS":
        "Access denied: the user ID or secret was not recognised. Re-enter your credentials; "
        "{remaining} attempt(s) remain before this ID is locked for 5 minutes.",
    "AUTH_DENIED_LOCKED_OUT":
        "Access denied: this ID is locked for {minutes} more minute(s) after 3 failed "
        "attempts. Wait for the lock to expire, or ask hospital IT for help.",
    "AUTH_DENIED_NO_ROLE":
        "Access denied: the ADC cannot tell this ID's role (its ID must start with nurse, "
        "doctor, pharm or tech). Contact hospital IT to correct your record.",
    "AUTH_DENIED_FAULT_ACTIVE":
        "Access denied: the ADC has an active hardware or software fault, so dispensing and "
        "refill are unavailable. Call a repair technician to clear the fault.",
    "AUTH_DENIED_HMS":
        "Access denied: the monitoring system did not respond. Try again in a moment, or "
        "contact hospital IT if this continues.",
    "PERMISSION_DENIED":
        "Not permitted: the {role} role cannot use this command. Log in with an account that "
        "has the right role.",
    "NOT_AVAILABLE_IN_MODE":
        "Unavailable: {function} cannot be used while the ADC is in {mode} mode. Wait until "
        "the current session ends.",
    "DRAWER_STILL_OPEN": "Drawer {drawer} is still open. Close it before ending the session.",
    "BAD_DRAWER": "There is no drawer '{drawer}'. Choose a drawer from 1 to {last}.",
    # dispensing
    "NURSE_MENU": nurse_menu,
    "DISPENSE_UNAVAILABLE": unavailable,
    "DRUG_UNKNOWN": "Unknown drug '{name}'. Choose one of: {drugs}.",
    "DRUG_SELECTED":
        "Selected {drug}. Enter the quantity with: qty <number> ({available} recorded).",
    "NO_DRUG_SELECTED": "No drug is selected. Choose one first with: drug <name>.",
    "QTY_INVALID":
        "Quantity '{value}' is not valid. Enter a whole number greater than zero, for "
        "example: qty 2.",
    "QTY_INSUFFICIENT":
        "Insufficient quantity: {quantity} x {drug} requested but only {available} recorded. "
        "Enter {available} or fewer.",
    "HMS_DENIED":
        "Not approved: the monitoring system refused {quantity} x {drug}. Nothing was "
        "dispensed. Ask the pharmacy to check the order, or log out.",
    "HMS_NO_REPLY":
        "Not approved: the monitoring system did not respond, so nothing was dispensed. Try "
        "again in a moment, or contact hospital IT if this continues.",
    "QTY_ACCEPTED": "Approved: {quantity} x {drug}. Unlocking drawer {drawer}.",
    "DISPENSE_PROMPT":
        "Drawer {drawer} is open. Remove exactly {quantity} x {drug}, then close the drawer.",
    "QTY_INCORRECT":
        "Incorrect quantity: {removed} removed but {quantity} requested. Drawer {drawer} is "
        "opening again; adjust the contents to remove exactly {quantity}, then close it.",
    "DISPENSE_DONE": "Dispensed {quantity} x {drug}. Drawer {drawer} is locked. Session ended.",
    "DISPENSE_BUSY": "A dispense is already in progress. Close drawer {drawer} to continue.",
    # refill
    "REFILL_UNAVAILABLE":
        "Refill unavailable: a hardware or software fault is active. A repair technician must"
        " clear it before a refill can start.",
    "REFILL_LIST": refill_list,
    "REFILL_ALL": refill_all,
    "REFILL_UNLOCKED":
        "Drawer {drawer} ({drug}) is unlocking; every other drawer stays locked. Open it "
        "with: refill extend {drawer}.",
    "REFILL_UNLOCK_FIRST":
        "Drawer {drawer} is not unlocked. Unlock it first with: refill unlock {drawer}.",
    "REFILL_CLOSE_FIRST": "Drawer {drawer} is still open. Close it before choosing another drawer.",
    "REFILL_DRAWER_OPEN":
        "Drawer {drawer} is open. Add {drug}, then close the drawer; it locks and the count "
        "updates automatically.",
    "REFILL_UPDATED": "Drawer {drawer} locked. {drug} count is now {quantity}.",
    "REFILL_DONE": refill_done,
    "REFILL_USAGE":
        "Unknown refill command '{command}'. Use: unlock <drawer>, extend <drawer>, list, "
        "finish.",
    # repair
    "REPAIR_MENU": repair_menu,
    "REPAIR_FAULTS": repair_faults,
    "REPAIR_FAULT_CLEARED":
        "Fault #{fault_id} ({kind}, {component}) cleared and logged under {user_id}. "
        "{remaining} fault(s) remain active.",
    "REPAIR_NO_SUCH_FAULT":
        "There is no active fault #{fault_id}. List the active faults with: repair faults.",
    "REPAIR_DRAWER_ACTION": "Drawer {drawer}: {action} command sent.",
    "REPAIR_UNLOCK_FIRST":
        "Drawer {drawer} is locked. Unlock it first with: repair unlock {drawer}.",
    "REPAIR_CALIBRATED":
        "Drawer {drawer} sensor calibrated: reading {reading} matches the reference "
        "{reference}.",
    "REPAIR_CALIBRATION_FAILED":
        "Calibration failed on drawer {drawer}: reading {reading} does not match the "
        "reference {reference}. The sensor is reported as faulty; replace it, then clear the "
        "fault.",
    "REPAIR_REBOOTING": "Rebooting the ADC. The action is logged; faults and records are kept.",
    "REPAIR_BAD_ARGS": "Usage: {usage}",
    "REPAIR_USAGE":
        "Unknown repair command '{command}'. Type 'repair faults' to see the menu commands.",
    "REPAIR_FINISHED":
        "Repair finished. Every drawer is locked and the cabinet state is sent to the "
        "monitoring system.",
    "EVENT_LOG_PAGE": event_log_page,
    # status and alerts
    "MODE_CHANGED": mode_changed,
    "ALERT_FAULT":
        "FAULT: {component} ({fault_kind}). The ADC is in fault mode and dispensing is "
        "unavailable. Call a repair technician to clear the fault.",
    "ALERT_CRITICALLY_LOW":
        "Inventory is critically low and dispensing is unavailable. Ask a pharmacist to "
        "refill the cabinet.",
    "ALERT_COMM_LOST":
        "Communication with the monitoring system is lost and dispensing is unavailable. Wait"
        " for communication to be restored, or contact hospital IT.",
    "NOTICE_COMM_LOST": "*** COMMUNICATION WITH THE MONITORING SYSTEM IS LOST ***",
    "COMM_RESTORED": "Communication with the monitoring system is restored.",
}


def text(key, **params):
    template = MESSAGES[key]
    return template(**params) if callable(template) else template.format(**params)

"""Message catalogue: every word the ADC shows lives here (and nowhere else).

* Every error states its cause and the next action (NFR-USA-05).
* Nothing shown before login names a drug or a patient (NFR-SEC-01).
* Changing wording, or translating it, is a change to this file only.

``text(key, **params)`` returns the wording for a message key.  A missing key
returns a visible marker instead of raising, so the screen never crashes; the
tests fail if any marker ever appears.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, List, Union

# --- helpers for the few messages that render lists --------------------------

_CAUSES = {
    "fault": "a hardware or software fault is active",
    "critically_low": "a drug is critically low",
    "offline": "communication with the monitoring system is lost",
    "mode": "the ADC is not in normal mode",
}
_ACTIONS = {
    "fault": "Call a repair technician to clear the fault.",
    "critically_low": "Ask a pharmacist to refill the cabinet.",
    "offline": "Wait for communication to be restored, or contact hospital IT.",
    "mode": "Wait until the current session ends.",
}


def _unavailable(cause: str = "fault", **_: object) -> str:
    return (f"Dispensing unavailable: {_CAUSES.get(cause, _CAUSES['fault'])}. "
            f"{_ACTIONS.get(cause, _ACTIONS['fault'])}")


def _nurse_menu(user_id: str, drugs: List[str], note: str = "", **_: object) -> str:
    base = (f"Logged in as {user_id} (nurse). Choose a drug with: drug <name>. "
            f"Available: {', '.join(drugs)}. Then enter: qty <number>. End with: logout.")
    return f"{base}\n{note}" if note else base


def _refill_list(user_id: str, flagged: List[dict], **_: object) -> str:
    if flagged:
        rows = "\n".join(
            f"  drawer {f['drawer']}: {f['drug']}  quantity {f['quantity']} "
            f"(threshold {f['threshold']})" for f in flagged)
        body = f"Drugs that need a refill:\n{rows}"
    else:
        body = "No drug is critically low. Any drawer can still be refilled."
    return (f"Refill mode ({user_id}).\n{body}\n"
            "Commands: refill unlock <drawer> | refill extend <drawer> | "
            "refill list | refill finish")


def _refill_all(drugs: List[dict], **_: object) -> str:
    rows = "\n".join(
        f"  drawer {d['drawer']}: {d['drug']}  quantity {d['quantity']} "
        f"(threshold {d['threshold']}){'  CRITICALLY LOW' if d['low'] else ''}"
        for d in drugs)
    return f"All drawers:\n{rows}"


def _faults_text(faults: List[dict]) -> str:
    if not faults:
        return "Active faults: none"
    rows = "\n".join(f"  #{f['fault_id']} {f['kind']} ({f['component']})" for f in faults)
    return f"Active faults:\n{rows}"


def _repair_menu(user_id: str, faults: List[dict], **_: object) -> str:
    return (f"Repair mode ({user_id}).\n{_faults_text(faults)}\n"
            "Commands: repair faults | repair clear <id> | repair lock <d> | "
            "repair unlock <d> | repair extend <d> | repair calibrate <d> <count> | "
            "repair reboot | repair log [page] | repair finish")


def _repair_faults(faults: List[dict], **_: object) -> str:
    return _faults_text(faults)


def _refill_done(still_low: List[str], **_: object) -> str:
    if still_low:
        return ("Refill ended. Still critically low: "
                f"{', '.join(still_low)}. The ADC stays in fault mode until they are refilled.")
    return "Refill complete. All critically low flags are cleared."


_FUNCTIONS = {            # names of the protected functions, keyed by the controllers' function_name
    "dispensing": "dispensing",
    "refill": "refilling",
    "repair": "the repair menu",
}


def _permission_denied(role: str, function: str, **_: object) -> str:
    return (f"Not permitted: the {role} role cannot use {_FUNCTIONS.get(function, function)}. "
            "Log in with an account that has the right role.")


def _not_available(function: str, mode: str, **_: object) -> str:
    name = _FUNCTIONS.get(function, function)
    return f"Unavailable: {name} cannot be used while the ADC is in {mode} mode. {_ACTIONS['mode']}"


def _mode_changed(old: str, new: str, causes: List[str] = (), **_: object) -> str:
    phrases = [_CAUSES.get(c, c) for c in causes]
    notes = {
        "NORMAL": "Dispensing is available.",
        "REFILL": "Refill functions are available.",
        "REPAIR": "The repair menu is available.",
        "FAULT": "Dispensing is unavailable" + (f" because {'; '.join(phrases)}." if phrases else "."),
    }
    return f"ADC mode: {old} -> {new}. {notes.get(new, '')}".strip()


def _event_log_page(entries: List[dict], offset: int, total: int, **_: object) -> str:
    if not entries:
        return "Event log: no entries on this page."
    lines = []
    for e in entries:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["ts"]))
        extra = ", ".join(f"{k}={v}" for k, v in e["details"].items())
        who = e["user_id"] or "-"
        comp = e["component"] or "-"
        lines.append(f"  {stamp} #{e['seq']} {e['kind']} user={who} component={comp} {extra}".rstrip())
    last = offset + len(entries)
    return (f"Event log, newest first ({offset + 1}-{last} of {total}):\n" + "\n".join(lines))


Template = Union[str, Callable[..., str]]

_TEMPLATES: Dict[str, Template] = {
    # login and session
    "LOGIN_PROMPT": "ADC ready. Log in with: login <user id>. The secret is requested next and is never displayed.",
    "LOGIN_REQUIRED": "Please log in first with: login <user id>.",
    "SESSION_BUSY": "A session is already open. End it with 'logout' before logging in again.",
    "SESSION_ENDED": "Session ended. Log in again to continue.",
    "SESSION_TIMEOUT": "Session ended after 120 seconds without input. Log in again to continue.",
    "AUTH_DENIED_UNKNOWN_USER": ("Access denied: the user ID or secret was not recognised. Re-enter your "
                                 "credentials; {remaining} attempt(s) remain before this ID is locked for 5 minutes."),
    "AUTH_DENIED_BAD_CREDENTIALS": ("Access denied: the user ID or secret was not recognised. Re-enter your "
                                    "credentials; {remaining} attempt(s) remain before this ID is locked for 5 minutes."),
    "AUTH_DENIED_LOCKED_OUT": ("Access denied: this ID is locked for {minutes} more minute(s) after 3 failed "
                               "attempts. Wait for the lock to expire, or ask hospital IT for help."),
    "AUTH_DENIED_ROLE_INVALID": ("Access denied: your account does not have exactly one valid role. "
                                 "Contact hospital IT to correct your record."),
    "AUTH_DENIED_FAULT_ACTIVE": ("Access denied: the ADC has an active hardware or software fault, so dispensing "
                                 "and refill are unavailable to nurses and pharmacists. "
                                 "Call a repair technician to clear the fault."),
    "AUTH_DENIED_HMS_TIMEOUT": ("Access denied: the monitoring system did not respond. Try again in a moment, "
                                "or contact hospital IT if this continues."),
    "PERMISSION_DENIED": _permission_denied,
    "NOT_AVAILABLE_IN_MODE": _not_available,
    "DRAWER_STILL_OPEN": "Drawer {drawer} is still open. Close it before ending the session.",
    "UNKNOWN_COMMAND": "Unknown command. Type 'help' for the list of commands.",
    # dispensing
    "NURSE_MENU": _nurse_menu,
    "DISPENSE_UNAVAILABLE": _unavailable,
    "DRUG_UNKNOWN": "Unknown drug '{name}'. Choose one of: {drugs}.",
    "DRUG_SELECTED": "Selected {drug}. Enter the quantity with: qty <number> ({available} recorded).",
    "QTY_INVALID": "Quantity '{value}' is not valid. Enter a whole number greater than zero, for example: qty 2.",
    "QTY_INSUFFICIENT": ("Insufficient quantity: {quantity} x {drug} requested but only {available} recorded. "
                         "Enter {available} or fewer."),
    "DISPENSE_HMS_DENIED": ("Not approved: the monitoring system refused {quantity} x {drug} for user {user}. "
                            "Nothing was dispensed. Ask the pharmacy to check the order, or log out."),
    "DISPENSE_HMS_NO_REPLY": ("Not approved: the monitoring system did not respond, so nothing was dispensed. "
                              "Try again in a moment, or contact hospital IT if this continues."),
    "QTY_ACCEPTED": "Request accepted: {quantity} x {drug}. Unlocking drawer {drawer}.",
    "DISPENSE_PROMPT": "Drawer {drawer} is open. Remove exactly {quantity} x {drug}, then close the drawer.",
    "QTY_INCORRECT": ("Incorrect quantity: {removed} removed but {quantity} requested. Drawer {drawer} is "
                      "opening again; adjust the contents to remove exactly {quantity}, then close it."),
    "DISPENSE_DONE": "Dispensed {quantity} x {drug}. Drawer {drawer} is locked. Session ended.",
    "NO_DRUG_SELECTED": "No drug is selected. Choose one first with: drug <name>.",
    "DISPENSE_BUSY": "A dispense is already in progress. Close drawer {drawer} to continue.",
    # refill
    "REFILL_UNAVAILABLE": ("Refill unavailable: a hardware or software fault is active. "
                           "A repair technician must clear it before a refill can start."),
    "REFILL_LIST": _refill_list,
    "REFILL_ALL": _refill_all,
    "REFILL_UNLOCKED": ("Drawer {drawer} ({drug}) is unlocking; every other drawer stays locked. "
                        "Open it with: refill extend {drawer}."),
    "REFILL_UNLOCK_FIRST": "Drawer {drawer} is not unlocked. Unlock it first with: refill unlock {drawer}.",
    "REFILL_CLOSE_FIRST": "Drawer {drawer} is still open. Close it before choosing another drawer.",
    "REFILL_DRAWER_OPEN": ("Drawer {drawer} is open. Add {drug}, then close the drawer; it locks and the "
                           "count updates automatically."),
    "REFILL_UPDATED": "Drawer {drawer} locked. {drug} count is now {quantity}.",
    "REFILL_DONE": _refill_done,
    "REFILL_BAD_DRAWER": "There is no drawer {drawer}. Choose a drawer from 1 to {last}.",
    "REFILL_USAGE": "Unknown refill command '{command}'. Use: unlock <drawer>, extend <drawer>, list, finish.",
    # repair
    "REPAIR_MENU": _repair_menu,
    "REPAIR_FAULTS": _repair_faults,
    "REPAIR_FAULT_CLEARED": ("Fault #{fault_id} ({kind}, {component}) cleared and logged under {user_id}. "
                             "{remaining} fault(s) remain active."),
    "REPAIR_NO_SUCH_FAULT": "There is no active fault #{fault_id}. List the active faults with: repair faults.",
    "REPAIR_DRAWER_ACTION": "Drawer {drawer}: {action} command sent.",
    "REPAIR_CALIBRATED": "Drawer {drawer} sensor calibrated: reading {reading} matches the reference {reference}.",
    "REPAIR_CALIBRATION_FAILED": ("Calibration failed on drawer {drawer}: reading {reading} does not match the "
                                  "reference {reference}. The sensor is reported as faulty; replace it, then "
                                  "clear the fault."),
    "REPAIR_REBOOTING": "Rebooting the ADC. The action is logged; faults and records are kept.",
    "REPAIR_USAGE": "Unknown repair command '{command}'. Type 'repair faults' to see the menu commands.",
    "REPAIR_BAD_DRAWER": "There is no drawer '{drawer}'. Choose a drawer from 1 to {last}.",
    "REPAIR_UNLOCK_FIRST": "Drawer {drawer} is locked. Unlock it first with: repair unlock {drawer}.",
    "REPAIR_BAD_ARGS": "Usage: {usage}",
    "REPAIR_FINISHED": "Repair session finished. Every drawer is being locked and the cabinet state is sent to the monitoring system.",
    "EVENT_LOG_PAGE": _event_log_page,
    # status and alerts
    "MODE_CHANGED": _mode_changed,
    "ALERT_FAULT": ("FAULT: {component} ({fault_kind}). The ADC is in fault mode and dispensing is "
                    "unavailable. Call a repair technician to clear the fault."),
    "ALERT_CRITICALLY_LOW": ("Inventory is critically low and dispensing is unavailable. "
                             "Ask a pharmacist to refill the cabinet."),
    "ALERT_COMM_LOST": ("Communication with the monitoring system is lost and dispensing is unavailable. "
                        "Wait for communication to be restored, or contact hospital IT."),
    "NOTICE_COMM_LOST": "*** COMMUNICATION WITH THE MONITORING SYSTEM IS LOST ***",
    "COMM_RESTORED": "Communication with the monitoring system is restored.",
}


def text(key: str, **params: object) -> str:
    """Return the wording for ``key`` filled in with ``params``."""
    template = _TEMPLATES.get(key)
    if template is None:
        return f"[missing message {key}]"
    try:
        return template(**params) if callable(template) else template.format(**params)
    except (KeyError, TypeError) as exc:
        return f"[message {key} has a bad parameter: {exc}]"


def has_key(key: str) -> bool:
    return key in _TEMPLATES

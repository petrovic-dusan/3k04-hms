"""Authentication & Access Control (policy layer).

Secret hidden here: the credential-check order, the lockout policy and the
session-timeout policy.  The role-to-permission matrix is in ``access_control``.

``login`` checks, in this order (each denial is logged with a timestamp):
  1. the ID is not locked out                              (NFR-SEC-02)
  2. the ID is on the local list - an unknown ID is denied
     immediately, with no request to the HMS               (FR-AUT-03, US-AUT-09)
  3. the secret matches
  4. the record holds exactly one valid role               (FR-AUT-02)
  5. no hardware/software fault for a nurse or pharmacist  (FR-AUT-04)
  6. the HMS is reachable: a status message is sent and
     must not be refused                                   (FR-AUT-09/10/11)
The HMS does not approve logins.  It approves each dispense instead, before
the drawer is unlocked (see DispensingController and HmsClient).
Only one session exists at a time.  A session ends on ``logout`` or after 120 s
without input (NFR-SEC-03).
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from adc import config
from adc.auth.user_directory import UserDirectory
from adc.clock import Clock
from adc.event_log import EventLog
from adc.events import Event, EventBus, EventType
from adc.fault_manager import FaultManager
from adc.hms.client import HmsClient
from adc.types import AuthResult, InvalidState, Role, Session

# denials that count towards the lockout (wrong credentials, not infrastructure problems)
_COUNTED = {AuthResult.DENIED_UNKNOWN_USER, AuthResult.DENIED_BAD_CREDENTIALS}


class AuthManager:
    def __init__(self, directory: UserDirectory, hms: HmsClient, faults: FaultManager,
                 event_log: EventLog, bus: EventBus, clock: Clock) -> None:
        self._directory = directory
        self._hms = hms
        self._faults = faults
        self._log = event_log
        self._bus = bus
        self._clock = clock
        self._session: Optional[Session] = None
        self._failures: Dict[str, int] = {}
        self._locked_until: Dict[str, float] = {}
        self._counter = 0

    # --- login ----------------------------------------------------------------------------

    def login(self, user_id: str, secret: str) -> Tuple[AuthResult, Optional[Session]]:
        if self._session is not None:
            raise InvalidState("a session is already open")
        result = self._decide(user_id, secret)
        if result is not AuthResult.GRANTED:
            self._deny(user_id, result)
            return result, None
        record = self._directory.lookup(user_id)
        role = self._directory.role_of(record)            # validated in _decide
        self._failures.pop(user_id, None)
        self._counter += 1
        now = self._clock.monotonic()
        self._session = Session(f"S{self._counter}", user_id, role, self._clock.now(), now)
        self._log.user_action(user_id, "login", role=role.value)
        self._bus.publish(Event(EventType.SESSION_STARTED, {"session": self._session}))
        return AuthResult.GRANTED, self._session

    def _decide(self, user_id: str, secret: str) -> AuthResult:
        now = self._clock.monotonic()
        locked_until = self._locked_until.get(user_id)
        if locked_until is not None:
            if now < locked_until:
                return AuthResult.DENIED_LOCKED_OUT
            del self._locked_until[user_id]               # lock expired
            self._failures.pop(user_id, None)
        record = self._directory.lookup(user_id)
        if record is None:
            return AuthResult.DENIED_UNKNOWN_USER
        if not self._directory.check_secret(record, secret):
            return AuthResult.DENIED_BAD_CREDENTIALS
        role = self._directory.role_of(record)
        if role is None:
            return AuthResult.DENIED_ROLE_INVALID
        if role in (Role.NURSE, Role.PHARMACIST) and self._faults.has_active():
            return AuthResult.DENIED_FAULT_ACTIVE
        if not self._hms.probe():
            return AuthResult.DENIED_HMS_TIMEOUT
        return AuthResult.GRANTED

    def _deny(self, user_id: str, result: AuthResult) -> None:
        self._log.auth_failed(user_id, result.value)
        if result in _COUNTED:
            count = self._failures.get(user_id, 0) + 1
            self._failures[user_id] = count
            if count >= config.LOCKOUT_MAX_FAILURES:
                self._locked_until[user_id] = self._clock.monotonic() + config.LOCKOUT_DURATION_S
                self._failures[user_id] = 0

    def attempts_remaining(self, user_id: str) -> int:
        return max(0, config.LOCKOUT_MAX_FAILURES - self._failures.get(user_id, 0))

    def lock_minutes_left(self, user_id: str) -> int:
        until = self._locked_until.get(user_id)
        if until is None:
            return 0
        return max(1, int((until - self._clock.monotonic() + 59) // 60))

    # --- session ---------------------------------------------------------------------------------

    def current_session(self) -> Optional[Session]:
        return self._session

    def touch(self, session: Session) -> None:
        """Any user input resets the idle timer."""
        if self._session is not None and session.session_id == self._session.session_id:
            session.last_input_at = self._clock.monotonic()

    def logout(self, session: Session, reason: str = "user") -> None:
        if self._session is None or session.session_id != self._session.session_id:
            return
        self._session = None
        self._log.user_action(session.user_id, "logout", reason=reason)
        self._bus.publish(Event(EventType.SESSION_ENDED, {"session": session, "reason": reason}))

    def tick(self, now: float) -> None:
        """End the session after 120 s without input (NFR-SEC-03)."""
        session = self._session
        if session is not None and now - session.last_input_at >= config.SESSION_IDLE_TIMEOUT_S:
            self.logout(session, reason="timeout")

    # --- permission re-check -----------------------------------------------------------------------
    # Protected actions call access_control.require_permission(session, ...) themselves.

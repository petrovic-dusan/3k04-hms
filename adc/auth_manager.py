from adc.adc_types import Role, Session

IDLE_TIMEOUT = 120.0    # a session ends after this long without input
MAX_FAILURES = 3        # wrong logins before the ID is locked
LOCKOUT = 300.0         # how long it stays locked

# the HMS only needs to know the user (AUTHORIZED_PERSONNEL); the ADC gives the role
ROLE_BY_PREFIX = {"nurse": Role.NURSE, "doctor": Role.NURSE,
                  "pharm": Role.PHARMACIST, "tech": Role.TECHNICIAN}


def role_of(user_id):
    return ROLE_BY_PREFIX.get(user_id.split("_")[0].lower())


def secret_of(user_id):
    # proof of concept: every user's secret is their ID followed by "pw"
    return f"{user_id}pw"


def require(session, role):
    # checked at every protected action, not only at login
    if session.role != role:
        raise PermissionError(role)


class AuthManager:
    # the login checks, the lockout and the idle timeout
    def __init__(self, personnel, hms, faults, log, clock, notify):
        self.personnel = set(personnel)
        self.hms = hms
        self.faults = faults
        self.log = log
        self.clock = clock
        self.notify = notify
        self.session = None
        self.failures = {}
        self.locked_until = {}

    def login(self, user_id, secret):
        # returns None when granted, otherwise the message key of the denial
        denial = self.check(user_id, secret)
        if denial is not None:
            self.log.record("auth_failed", user_id=user_id, reason=denial)
            if denial == "AUTH_DENIED_CREDENTIALS":
                self.failures[user_id] = self.failures.get(user_id, 0) + 1
                if self.failures[user_id] >= MAX_FAILURES:
                    self.locked_until[user_id] = self.clock.monotonic() + LOCKOUT
                    self.failures[user_id] = 0
                    denial = "AUTH_DENIED_LOCKED_OUT"
            return denial
        self.failures.pop(user_id, None)
        self.session = Session(user_id, role_of(user_id), self.clock.monotonic())
        self.log.record("login", user_id=user_id, role=self.session.role.value)
        self.notify("session_started", session=self.session)
        return None

    def check(self, user_id, secret):
        until = self.locked_until.get(user_id)
        if until is not None:
            if self.clock.monotonic() < until:
                return "AUTH_DENIED_LOCKED_OUT"
            del self.locked_until[user_id]
        if user_id not in self.personnel or secret != secret_of(user_id):
            return "AUTH_DENIED_CREDENTIALS"
        role = role_of(user_id)
        if role is None:
            return "AUTH_DENIED_NO_ROLE"
        if role in (Role.NURSE, Role.PHARMACIST) and self.faults.has_active():
            return "AUTH_DENIED_FAULT_ACTIVE"
        if not self.hms.probe():
            return "AUTH_DENIED_HMS"
        return None

    def attempts_left(self, user_id):
        return MAX_FAILURES - self.failures.get(user_id, 0)

    def minutes_locked(self, user_id):
        until = self.locked_until.get(user_id, 0)
        return max(1, int((until - self.clock.monotonic() + 59) // 60))

    def touch(self):
        if self.session is not None:
            self.session.last_input = self.clock.monotonic()

    def logout(self, reason):
        session, self.session = self.session, None
        if session is not None:
            self.log.record("logout", user_id=session.user_id, reason=reason)
            self.notify("session_ended", session=session, reason=reason)

    def tick(self):
        if self.session is None:
            return
        if self.clock.monotonic() - self.session.last_input >= IDLE_TIMEOUT:
            self.logout("timeout")

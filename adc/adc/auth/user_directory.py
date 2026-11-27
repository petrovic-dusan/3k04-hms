"""Local authorized-user list.

Secret hidden here: how credentials are stored and checked.  For this proof of
concept the check is a plain comparison against the seed table.  Replacing it
with salted hashes is a change to ``check_secret`` only.
"""
from __future__ import annotations

import hmac
from typing import Optional

from adc.storage.store import Storage
from adc.types import Role, UserRecord


class UserDirectory:
    def __init__(self, storage: Storage) -> None:
        self._users = {u.user_id: u for u in storage.load_users()}

    def lookup(self, user_id: str) -> Optional[UserRecord]:
        return self._users.get(user_id)

    @staticmethod
    def check_secret(record: UserRecord, secret: str) -> bool:
        return hmac.compare_digest(record.secret.encode(), secret.encode())

    @staticmethod
    def role_of(record: UserRecord) -> Optional[Role]:
        """The one valid role, or None when the record has none or several (FR-AUT-02)."""
        roles = [Role.parse(r) for r in record.roles]
        valid = [r for r in roles if r is not None]
        if len(record.roles) != 1 or len(valid) != 1:
            return None
        return valid[0]

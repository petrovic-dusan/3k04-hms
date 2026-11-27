"""Role-to-permission matrix.  A pure function of the role: changing who may do
what, or adding a fourth role, is a change to this file only.  Checked at every
protected action, not only at login (D1 decision)."""
from __future__ import annotations

from typing import Dict, FrozenSet

from adc.types import PermissionDenied, Permission, Role, Session

_MATRIX: Dict[Role, FrozenSet[Permission]] = {
    Role.NURSE: frozenset({Permission.SELECT_DRUG}),
    Role.PHARMACIST: frozenset({Permission.REFILL}),
    Role.REPAIR_TECH: frozenset({Permission.REPAIR_MENU, Permission.CLEAR_FAULT,
                                 Permission.VIEW_EVENT_LOG}),
}


def permissions_for(role: Role) -> FrozenSet[Permission]:
    return _MATRIX.get(role, frozenset())


def has_permission(session: Session, permission: Permission) -> bool:
    return permission in permissions_for(session.role)


def require_permission(session: Session, permission: Permission) -> None:
    """Raise PermissionDenied unless the session's role holds ``permission``."""
    if not has_permission(session, permission):
        raise PermissionDenied(
            f"{session.role.value} may not use '{permission.value}'")

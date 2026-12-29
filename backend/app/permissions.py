from enum import StrEnum


class Role(StrEnum):
    EXECUTIVE = "executive"
    MANAGER = "manager"
    ADMIN = "admin"


class Permission(StrEnum):
    VIEW_BIDS = "view_bids"
    WORK_BIDS = "work_bids"  # upload, edit, shortlist, prepare, record submission
    DECIDE_BIDS = "decide_bids"  # approve, reject, send back, approve rates
    VIEW_COSTS = "view_costs"  # cost, margin, floor, ceiling
    MANAGE_SETTINGS = "manage_settings"  # users, company, sources


# Admin alone cannot approve bids or see costs. Someone who does both holds both roles.
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.EXECUTIVE: frozenset({Permission.VIEW_BIDS, Permission.WORK_BIDS}),
    Role.MANAGER: frozenset(
        {Permission.VIEW_BIDS, Permission.WORK_BIDS, Permission.DECIDE_BIDS, Permission.VIEW_COSTS}
    ),
    Role.ADMIN: frozenset({Permission.VIEW_BIDS, Permission.MANAGE_SETTINGS}),
}


def permissions_for(roles: list[str]) -> frozenset[Permission]:
    return frozenset().union(*(ROLE_PERMISSIONS[Role(r)] for r in roles))

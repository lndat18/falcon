"""Re-export gán nhóm email; logic nằm ở `falcon.backend.shipments.parties`."""

from falcon.backend.shipments.parties import (
    DEFAULT_PARTIES_PATH,
    Channel,
    Direction,
    EmailGroup,
    GroupStatus,
    PartyDirectory,
    group_email,
    load_party_directory,
)

__all__ = [
    "DEFAULT_PARTIES_PATH",
    "Channel",
    "Direction",
    "EmailGroup",
    "GroupStatus",
    "PartyDirectory",
    "group_email",
    "load_party_directory",
]

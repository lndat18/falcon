"""Đọc dữ liệu shipment đã lưu; frontend và các bước sau (AI, agent) dùng chung."""

from falcon.backend.shipments.models import (
    AttachmentInfo,
    EmailView,
    ShipmentDetail,
    ShipmentSummary,
    StoredAttachment,
    SyncStatus,
    UnassignedList,
    UnassignedSummary,
)
from falcon.backend.shipments.parties import (
    Channel,
    Direction,
    EmailGroup,
    GroupStatus,
    PartyDirectory,
    group_email,
    load_party_directory,
)
from falcon.backend.shipments.repository import ShipmentRepository
from falcon.backend.shipments.threads import (
    EmailThread,
    format_thread_report,
    group_threads,
)

__all__ = [
    "AttachmentInfo",
    "Channel",
    "Direction",
    "EmailGroup",
    "EmailThread",
    "EmailView",
    "GroupStatus",
    "PartyDirectory",
    "ShipmentDetail",
    "ShipmentRepository",
    "ShipmentSummary",
    "StoredAttachment",
    "SyncStatus",
    "UnassignedList",
    "UnassignedSummary",
    "format_thread_report",
    "group_email",
    "group_threads",
    "load_party_directory",
]

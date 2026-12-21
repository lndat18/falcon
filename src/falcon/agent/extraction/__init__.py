"""Trích xuất thông tin lô hàng (agent, shipper, consignee, shipment detail) từ email.

Hiện có phần chuẩn bị: schema đầu ra (`models`) và dựng input sạch cho agent (`thread_builder`).
Phần gọi LLM chưa làm.
"""

from falcon.agent.extraction.models import (
    ExtractedShipment,
    LoadDetail,
    Package,
    Party,
    Source,
)
from falcon.agent.extraction.thread_builder import (
    CleanEmail,
    ExtractionInput,
    build_extraction_input,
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
from falcon.backend.shipments.threads import (
    EmailThread,
    format_thread_report,
    group_threads,
)

__all__ = [
    "Channel",
    "CleanEmail",
    "Direction",
    "EmailGroup",
    "GroupStatus",
    "EmailThread",
    "ExtractedShipment",
    "ExtractionInput",
    "LoadDetail",
    "Package",
    "Party",
    "PartyDirectory",
    "Source",
    "build_extraction_input",
    "group_email",
    "format_thread_report",
    "group_threads",
    "load_party_directory",
]

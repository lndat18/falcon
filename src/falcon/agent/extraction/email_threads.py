"""Re-export ghép thread email; logic nằm ở `falcon.backend.shipments.threads`."""

from falcon.backend.shipments.threads import (
    EmailThread,
    format_thread_report,
    group_threads,
)

__all__ = ["EmailThread", "format_thread_report", "group_threads"]

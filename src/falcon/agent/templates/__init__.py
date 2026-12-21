"""Mẫu email gửi đi của agent (nội dung cố định, chỉ điền chỗ trống)."""

from falcon.agent.templates.pickup_request import (
    EmailDraft,
    fixed_lines,
    render_pickup_request,
)

__all__ = ["EmailDraft", "fixed_lines", "render_pickup_request"]

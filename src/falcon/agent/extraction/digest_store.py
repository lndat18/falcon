"""Lưu bản tóm tắt email ra file JSON để giao diện web hiển thị.

Web (`falcon.frontend`) không được import `agent`, nên hai bên chỉ chung một hợp đồng là file
`<DATA_DIR>/digests/<mã shipment>.json`. Mỗi phần tử là một `DigestRecord`.
"""

import json
from pathlib import Path

from pydantic import BaseModel

from falcon.agent.extraction.digest import EmailDigest
from falcon.agent.extraction.thread_builder import CleanEmail


class DigestRecord(BaseModel):
    """Bản tóm tắt của một email kèm thông tin để web xếp theo kênh."""

    email_id: int
    channel: str
    direction: str
    sender: str
    recipients: list[str]
    sent_at: str | None
    subject: str
    digest: EmailDigest


def digest_path(data_dir: Path, code: str) -> Path:
    """Đường dẫn file tóm tắt của một shipment.

    Args:
        data_dir: Thư mục gốc `DATA_DIR`.
        code: Mã shipment, ví dụ `AE-49471`.

    Returns:
        Đường dẫn `<data_dir>/digests/<code>.json`.

    """
    return data_dir / "digests" / f"{code}.json"


def save_digests(
    data_dir: Path, code: str, emails: list[CleanEmail], digests: list[EmailDigest]
) -> Path:
    """Ghi bản tóm tắt của cả shipment ra file JSON.

    Args:
        data_dir: Thư mục gốc `DATA_DIR`.
        code: Mã shipment.
        emails: Các email đã làm sạch (để lấy kênh, người gửi, thời gian).
        digests: Bản tóm tắt tương ứng, khớp theo `email_id`.

    Returns:
        Đường dẫn file đã ghi.

    """
    by_id = {d.email_id: d for d in digests}
    records = [
        DigestRecord(
            email_id=e.id,
            channel=e.channel.value if e.channel else "unknown",
            direction=e.direction.value,
            sender=e.sender,
            recipients=e.recipients,
            sent_at=e.sent_at.isoformat() if e.sent_at else None,
            subject=e.subject,
            digest=by_id[e.id],
        )
        for e in emails
        if e.id in by_id
    ]
    path = digest_path(data_dir, code)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"code": code, "records": [r.model_dump(mode="json") for r in records]}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def relabel_digests(data_dir: Path, code: str, emails: list[CleanEmail]) -> int:
    """Cập nhật kênh, hướng và người nhận của file tóm tắt đã có, giữ nguyên nội dung tóm tắt.

    Dùng khi quy tắc gán nhóm đổi (hoặc `parties.toml` được bổ sung) mà không muốn gọi lại LLM.
    Làm việc trên JSON thô để không mất trường mà phiên bản cũ của `DigestRecord` đã ghi.

    Args:
        data_dir: Thư mục gốc `DATA_DIR`.
        code: Mã shipment.
        emails: Email đã làm sạch với kênh mới, khớp record theo `email_id`.

    Returns:
        Số record đổi kênh. 0 nếu file không tồn tại hoặc hỏng (không ghi lại file).
        Record có `email_id` không còn trong `emails` được giữ nguyên.

    """
    path = digest_path(data_dir, code)
    if not path.is_file():
        return 0
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        records = payload["records"]
    except json.JSONDecodeError, KeyError, TypeError:
        return 0
    by_id = {e.id: e for e in emails}
    changed = 0
    for record in records:
        email = by_id.get(record.get("email_id"))
        if email is None:
            continue
        channel = email.channel.value if email.channel else "unknown"
        if record.get("channel") != channel:
            changed += 1
        record["channel"] = channel
        record["direction"] = email.direction.value
        record["recipients"] = email.recipients
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return changed

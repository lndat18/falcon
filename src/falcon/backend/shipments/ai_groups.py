"""Nhóm do LLM gán cho email mà code bỏ trống: đọc, ghi và chọn email còn thiếu.

Service `classify` (package `agent`) ghi, web đọc; module này không gọi model
(`agent/classification/ai_groups_spec.md`).
"""

from collections.abc import Collection
from datetime import datetime
from typing import Literal

from psycopg import Connection
from psycopg.rows import DictRow
from pydantic import BaseModel

from falcon.backend.shipments.parties import Channel

_COLUMNS = (
    "a.email_id, a.status, a.party, a.confidence, a.reason, a.evidence, a.rules, "
    "a.model, a.prompt_version, a.rubric_version, a.attempts"
)
# Email còn cần AI (spec mục 7, điều kiện 2-5). Điều kiện 1 (code bỏ trống) tính bằng Python.
_PENDING = (
    "FROM shipments s JOIN shipment_emails se ON se.shipment_id = s.id "
    "JOIN emails e ON e.id = se.email_id "
    "LEFT JOIN email_ai_groups a ON a.email_id = e.id "
    "WHERE NOT EXISTS (SELECT 1 FROM email_gold_labels g WHERE g.email_id = e.id) "
    "AND NOT EXISTS (SELECT 1 FROM shipment_emails sh "
    "  JOIN gold_shipments gs ON gs.shipment_id = sh.shipment_id AND gs.holdout "
    "  WHERE sh.email_id = e.id) "
    "AND (%(since)s::timestamptz IS NULL OR e.sent_at >= %(since)s::timestamptz) "
    "AND (a.email_id IS NULL OR (a.status = 'error' AND a.attempts < %(max_attempts)s))"
)


class AiGroup(BaseModel):
    """Kết quả LLM đã lưu cho một email."""

    email_id: int
    status: Literal["classified", "uncertain", "error"]
    party: Channel | None
    confidence: Literal["high", "medium", "low"] | None
    reason: str | None
    evidence: str | None
    rules: list[str]
    model: str
    prompt_version: str
    rubric_version: str | None
    attempts: int = 1

    @property
    def applied(self) -> bool:
        """AI đủ chắc để email vào thẳng nhóm; ngược lại chỉ là gợi ý chờ người duyệt."""
        return self.status == "classified" and self.confidence == "high"


class AiGroupRepository:
    """Đọc và ghi bảng `email_ai_groups` (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối trả hàng dạng dict."""
        self._conn = conn

    def get_for_shipment(self, code: str) -> dict[int, AiGroup]:
        """Kết quả của các email trong shipment theo `email_id`; `{}` khi không có."""
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM email_ai_groups a "
            "JOIN shipment_emails se ON se.email_id = a.email_id "
            "JOIN shipments s ON s.id = se.shipment_id WHERE s.code = %s",
            (code.upper(),),
        ).fetchall()
        return _by_email(rows)

    def get_many(self, email_ids: Collection[int]) -> dict[int, AiGroup]:
        """Kết quả của các email này; email chưa có kết quả thì không có khóa."""
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM email_ai_groups a WHERE a.email_id = ANY(%s::bigint[])",
            (list(email_ids),),
        ).fetchall()
        return _by_email(rows)

    def save(self, group: AiGroup) -> None:
        """Ghi đè kết quả của một email; dòng cũ là `error` thì `attempts` bằng cũ cộng 1."""
        self._conn.execute(
            "INSERT INTO email_ai_groups AS old (email_id, status, party, confidence, reason, "
            "evidence, rules, model, prompt_version, rubric_version, attempts) "
            "VALUES (%(email_id)s, %(status)s, %(party)s, %(confidence)s, %(reason)s, "
            "%(evidence)s, %(rules)s::text[], %(model)s, %(prompt_version)s, "
            "%(rubric_version)s, %(attempts)s) "
            "ON CONFLICT (email_id) DO UPDATE SET status = EXCLUDED.status, "
            "party = EXCLUDED.party, confidence = EXCLUDED.confidence, "
            "reason = EXCLUDED.reason, evidence = EXCLUDED.evidence, rules = EXCLUDED.rules, "
            "model = EXCLUDED.model, prompt_version = EXCLUDED.prompt_version, "
            "rubric_version = EXCLUDED.rubric_version, created_at = now(), "
            "attempts = CASE WHEN old.status = 'error' THEN old.attempts + 1 "
            "ELSE EXCLUDED.attempts END",
            group.model_dump(mode="json"),
        )

    def list_labeled(self) -> list[tuple[AiGroup, Channel]]:
        """Kết quả của các email đã có nhãn người duyệt, kèm nhãn; xếp theo `email_id`."""
        rows = self._conn.execute(
            f"SELECT {_COLUMNS}, g.party AS gold FROM email_ai_groups a "
            "JOIN email_gold_labels g ON g.email_id = a.email_id ORDER BY a.email_id"
        ).fetchall()
        return [(AiGroup.model_validate(row), Channel(row["gold"])) for row in rows]

    def candidate_codes(self, since: datetime | None, max_attempts: int) -> list[str]:
        """Mã shipment có email có thể cần AI, xếp tăng dần.

        Lọc trước bằng SQL để không phải nạp thân thư của mọi shipment ở mỗi chu kỳ.

        Args:
            since: Chỉ tính email gửi từ lúc này; `None` là không giới hạn.
            max_attempts: Email lỗi đủ số lần này thì bỏ hẳn.

        """
        rows = self._conn.execute(
            f"SELECT DISTINCT s.code {_PENDING}",
            {"since": since, "max_attempts": max_attempts},
        ).fetchall()
        return sorted(row["code"] for row in rows)

    def pending_email_ids(self, code: str, since: datetime | None, max_attempts: int) -> set[int]:
        """Email của shipment có thể cần AI (chưa xét code có gán được nhóm không).

        Args:
            code: Mã shipment.
            since: Như `candidate_codes`.
            max_attempts: Như `candidate_codes`.

        """
        rows = self._conn.execute(
            f"SELECT e.id {_PENDING} AND s.code = %(code)s",
            {"since": since, "max_attempts": max_attempts, "code": code.upper()},
        ).fetchall()
        return {int(row["id"]) for row in rows}


def _by_email(rows: list[DictRow]) -> dict[int, AiGroup]:
    return {int(row["email_id"]): AiGroup.model_validate(row) for row in rows}

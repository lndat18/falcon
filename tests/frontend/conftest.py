"""Fixture chung cho test web."""

import pytest


class NoAiGroups:
    """`AiGroupRepository` rỗng: pool giả trả conn None nên không chạm database."""

    def __init__(self, conn: object) -> None:
        pass

    def get_for_shipment(self, code: str) -> dict[int, object]:
        return {}


@pytest.fixture(autouse=True)
def _no_ai_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ai_groups_spec.md` mục 7: trang shipment đọc dòng AI; mặc định không có dòng nào."""
    monkeypatch.setattr("falcon.frontend.app.AiGroupRepository", NoAiGroups, raising=False)

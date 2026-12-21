"""Kiểm thử hợp đồng file tóm tắt giữa agent và web."""

import json
from pathlib import Path

from falcon.agent.extraction.digest_store import digest_path, relabel_digests
from falcon.agent.extraction.thread_builder import CleanEmail
from falcon.backend.shipments.parties import Channel, Direction
from falcon.frontend.digests import load_digests_by_channel


def test_missing_file_gives_six_empty_channels(tmp_path: Path) -> None:
    grouped = load_digests_by_channel(tmp_path, "AE-1")
    assert grouped == {
        "shipper": [],
        "agency": [],
        "airline": [],
        "warehouse": [],
        "trucker": [],
        "internal": [],
    }


def test_records_grouped_by_channel_newest_first(tmp_path: Path) -> None:
    (tmp_path / "digests").mkdir()
    records = [
        {"email_id": 1, "channel": "shipper", "sent_at": "2026-12-07T10:00:00"},
        {"email_id": 2, "channel": "shipper", "sent_at": "2026-12-08T10:00:00"},
        {"email_id": 3, "channel": "unknown", "sent_at": None},
    ]
    (tmp_path / "digests" / "AE-1.json").write_text(json.dumps({"records": records}))
    grouped = load_digests_by_channel(tmp_path, "AE-1")
    assert [r["email_id"] for r in grouped["shipper"]] == [2, 1]
    assert all(r["channel"] != "unknown" for items in grouped.values() for r in items)


def test_corrupt_file_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "digests").mkdir()
    (tmp_path / "digests" / "AE-1.json").write_text("{not json")
    assert load_digests_by_channel(tmp_path, "AE-1")["shipper"] == []


def _clean(email_id: int, channel: Channel | None, direction: Direction) -> CleanEmail:
    return CleanEmail(
        id=email_id,
        sender="a@x.com",
        recipients=["b@y.com [airline]"],
        sent_at=None,
        subject="s",
        channel=channel,
        direction=direction,
        body="",
    )


def _write(tmp_path: Path, records: list[dict[str, object]]) -> Path:
    path = digest_path(tmp_path, "AE-1")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"code": "AE-1", "records": records}))
    return path


def test_relabel_updates_channel_and_keeps_digest(tmp_path: Path) -> None:
    digest = {"summary": "giữ nguyên"}
    path = _write(
        tmp_path,
        [
            {
                "email_id": 1,
                "channel": "agency",
                "direction": "in",
                "recipients": [],
                "digest": digest,
            },
            {
                "email_id": 2,
                "channel": "airline",
                "direction": "in",
                "recipients": [],
                "digest": digest,
            },
            {
                "email_id": 9,
                "channel": "internal",
                "direction": "in",
                "recipients": [],
                "digest": digest,
            },
        ],
    )
    emails = [
        _clean(1, Channel.AIRLINE, Direction.OUT),
        _clean(2, Channel.AIRLINE, Direction.IN),
    ]
    assert relabel_digests(tmp_path, "AE-1", emails) == 1
    records = json.loads(path.read_text())["records"]
    assert records[0]["channel"] == "airline"
    assert records[0]["direction"] == Direction.OUT.value
    assert records[0]["recipients"] == ["b@y.com [airline]"]
    assert all(r["digest"] == digest for r in records)
    assert records[2]["channel"] == "internal"  # email_id không còn: giữ nguyên


def test_relabel_none_channel_becomes_unknown(tmp_path: Path) -> None:
    path = _write(tmp_path, [{"email_id": 1, "channel": "agency"}])
    assert relabel_digests(tmp_path, "AE-1", [_clean(1, None, Direction.IN)]) == 1
    assert json.loads(path.read_text())["records"][0]["channel"] == "unknown"


def test_relabel_missing_or_corrupt_file_returns_zero(tmp_path: Path) -> None:
    assert relabel_digests(tmp_path, "AE-1", []) == 0
    path = digest_path(tmp_path, "AE-1")
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    assert relabel_digests(tmp_path, "AE-1", []) == 0
    assert path.read_text() == "{not json"

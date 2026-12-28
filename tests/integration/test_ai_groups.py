"""Integration PostgreSQL cho nhóm AI (`ai_groups_spec.md` mục 5, 6, 7, 9).

Chỉ chạy khi có `TEST_DATABASE_URL`; mỗi test dùng một schema riêng. Dữ liệu bịa hoàn toàn.
"""

import asyncio
import itertools
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from psycopg import Connection
from psycopg.errors import CheckViolation
from psycopg.rows import DictRow

from falcon.agent.classification.ai_groups import MAX_ATTEMPTS, Job, pending_jobs, run_jobs
from falcon.agent.classification.email_classifier import EmailVerdict
from falcon.backend.ingestion.models import ParsedEmail
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.shipments.ai_groups import AiGroup, AiGroupRepository
from falcon.backend.shipments.gold import GoldRepository
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations

pytestmark = pytest.mark.integration

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
OPS = "ops@baylinkusa.com"
STRANGER = "pat@nowhere.example"
DIRECTORY = PartyDirectory(domains={"agency.example": Channel.AGENCY})
_UIDS = itertools.count(1)


@pytest.fixture
def conn() -> Iterator[Connection[DictRow]]:
    if not TEST_DATABASE_URL:
        pytest.skip("cần TEST_DATABASE_URL")
    schema = f"t_{uuid.uuid4().hex}"
    admin = make_dict_connection(TEST_DATABASE_URL)
    admin.execute(f"CREATE SCHEMA {schema}")
    connection = make_dict_connection(TEST_DATABASE_URL)
    connection.execute(f"SET search_path TO {schema}")
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()
        admin.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()


@pytest.fixture
def repo(conn: Connection[DictRow]) -> AiGroupRepository:
    return AiGroupRepository(conn)


def _add(
    conn: Connection[DictRow],
    codes: list[str],
    *,
    days_ago: float | None = 1,
    to: str = STRANGER,
) -> int:
    uid = next(_UIDS)
    message_id = f"<m{uid}@x>"
    IngestionRepository(conn).ingest_email(
        ParsedEmail(
            message_id=message_id,
            subject=f"S-{uid}",
            from_addr=OPS,
            to_addrs=[to],
            cc_addrs=[],
            sent_at=None if days_ago is None else NOW - timedelta(days=days_ago),
            body_text=f"MAILBODY-{uid} here",
            in_reply_to="",
            reference_ids=[],
            attachments=[],
        ),
        codes,
        "INBOX",
        1,
        uid,
        lambda a: None,
    )
    row = conn.execute("SELECT id FROM emails WHERE message_id = %s", (message_id,)).fetchone()
    assert row is not None
    return int(row["id"])


def _ai(email_id: int, status: str = "classified", **changes: Any) -> AiGroup:
    ok = status == "classified"
    data: dict[str, Any] = {
        "email_id": email_id,
        "status": status,
        "party": "agency" if ok else None,
        "confidence": "high" if ok else None,
        "reason": "Boom" if status == "error" else "vì vậy",
        "evidence": "câu trích" if ok else None,
        "rules": ["R1", "R2"] if ok else [],
        "model": "haiku",
        "prompt_version": "v3.0",
        "rubric_version": "v001",
    }
    return AiGroup.model_validate({**data, **changes})


def _jobs(conn: Connection[DictRow], days: int = 14, limit: int = 0) -> list[Job]:
    jobs: list[Job] = pending_jobs(conn, DIRECTORY, now=NOW, days=days, limit=limit)
    return jobs


def _ids(jobs: list[Job]) -> list[int]:
    return [job.email_id for job in jobs]


# --- mục 5: schema ---


@pytest.mark.parametrize(
    ("status", "party", "confidence"),
    [
        ("classified", None, "high"),
        ("classified", "agency", None),
        ("classified", "agency", "low"),
        ("classified", "unknown", "high"),
        ("uncertain", "conflict", None),
        ("uncertain", None, "sure"),
        ("done", None, None),
    ],
)
def test_check_constraints(
    conn: Connection[DictRow], status: str, party: str | None, confidence: str | None
) -> None:
    """Mục 5: ràng buộc của bảng `email_ai_groups`."""
    email_id = _add(conn, ["AE-1"])
    with pytest.raises(CheckViolation):
        conn.execute(
            "INSERT INTO email_ai_groups "
            "(email_id, status, party, confidence, model, prompt_version) "
            "VALUES (%s, %s, %s, %s, 'haiku', 'v3.0')",
            (email_id, status, party, confidence),
        )


def test_row_deleted_with_email(conn: Connection[DictRow], repo: AiGroupRepository) -> None:
    """Mục 5: ON DELETE CASCADE."""
    email_id = _add(conn, ["AE-1"])
    repo.save(_ai(email_id))
    conn.execute("DELETE FROM shipment_emails WHERE email_id = %s", (email_id,))
    conn.execute("DELETE FROM email_sources WHERE email_id = %s", (email_id,))
    conn.execute("DELETE FROM emails WHERE id = %s", (email_id,))
    assert repo.get_many([email_id]) == {}


# --- mục 6: repository ---


def test_save_and_read_back(conn: Connection[DictRow], repo: AiGroupRepository) -> None:
    """Mục 6: `get_for_shipment` và `get_many` trả đúng dòng đã lưu."""
    first = _add(conn, ["AE-1"])
    second = _add(conn, ["AE-1"])
    other = _add(conn, ["AE-2"])
    bare = _add(conn, ["AE-1"])
    groups = [_ai(first), _ai(second, "uncertain"), _ai(other)]
    for group in groups:
        repo.save(group)
    assert repo.get_for_shipment("AE-1") == {first: groups[0], second: groups[1]}
    assert repo.get_many([first, other, bare]) == {first: groups[0], other: groups[2]}
    assert repo.get_many([]) == {}


def test_get_for_shipment_empty(conn: Connection[DictRow], repo: AiGroupRepository) -> None:
    """Mục 6: `{}` khi không có."""
    _add(conn, ["AE-1"])
    assert repo.get_for_shipment("AE-1") == {}
    assert repo.get_for_shipment("AE-404") == {}


def test_save_overwrites_and_counts_attempts_after_error(
    conn: Connection[DictRow], repo: AiGroupRepository
) -> None:
    """Mục 6: ghi đè; dòng cũ là `error` thì `attempts` = cũ + 1."""
    email_id = _add(conn, ["AE-1"])
    repo.save(_ai(email_id, "error"))
    assert repo.get_many([email_id])[email_id].attempts == 1
    repo.save(_ai(email_id, "error"))
    assert repo.get_many([email_id])[email_id].attempts == 2
    repo.save(_ai(email_id))
    stored = repo.get_many([email_id])[email_id]
    assert stored.status == "classified"
    assert stored.party is Channel.AGENCY
    assert stored.attempts == 3


def test_list_labeled(conn: Connection[DictRow], repo: AiGroupRepository) -> None:
    """Mục 6: chỉ dòng AI của email có nhãn, theo `email_id`."""
    first = _add(conn, ["AE-1"])
    second = _add(conn, ["AE-1", "AE-2"])
    unlabeled = _add(conn, ["AE-1"])
    no_ai = _add(conn, ["AE-1"])
    gold = GoldRepository(conn)
    gold.set_label(second, Channel.TRUCKER)
    gold.set_label(first, Channel.AGENCY)
    gold.set_label(no_ai, Channel.AIRLINE)
    for email_id in (second, unlabeled, first):
        repo.save(_ai(email_id))
    assert repo.list_labeled() == [(_ai(first), Channel.AGENCY), (_ai(second), Channel.TRUCKER)]


def test_holdout_email_ids(conn: Connection[DictRow]) -> None:
    """Mục 6: id mọi email nằm trong ít nhất một shipment giữ riêng."""
    held = _add(conn, ["AE-2"])
    shared = _add(conn, ["AE-1", "AE-2"])
    _add(conn, ["AE-1"])
    gold = GoldRepository(conn)
    assert gold.holdout_email_ids() == set()
    gold.set_holdout("AE-2", True)
    gold.set_holdout("AE-1", False)
    assert gold.holdout_email_ids() == {held, shared}


def test_pending_queries_apply_conditions(
    conn: Connection[DictRow], repo: AiGroupRepository
) -> None:
    """Mục 6, 7: `candidate_codes` và `pending_email_ids` lọc theo điều kiện 2-5."""
    gold = GoldRepository(conn)
    fresh = _add(conn, ["AE-2"])
    old = _add(conn, ["AE-2"], days_ago=40)
    undated = _add(conn, ["AE-2"], days_ago=None)
    retry = _add(conn, ["AE-2"])
    repo.save(_ai(retry, "error"))
    exhausted = _add(conn, ["AE-2"])
    for _ in range(3):
        repo.save(_ai(exhausted, "error"))
    done = _add(conn, ["AE-2"])
    repo.save(_ai(done, "uncertain"))
    labeled = _add(conn, ["AE-2"])
    gold.set_label(labeled, Channel.AGENCY)
    _add(conn, ["AE-2", "AE-9"])  # nằm trong shipment giữ riêng
    gold.set_holdout("AE-9", True)
    first = _add(conn, ["AE-1"])
    only_done = _add(conn, ["AE-0"])
    repo.save(_ai(only_done))
    since = NOW - timedelta(days=14)

    assert repo.candidate_codes(since, 3) == ["AE-1", "AE-2"]
    assert repo.pending_email_ids("AE-2", since, 3) == {fresh, retry}
    assert repo.pending_email_ids("AE-2", None, 3) == {fresh, old, undated, retry}
    assert repo.pending_email_ids("AE-1", since, 3) == {first}
    assert repo.pending_email_ids("AE-0", None, 3) == set()
    assert repo.pending_email_ids("AE-9", None, 3) == set()


# --- mục 7: pending_jobs ---


def test_jobs_only_for_emails_code_leaves_empty(conn: Connection[DictRow]) -> None:
    """Mục 7 điều kiện 1; mục 2: không gán email Unassigned."""
    _add(conn, ["AE-1"], to="ken@agency.example")
    unknown = _add(conn, ["AE-1"])
    _add(conn, [])
    jobs = _jobs(conn, days=0)
    assert _ids(jobs) == [unknown]
    assert jobs[0].code == "AE-1"


def test_jobs_skip_labeled_done_and_exhausted(
    conn: Connection[DictRow], repo: AiGroupRepository
) -> None:
    """Mục 7 điều kiện 2, 5: `error` còn lượt thì chạy lại."""
    labeled = _add(conn, ["AE-1"])
    GoldRepository(conn).set_label(labeled, Channel.AGENCY)
    for status in ("classified", "uncertain"):
        repo.save(_ai(_add(conn, ["AE-1"]), status))
    retry = _add(conn, ["AE-1"])
    repo.save(_ai(retry, "error"))
    repo.save(_ai(retry, "error"))
    exhausted = _add(conn, ["AE-1"])
    for _ in range(3):
        repo.save(_ai(exhausted, "error"))
    assert _ids(_jobs(conn)) == [retry]


def test_jobs_days_window(conn: Connection[DictRow]) -> None:
    """Mục 7 điều kiện 4: email không ngày gửi chỉ vào khi `days=0`."""
    recent = _add(conn, ["AE-1"], days_ago=13)
    old = _add(conn, ["AE-1"], days_ago=15)
    undated = _add(conn, ["AE-1"], days_ago=None)
    assert _ids(_jobs(conn, days=14)) == [recent]
    assert _ids(_jobs(conn, days=0)) == [recent, old, undated]


def test_jobs_newest_first_and_limit(conn: Connection[DictRow]) -> None:
    """Mục 7: mới nhất trước, không ngày ở cuối, cắt ở `limit`; `limit=0` không giới hạn."""
    undated = _add(conn, ["AE-1"], days_ago=None)
    middle = _add(conn, ["AE-2"], days_ago=5)
    newest = _add(conn, ["AE-3"], days_ago=1)
    oldest = _add(conn, ["AE-1"], days_ago=9)
    assert _ids(_jobs(conn, days=0)) == [newest, middle, oldest, undated]
    assert _ids(_jobs(conn, days=0, limit=2)) == [newest, middle]


def test_jobs_shared_email_once_with_smallest_code(conn: Connection[DictRow]) -> None:
    """Mục 7: email chung chạy một lần, ngữ cảnh ở mã nhỏ nhất."""
    context = _add(conn, ["AE-1"], days_ago=3, to="ken@agency.example")
    shared = _add(conn, ["AE-2", "AE-1"], days_ago=2)
    _add(conn, ["AE-2"], days_ago=4, to="ken@agency.example")
    (job,) = _jobs(conn)
    assert (job.code, job.email_id) == ("AE-1", shared)
    assert {e.id for e in job.emails} == {context, shared}


def test_holdout_never_selected_nor_used_as_context(conn: Connection[DictRow]) -> None:
    """Mục 1, 7: email giữ riêng không được chọn và bị bỏ khỏi `Job.emails`."""
    dev = _add(conn, ["AE-1"])
    context = _add(conn, ["AE-1"], days_ago=3, to="ken@agency.example")
    _add(conn, ["AE-1", "AE-9"], days_ago=2)
    _add(conn, ["AE-9"])
    GoldRepository(conn).set_holdout("AE-9", True)
    (job,) = _jobs(conn)
    assert job.email_id == dev
    assert {e.id for e in job.emails} == {dev, context}


def test_holdout_content_never_reaches_model_and_rerun_calls_nothing(
    conn: Connection[DictRow], repo: AiGroupRepository
) -> None:
    """Mục 1, 9: giữ riêng không tới `classify_fn`; chạy lại không gọi model cho email đã xong."""
    _add(conn, ["AE-1"], days_ago=3)
    shared = _add(conn, ["AE-1", "AE-9"], days_ago=2)
    held = _add(conn, ["AE-9"])
    _add(conn, ["AE-1"])
    GoldRepository(conn).set_holdout("AE-9", True)
    secrets = []
    for email_id in (shared, held):
        row = conn.execute("SELECT body_text FROM emails WHERE id = %s", (email_id,)).fetchone()
        assert row is not None
        secrets.append(str(row["body_text"]))
    prompts: list[str] = []

    async def classify(prompt: str, model: str) -> EmailVerdict:
        prompts.append(prompt)
        # need_context buộc đọc lùi qua mọi email ngữ cảnh.
        return EmailVerdict.model_validate(
            {
                "status": "need_context",
                "group": None,
                "confidence": None,
                "evidence": None,
                "reason": "thiếu",
                "signals": [],
            }
        )

    asyncio.run(
        run_jobs(
            _jobs(conn),
            DIRECTORY,
            model="haiku",
            rubric=None,
            classify_fn=classify,
            save=repo.save,
        )
    )
    assert prompts
    for secret in secrets:
        assert all(secret not in prompt for prompt in prompts)
    assert repo.get_many([shared, held]) == {}
    assert _jobs(conn) == []


def test_runs_with_only_errors_never_exhaust_attempts(
    conn: Connection[DictRow], repo: AiGroupRepository
) -> None:
    """Mục 7: nhiều lượt nhỏ toàn lỗi không tính `attempts`, email vẫn được chọn lại."""
    fresh = _add(conn, ["AE-1"], days_ago=1)
    retried = _add(conn, ["AE-2"], days_ago=2)
    repo.save(_ai(retried, "error"))

    async def classify(prompt: str, model: str) -> EmailVerdict:
        raise RuntimeError("hết hạn mức")

    for _ in range(MAX_ATTEMPTS + 1):
        jobs = _jobs(conn)
        assert _ids(jobs) == [fresh, retried]
        summary = asyncio.run(
            run_jobs(
                jobs,
                DIRECTORY,
                model="haiku",
                rubric=None,
                classify_fn=classify,
                save=repo.save,
            )
        )
        assert (summary.error, summary.aborted) == (2, False)

    stored = repo.get_many([fresh, retried])
    assert fresh not in stored
    assert stored[retried].attempts == 1

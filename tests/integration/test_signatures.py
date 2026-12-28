"""Integration PostgreSQL: bảng `email_signatures`, `clean signatures`, `classify run`.

`cleaning_spec.md` mục 5, 9. Chỉ chạy khi có `TEST_DATABASE_URL`; mỗi test một schema riêng. Model
luôn giả, dữ liệu bịa hoàn toàn.
"""

import itertools
import os
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from psycopg import Connection
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow
from typer.testing import CliRunner

from falcon.agent.classification.email_classifier import EmailVerdict
from falcon.backend.ingestion.models import ParsedEmail
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.shipments.models import SignatureFields
from falcon.backend.shipments.parties import PartyDirectory
from falcon.backend.shipments.signatures import SignatureRepository
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations
from falcon.cli import app

pytestmark = pytest.mark.integration

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
OPS = "ops@baylinkusa.com"
PAT = "pat@nowhere.example"
_UIDS = itertools.count(1)
RUBRIC = """\
---
version: v001
parent: null
created: 2026-12-24T03:10:00Z
model: opus
dev_shipments: 2
dev_emails: 5
---
# Rubric phân loại email

## Luật
### R1 [shipper] Pick up request
Dấu hiệu: ready for pickup
"""


@pytest.fixture
def schema_url() -> Iterator[str]:
    if not TEST_DATABASE_URL:
        pytest.skip("cần TEST_DATABASE_URL")
    schema = f"t_{uuid.uuid4().hex}"
    admin = make_dict_connection(TEST_DATABASE_URL)
    admin.execute(f"CREATE SCHEMA {schema}")
    try:
        yield make_conninfo(TEST_DATABASE_URL, options=f"-csearch_path={schema}")
    finally:
        admin.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()


@pytest.fixture
def conn(schema_url: str) -> Iterator[Connection[DictRow]]:
    with make_dict_connection(schema_url) as connection:
        apply_migrations(connection)
        yield connection


# --- repository ---


def test_repository_save_get_and_keys(conn: Connection[DictRow]) -> None:
    repo = SignatureRepository(conn)
    assert repo.all_keys() == set()
    assert repo.get([]) == {}
    full = SignatureFields(
        name="Maria Lopez",
        company="Zeta Freight LLC",
        address="12 Sample Road",
        phone="555-010-2233",
    )
    repo.save("k1", full, "haiku")
    repo.save("k2", SignatureFields(), "haiku")
    assert repo.get(["k1", "k2", "missing"]) == {"k1": full, "k2": SignatureFields()}
    assert repo.all_keys() == {"k1", "k2"}


def test_repository_save_overwrites(conn: Connection[DictRow]) -> None:
    repo = SignatureRepository(conn)
    repo.save("k1", SignatureFields(company="Old LLC", phone="555-010-2233"), "haiku")
    repo.save("k1", SignatureFields(company="New LLC"), "opus")
    assert repo.get(["k1"]) == {"k1": SignatureFields(company="New LLC")}
    assert repo.all_keys() == {"k1"}


# --- CLI ---


class Model:
    """`extract_with_claude` giả."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.failing = False

    async def extract(self, block: str, model: str) -> SignatureFields:
        self.calls.append((block, model))
        if self.failing:
            raise RuntimeError("SECRET-ERROR")
        company = re.search(r"^(.* LLC)$", block, re.M)
        return SignatureFields(company=company.group(1) if company else None)


@pytest.fixture
def model(schema_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Model:
    fake = Model()
    folder = tmp_path / "data" / "rubrics" / "classification"
    folder.mkdir(parents=True)
    (folder / "v001.md").write_text(RUBRIC, encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", schema_url)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PARTIES_FILE", str(tmp_path / "parties.toml"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fake-token")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("falcon.cli.load_party_directory", lambda *a, **k: PartyDirectory())
    monkeypatch.setattr("falcon.cli.extract_with_claude", fake.extract, raising=False)
    monkeypatch.setattr("falcon.agent.cleaning.signature_llm.extract_with_claude", fake.extract)
    return fake


def _add(
    conn: Connection[DictRow],
    company: str,
    *,
    days_ago: float = 1,
    sender: str = PAT,
    code: str = "AE-1",
) -> None:
    uid = next(_UIDS)
    IngestionRepository(conn).ingest_email(
        ParsedEmail(
            message_id=f"<s{uid}@x>",
            subject=f"S-{uid}",
            from_addr=sender,
            to_addrs=[OPS],
            cc_addrs=[],
            sent_at=datetime.now(UTC) - timedelta(days=days_ago),
            body_text=f"MAILBODY-{uid}\n\nRegards,\nPat\n{company}\nTel: 555-010-2233",
            in_reply_to="",
            reference_ids=[],
            attachments=[],
        ),
        [code],
        "INBOX",
        1,
        uid,
        lambda a: None,
    )


def _clean(*args: str) -> str:
    result = CliRunner().invoke(app, ["clean", "signatures", *args])
    assert result.exit_code == 0, result.output
    return re.sub(r"\x1b\[[0-9;]*m", "", result.output)


def _counted(output: str, name: str) -> int:
    match = re.search(rf"{name}\W+(\d+)", output)
    assert match is not None, output
    return int(match.group(1))


def test_clean_signatures_extracts_saves_once_and_prints_counts(
    conn: Connection[DictRow], model: Model
) -> None:
    _add(conn, "Zeta Freight LLC")
    _add(conn, "Zeta Freight LLC")  # cùng khối: chỉ gọi một lần
    _add(conn, "Internal Team LLC", sender=OPS)  # người Baylink cũng rút
    output = _clean()
    assert [m for _, m in model.calls] == ["haiku", "haiku"]
    blocks = "\n".join(block for block, _ in model.calls)
    assert "Zeta Freight LLC" in blocks
    assert "Internal Team LLC" in blocks
    assert (_counted(output, "extracted"), _counted(output, "empty")) == (2, 0)
    assert _counted(output, "error") == 0
    assert "Zeta" not in output
    assert "MAILBODY" not in output
    repo = SignatureRepository(conn)
    stored = repo.get(sorted(repo.all_keys()))
    assert sorted(f.company or "" for f in stored.values()) == [
        "Internal Team LLC",
        "Zeta Freight LLC",
    ]

    again = _clean()
    assert len(model.calls) == 2
    assert _counted(again, "extracted") == 0


def test_clean_signatures_days_window_and_model(conn: Connection[DictRow], model: Model) -> None:
    _add(conn, "Zeta Freight LLC")
    _add(conn, "Omega Cargo LLC", days_ago=40)
    _clean()
    assert len(model.calls) == 1
    assert "Zeta" in model.calls[0][0]
    _clean("--days", "60", "--model", "opus-x")
    assert len(model.calls) == 2
    assert "Omega" in model.calls[1][0]
    assert model.calls[1][1] == "opus-x"


def test_clean_signatures_limit(conn: Connection[DictRow], model: Model) -> None:
    _add(conn, "Zeta Freight LLC")
    _add(conn, "Omega Cargo LLC")
    _clean("--limit", "1")
    assert len(model.calls) == 1


def test_clean_signatures_errors_are_counted_not_saved(
    conn: Connection[DictRow], model: Model
) -> None:
    _add(conn, "Zeta Freight LLC")
    model.failing = True
    output = _clean()
    assert _counted(output, "error") == 1
    assert "SECRET" not in output
    assert SignatureRepository(conn).all_keys() == set()


@pytest.mark.parametrize("failing", [False, True], ids=["ok", "extract_error"])
def test_classify_run_extracts_job_signatures_first(
    conn: Connection[DictRow],
    model: Model,
    monkeypatch: pytest.MonkeyPatch,
    failing: bool,
) -> None:
    """Mục 5, 9: chữ ký của email trong job được rút trước, input phân nhóm dùng kết quả đó."""
    _add(conn, "Zeta Freight LLC")
    _add(conn, "Omega Cargo LLC", days_ago=40, code="AE-2")  # ngoài lượt chạy
    model.failing = failing
    prompts: list[str] = []

    async def classify(prompt: str, name: str) -> EmailVerdict:
        prompts.append(prompt)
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

    def make_classify(rubric: Any) -> Any:
        return classify

    monkeypatch.setattr("falcon.cli.make_claude_classify_fn", make_classify)
    result = CliRunner().invoke(app, ["classify", "run", "--rubric", "v001"])
    assert result.exit_code == 0, result.output
    assert len(model.calls) == 1
    assert "Zeta" in model.calls[0][0]
    (prompt,) = prompts
    if failing:
        assert "Tel: 555-010-2233" in prompt  # giữ nguyên khối
        assert SignatureRepository(conn).all_keys() == set()
    else:
        assert f"Email: {PAT}\nZeta Freight LLC" in prompt
        assert "Regards," not in prompt
        assert len(SignatureRepository(conn).all_keys()) == 1

"""Smoke test cả luồng: mail giả -> sync -> PostgreSQL thật -> web.

Không cần hộp thư IMAP. Dữ liệu ghi vào một schema tạm và thư mục tạm, xóa khi kết thúc.

    TEST_DATABASE_URL=postgresql://... uv run python scripts/smoke_test.py
    TEST_DATABASE_URL=postgresql://... uv run python scripts/smoke_test.py --serve

`--serve` giữ web chạy với dữ liệu mẫu để xem bằng trình duyệt (Ctrl+C để dừng).
"""

import os
import sys
import tempfile
import uuid
from contextlib import nullcontext, suppress
from email.message import EmailMessage
from pathlib import Path
from typing import cast

import psycopg
import uvicorn
from fastapi.testclient import TestClient
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from falcon.backend.ingestion.models import FolderStatus
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.ingestion.sync import FolderSyncResult, run_sync
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations
from falcon.frontend.app import create_app

FOLDERS = ("INBOX", "Sent Items")
PDF = b"%PDF-1.4 smoke test"
SERVE_PORT = 8765

failures: list[str] = []


class FakeMailbox:
    """Hộp thư giả thỏa Protocol `MailSource`."""

    def __init__(self) -> None:
        self.folders: dict[str, dict[int, EmailMessage]] = {name: {} for name in FOLDERS}
        self.current = ""
        self.fetched: list[tuple[str, int]] = []

    def open_folder(self, folder: str) -> FolderStatus:
        self.current = folder
        return FolderStatus(uidvalidity=1, uidnext=max(self.folders[folder], default=0) + 1)

    def search_subject_since(self, min_uid: int, subject_fragment: str) -> list[int]:
        return sorted(
            uid
            for uid, mail in self.folders[self.current].items()
            if uid >= min_uid and subject_fragment.lower() in str(mail["Subject"]).lower()
        )

    def fetch(self, uid: int) -> EmailMessage:
        self.fetched.append((self.current, uid))
        return self.folders[self.current][uid]


def make_mail(
    message_id: str, subject: str, day: int, body: str = "hello", attach: bool = False
) -> EmailMessage:
    mail = EmailMessage()
    mail["Message-ID"] = f"<{message_id}@smoke.test>"
    mail["Subject"] = subject
    mail["From"] = "Customer <customer@example.com>"
    mail["To"] = "team@example.com"
    mail["Date"] = f"{day:02d} Nov 2026 10:00:00 +0700"
    mail.set_content(body)
    if attach:
        mail.add_attachment(PDF, maintype="application", subtype="pdf", filename="packing.pdf")
    return mail


def sample_mailbox() -> FakeMailbox:
    box = FakeMailbox()
    request = make_mail("req", "AE-49270 quote request", 1, attach=True)
    box.folders["INBOX"] = {
        1: request,
        2: make_mail("two", "ae-11111 + AE-22222 pickup", 2, body="<script>alert(1)</script>"),
        3: make_mail("bad", "AE-1234 ma thieu so", 3),
        4: make_mail("lunch", "Lunch?", 4),
    }
    box.folders["Sent Items"] = {
        1: make_mail("reply", "Re: AE-49270 rate", 5),
        2: request,  # cùng Message-ID với mail trong INBOX
    }
    return box


def check(name: str, actual: object, expected: object) -> None:
    if actual == expected:
        print(f"  PASS  {name}")
        return
    failures.append(name)
    print(f"  FAIL  {name}: mong đợi {expected!r}, nhận {actual!r}")


def counts(results: list[FolderSyncResult]) -> list[tuple[int, int, int]]:
    """(mới, đã có, bỏ qua) theo từng folder."""
    return [(r.stored, r.already_present, r.skipped_no_code) for r in results]


def table_sizes(conn: Connection[DictRow]) -> dict[str, int]:
    sizes = {}
    for table in ("shipments", "emails", "email_sources", "shipment_emails", "attachments"):
        row = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()
        assert row is not None
        sizes[table] = row["n"]
    return sizes


def check_sync(conn: Connection[DictRow], box: FakeMailbox, data_dir: Path) -> None:
    repository = IngestionRepository(conn)

    def sync(full: bool = False) -> list[FolderSyncResult]:
        results = run_sync(repository, lambda: nullcontext(box), FOLDERS, data_dir, full)
        if results is None:
            raise RuntimeError("Worker sync khác đang chạy trên database này; tắt nó rồi thử lại.")
        return results

    print("1. Sync lần đầu")
    first = sync()
    check("mọi folder OK", [r.ok for r in first], [True, True])
    check("số mail mới/đã có/bỏ qua", counts(first), [(2, 0, 1), (1, 1, 0)])
    expected = {
        "shipments": 3,
        "emails": 3,
        "email_sources": 4,
        "shipment_emails": 4,
        "attachments": 1,
    }
    check("số dòng trong DB", table_sizes(conn), expected)
    saved = [p.read_bytes() for p in (data_dir / "attachments").glob("*")]
    check("file đính kèm trên đĩa", saved, [PDF])

    print("2. Sync lại, không có mail mới")
    box.fetched.clear()
    check("không xử lý gì thêm", counts(sync()), [(0, 0, 0), (0, 0, 0)])
    check("không tải lại mail", box.fetched, [])

    print("3. Có 1 mail mới")
    box.folders["INBOX"][5] = make_mail("booked", "AE-49270 booked", 6)
    check("chỉ lưu mail mới", counts(sync()), [(1, 0, 0), (0, 0, 0)])
    check("chỉ tải mail mới", box.fetched, [("INBOX", 5)])

    print("4. Sync --full")
    before = table_sizes(conn)
    check("nhận ra mail cũ", counts(sync(full=True)), [(0, 3, 1), (0, 2, 0)])
    check("DB không bị nhân đôi", table_sizes(conn), before)


def check_web(client: TestClient, conn: Connection[DictRow]) -> None:
    print("5. Web")
    index = client.get("/")
    check("GET / trả 200", index.status_code, 200)
    for code in ("AE-49270", "AE-11111", "AE-22222"):
        check(f"danh sách có {code}", f"/shipments/{code}" in index.text, True)

    filtered = client.get("/", params={"q": "111"}).text
    check(
        "lọc theo mã",
        ("/shipments/AE-11111" in filtered, "/shipments/AE-22222" in filtered),
        (True, False),
    )

    detail = client.get("/shipments/AE-49270").text
    subjects = ("AE-49270 quote request", "Re: AE-49270 rate", "AE-49270 booked")
    positions = [detail.find(subject) for subject in subjects]
    check("chi tiết đủ 3 mail", -1 not in positions, True)
    check("mail mới nhất ở trên", positions, sorted(positions, reverse=True))

    escaped = client.get("/shipments/AE-11111").text
    check("nội dung mail được escape", "<script>alert(1)" in escaped, False)
    check("shipment không tồn tại trả 404", client.get("/shipments/AE-00000").status_code, 404)

    row = conn.execute("SELECT id FROM attachments").fetchone()
    assert row is not None
    download = client.get(f"/attachments/{row['id']}")
    check("tải file đúng nội dung", download.content, PDF)
    check(
        "file được tải về, không mở trong trình duyệt",
        download.headers.get("content-disposition", "").startswith("attachment"),
        True,
    )


def run(database_url: str, serve: bool) -> None:
    schema = f"smoke_{uuid.uuid4().hex}"
    with make_dict_connection(database_url) as conn, tempfile.TemporaryDirectory() as tmp:
        conn.execute(f"CREATE SCHEMA {schema}")
        try:
            conn.execute(f"SET search_path TO {schema}")
            apply_migrations(conn)
            data_dir = Path(tmp)
            check_sync(conn, sample_mailbox(), data_dir)
            raw_pool = ConnectionPool(
                database_url,
                kwargs={
                    "autocommit": True,
                    "row_factory": dict_row,
                    "options": f"-c search_path={schema}",
                },
                open=True,
            )
            with raw_pool:
                web = create_app(cast("ConnectionPool[Connection[DictRow]]", raw_pool), data_dir)
                check_web(TestClient(web), conn)
                if serve:
                    print(f"\nXem tại http://127.0.0.1:{SERVE_PORT} (Ctrl+C để dừng)")
                    with suppress(KeyboardInterrupt):
                        uvicorn.run(web, host="127.0.0.1", port=SERVE_PORT)
        finally:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


def main() -> int:
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        print("Thiếu TEST_DATABASE_URL (xem hướng dẫn ở đầu file).", file=sys.stderr)
        return 2
    try:
        run(database_url, "--serve" in sys.argv[1:])
    except psycopg.OperationalError:
        # Không in thông điệp: nó có thể chứa mật khẩu.
        print("Không kết nối được PostgreSQL. Kiểm tra server và URL.", file=sys.stderr)
        return 2
    print(f"\n{len(failures)} kiểm tra thất bại" if failures else "\nTất cả kiểm tra đều đạt")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

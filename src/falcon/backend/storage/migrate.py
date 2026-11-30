"""Chạy migration SQL đánh số trong thư mục `migrations/`."""

import re
from pathlib import Path

from psycopg import Connection
from psycopg.rows import DictRow

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATE_LOCK_KEY = 0x66616C64
_MIGRATION_FILE_RE = re.compile(r"(?P<version>\d+)_.+\.sql")


def apply_migrations(conn: Connection[DictRow], migrations_dir: Path = MIGRATIONS_DIR) -> list[int]:
    """Chạy các migration `NNN_*.sql` chưa áp dụng, mỗi file một transaction.

    Args:
        conn: Kết nối ở chế độ autocommit.
        migrations_dir: Thư mục chứa file migration.

    Returns:
        Danh sách version vừa áp dụng (rỗng nếu đã cập nhật).

    """
    conn.execute("SELECT pg_advisory_lock(%s)", (_MIGRATE_LOCK_KEY,))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = _applied_versions(conn)
        applied: list[int] = []
        for version, path in _list_migration_files(migrations_dir):
            if version in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
            applied.append(version)
        return applied
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (_MIGRATE_LOCK_KEY,))


def pending_migrations(
    conn: Connection[DictRow], migrations_dir: Path = MIGRATIONS_DIR
) -> list[int]:
    """Liệt kê migration chưa áp dụng, không thay đổi database.

    Args:
        conn: Kết nối ở chế độ autocommit.
        migrations_dir: Thư mục chứa file migration.

    Returns:
        Các version còn thiếu, tăng dần.

    """
    row = conn.execute("SELECT to_regclass('schema_migrations') IS NOT NULL AS ok").fetchone()
    done = _applied_versions(conn) if row and row["ok"] else set()
    return [version for version, _ in _list_migration_files(migrations_dir) if version not in done]


def _applied_versions(conn: Connection[DictRow]) -> set[int]:
    return {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}


def _list_migration_files(migrations_dir: Path) -> list[tuple[int, Path]]:
    found = []
    for path in migrations_dir.iterdir():
        match = _MIGRATION_FILE_RE.fullmatch(path.name)
        if match:
            found.append((int(match["version"]), path))
    return sorted(found)

"""Mở kết nối PostgreSQL theo cấu hình chung của dự án."""

from psycopg import Connection
from psycopg.rows import DictRow, dict_row


def make_dict_connection(database_url: str) -> Connection[DictRow]:
    """Mở kết nối autocommit trả hàng dạng dict.

    Args:
        database_url: URL PostgreSQL.

    Returns:
        Kết nối mới; người gọi tự đóng.

    """
    return Connection.connect(database_url, autocommit=True, row_factory=dict_row)

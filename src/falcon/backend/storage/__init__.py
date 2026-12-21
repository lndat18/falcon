"""Phần lưu trữ dùng chung: kết nối PostgreSQL, migration, file đính kèm trên đĩa."""

from falcon.backend.storage.connection import make_dict_connection

__all__ = ["make_dict_connection"]

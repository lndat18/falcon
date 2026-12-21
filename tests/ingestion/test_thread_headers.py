"""Test đọc header ghép thread và `parse_email` điền các trường mới."""

from email import message_from_string, policy
from email.message import EmailMessage

from conftest import MessageFactory

from falcon.backend.ingestion.parser import parse_email
from falcon.backend.ingestion.thread_headers import extract_message_ids, parse_thread_headers


def test_extract_simple_and_ordered() -> None:
    assert extract_message_ids("<a@x> <b@x>") == ["<a@x>", "<b@x>"]


def test_extract_folded_with_junk_and_duplicates() -> None:
    raw = "<a@x>\r\n\t<b@x> junk ; <a@x>\n <c@x>,garbage<d y>"
    assert extract_message_ids(raw) == ["<a@x>", "<b@x>", "<c@x>"]


def test_extract_is_case_sensitive_and_keeps_brackets() -> None:
    assert extract_message_ids("<A@x> <a@x>") == ["<A@x>", "<a@x>"]


def test_extract_empty() -> None:
    assert extract_message_ids("") == []


def test_parse_headers_present() -> None:
    msg = message_from_string(
        "In-Reply-To: <p@x> <ignored@x>\r\nReferences: <r@x>\r\n <p@x>\r\n\r\n",
        policy=policy.default,
    )
    assert parse_thread_headers(msg) == ("<p@x>", ["<r@x>", "<p@x>"])


def test_parse_headers_absent() -> None:
    assert parse_thread_headers(EmailMessage()) == ("", [])


def test_parse_headers_broken_header_is_ignored() -> None:
    class Broken(EmailMessage):
        def get_all(self, name, failobj=None):  # type: ignore[no-untyped-def]
            raise ValueError("hỏng")

    assert parse_thread_headers(Broken()) == ("", [])


def test_parse_email_fills_thread_fields(make_message: MessageFactory) -> None:
    msg = make_message()
    msg["In-Reply-To"] = "<p@x>"
    msg["References"] = "<r@x> <p@x>"
    parsed = parse_email(msg)
    assert parsed.in_reply_to == "<p@x>"
    assert parsed.reference_ids == ["<r@x>", "<p@x>"]


def test_parse_email_without_thread_headers(make_message: MessageFactory) -> None:
    parsed = parse_email(make_message())
    assert (parsed.in_reply_to, parsed.reference_ids) == ("", [])

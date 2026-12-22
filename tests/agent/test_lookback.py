"""Test `lookback_chain` (`classification_spec_v3.md` mục 4, 8).

Giả định đường import: `falcon.agent.classification.lookback` chứa `lookback_chain`, `MAX_LOOKBACK`.
"""

from falcon.agent.classification.lookback import MAX_LOOKBACK, lookback_chain

from falcon.backend.shipments.models import EmailView

from .classification_v3_data import at, mail


def _ids(chain: list[EmailView]) -> list[int]:
    return [e.id for e in chain]


def test_max_lookback_is_3() -> None:
    """Mục 4: MAX_LOOKBACK = 3."""
    assert MAX_LOOKBACK == 3


def test_first_email_has_empty_chain() -> None:
    """Mục 8: email đầu tiên của shipment -> rỗng."""
    emails = [mail(1, sent_at=at(1)), mail(2, sent_at=at(2))]
    assert lookback_chain(emails[0], emails) == []


def test_parent_by_in_reply_to_beats_time_order() -> None:
    """Mục 4 luật 1: cha theo In-Reply-To, kể cả khi không liền trước theo thời gian."""
    emails = [
        mail(1, sent_at=at(1)),
        mail(2, sent_at=at(2)),
        mail(3, sent_at=at(3)),
        mail(4, sent_at=at(4), in_reply_to="<m1@x>", refs=["<m1@x>"]),
    ]
    assert _ids(lookback_chain(emails[3], emails, limit=1)) == [1]


def test_chain_follows_parents_repeatedly() -> None:
    """Mục 4: chuỗi lặp luật bắt đầu từ email vừa lùi tới."""
    emails = [
        mail(1, sent_at=at(1)),
        mail(2, sent_at=at(2)),  # chen vào, không liên quan
        mail(3, sent_at=at(3), in_reply_to="<m1@x>", refs=["<m1@x>"]),
        mail(4, sent_at=at(4), in_reply_to="<m3@x>", refs=["<m1@x>", "<m3@x>"]),
    ]
    assert _ids(lookback_chain(emails[3], emails))[:2] == [3, 1]


def test_parent_outside_shipment_falls_back_to_same_thread_by_time() -> None:
    """Mục 4 luật 2: cha ngoài shipment -> email trước trong cùng thread theo thời gian."""
    emails = [
        mail(1, sent_at=at(1)),  # gốc thread
        mail(2, sent_at=at(2)),  # thread khác, nằm giữa theo thời gian
        mail(3, sent_at=at(3), in_reply_to="<gone@x>", refs=["<m1@x>"]),
    ]
    assert _ids(lookback_chain(emails[2], emails, limit=1)) == [1]


def test_no_headers_falls_back_to_whole_shipment_by_time() -> None:
    """Mục 4 luật 3: không cha, không thread chung -> email ngay trước theo thời gian."""
    emails = [mail(1, sent_at=at(1)), mail(2, sent_at=at(2)), mail(3, sent_at=at(3))]
    assert _ids(lookback_chain(emails[2], emails)) == [2, 1]


def test_time_tie_broken_by_id() -> None:
    """Mục 4: thứ tự theo (sent_at, id)."""
    same = at(1, 10)
    emails = [mail(5, sent_at=same), mail(7, sent_at=same), mail(6, sent_at=same)]
    assert _ids(lookback_chain(emails[1], emails)) == [6, 5]


def test_limit_default_is_three() -> None:
    """Mục 4/8: giới hạn 3."""
    emails = [mail(i, sent_at=at(i)) for i in range(1, 8)]
    assert _ids(lookback_chain(emails[-1], emails)) == [6, 5, 4]


def test_limit_param_respected() -> None:
    """Mục 4: tham số limit."""
    emails = [mail(i, sent_at=at(i)) for i in range(1, 8)]
    assert _ids(lookback_chain(emails[-1], emails, limit=2)) == [6, 5]
    assert lookback_chain(emails[-1], emails, limit=0) == []


def test_header_loop_stops_without_repeat() -> None:
    """Mục 4/8: vòng lặp header không tạo vòng lặp vô hạn hay email lặp."""
    emails = [
        mail(1, sent_at=at(1), in_reply_to="<m2@x>"),
        mail(2, sent_at=at(2), in_reply_to="<m1@x>"),
    ]
    ids = _ids(lookback_chain(emails[0], emails))
    assert len(ids) == len(set(ids))
    assert 1 not in ids
    assert set(ids) <= {2}


def test_reply_chain_excludes_self() -> None:
    """Mục 4: chuỗi cha liên tiếp, không chứa chính email."""
    emails = [mail(1, sent_at=at(1))] + [
        mail(i, sent_at=at(i), in_reply_to=f"<m{i - 1}@x>") for i in range(2, 6)
    ]
    ids = _ids(lookback_chain(emails[-1], emails))
    assert ids == [4, 3, 2]
    assert 5 not in ids


def test_is_pure_does_not_mutate_input() -> None:
    """Mục 4: pure; không đổi danh sách đầu vào."""
    emails = [mail(3, sent_at=at(3)), mail(1, sent_at=at(1)), mail(2, sent_at=at(2))]
    before = [e.id for e in emails]
    lookback_chain(emails[0], emails)
    assert [e.id for e in emails] == before

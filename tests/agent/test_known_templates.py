"""Test thu gọn mẫu pickup request."""

from falcon.agent.extraction.known_templates import PICKUP_REQUEST_MARKER, collapse_pickup_request
from falcon.agent.templates import render_pickup_request


def test_full_template_collapses_to_marker_and_keeps_variable_parts() -> None:
    body = render_pickup_request("Maria", "Kaapi Machines", "AE-1", "ORD-BOM").body
    expected = (
        f"Dear Maria,\n\nCNEE: Kaapi Machines\n\n{PICKUP_REQUEST_MARKER}\n\n"
        "[[IMAGE: ippc_mark_sample.jpg]]"
    )
    assert collapse_pickup_request(body) == expected


def test_trailing_spaces_and_nbsp_do_not_break_matching() -> None:
    body = render_pickup_request("Maria", "X", "AE-1", "ORD-BOM").body
    noisy = "\n".join(line.replace(" ", "\xa0 ", 1) + "   " for line in body.splitlines())
    assert PICKUP_REQUEST_MARKER in collapse_pickup_request(noisy)


def test_reply_quoting_few_template_lines_is_untouched() -> None:
    body = (
        "A) Total pieces (cardboard box, wooden skid, or wooden crate): 2 pallets\n"
        "B) Gross weight each piece, 652 lbs"
    )
    assert collapse_pickup_request(body) == body


def test_unrelated_body_is_untouched() -> None:
    assert collapse_pickup_request("Hello\nWeight 652 lbs") == "Hello\nWeight 652 lbs"

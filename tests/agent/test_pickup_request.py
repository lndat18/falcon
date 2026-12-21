"""Test mẫu email pickup request."""

import re
from html.parser import HTMLParser

from falcon.agent.templates import render_pickup_request


def test_render_fills_placeholders() -> None:
    draft = render_pickup_request("Maria", "Kaapi Machines", "AE-49471", "ORD-BOM")
    assert draft.subject == "CNEE: Kaapi Machines / PICK UP REQUEST / AE-49471 / ORD-BOM"
    assert draft.body.startswith("Dear Maria,\n\nCNEE: Kaapi Machines\n")
    assert "{" not in draft.body


def test_body_contains_all_questions() -> None:
    body = render_pickup_request("Maria", "X", "AE-1", "ORD-BOM").body
    for label in ("A) Total pieces", "J) Please CONFIRM", "2) Please advise your customer type"):
        assert label in body


def test_image_becomes_marker_and_file_exists() -> None:
    draft = render_pickup_request("Maria", "X", "AE-1", "ORD-BOM")
    assert "[[IMAGE: ippc_mark_sample.jpg]]" in draft.body
    assert "![" not in draft.body
    assert draft.inline_images["ippc_mark_sample.jpg"].is_file()


def test_body_has_no_trailing_spaces_and_keeps_last_paragraph() -> None:
    body = render_pickup_request("Maria", "X", "AE-1", "ORD-BOM").body
    assert all(line == line.rstrip() for line in body.splitlines())
    assert body.endswith("(See § 30.6(a)(17))")


def _visible_words(markup: str) -> list[str]:
    parser = _TextOnly()
    parser.feed(markup)
    return "".join(parser.parts).replace("\xa0", " ").split()


class _TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._skip = tag == "style"
        if tag in ("br", "div", "p"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def test_html_and_text_versions_say_the_same_words() -> None:
    draft = render_pickup_request("Maria", "Kaapi Machines", "AE-1", "ORD-BOM")
    text_words = re.sub(r"\[\[IMAGE: [^\]]+\]\]", " ", draft.body).split()
    assert _visible_words(draft.html) == text_words


def test_html_keeps_formatting_and_points_image_to_cid() -> None:
    draft = render_pickup_request("Maria", "A & B <Co>", "AE-1", "ORD-BOM")
    assert "background-color: rgb(0, 255, 255)" in draft.html
    assert 'src="cid:ippc_mark_sample.jpg"' in draft.html
    assert "A &amp; B &lt;Co&gt;" in draft.html
    assert "{{" not in draft.html

"""Test dựng input cho agent trích xuất từ email của shipment."""

from datetime import UTC, datetime

from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.agent.extraction import build_extraction_input
from falcon.backend.shipments import AttachmentInfo, EmailView, ShipmentDetail
from falcon.backend.shipments.models import SignatureFields
from falcon.backend.shipments.parties import Channel, Direction, PartyDirectory

SIGNATURE = "Laura Bennett\nTel: 312-555-0101\nAcme Group"


def _email(
    email_id: int,
    body: str,
    hour: int,
    sender: str = "laura@acme.example",
    attachments: list[AttachmentInfo] | None = None,
) -> EmailView:
    return EmailView(
        id=email_id,
        subject="Pickup AE-49471",
        from_addr=sender,
        from_name="Laura Bennett" if sender.startswith("laura") else "Ann",
        to_addrs=[],
        cc_addrs=[],
        sent_at=datetime(2026, 12, 8, hour, tzinfo=UTC),
        body_text=body,
        attachments=attachments or [],
    )


def _attachment(name: str, content_type: str, size: int = 100) -> AttachmentInfo:
    return AttachmentInfo(id=1, filename=name, content_type=content_type, size_bytes=size)


def test_emails_are_ordered_oldest_first() -> None:
    shipment = ShipmentDetail(code="AE-1", emails=[_email(2, "sau", 12), _email(1, "trước", 9)])
    assert [e.id for e in build_extraction_input(shipment).emails] == [1, 2]


def _signatures(emails: list[EmailView], fields: SignatureFields) -> dict[str, SignatureFields]:
    return {key: fields for key, _ in pending_blocks(emails, set())}


ACME = SignatureFields(company="Acme Group", phone="312-555-0101")


ACME_TEXT = "Laura Bennett\nEmail: laura@acme.example\nAcme Group\nTel: 312-555-0101"


def test_signature_replaced_by_compact_lines_in_every_email() -> None:
    emails = [_email(i, f"nội dung {i}\n\n{SIGNATURE}", 8 + i) for i in range(1, 5)]
    result = build_extraction_input(
        ShipmentDetail(code="AE-1", emails=emails), signatures=_signatures(emails, ACME)
    )
    for number, email in enumerate(result.emails, start=1):
        assert email.body == f"nội dung {number}"
        assert email.signature == ACME_TEXT
    assert result.render().count(f"\n--\n{ACME_TEXT}") == 4


def test_signature_block_stays_in_body_without_fields() -> None:
    """`cleaning_spec.md` mục 9: không có chữ ký rút gọn thì khối nằm lại cuối thân."""
    body = f"652 lbs\n\nRegards,\n{SIGNATURE}"
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=[_email(1, body, 9)]))
    (email,) = result.emails
    assert email.signature == ""
    assert email.body.startswith("652 lbs")
    for line in ("Regards,", "Tel: 312-555-0101", "Acme Group"):
        assert line in email.body
    assert "--" not in result.render().splitlines()


BAYLINK_SIGNATURE = (
    "Regards,\nAnn\nBAYLINK SHIPPING INC.\n1 SAMPLE AVE, SUITE 100\n"
    "SPRINGFIELD, NY 10000 USA\nTel: 1-212-555-0100"
)


def test_internal_sender_signature_same_format() -> None:
    """`cleaning_spec.md` mục 1, 9: nhân viên Baylink cùng định dạng."""
    email = _email(1, f"nội dung\n\n{BAYLINK_SIGNATURE}", 9, sender="ann@baylinkusa.com")
    fields = SignatureFields(
        company="BAYLINK SHIPPING INC.",
        address="1 SAMPLE AVE, SUITE 100\nSPRINGFIELD, NY 10000 USA",
        phone="1-212-555-0100",
    )
    result = build_extraction_input(
        ShipmentDetail(code="AE-1", emails=[email]), signatures=_signatures([email], fields)
    )
    compact = (
        "Ann\nEmail: ann@baylinkusa.com\nBAYLINK SHIPPING INC.\n"
        "1 SAMPLE AVE, SUITE 100 SPRINGFIELD, NY 10000 USA\nTel: 1-212-555-0100"
    )
    assert result.emails[0].signature == compact
    assert result.emails[0].body == "nội dung"
    text = result.render()
    assert f"\n--\n{compact}" in text
    assert "Regards," not in text


def test_internal_sender_keeps_signature_block_without_fields() -> None:
    """`cleaning_spec.md` mục 5, 9."""
    email = _email(1, f"nội dung\n\n{BAYLINK_SIGNATURE}", 9, sender="ann@baylinkusa.com")
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=[email]))
    assert result.emails[0].signature == ""
    for line in BAYLINK_SIGNATURE.splitlines():
        assert line in result.emails[0].body


def test_media_refs_and_disclaimers_removed() -> None:
    """`cleaning_spec.md` mục 4.1, 4.3, 6."""
    body = "652 lbs [cid:image001.png@01DB]\n\nCONFIDENTIALITY NOTICE: SECRET-NOTICE."
    text = build_extraction_input(ShipmentDetail(code="AE-1", emails=[_email(1, body, 9)])).render()
    assert "652 lbs" in text
    assert "[cid:" not in text
    assert "SECRET-NOTICE" not in text


def test_webmail_quote_goes_to_quoted_extra() -> None:
    """`cleaning_spec.md` mục 1, 4.2: dòng trích dẫn chưa từng thấy vẫn được giữ."""
    body = "OK.\n\nSender: Ann\nSend Time: Monday\nSubject: AE-1\n\nOriginal: 2649 lbs"
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=[_email(1, body, 9)]))
    assert result.emails[0].body == "OK."
    assert "2649 lbs" in result.emails[0].quoted_extra


def test_quote_of_known_email_is_dropped() -> None:
    first = _email(1, "Pallet 1: 652 lbs\nDims 48x40x31", 9)
    reply = _email(
        2, "OK, booked.\n\nFrom: Laura\nSent: Mon\nTo: Ann\n\nPallet 1: 652 lbs\nDims 48x40x31", 10
    )
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=[first, reply]))
    assert result.emails[1].body == "OK, booked."
    assert "652" not in result.emails[1].quoted_extra


def test_quote_of_unknown_email_is_kept_once() -> None:
    quote = "\n\nFrom: Laura\nSent: Mon\nTo: Ann\n\nOriginal pallets: 2 / 2649 lbs"
    emails = [_email(1, "reply 1" + quote, 9), _email(2, "reply 2" + quote, 10)]
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=emails))
    assert "2649 lbs" in result.emails[0].quoted_extra
    assert "2649 lbs" not in result.emails[1].quoted_extra


def test_documents_skip_images_and_repeats() -> None:
    pdf = _attachment("199926\xa0SLI.pdf", "application/pdf", 500)
    logo = _attachment("image001.png", "image/png")
    emails = [
        _email(1, "a", 9, attachments=[pdf, logo]),
        _email(2, "b", 10, attachments=[pdf, _attachment("PL.pdf", "application/pdf", 600)]),
    ]
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=emails))
    assert result.emails[0].documents == ["199926 SLI.pdf"]
    assert result.emails[1].documents == ["PL.pdf"]


def test_render_contains_code_ids_and_documents() -> None:
    pdf = _attachment("SLI.pdf", "application/pdf")
    shipment = ShipmentDetail(code="AE-1", emails=[_email(7, "652 lbs", 9, attachments=[pdf])])
    text = build_extraction_input(shipment).render()
    assert text.startswith('<shipment code="AE-1"')
    assert '<email id="7"' in text
    assert 'documents="SLI.pdf"' in text
    assert "652 lbs" in text
    assert text.endswith("</shipment>")


def test_quote_with_only_headers_is_dropped() -> None:
    first = _email(1, "Pallet 1: 652 lbs", 9)
    header = "From: Ann\nDate: 2026-12-07\nTo: laura@acme.example\nSubject: Pickup\n\n"
    reply = _email(2, "OK.\n\nFrom: Ann\nSent: Mon\nTo: Laura\n" + header + "Pallet 1: 652 lbs", 10)
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=[first, reply]))
    assert result.emails[1].quoted_extra == ""


def test_emails_get_channel_and_direction_in_render() -> None:
    directory = PartyDirectory(
        domains={"baylink.example": Channel.INTERNAL, "acme.example": Channel.SHIPPER}
    )
    email = _email(1, "hi", 9, sender="ann@baylink.example")
    email = email.model_copy(update={"to_addrs": ["laura@acme.example"]})
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=[email]), parties=directory)
    assert (result.emails[0].channel, result.emails[0].direction) == (
        Channel.SHIPPER,
        Direction.OUT,
    )
    assert 'channel="shipper" direction="out"' in result.render()


def test_near_identical_emails_keep_their_body() -> None:
    """`cleaning_spec.md` mục 4.4: thư gần giống nhau không có câu chào không bị cắt hết thân."""
    body = "Cargo arrived at the warehouse.\nWe will update you."
    emails = [_email(i, body, 8 + i, sender="ann@baylinkusa.com") for i in (1, 2, 3)]
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=emails))
    for email in result.emails:
        assert email.body == body
        assert email.signature == ""

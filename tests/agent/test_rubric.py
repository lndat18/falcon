"""Test `falcon.agent.classification.rubric` (`rubric_spec.md` mục 3, 4, 9).

Lỗi định dạng được phép phát hiện ở `parse_rubric` hoặc `validate_rubric`, nên test gọi cả hai.
"""

import os
from datetime import datetime
from pathlib import Path

import pytest

from falcon.agent.classification.rubric import (
    MAX_RUBRIC_CHARS,
    RULE_ID,
    Rubric,
    RubricError,
    forbidden_terms,
    load_rubric,
    next_version,
    parse_rubric,
    save_rubric,
    validate_rubric,
)
from falcon.backend.shipments.parties import Channel, PartyDirectory

from .classification_v3_data import mail
from .rubric_data import front_matter, rubric_body, rubric_text


def _check(text: str, forbidden: tuple[str, ...] = (), previous: Rubric | None = None) -> None:
    validate_rubric(parse_rubric(text), forbidden, previous)


# --- hằng số ---


def test_max_rubric_chars() -> None:
    """Mục 4."""
    assert MAX_RUBRIC_CHARS == 24_000


@pytest.mark.parametrize(
    "group", ["shipper", "agency", "airline", "warehouse", "trucker", "internal", "any"]
)
def test_rule_id_matches_all_groups(group: str) -> None:
    """Mục 3, 4: 6 nhóm và `[any]`."""
    match = RULE_ID.match(f"### R12 [{group}] Tên luật")
    assert match is not None
    assert match.group(1) == "R12"
    assert match.group(2) == group


# --- parse / validate ---


def test_parse_valid_rubric() -> None:
    """Mục 4: rubric hợp lệ; `rule_ids` theo thứ tự xuất hiện."""
    body = rubric_body((("R3", "any"), ("R1", "shipper"), ("R10", "trucker")))
    rubric = parse_rubric(rubric_text(body, version="v002", parent="v001"))
    validate_rubric(rubric, [])
    assert rubric.meta.version == "v002"
    assert rubric.meta.parent == "v001"
    assert isinstance(rubric.meta.created, datetime)
    assert rubric.meta.model == "opus"
    assert rubric.meta.dev_shipments == 7
    assert rubric.meta.dev_emails == 175
    assert rubric.rule_ids == ["R3", "R1", "R10"]
    assert "# Rubric phân loại email" in rubric.body
    assert "dev_emails" not in rubric.body


def test_parse_null_parent() -> None:
    """Mục 3: `parent` null ở v001."""
    assert parse_rubric(rubric_text()).meta.parent is None


def test_missing_front_matter_is_error() -> None:
    """Mục 4.1."""
    with pytest.raises(RubricError):
        _check(rubric_body())


@pytest.mark.parametrize("field", ["version", "created", "model", "dev_shipments", "dev_emails"])
def test_front_matter_missing_field_is_error(field: str) -> None:
    """Mục 4.1: thiếu trường."""
    meta = front_matter()
    del meta[field]
    with pytest.raises(RubricError):
        _check(rubric_text(meta=meta))


@pytest.mark.parametrize(
    ("field", "value"),
    [("dev_emails", "nhiều"), ("dev_shipments", "bảy"), ("created", "hôm qua")],
)
def test_front_matter_wrong_type_is_error(field: str, value: str) -> None:
    """Mục 4.1: sai kiểu."""
    meta = front_matter() | {field: value}
    with pytest.raises(RubricError):
        _check(rubric_text(meta=meta))


def test_no_rules_is_error() -> None:
    """Mục 4.2: không có luật nào."""
    with pytest.raises(RubricError):
        _check(rubric_text(rubric_body(())))


def test_duplicate_rule_id_is_error() -> None:
    """Mục 4.2: mã trùng."""
    body = rubric_body((("R1", "shipper"), ("R1", "trucker")))
    with pytest.raises(RubricError):
        _check(rubric_text(body))


@pytest.mark.parametrize(
    "line",
    ["### R9 trucker thiếu ngoặc", "### R9 [pilot] nhóm lạ", "### R9[trucker] thiếu cách"],
)
def test_malformed_rule_line_is_error(line: str) -> None:
    """Mục 4.2: dòng `### R...` sai khuôn, dù vẫn có luật đúng khác."""
    with pytest.raises(RubricError):
        _check(rubric_text(rubric_body(extra=line)))


def test_new_code_after_previous_max_is_ok() -> None:
    """Mục 3, 4.3: giữ mã cũ, xóa luật, luật mới lấy số lớn nhất + 1."""
    previous = parse_rubric(
        rubric_text(rubric_body((("R1", "shipper"), ("R2", "trucker"), ("R3", "agency"))))
    )
    body = rubric_body((("R1", "shipper"), ("R3", "agency"), ("R4", "airline")))
    _check(rubric_text(body, version="v002", parent="v001"), previous=previous)


def test_reusing_deleted_code_is_error() -> None:
    """Mục 4.3: previous có R1, R3 (R2 đã xóa) thì không được dùng lại R2."""
    previous = parse_rubric(rubric_text(rubric_body((("R1", "shipper"), ("R3", "agency")))))
    body = rubric_body((("R1", "shipper"), ("R2", "trucker"), ("R3", "agency")))
    with pytest.raises(RubricError):
        _check(rubric_text(body, version="v002", parent="v001"), previous=previous)


def test_body_over_limit_is_error() -> None:
    """Mục 4.4."""
    with pytest.raises(RubricError):
        _check(rubric_text(rubric_body(extra="x" * (MAX_RUBRIC_CHARS + 1))))


def test_body_under_limit_is_ok() -> None:
    """Mục 4.4."""
    _check(rubric_text(rubric_body(extra="x" * (MAX_RUBRIC_CHARS - 2_000))))


def test_forbidden_term_is_error_case_insensitive() -> None:
    """Mục 4.5: domain khách, khác hoa thường."""
    text = rubric_text(rubric_body(extra="Gửi từ ExAmPle-Freight.COM"))
    with pytest.raises(RubricError):
        _check(text, forbidden=("example-freight.com",))


def test_forbidden_term_with_uppercase_in_list() -> None:
    """Mục 4.5: không phân biệt hoa thường ở cả mục cấm."""
    text = rubric_text(rubric_body(extra="hỏi zelda"))
    with pytest.raises(RubricError):
        _check(text, forbidden=("Zelda",))


def test_baylink_and_public_domains_are_not_errors() -> None:
    """Mục 4, 9: domain Baylink và domain công cộng không phải tên khách."""
    emails = [
        mail(1, sender="ops@baylinkusa.com", to=["someone@gmail.com"], cc=["x@baylinkusa.com"])
    ]
    terms = forbidden_terms(emails, PartyDirectory())
    text = rubric_text(rubric_body(extra="Địa chỉ baylinkusa.com hay gmail.com."))
    validate_rubric(parse_rubric(text), terms)


def test_error_message_does_not_copy_body() -> None:
    """Mục 4 (RubricError): thông điệp không chép nội dung."""
    text = rubric_text(rubric_body(extra="SECRET-LINE-XYZ example-freight.com"))
    with pytest.raises(RubricError) as caught:
        _check(text, forbidden=("example-freight.com",))
    assert "SECRET-LINE-XYZ" not in str(caught.value)


def test_rubric_error_is_value_error() -> None:
    """Mục 4."""
    assert issubclass(RubricError, ValueError)


# --- forbidden_terms ---


def _terms(**kwargs: object) -> set[str]:
    directory = kwargs.pop("directory", PartyDirectory())
    emails = [mail(1, **kwargs)]  # type: ignore[arg-type]
    return {t.lower() for t in forbidden_terms(emails, directory)}  # type: ignore[arg-type]


def test_forbidden_terms_addresses_and_domains_from_all_headers() -> None:
    """Mục 4: địa chỉ và domain trong From/To/Cc."""
    terms = _terms(sender="Ann@From-Co.example", to=["bo@to-co.example"], cc=["cy@cc-co.example"])
    assert {"ann@from-co.example", "bo@to-co.example", "cy@cc-co.example"} <= terms
    assert {"from-co.example", "to-co.example", "cc-co.example"} <= terms


def test_forbidden_terms_include_directory_entries() -> None:
    """Mục 4: mọi mục trong bảng tra, kể cả không có trong email."""
    directory = PartyDirectory(
        domains={"listed.example": Channel.AGENCY},
        addresses={"solo@other.example": Channel.TRUCKER},
    )
    terms = _terms(directory=directory)
    assert {"listed.example", "solo@other.example"} <= terms


def test_forbidden_terms_display_names_from_all_headers() -> None:
    """Mục 4: tên hiển thị từ 4 ký tự."""
    terms = _terms(from_name="Zelda", to_names=["Quorn"], cc=["c@c.example"], cc_names=["Yusuf"])
    assert {"zelda", "quorn", "yusuf"} <= terms


def test_forbidden_terms_full_name_is_caught() -> None:
    """Mục 4: rubric chép họ tên đầy đủ bị chặn."""
    terms = _terms(from_name="Zelda Quorn")
    assert any(t in "zelda quorn" and len(t) >= 4 for t in terms)


@pytest.mark.parametrize("name", ["Bo", "Ann", "Team", "Cargo", "Logistics", "Export"])
def test_forbidden_terms_skip_short_and_common_names(name: str) -> None:
    """Mục 4: bỏ tên ngắn và từ chung."""
    assert name.lower() not in _terms(from_name=name)


def test_forbidden_terms_skip_baylink_and_public_domains() -> None:
    """Mục 4: loại domain Baylink và công cộng; địa chỉ lẻ ở domain công cộng vẫn cấm."""
    terms = _terms(sender="ops@baylinkusa.com", to=["driver@gmail.com"], cc=["x@yahoo.com"])
    assert not {"baylinkusa.com", "gmail.com", "yahoo.com"} & terms
    assert "driver@gmail.com" in terms


# --- next_version / save / load ---


def test_next_version_missing_folder(tmp_path: Path) -> None:
    """Mục 4."""
    assert next_version(tmp_path / "nope") == "v001"


def test_next_version_empty_folder(tmp_path: Path) -> None:
    """Mục 4."""
    assert next_version(tmp_path) == "v001"


def test_next_version_uses_max(tmp_path: Path) -> None:
    """Mục 4, 9: v001 và v003 -> v004."""
    (tmp_path / "v001.md").write_text("x", encoding="utf-8")
    (tmp_path / "v003.md").write_text("x", encoding="utf-8")
    assert next_version(tmp_path) == "v004"


def test_next_version_ignores_domains_json(tmp_path: Path) -> None:
    """Mục 9."""
    (tmp_path / "v001.md").write_text("x", encoding="utf-8")
    (tmp_path / "v009.domains.json").write_text("{}", encoding="utf-8")
    assert next_version(tmp_path) == "v002"


def test_save_then_load_round_trip(tmp_path: Path) -> None:
    """Mục 3, 4."""
    rubric = parse_rubric(rubric_text(version="v002", parent="v001"))
    path = save_rubric(rubric, tmp_path)
    assert path == tmp_path / "v002.md"
    assert path.read_text(encoding="utf-8").startswith("---\n")
    loaded = load_rubric(tmp_path, "v002")
    assert loaded.meta == rubric.meta
    assert loaded.rule_ids == rubric.rule_ids
    assert loaded.body.strip() == rubric.body.strip()
    assert [p.name for p in tmp_path.iterdir()] == ["v002.md"]


def test_save_never_overwrites(tmp_path: Path) -> None:
    """Mục 4, 9."""
    (tmp_path / "v001.md").write_text("ORIGINAL", encoding="utf-8")
    with pytest.raises(FileExistsError):
        save_rubric(parse_rubric(rubric_text()), tmp_path)
    assert (tmp_path / "v001.md").read_text(encoding="utf-8") == "ORIGINAL"
    assert [p.name for p in tmp_path.iterdir()] == ["v001.md"]


def test_save_failure_leaves_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mục 4: ghi nguyên tử (file tạm rồi rename); lỗi lúc đổi tên không để lại file."""
    rubric = parse_rubric(rubric_text())

    def boom(*args: object, **kwargs: object) -> None:
        raise OSError("disk")

    for target, name in [(os, "replace"), (os, "rename"), (os, "link")]:
        monkeypatch.setattr(target, name, boom)
    for name in ("replace", "rename", "hardlink_to"):
        monkeypatch.setattr(Path, name, boom)
    with pytest.raises(OSError):
        save_rubric(rubric, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_load_missing_file(tmp_path: Path) -> None:
    """Mục 4."""
    with pytest.raises(FileNotFoundError):
        load_rubric(tmp_path, "v001")


def test_load_bad_content(tmp_path: Path) -> None:
    """Mục 4."""
    (tmp_path / "v001.md").write_text("không phải rubric", encoding="utf-8")
    with pytest.raises(RubricError):
        load_rubric(tmp_path, "v001")

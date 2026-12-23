"""Test `falcon.backend.shipments.parties_edit` (`parties_edit_spec.md` mục 5, 6).

`entry_for` và `plan_auto_add` là hàm thuần; `add_party_entry` / `remove_party_entry` chạy trên
file tạm. Bản mẫu bên dưới có cùng kiểu comment với `parties.toml` thật (comment đầu section,
comment trong mảng nhiều dòng, mảng một dòng) nhưng không chứa dữ liệu khách.
"""

import os
import re
import tomllib
from pathlib import Path

import pytest
from falcon.backend.shipments.parties_edit import (
    PUBLIC_EMAIL_DOMAINS,
    AlreadyKnownError,
    AutoPlan,
    InvalidEntryError,
    PartyEditError,
    PartyEntry,
    add_party_entry,
    entry_for,
    plan_auto_add,
    remove_party_entry,
)
from pydantic import ValidationError

from falcon.backend.shipments.parties import Channel, load_party_directory

SAMPLE = """\
# Bên gửi hàng và kho/3PL của họ
[shipper]
# domain công ty
domains = [
    "acme.example",  # kho chính
    # comment nằm giữa mảng
    "beta.example",
]
addresses = ["boss@gmail.com"]  # địa chỉ lẻ

# Đại lý nước đến
[agency]
domains = ["agency.example"]
"""


@pytest.fixture
def parties_file(tmp_path: Path) -> Path:
    path = tmp_path / "parties.toml"
    path.write_text(SAMPLE, encoding="utf-8")
    return path


def _domain(value: str, party: Channel = Channel.TRUCKER) -> PartyEntry:
    return PartyEntry(kind="domain", value=value, party=party)


def _address(value: str, party: Channel = Channel.TRUCKER) -> PartyEntry:
    return PartyEntry(kind="address", value=value, party=party)


def _comments(text: str) -> list[str]:
    return re.findall(r"#[^\n]*", text)


# --- hằng số và kiểu ---


@pytest.mark.parametrize(
    "domain",
    [
        "gmail.com",
        "yahoo.com",
        "outlook.com",
        "hotmail.com",
        "icloud.com",
        "aol.com",
        "qq.com",
        "163.com",
        "126.com",
        "proton.me",
        "protonmail.com",
    ],
)
def test_public_domains_include_required(domain: str) -> None:
    assert domain in PUBLIC_EMAIL_DOMAINS


def test_party_entry_is_frozen() -> None:
    entry = _domain("x.example")
    with pytest.raises(ValidationError):
        entry.value = "y.example"  # type: ignore[misc]


def test_party_entry_rejects_bad_kind() -> None:
    with pytest.raises(ValidationError):
        PartyEntry(kind="subdomain", value="x.example", party=Channel.AGENCY)  # type: ignore[arg-type]


def test_error_hierarchy() -> None:
    assert issubclass(InvalidEntryError, PartyEditError)
    assert issubclass(InvalidEntryError, ValueError)
    assert issubclass(AlreadyKnownError, PartyEditError)


# --- entry_for (mục 5, 6) ---


def test_entry_for_company_address_gives_domain() -> None:
    assert entry_for("dispatch@texasalmet.com", Channel.TRUCKER) == _domain("texasalmet.com")


def test_entry_for_normalizes_case_and_whitespace() -> None:
    assert entry_for("  Dispatch@TexasAlmet.COM ", Channel.TRUCKER) == _domain("texasalmet.com")


def test_entry_for_keeps_subdomain_without_rollup() -> None:
    assert entry_for("a@mail.acme.example", Channel.SHIPPER) == _domain(
        "mail.acme.example", Channel.SHIPPER
    )


@pytest.mark.parametrize("public", ["gmail.com", "qq.com", "proton.me", "163.com"])
def test_entry_for_public_domain_gives_address(public: str) -> None:
    assert entry_for(f"Bob@{public}", Channel.AGENCY) == _address(f"bob@{public}", Channel.AGENCY)


def test_entry_for_carries_party() -> None:
    assert entry_for("a@x.example", Channel.AIRLINE).party is Channel.AIRLINE


@pytest.mark.parametrize(
    "bad",
    ["", "nodomain", "a@b", "a b@x.example", "a@x .example", "@x.example"],
)
def test_entry_for_malformed_raises(bad: str) -> None:
    with pytest.raises(InvalidEntryError):
        entry_for(bad, Channel.TRUCKER)


def test_entry_for_baylink_domain_raises() -> None:
    with pytest.raises(InvalidEntryError):
        entry_for("ops@baylinkusa.com", Channel.TRUCKER)


def test_invalid_entry_error_is_value_error() -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        entry_for("nodomain", Channel.TRUCKER)


# --- plan_auto_add (mục 5, 6) ---


def test_plan_no_addresses_is_none() -> None:
    assert plan_auto_add([], Channel.TRUCKER) == AutoPlan(status="none", entries=[])


def test_plan_one_key_adds() -> None:
    plan = plan_auto_add(["d@texasalmet.com"], Channel.TRUCKER)
    assert plan.status == "add"
    assert plan.entries == [_domain("texasalmet.com")]


def test_plan_two_addresses_same_domain_is_one_key() -> None:
    plan = plan_auto_add(["a@same.example", "B@Same.Example"], Channel.AGENCY)
    assert plan.status == "add"
    assert plan.entries == [_domain("same.example", Channel.AGENCY)]


def test_plan_two_keys_asks_in_order() -> None:
    plan = plan_auto_add(["a@one.example", "b@two.example"], Channel.TRUCKER)
    assert plan.status == "ask"
    assert plan.entries == [_domain("one.example"), _domain("two.example")]


def test_plan_public_plus_company_is_two_keys_ask() -> None:
    plan = plan_auto_add(["bob@gmail.com", "a@corp.example"], Channel.SHIPPER)
    assert plan.status == "ask"
    assert plan.entries == [
        _address("bob@gmail.com", Channel.SHIPPER),
        _domain("corp.example", Channel.SHIPPER),
    ]


def test_plan_two_public_addresses_same_domain_are_two_keys() -> None:
    plan = plan_auto_add(["a@gmail.com", "b@gmail.com"], Channel.SHIPPER)
    assert plan.status == "ask"
    assert [e.value for e in plan.entries] == ["a@gmail.com", "b@gmail.com"]


def test_plan_single_public_address_adds_address() -> None:
    plan = plan_auto_add(["bob@gmail.com"], Channel.SHIPPER)
    assert plan.status == "add"
    assert plan.entries == [_address("bob@gmail.com", Channel.SHIPPER)]


def test_plan_internal_always_asks_even_with_one_key() -> None:
    plan = plan_auto_add(["a@corp.example"], Channel.INTERNAL)
    assert plan.status == "ask"
    assert plan.entries == [_domain("corp.example", Channel.INTERNAL)]


def test_plan_drops_malformed_and_baylink() -> None:
    plan = plan_auto_add(["junk", "ops@baylinkusa.com", "a@corp.example"], Channel.TRUCKER)
    assert plan.status == "add"
    assert plan.entries == [_domain("corp.example")]


def test_plan_only_invalid_is_none() -> None:
    plan = plan_auto_add(["junk", "ops@baylinkusa.com"], Channel.TRUCKER)
    assert plan == AutoPlan(status="none", entries=[])


def test_plan_dedupes_keeping_order() -> None:
    plan = plan_auto_add(["b@two.example", "a@one.example", "c@two.example"], Channel.TRUCKER)
    assert plan.entries == [_domain("two.example"), _domain("one.example")]


def test_plan_is_frozen() -> None:
    plan = plan_auto_add([], Channel.TRUCKER)
    with pytest.raises(ValidationError):
        plan.status = "ask"  # type: ignore[misc]


# --- add_party_entry ---


def test_add_to_existing_multiline_array_and_load(parties_file: Path) -> None:
    add_party_entry(_domain("new.example", Channel.SHIPPER), path=parties_file)
    data = tomllib.loads(parties_file.read_text(encoding="utf-8"))
    assert data["shipper"]["domains"] == ["acme.example", "beta.example", "new.example"]
    directory = load_party_directory(parties_file)
    assert directory.channel_of("x@new.example") is Channel.SHIPPER


def test_add_to_single_line_array(parties_file: Path) -> None:
    add_party_entry(_domain("agency2.example", Channel.AGENCY), path=parties_file)
    data = tomllib.loads(parties_file.read_text(encoding="utf-8"))
    assert data["agency"]["domains"] == ["agency.example", "agency2.example"]


def test_add_address_to_existing_addresses_array(parties_file: Path) -> None:
    add_party_entry(_address("ceo@gmail.com", Channel.SHIPPER), path=parties_file)
    data = tomllib.loads(parties_file.read_text(encoding="utf-8"))
    assert data["shipper"]["addresses"] == ["boss@gmail.com", "ceo@gmail.com"]
    assert load_party_directory(parties_file).channel_of("ceo@gmail.com") is Channel.SHIPPER


def test_add_creates_missing_array(parties_file: Path) -> None:
    add_party_entry(_address("agent@gmail.com", Channel.AGENCY), path=parties_file)
    data = tomllib.loads(parties_file.read_text(encoding="utf-8"))
    assert data["agency"]["addresses"] == ["agent@gmail.com"]
    assert data["agency"]["domains"] == ["agency.example"]


def test_add_creates_missing_section(parties_file: Path) -> None:
    add_party_entry(_domain("texasalmet.com", Channel.TRUCKER), path=parties_file)
    data = tomllib.loads(parties_file.read_text(encoding="utf-8"))
    assert data["trucker"]["domains"] == ["texasalmet.com"]
    assert load_party_directory(parties_file).channel_of("d@texasalmet.com") is Channel.TRUCKER


def test_add_creates_new_file(tmp_path: Path) -> None:
    path = tmp_path / "new_parties.toml"
    add_party_entry(_domain("texasalmet.com", Channel.TRUCKER), path=path)
    assert path.is_file()
    assert tomllib.loads(path.read_text(encoding="utf-8")) == {
        "trucker": {"domains": ["texasalmet.com"]}
    }


def test_add_normalizes_value(parties_file: Path) -> None:
    add_party_entry(_domain("  Texas.COM ", Channel.TRUCKER), path=parties_file)
    assert load_party_directory(parties_file).channel_of("a@texas.com") is Channel.TRUCKER
    assert "Texas.COM" not in parties_file.read_text(encoding="utf-8")


def test_add_keeps_comments_and_untouched_lines(parties_file: Path) -> None:
    before = parties_file.read_text(encoding="utf-8")
    add_party_entry(_domain("new.example", Channel.SHIPPER), path=parties_file)
    after = parties_file.read_text(encoding="utf-8")
    for comment in _comments(before):
        assert comment in after
    # Section agency không bị đụng: các dòng còn nguyên, đúng thứ tự.
    assert after.index("# Đại lý nước đến") > after.index('addresses = ["boss@gmail.com"]')
    assert '[agency]\ndomains = ["agency.example"]' in after
    # Thứ tự các giá trị cũ không đổi.
    assert (
        after.index('"acme.example"') < after.index('"beta.example"') < after.index('"new.example"')
    )


def test_add_with_note_writes_comment_and_still_parses(parties_file: Path) -> None:
    add_party_entry(
        _domain("new.example", Channel.SHIPPER), path=parties_file, note="2026-12-23 AE-49270"
    )
    text = parties_file.read_text(encoding="utf-8")
    assert "# 2026-12-23 AE-49270" in text
    for line in text.splitlines():
        if "new.example" in line:
            assert "2026-12-23 AE-49270" in line  # comment cùng dòng
    assert load_party_directory(parties_file).channel_of("a@new.example") is Channel.SHIPPER


def test_add_known_domain_raises_with_existing(parties_file: Path) -> None:
    before = parties_file.read_bytes()
    with pytest.raises(AlreadyKnownError) as info:
        add_party_entry(_domain("acme.example", Channel.TRUCKER), path=parties_file)
    assert info.value.existing is Channel.SHIPPER
    assert parties_file.read_bytes() == before


def test_add_same_party_already_known_still_raises(parties_file: Path) -> None:
    with pytest.raises(AlreadyKnownError) as info:
        add_party_entry(_domain("acme.example", Channel.SHIPPER), path=parties_file)
    assert info.value.existing is Channel.SHIPPER


def test_add_subdomain_of_known_domain_raises(parties_file: Path) -> None:
    before = parties_file.read_bytes()
    with pytest.raises(AlreadyKnownError) as info:
        add_party_entry(_domain("mail.acme.example", Channel.TRUCKER), path=parties_file)
    assert info.value.existing is Channel.SHIPPER
    assert parties_file.read_bytes() == before


def test_add_address_under_known_domain_raises(parties_file: Path) -> None:
    with pytest.raises(AlreadyKnownError) as info:
        add_party_entry(_address("x@acme.example", Channel.TRUCKER), path=parties_file)
    assert info.value.existing is Channel.SHIPPER


def test_add_known_address_raises(parties_file: Path) -> None:
    with pytest.raises(AlreadyKnownError):
        add_party_entry(_address("boss@gmail.com", Channel.TRUCKER), path=parties_file)


def test_add_preserves_file_mode_and_leaves_no_temp_files(parties_file: Path) -> None:
    parties_file.chmod(0o640)
    add_party_entry(_domain("new.example", Channel.SHIPPER), path=parties_file)
    assert parties_file.stat().st_mode & 0o777 == 0o640
    assert [p.name for p in parties_file.parent.iterdir()] == ["parties.toml"]


def test_add_default_path_uses_parties_file_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "env_parties.toml"
    monkeypatch.setenv("PARTIES_FILE", str(path))
    add_party_entry(_domain("texasalmet.com", Channel.TRUCKER))
    assert load_party_directory().channel_of("a@texasalmet.com") is Channel.TRUCKER


def test_add_write_error_propagates_oserror(tmp_path: Path) -> None:
    blocker = tmp_path / "afile"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):  # noqa: PT011
        add_party_entry(_domain("x.example"), path=blocker / "parties.toml")


@pytest.mark.skipif(os.geteuid() == 0, reason="root bỏ qua quyền ghi")
def test_add_to_readonly_directory_raises_oserror(parties_file: Path) -> None:
    parties_file.parent.chmod(0o555)
    try:
        with pytest.raises(OSError):  # noqa: PT011
            add_party_entry(_domain("new.example", Channel.SHIPPER), path=parties_file)
    finally:
        parties_file.parent.chmod(0o755)


# --- remove_party_entry ---


def test_remove_added_entry_returns_true_and_restores_file(parties_file: Path) -> None:
    before = parties_file.read_text(encoding="utf-8")
    entry = _domain("new.example", Channel.SHIPPER)
    add_party_entry(entry, path=parties_file, note="2026-12-23 AE-1")
    assert remove_party_entry(entry, path=parties_file) is True
    assert parties_file.read_text(encoding="utf-8") == before


def test_remove_from_single_line_array_round_trip(parties_file: Path) -> None:
    before = parties_file.read_text(encoding="utf-8")
    entry = _domain("agency2.example", Channel.AGENCY)
    add_party_entry(entry, path=parties_file)
    assert remove_party_entry(entry, path=parties_file) is True
    assert parties_file.read_text(encoding="utf-8") == before


def test_remove_drops_note_comment(parties_file: Path) -> None:
    entry = _domain("new.example", Channel.SHIPPER)
    add_party_entry(entry, path=parties_file, note="2026-12-23 AE-49270")
    remove_party_entry(entry, path=parties_file)
    assert "AE-49270" not in parties_file.read_text(encoding="utf-8")


def test_remove_existing_original_entry_keeps_other_comments(parties_file: Path) -> None:
    assert remove_party_entry(_domain("beta.example", Channel.SHIPPER), path=parties_file)
    text = parties_file.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    assert data["shipper"]["domains"] == ["acme.example"]
    assert "# Bên gửi hàng và kho/3PL của họ" in text
    assert "# Đại lý nước đến" in text
    assert "# domain công ty" in text
    assert "# kho chính" in text


def test_remove_no_match_returns_false_and_file_unchanged(parties_file: Path) -> None:
    before = parties_file.read_bytes()
    assert remove_party_entry(_domain("nope.example", Channel.SHIPPER), path=parties_file) is False
    assert parties_file.read_bytes() == before


def test_remove_wrong_section_returns_false(parties_file: Path) -> None:
    before = parties_file.read_bytes()
    assert remove_party_entry(_domain("acme.example", Channel.AGENCY), path=parties_file) is False
    assert parties_file.read_bytes() == before


def test_remove_wrong_kind_returns_false(parties_file: Path) -> None:
    before = parties_file.read_bytes()
    assert remove_party_entry(_address("acme.example", Channel.SHIPPER), path=parties_file) is False
    assert parties_file.read_bytes() == before


def test_remove_missing_file_returns_false(tmp_path: Path) -> None:
    path = tmp_path / "none.toml"
    assert remove_party_entry(_domain("x.example"), path=path) is False


def test_remove_last_element_keeps_empty_array_and_section(parties_file: Path) -> None:
    assert remove_party_entry(_domain("agency.example", Channel.AGENCY), path=parties_file)
    data = tomllib.loads(parties_file.read_text(encoding="utf-8"))
    assert data["agency"]["domains"] == []
    assert "# Đại lý nước đến" in parties_file.read_text(encoding="utf-8")
    assert load_party_directory(parties_file).channel_of("a@agency.example") is None

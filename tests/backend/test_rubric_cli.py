"""Test `falcon rubric distill|check|domains` và `parties llm-eval --rubric` (`rubric_spec.md`).

Giả định về chỗ ghép: `falcon.cli` dùng các tên `make_dict_connection`, `pending_migrations`,
`GoldRepository`, `ShipmentRepository`, `SignatureRepository`, `distill_with_claude`,
`make_claude_classify_fn`.
Bảng tra và `DATA_DIR` là file tạm (`PARTIES_FILE`, `DATA_DIR`): không đụng file thật. File lỗi cho
`--errors` luôn do chính `llm-eval` ghi ra, nên test không giả định cấu trúc JSON.
"""

import json
import re
import tomllib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest
from typer.testing import CliRunner

from falcon.agent.classification.distill import DistillOutput, DomainProposal
from falcon.agent.classification.email_classifier import EmailVerdict
from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.backend.shipments.gold import GoldShipment
from falcon.backend.shipments.models import EmailView, ShipmentDetail, SignatureFields
from falcon.backend.shipments.parties import Channel
from falcon.cli import app

OPS = "ops@baylinkusa.com"
MARIA = "maria@shipper.example"
KEN = "ken@agency.example"
NEWCO = "dee@newco-haul.example"

PARTIES = """\
[shipper]
domains = ["shipper.example"]

[agency]
domains = ["agency.example"]
"""

BODY = """\
# Rubric phân loại email

## Luật
### R1 [shipper] Pick up request
Dấu hiệu: ready for pickup

### R2 [trucker] Hỏi pickup
Dấu hiệu: picked up yet

BODY-MARK-XYZ
"""


def _email(id_: int, to: str, hour: int) -> EmailView:
    return EmailView(
        id=id_,
        subject=f"S-{id_}",
        from_addr=OPS,
        to_addrs=[to],
        cc_addrs=[],
        sent_at=datetime(2026, 11, 1, hour, tzinfo=UTC),
        body_text=f"MAILBODY-{id_}",
        attachments=[],
        message_id=f"<m{id_}@x>",
    )


DETAILS = {
    "AE-1": [_email(10, MARIA, 1), _email(11, MARIA, 2), _email(12, NEWCO, 3), _email(13, KEN, 4)],
    "AE-2": [_email(21, KEN, 5), _email(22, NEWCO, 6)],
    "AE-3": [_email(31, "h@holdout-co.example", 7)],
}
LABELS = {
    "AE-1": {11: Channel.SHIPPER, 12: Channel.TRUCKER, 13: Channel.AGENCY},
    "AE-2": {21: Channel.AGENCY, 22: Channel.TRUCKER},
    "AE-3": {31: Channel.AIRLINE},
}

# id -> (nhóm Haiku giả trả, mã luật). Nhóm None = need_context.
ANSWERS: dict[int, tuple[str | None, list[str]]] = {
    11: ("shipper", ["R1"]),  # đúng
    12: ("airline", ["R1"]),  # sai
    13: ("agency", ["R1"]),  # đúng
    21: ("warehouse", ["R2", "R99"]),  # sai, có mã lạ
    22: (None, []),  # uncertain
    31: ("airline", []),
}
REASONS = {
    11: "REASON-RIGHT-11",
    12: "REASON-WRONG-12",
    13: "REASON-RIGHT-13",
    21: "REASON-WRONG-21",
    22: "REASON-UNSURE-22",
    31: "REASON-HOLDOUT-31",
}


class FakeConn:
    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeGold:
    def __init__(self, conn: object) -> None:
        pass

    def list_gold_shipments(self) -> list[GoldShipment]:
        return [
            GoldShipment(
                code=code,
                holdout=code == "AE-3",
                labeled=len(LABELS[code]),
                total=len(DETAILS[code]),
            )
            for code in sorted(DETAILS)
        ]

    def get_labels(self, code: str) -> dict[int, Channel]:
        return dict(LABELS.get(code.upper(), {}))

    def is_holdout(self, code: str) -> bool:
        return code.upper() == "AE-3"


class FakeShipments:
    def __init__(self, conn: object) -> None:
        pass

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        emails = DETAILS.get(code.upper())
        if emails is None:
            return None
        return ShipmentDetail(code=code.upper(), emails=list(reversed(emails)))


class FakeSignatures:
    stored: ClassVar[dict[str, SignatureFields]] = {}

    def __init__(self, conn: object) -> None:
        pass

    def get(self, keys: object) -> dict[str, SignatureFields]:
        return dict(FakeSignatures.stored)

    def all_keys(self) -> set[str]:
        return set(FakeSignatures.stored)


def _proposal(key: str, party: str = "trucker") -> DomainProposal:
    return DomainProposal.model_validate(
        {"key": key, "party": party, "examples": ["dev 1#3"], "reason": "vì vậy"}
    )


class Env:
    """Môi trường giả cho một test."""

    def __init__(self, root: Path) -> None:
        self.data = root / "data"
        self.rubrics = self.data / "rubrics" / "classification"
        self.parties = root / "parties.toml"
        self.parties.write_text(PARTIES, encoding="utf-8")
        self.body = BODY
        self.proposals = [_proposal("newco-haul.example")]
        self.prompts: list[str] = []
        self.models: list[str] = []
        self.classify_rubrics: list[Any] = []
        self.classify_calls = 0

    async def distill(self, prompt: str, model: str) -> DistillOutput:
        self.prompts.append(prompt)
        self.models.append(model)
        return DistillOutput(
            rubric_body=self.body, domain_proposals=self.proposals, notes="NOTES-XYZ"
        )

    async def classify(self, prompt: str, model: str) -> EmailVerdict:
        self.classify_calls += 1
        match = re.search(r"^Subject: S-(\d+)$", prompt, re.M)  # khối đầu là current
        assert match is not None
        email_id = int(match.group(1))
        group, rules = ANSWERS[email_id]
        return EmailVerdict.model_validate(
            {
                "status": "classified" if group else "need_context",
                "group": group,
                "confidence": "high" if group else None,
                "evidence": f"MAILBODY-{email_id}" if group else None,
                "reason": REASONS[email_id],
                "signals": [],
                "rules": rules if self.classify_rubrics[-1] is not None else [],
            }
        )

    def make_classify(self, rubric: Any) -> Callable[[str, str], Awaitable[EmailVerdict]]:
        self.classify_rubrics.append(rubric)
        return self.classify

    async def plain_classify(self, prompt: str, model: str) -> EmailVerdict:
        self.classify_rubrics.append(None)
        return await self.classify(prompt, model)

    def write_rubric(self, version: str = "v001", body: str = BODY) -> None:
        self.rubrics.mkdir(parents=True, exist_ok=True)
        head = (
            f"---\nversion: {version}\nparent: null\ncreated: 2026-12-24T03:10:00Z\n"
            "model: opus\ndev_shipments: 2\ndev_emails: 5\n---\n"
        )
        (self.rubrics / f"{version}.md").write_text(head + body, encoding="utf-8")

    def eval_file(self, *args: str) -> Path:
        result = run("parties", "llm-eval", "--model", "haiku", "--limit", "0", *args)
        assert result.exit_code == 0, result.output
        files = list((self.data / "llm_eval").glob("*.json"))
        assert len(files) == 1
        return files[0]

    def parties_data(self) -> dict[str, Any]:
        return tomllib.loads(self.parties.read_text(encoding="utf-8"))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    state = Env(tmp_path)

    async def forbidden(*args: object, **kwargs: object) -> Any:
        raise AssertionError("gọi model thật")
        yield

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("DATA_DIR", str(state.data))
    monkeypatch.setenv("PARTIES_FILE", str(state.parties))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("falcon.agent.classification.email_classifier.query", forbidden)
    monkeypatch.setattr("falcon.agent.classification.distill.query", forbidden)
    monkeypatch.setattr("falcon.cli.make_dict_connection", lambda url: FakeConn())
    monkeypatch.setattr("falcon.cli.pending_migrations", lambda conn: [])
    monkeypatch.setattr("falcon.cli.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.cli.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.cli.SignatureRepository", FakeSignatures, raising=False)
    FakeSignatures.stored = {}
    monkeypatch.setattr("falcon.cli.distill_with_claude", state.distill)
    monkeypatch.setattr("falcon.cli.make_claude_classify_fn", state.make_classify)
    monkeypatch.setattr("falcon.cli.classify_with_claude", state.plain_classify, raising=False)
    return state


def run(*args: str, stdin: str | None = None) -> Any:
    return CliRunner().invoke(app, list(args), input=stdin)


def _distill(*args: str) -> Any:
    return run("rubric", "distill", *args)


def _meta_line(path: Path, key: str) -> str:
    match = re.search(rf"^{key}:\s*(.*)$", path.read_text(encoding="utf-8"), re.M)
    assert match is not None
    return match.group(1).strip().strip("\"'")


# --- distill ---


def test_distill_writes_rubric_and_domains_file(env: Env) -> None:
    """Mục 8: ghi vNNN.md và vNNN.domains.json; in version, không in nội dung rubric."""
    result = _distill()
    assert result.exit_code == 0, result.output
    assert "v001" in result.output
    assert "BODY-MARK-XYZ" not in result.output
    assert env.models == ["sonnet"]
    rubric = env.rubrics / "v001.md"
    assert _meta_line(rubric, "version") == "v001"
    assert _meta_line(rubric, "dev_shipments") == "2"
    assert _meta_line(rubric, "dev_emails") == "5"
    assert "BODY-MARK-XYZ" in rubric.read_text(encoding="utf-8")
    domains = (env.rubrics / "v001.domains.json").read_text(encoding="utf-8")
    assert "newco-haul.example" in domains
    assert "NOTES-XYZ" in domains
    json.loads(domains)


def test_distill_sends_only_labeled_dev_emails(env: Env) -> None:
    """Mục 2, 5.1, 8: dev là gold holdout=false; giữ riêng và email chưa nhãn không tới Opus."""
    assert _distill("--model", "opus-x").exit_code == 0
    prompt = env.prompts[0]
    assert env.models == ["opus-x"]
    for number in (11, 12, 13, 21, 22):
        assert f"MAILBODY-{number}" in prompt
    assert "MAILBODY-31" not in prompt
    assert "holdout-co.example" not in prompt
    assert "MAILBODY-10" not in prompt


def test_distill_again_takes_next_version_without_parent(env: Env) -> None:
    """Mục 4, 5.4: version kế tiếp theo thư mục; không có --from thì không có parent."""
    assert _distill().exit_code == 0
    result = _distill()
    assert result.exit_code == 0, result.output
    assert _meta_line(env.rubrics / "v002.md", "version") == "v002"
    assert _meta_line(env.rubrics / "v002.md", "parent") in ("null", "~", "")


def test_distill_from_previous(env: Env) -> None:
    """Mục 8: --from là rubric cũ; version là số lớn nhất + 1."""
    env.write_rubric("v001", BODY + "OLD-V001-XYZ\n")
    env.write_rubric("v002")
    result = _distill("--from", "v001")
    assert result.exit_code == 0, result.output
    assert "OLD-V001-XYZ" in env.prompts[0]
    assert _meta_line(env.rubrics / "v003.md", "version") == "v003"
    assert _meta_line(env.rubrics / "v003.md", "parent") == "v001"


@pytest.mark.parametrize("name", ["newco-haul.example", "shipper.example"])
def test_distill_with_customer_name_writes_nothing(env: Env, name: str) -> None:
    """Mục 4, 5.4: chứa domain khách (từ header hoặc bảng tra) -> lỗi, không ghi file."""
    env.body = BODY + f"Gửi tới {name.upper()}\n"
    result = _distill()
    assert result.exit_code != 0
    assert env.prompts
    assert list(env.rubrics.glob("v*")) == []


def test_distill_drops_known_and_baylink_proposals(env: Env) -> None:
    """Mục 5.5: bỏ đề xuất đã có trong bảng tra và domain Baylink."""
    env.proposals = [
        _proposal("shipper.example"),
        _proposal("baylinkusa.com"),
        _proposal("newco-haul.example"),
    ]
    assert _distill().exit_code == 0
    domains = (env.rubrics / "v001.domains.json").read_text(encoding="utf-8")
    assert "newco-haul.example" in domains
    assert "shipper.example" not in domains
    assert "baylinkusa.com" not in domains


def test_errors_without_from_is_error(env: Env) -> None:
    """Mục 8, 9."""
    env.write_rubric()
    errors = env.eval_file("--split", "dev", "--rubric", "v001")
    result = _distill("--errors", str(errors))
    assert result.exit_code != 0
    assert env.prompts == []


@pytest.mark.parametrize("split", ["holdout", "all"])
def test_errors_file_from_other_split_is_error(env: Env, split: str) -> None:
    """Mục 2, 8, 9: split khác dev -> lỗi, không gọi Opus."""
    env.write_rubric()
    errors = env.eval_file("--split", split, "--rubric", "v001")
    result = _distill("--from", "v001", "--errors", str(errors))
    assert result.exit_code != 0
    assert env.prompts == []
    assert not (env.rubrics / "v002.md").exists()


def test_errors_file_from_other_rubric_is_error(env: Env) -> None:
    """Mục 8: rubric_version khác --from -> lỗi."""
    env.write_rubric("v001")
    env.write_rubric("v002")
    errors = env.eval_file("--split", "dev", "--rubric", "v001")
    result = _distill("--from", "v002", "--errors", str(errors))
    assert result.exit_code != 0
    assert env.prompts == []


def test_distill_with_dev_errors(env: Env) -> None:
    """Mục 5.2, 8: lỗi Haiku trên dev (sai và uncertain) vào prompt; email đúng thì không."""
    env.write_rubric()
    errors = env.eval_file("--split", "dev", "--rubric", "v001")
    result = _distill("--from", "v001", "--errors", str(errors))
    assert result.exit_code == 0, result.output
    prompt = env.prompts[0]
    for reason in ("REASON-WRONG-12", "REASON-WRONG-21", "REASON-UNSURE-22"):
        assert reason in prompt
    assert "REASON-RIGHT-11" not in prompt
    assert "REASON-RIGHT-13" not in prompt
    assert (env.rubrics / "v002.md").is_file()


# --- check ---


def test_check_ok(env: Env) -> None:
    """Mục 8."""
    env.write_rubric()
    result = run("rubric", "check", "v001")
    assert result.exit_code == 0, result.output
    assert "OK" in result.output


@pytest.mark.parametrize(
    "body", ["không có luật\n", BODY + "Newco-Haul.example\n", BODY + "agency.example\n"]
)
def test_check_reports_invalid_rubric(env: Env, body: str) -> None:
    """Mục 8: in lý do lỗi, không in OK."""
    env.write_rubric("v001", body)
    result = run("rubric", "check", "v001")
    assert not re.search(r"\bOK\b", result.output)
    assert result.output.strip()
    assert "No such command" not in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


# --- domains ---


def test_domains_shows_proposal_and_n_does_not_write(env: Env) -> None:
    """Mục 8, 9: in key, nhóm, ví dụ kèm mã shipment; `n` không ghi."""
    assert _distill().exit_code == 0
    result = run("rubric", "domains", "v001", stdin="n\n")
    assert result.exit_code == 0, result.output
    for piece in ("newco-haul.example", "trucker", "dev 1#3", "AE-1"):
        assert piece in result.output
    assert env.parties.read_text(encoding="utf-8") == PARTIES


def test_domains_skip_does_not_write(env: Env) -> None:
    """Mục 8: s(kip)."""
    assert _distill().exit_code == 0
    result = run("rubric", "domains", "v001", stdin="s\n")
    assert result.exit_code == 0, result.output
    assert env.parties.read_text(encoding="utf-8") == PARTIES


def test_domains_yes_writes_with_comment(env: Env) -> None:
    """Mục 8, 9: `y` ghi bảng tra với comment `<ngày> rubric vNNN`."""
    assert _distill().exit_code == 0
    result = run("rubric", "domains", "v001", stdin="y\n")
    assert result.exit_code == 0, result.output
    assert env.parties_data()["trucker"]["domains"] == ["newco-haul.example"]
    assert env.parties_data()["shipper"]["domains"] == ["shipper.example"]
    assert re.search(r"#[^\n]*rubric v001", env.parties.read_text(encoding="utf-8"))


def test_domains_public_domain_key_is_added_as_address(env: Env) -> None:
    """Mục 5 (`DomainProposal.key`), 8: địa chỉ ở domain công cộng ghi theo địa chỉ."""
    env.proposals = [_proposal("driver@gmail.com")]
    assert _distill().exit_code == 0
    result = run("rubric", "domains", "v001", stdin="y\n")
    assert result.exit_code == 0, result.output
    trucker = env.parties_data()["trucker"]
    assert trucker["addresses"] == ["driver@gmail.com"]
    assert "gmail.com" not in trucker.get("domains", [])


def test_domains_skips_entries_already_known(env: Env) -> None:
    """Mục 8: chỉ hỏi đề xuất còn chưa có trong bảng tra."""
    assert _distill().exit_code == 0
    text = PARTIES + '\n[warehouse]\ndomains = ["newco-haul.example"]\n'
    env.parties.write_text(text, encoding="utf-8")
    result = run("rubric", "domains", "v001", stdin="y\n")
    assert result.exit_code == 0, result.output
    assert "newco-haul.example" not in result.output
    assert env.parties.read_text(encoding="utf-8") == text


# --- llm-eval --rubric ---


def _llm_eval(*args: str) -> Any:
    return run("parties", "llm-eval", "--split", "dev", "--model", "haiku", "--limit", "0", *args)


def _numbers_on_rule_line(output: str, rule: str) -> list[list[int]]:
    lines = [line for line in output.splitlines() if re.search(rf"\b{rule}\b", line)]
    return [[int(n) for n in re.findall(r"\b\d+\b", line)] for line in lines]


def test_llm_eval_with_rubric_reports_per_rule(env: Env) -> None:
    """Mục 7: mỗi mã luật có số email dẫn và số đúng; số email có unknown_rules."""
    env.write_rubric()
    result = _llm_eval("--rubric", "v001")
    assert result.exit_code == 0, result.output
    assert env.classify_rubrics[0].meta.version == "v001"
    assert any({3, 2} <= set(n) for n in _numbers_on_rule_line(result.output, "R1"))
    assert any({1, 0} <= set(n) for n in _numbers_on_rule_line(result.output, "R2"))
    unknown = [
        line
        for line in result.output.splitlines()
        if re.search("unknown_rules|mã lạ|không có trong rubric", line, re.I)
    ]
    assert any(re.search(r"\b1\b", line) for line in unknown)


def test_llm_eval_result_file_has_rubric_fields(env: Env) -> None:
    """Mục 7: `split` ở cấp file; `rubric_version`, `rules`, `unknown_rules` từng bản ghi."""
    env.write_rubric()
    payload = json.loads(
        env.eval_file("--split", "dev", "--rubric", "v001").read_text(encoding="utf-8")
    )
    assert payload["split"] == "dev"
    records = {r["email_id"]: r | r.get("result", {}) for r in payload["items"]}
    assert set(records) == {11, 12, 13, 21, 22}
    assert {r["rubric_version"] for r in records.values()} == {"v001"}
    assert records[21]["rules"] == ["R2", "R99"]
    assert records[21]["unknown_rules"] == ["R99"]
    assert records[11]["unknown_rules"] == []


def test_llm_eval_without_rubric(env: Env) -> None:
    """Mục 6, 7: không có --rubric thì không nạp rubric, không có báo cáo theo luật."""
    env.write_rubric()
    result = _llm_eval()
    assert result.exit_code == 0, result.output
    assert all(r is None for r in env.classify_rubrics)
    assert not _numbers_on_rule_line(result.output, "R1")


def test_llm_eval_missing_rubric_file(env: Env) -> None:
    """Mục 7: thiếu file -> báo lỗi rõ và thoát."""
    result = _llm_eval("--rubric", "v009")
    assert result.exit_code != 0
    assert "v009" in result.output
    assert env.classify_calls == 0


# --- chữ ký khi đo và đúc kết (cleaning_spec.md mục 9) ---


@pytest.fixture
def signed(env: Env, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Email 11 do người ngoài gửi, có chữ ký đã lưu; trả danh sách khối bị gửi đi rút lại."""
    body = "MAILBODY-11\n\nRegards,\nMaria\nZeta Freight LLC\nTel: 555-010-2233"
    email = DETAILS["AE-1"][1].model_copy(
        update={"from_addr": MARIA, "to_addrs": [OPS], "body_text": body}
    )
    first, _, *rest = DETAILS["AE-1"]
    monkeypatch.setitem(DETAILS, "AE-1", [first, email, *rest])
    ((key, _),) = pending_blocks([email], set())
    FakeSignatures.stored = {key: SignatureFields(company="Zeta Freight LLC")}
    calls: list[str] = []

    async def extract(block: str, model: str) -> SignatureFields:
        calls.append(block)
        return SignatureFields()

    monkeypatch.setattr("falcon.cli.extract_with_claude", extract, raising=False)
    monkeypatch.setattr("falcon.agent.cleaning.signature_llm.extract_with_claude", extract)
    return calls


def test_distill_reads_stored_signatures(env: Env, signed: list[str]) -> None:
    result = _distill()
    assert result.exit_code == 0, result.output
    assert f"Email: {MARIA}\nZeta Freight LLC" in env.prompts[0]
    assert "Regards,\nMaria" not in env.prompts[0]
    assert signed == []


@pytest.mark.parametrize("rubric", [True, False])
def test_llm_eval_reads_stored_signatures(
    env: Env, signed: list[str], monkeypatch: pytest.MonkeyPatch, rubric: bool
) -> None:
    prompts: list[str] = []
    original = env.classify

    async def capture(prompt: str, model: str) -> EmailVerdict:
        prompts.append(prompt)
        return await original(prompt, model)

    monkeypatch.setattr(env, "classify", capture)
    if rubric:
        env.write_rubric()
    result = _llm_eval(*(["--rubric", "v001"] if rubric else []))
    assert result.exit_code == 0, result.output
    assert any(f"Email: {MARIA}\nZeta Freight LLC" in prompt for prompt in prompts)
    assert all("Regards,\nMaria" not in prompt for prompt in prompts)
    assert signed == []

"""Đo LLM phân loại email trên nhãn chuẩn (`classification_spec_v3.md` mục 7.2).

Chỉ gom số liệu và dựng báo cáo; việc gọi model nằm ở `email_classifier`. Báo cáo không chứa
subject, thân thư hay địa chỉ.
"""

from pydantic import BaseModel

from falcon.agent.classification.email_classifier import EmailClassification
from falcon.agent.classification.lookback import MAX_LOOKBACK
from falcon.backend.shipments.parties import Channel

UNCERTAIN = "uncertain"
_GROUPS = [channel.value for channel in Channel]


class EvalItem(BaseModel):
    """Một email có nhãn: nhãn người duyệt, nhóm code gán và kết quả LLM."""

    code: str
    number: int
    email_id: int
    gold: Channel
    code_prediction: str  # một nhóm, hoặc `unknown`/`conflict`
    result: EmailClassification

    @property
    def llm_correct(self) -> bool:
        """LLM đã gán nhóm và nhóm đó khớp nhãn."""
        return self.result.group == self.gold.value

    @property
    def code_correct(self) -> bool:
        """Code đã gán nhóm và nhóm đó khớp nhãn."""
        return self.code_prediction == self.gold.value


def format_llm_report(items: list[EvalItem], header: str) -> str:
    """Báo cáo để in ra terminal.

    Args:
        items: Kết quả từng email.
        header: Dòng đầu (mô tả bộ nhãn, model, prompt).

    Returns:
        Nhiều dòng: độ phủ, độ đúng của LLM so với code, độ đúng theo số lần lùi, ma trận nhầm và
        danh sách email LLM gán sai.

    """
    classified = [i for i in items if i.result.final_status == "classified"]
    code_covered = [i for i in items if i.code_prediction in _GROUPS]
    invented = sum(i.result.evidence is not None and not i.result.evidence_found for i in items)
    lines = [
        header,
        f"LLM gán được nhóm: {_ratio(len(classified), len(items))}"
        f"   (uncertain {len(items) - len(classified)},"
        f" bằng chứng không có trong email {invented})",
        "LLM đúng trên email đã gán: "
        f"{_ratio(sum(i.llm_correct for i in classified), len(classified))}",
        f"Code đúng trên email code đã gán: "
        f"{_ratio(sum(i.code_correct for i in code_covered), len(code_covered))}"
        f" (code gán được {_ratio(len(code_covered), len(items))})",
        f"Code đúng trên đúng các email LLM đã gán: "
        f"{_ratio(sum(i.code_correct for i in classified), len(classified))}",
        "",
        f"{'lần lùi':<8} {'email':>6} {'LLM gán':>8} {'LLM đúng':>9}",
    ]
    for depth in range(MAX_LOOKBACK + 1):
        at_depth = [i for i in items if len(i.result.lookback_email_ids) == depth]
        done = [i for i in at_depth if i.result.final_status == "classified"]
        lines.append(
            f"{depth:<8} {len(at_depth):>6} {len(done):>8} {sum(i.llm_correct for i in done):>9}"
        )
    columns = [*_GROUPS, UNCERTAIN]
    lines += [
        "",
        "Ma trận (hàng = nhãn, cột = LLM):",
        " " * 10 + "".join(f"{c:>10}" for c in columns),
    ]
    for group in _GROUPS:
        row = [i for i in items if i.gold.value == group]
        cells = "".join(f"{sum(_llm_key(i) == c for i in row):>10}" for c in columns)
        lines.append(f"{group:<10}{cells}")
    wrong = [i for i in classified if not i.llm_correct]
    lines += ["", f"Email LLM gán sai ({len(wrong)}):"]
    lines += [
        f"{i.code} #{i.number} email {i.email_id}: LLM={i.result.group} nhãn={i.gold.value}"
        f" code={i.code_prediction} lùi={len(i.result.lookback_email_ids)}"
        for i in sorted(wrong, key=lambda i: (i.code, i.number))
    ]
    return "\n".join(lines)


def _llm_key(item: EvalItem) -> str:
    return item.result.group or UNCERTAIN


def _ratio(numerator: int, denominator: int) -> str:
    if not denominator:
        return "-"
    return f"{numerator}/{denominator} = {numerator / denominator * 100:.1f}%".replace(".", ",")


def format_rule_report(items: list[EvalItem], rule_ids: list[str]) -> str:
    """Độ đúng theo luật rubric (`rubric_spec.md` mục 7).

    Args:
        items: Kết quả từng email, chạy với rubric.
        rule_ids: Mã luật của rubric, theo thứ tự trong rubric.

    Returns:
        Mỗi mã luật một dòng: số email dẫn luật đó và số email trong đó LLM gán đúng; cuối là số
        email có mã lạ (`unknown_rules`).

    """
    lines = ["Theo luật rubric:", f"{'luật':<8} {'email dẫn':>10} {'LLM đúng':>9}"]
    for rule in rule_ids:
        citing = [i for i in items if rule in i.result.rules]
        lines.append(f"{rule:<8} {len(citing):>10} {sum(i.llm_correct for i in citing):>9}")
    with_unknown = sum(bool(i.result.unknown_rules) for i in items)
    lines.append(f"Email dẫn mã lạ (unknown_rules): {with_unknown}")
    return "\n".join(lines)

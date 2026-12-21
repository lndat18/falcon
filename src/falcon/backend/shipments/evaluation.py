"""So nhóm do code gán với nhãn chuẩn của người duyệt (classification_eval_spec.md mục 5, 6).

Thuần tính toán, không đọc DB: nơi gọi dựng `EvalRow` cho từng email có nhãn. Báo riêng độ phủ
(code có gán được nhóm không) và độ đúng trên các email code đã gán, vì hiện điểm nghẽn là bảng tra
thiếu chứ không phải luật cho điểm.
"""

from pydantic import BaseModel, Field

from falcon.backend.shipments.parties import Channel, EmailGroup

UNKNOWN = "unknown"
CONFLICT = "conflict"
PREDICTION_KEYS: tuple[str, ...] = (
    Channel.SHIPPER.value,
    Channel.AGENCY.value,
    Channel.AIRLINE.value,
    Channel.WAREHOUSE.value,
    Channel.TRUCKER.value,
    Channel.INTERNAL.value,
    UNKNOWN,
    CONFLICT,
)
"""Mọi giá trị có thể của nhóm code gán: 6 nhóm rồi `unknown`, `conflict`."""
_GROUPS = tuple(Channel(key) for key in PREDICTION_KEYS[:6])


class EvalRow(BaseModel):
    """Một email có nhãn: nhóm code gán và nhãn của người duyệt."""

    code: str
    number: int = Field(description="Thứ tự email trong shipment theo (sent_at, id), từ 1.")
    email_id: int
    predicted: str = Field(description="Một giá trị trong PREDICTION_KEYS.")
    gold: Channel


class GroupStats(BaseModel):
    """Số đếm của một nhóm."""

    support: int = Field(description="Số email có nhãn là nhóm này.")
    predicted: int = Field(description="Số email code gán vào nhóm này.")
    correct: int

    @property
    def precision(self) -> float | None:
        """Tỉ lệ đúng trong số email code gán vào nhóm; `None` khi code không gán email nào."""
        return _ratio(self.correct, self.predicted)

    @property
    def recall(self) -> float | None:
        """Tỉ lệ email của nhóm mà code nhận ra; `None` khi không có nhãn nào là nhóm này."""
        return _ratio(self.correct, self.support)


class EvalReport(BaseModel):
    """Kết quả so sánh trên một tập email có nhãn."""

    total: int
    covered: int = Field(description="Số email code gán được một trong 6 nhóm.")
    correct: int
    unknown: int
    conflict: int
    per_group: dict[Channel, GroupStats]
    confusion: dict[tuple[Channel, str], int] = Field(
        description="(nhãn, nhóm code) → số email; ô 0 không có khóa."
    )
    errors: list[EvalRow] = Field(description="Email code gán khác nhãn, xếp theo (code, number).")

    @property
    def coverage(self) -> float | None:
        """Tỉ lệ email code gán được nhóm."""
        return _ratio(self.covered, self.total)

    @property
    def accuracy_covered(self) -> float | None:
        """Tỉ lệ đúng trên các email code đã gán nhóm."""
        return _ratio(self.correct, self.covered)

    @property
    def accuracy_all(self) -> float | None:
        """Tỉ lệ đúng trên mọi email có nhãn (unknown/conflict tính là sai)."""
        return _ratio(self.correct, self.total)


def prediction_key(group: EmailGroup) -> str:
    """Nhóm code gán dưới dạng khóa: tên nhóm, hoặc `unknown`/`conflict`.

    Args:
        group: Kết quả `group_email`.

    Returns:
        Một giá trị trong `PREDICTION_KEYS`.

    """
    return group.group.value if group.group else group.status.value


def evaluate(rows: list[EvalRow]) -> EvalReport:
    """Đếm độ phủ, độ đúng, chỉ số từng nhóm và ma trận nhầm.

    Args:
        rows: Mỗi email có nhãn một dòng.

    Returns:
        `EvalReport`; tỉ lệ có mẫu số 0 là `None`.

    """
    per_group = {group: [0, 0, 0] for group in _GROUPS}  # support, predicted, correct
    confusion: dict[tuple[Channel, str], int] = {}
    covered = correct = 0
    for row in rows:
        per_group[row.gold][0] += 1
        confusion[(row.gold, row.predicted)] = confusion.get((row.gold, row.predicted), 0) + 1
        if row.predicted in (UNKNOWN, CONFLICT):
            continue
        covered += 1
        per_group[Channel(row.predicted)][1] += 1
        if row.predicted == row.gold.value:
            correct += 1
            per_group[row.gold][2] += 1
    return EvalReport(
        total=len(rows),
        covered=covered,
        correct=correct,
        unknown=sum(1 for row in rows if row.predicted == UNKNOWN),
        conflict=sum(1 for row in rows if row.predicted == CONFLICT),
        per_group={
            group: GroupStats(support=s, predicted=p, correct=c)
            for group, (s, p, c) in per_group.items()
        },
        confusion=confusion,
        errors=sorted(
            (row for row in rows if row.predicted != row.gold.value),
            key=lambda row: (row.code, row.number),
        ),
    )


def format_report(report: EvalReport, header: str) -> str:
    """Văn bản báo cáo để in ra terminal; không chứa subject, thân thư hay địa chỉ.

    Args:
        report: Kết quả `evaluate`.
        header: Dòng đầu (mô tả bộ nhãn).

    Returns:
        Nhiều dòng; phần trăm 1 chữ số thập phân, dấu phẩy; tỉ lệ không xác định in `-`.

    """
    lines = [
        header,
        f"Độ phủ: {report.covered}/{report.total} = {_percent(report.coverage)}"
        f"   (unknown {report.unknown}, conflict {report.conflict})",
        f"Đúng trên email code đã gán: {report.correct}/{report.covered}"
        f" = {_percent(report.accuracy_covered)}",
        f"Đúng trên tất cả email có nhãn: {report.correct}/{report.total}"
        f" = {_percent(report.accuracy_all)}",
        "",
        f"{'nhóm':<10} {'precision':>10} {'recall':>8} {'nhãn':>6}",
    ]
    for group, stats in report.per_group.items():
        lines.append(
            f"{group.value:<10} {_percent(stats.precision):>10} {_percent(stats.recall):>8}"
            f" {stats.support:>6}"
        )
    lines += [
        "",
        "Ma trận (hàng = nhãn, cột = code):",
        " " * 10 + "".join(f"{key:>10}" for key in PREDICTION_KEYS),
    ]
    for group in _GROUPS:
        cells = "".join(f"{report.confusion.get((group, key), 0):>10}" for key in PREDICTION_KEYS)
        lines.append(f"{group.value:<10}{cells}")
    lines += ["", f"Email sai ({len(report.errors)}):"]
    lines += [
        f"{row.code} #{row.number} email {row.email_id}: code={row.predicted} nhãn={row.gold.value}"
        for row in report.errors
    ]
    return "\n".join(lines)


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%".replace(".", ",")

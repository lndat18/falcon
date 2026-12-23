"""Rubric giả dùng chung cho test bước 6 (`rubric_spec.md` mục 3); không có dữ liệu khách."""

DEFAULT_RULES: tuple[tuple[str, str], ...] = (("R1", "shipper"), ("R2", "trucker"))


def rubric_body(rules: tuple[tuple[str, str], ...] = DEFAULT_RULES, extra: str = "") -> str:
    """Body rubric theo khuôn mục 3."""
    parts = [
        "# Rubric phân loại email",
        "",
        "## Thứ tự quyết định",
        "1. Địa chỉ đã biết trong header.",
        "",
        "## Luật",
    ]
    for rule_id, group in rules:
        parts += [f"### {rule_id} [{group}] Luật {rule_id}", "Dấu hiệu: ready for pickup", ""]
    parts += ["## Khi nào trả need_context", "Thiếu thông tin.", extra]
    return "\n".join(parts) + "\n"


def front_matter(version: str = "v001", parent: str | None = None) -> dict[str, str]:
    return {
        "version": version,
        "parent": parent or "null",
        "created": "2026-12-24T03:10:00Z",
        "model": "opus",
        "dev_shipments": "7",
        "dev_emails": "175",
    }


def rubric_text(
    body: str | None = None,
    version: str = "v001",
    parent: str | None = None,
    meta: dict[str, str] | None = None,
) -> str:
    """Nội dung file rubric đầy đủ; `meta` thay toàn bộ front matter."""
    fields = front_matter(version, parent) if meta is None else meta
    head = "".join(f"{key}: {value}\n" for key, value in fields.items())
    return f"---\n{head}---\n{rubric_body() if body is None else body}"

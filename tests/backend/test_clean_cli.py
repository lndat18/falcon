"""Khai báo lệnh `falcon clean signatures` (`cleaning_spec.md` mục 9).

Hành vi của lệnh đo ở `tests/integration/test_signatures.py`.
"""

import re

import pytest
from typer.testing import CliRunner

from falcon.cli import app


def test_clean_signatures_options_and_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    result = CliRunner().invoke(app, ["clean", "signatures", "--help"])
    assert result.exit_code == 0, result.output
    # CI (GITHUB_ACTIONS) ép rich in màu.
    output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    for piece in ("--days", "--limit", "--model", "14", "200", "haiku"):
        assert piece in output

"""Mục "Báo giá" trong khung Pickup (quotes_spec.md mục 3)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from falcon.backend.shipments.quotes import QuoteOption, SiteQuotes, quote_shots
from falcon.frontend.pickup_view import quotes_view


def _site(name: str, *prices: str) -> SiteQuotes:
    return SiteQuotes(
        shipment="AE-1",
        site=name,
        quoted_at=datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
        ship_date=date(2026, 1, 5),
        inputs="1 kiện",
        options=[QuoteOption(carrier=f"Hãng {p}", price=Decimal(p)) for p in prices],
    )


def test_rows_of_all_sites_sorted_by_price() -> None:
    view = quotes_view([_site("A", "1200", "90.5"), _site("B", "100")])

    assert [(r.site, r.price) for r in view.rows] == [
        ("A", "$90.50"),
        ("B", "$100.00"),
        ("A", "$1,200.00"),
    ]
    assert view.inputs == ["1 kiện"]
    assert len(view.sources) == 2


def test_no_quotes_gives_empty_view() -> None:
    assert quotes_view([]).rows == []


def test_only_listed_carriers_are_recommended() -> None:
    site = _site("A", "1")
    site.options = [
        QuoteOption(carrier=name, price=Decimal(i))
        for i, name in enumerate(["ESTES (Guaranteed)", "Forward Air LTL", "XPO", "Spacely"], 1)
    ]

    view = quotes_view([site], ["estes", "forward air", "pace"])

    assert [r.recommended for r in view.rows] == [True, True, False, False]


def test_shots_of_one_site_only(tmp_path: Path) -> None:
    folder = tmp_path / "quote_shots" / "AE-1"
    folder.mkdir(parents=True)
    for name in ("myunishippers-2.png", "myunishippers-1.png", "shiprite-1.png", "note.txt"):
        (folder / name).write_bytes(b"")

    paths = quote_shots(tmp_path, "ae-1", "myUnishippers")

    assert [p.name for p in paths] == ["myunishippers-1.png", "myunishippers-2.png"]
    assert quote_shots(tmp_path, "AE-2", "ShipRite") == []

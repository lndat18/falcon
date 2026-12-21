"""Gán mỗi email vào một trong 6 nhóm: shipper, agency, airline, warehouse, trucker, internal.

Nhóm là loại bên ngoài (không phải Baylink) có trong From/To/Cc của email; Baylink có mặt là
bình thường. Vai trò của từng địa chỉ tra trong `config/parties.toml` (xem
`parties.example.toml`); địa chỉ lạ không tự đoán, email được đánh dấu `unknown` để người
dùng bổ sung vào file.
"""

import difflib
import os
import re
import tomllib
from collections import defaultdict
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from falcon.backend.shipments.models import EmailView

DEFAULT_PARTIES_PATH = Path(__file__).resolve().parents[4] / "config" / "parties.toml"
INTERNAL_DOMAINS = frozenset({"baylinkusa.com"})
"""Domain email của nhân viên Baylink."""


class Channel(StrEnum):
    """Kênh liên lạc của một email."""

    INTERNAL = "internal"
    SHIPPER = "shipper"
    AGENCY = "agency"
    AIRLINE = "airline"
    WAREHOUSE = "warehouse"
    TRUCKER = "trucker"


class Direction(StrEnum):
    """Hướng của email so với Baylink."""

    OUT = "out"
    IN = "in"


class GroupStatus(StrEnum):
    """Mức chắc chắn của nhóm gán cho một email."""

    OK = "ok"  # đúng một loại bên ngoài, hoặc internal
    UNKNOWN = "unknown"  # có địa chỉ lạ và không có bên ngoài đã biết
    CONFLICT = "conflict"  # từ 2 loại bên ngoài mà số địa chỉ hòa nhau


class PartyDirectory(BaseModel):
    """Bảng tra địa chỉ email → kênh."""

    domains: dict[str, Channel] = Field(default_factory=dict)
    addresses: dict[str, Channel] = Field(default_factory=dict)

    def channel_of(self, address: str) -> Channel | None:
        """Kênh của một địa chỉ; `None` nếu chưa có trong bảng.

        Địa chỉ cụ thể thắng domain. Domain khớp cả subdomain (`mail.acmegroup.com`).

        Args:
            address: Địa chỉ email.

        Returns:
            `Channel` hoặc `None` nếu không nhận ra.

        """
        lowered = address.strip().lower()
        if lowered in self.addresses:
            return self.addresses[lowered]
        domain = lowered.rsplit("@", 1)[-1]
        for known, channel in self.domains.items():
            if domain == known or domain.endswith(f".{known}"):
                return channel
        return None


class EmailGroup(BaseModel):
    """Nhóm của một email."""

    group: Channel | None = Field(description="None khi status là UNKNOWN hoặc CONFLICT.")
    status: GroupStatus
    direction: Direction
    external_channels: list[Channel] = Field(
        default_factory=list, description="Các loại bên ngoài đã biết có mặt trong email."
    )
    unknown_addresses: list[str] = Field(
        default_factory=list, description="Địa chỉ ngoài Baylink chưa có trong bảng."
    )


def load_party_directory(path: Path | None = None) -> PartyDirectory:
    """Đọc `parties.toml`.

    Args:
        path: Đường dẫn file; mặc định lấy biến `PARTIES_FILE` hoặc `config/parties.toml`.

    Returns:
        Bảng tra; rỗng nếu file không tồn tại (mọi người ngoài sẽ là "chưa rõ").

    """
    file = path or Path(os.environ.get("PARTIES_FILE") or DEFAULT_PARTIES_PATH)
    if not file.is_file():
        return PartyDirectory()
    data = tomllib.loads(file.read_text(encoding="utf-8"))
    directory = PartyDirectory()
    for name, section in data.items():
        channel = Channel(name)
        for domain in section.get("domains", []):
            directory.domains[domain.lower()] = channel
        for address in section.get("addresses", []):
            directory.addresses[address.lower()] = channel
    return directory


def is_baylink(address: str, directory: PartyDirectory) -> bool:
    """Địa chỉ này là người của Baylink không.

    Args:
        address: Địa chỉ email.
        directory: Bảng tra; địa chỉ lẻ như Gmail của nhân viên nằm ở nhóm `internal`.

    Returns:
        `True` nếu bảng xếp vào `internal` hoặc domain thuộc `INTERNAL_DOMAINS`.

    """
    lowered = address.strip().lower()
    return (
        directory.channel_of(lowered) is Channel.INTERNAL
        or lowered.rsplit("@", 1)[-1] in INTERNAL_DOMAINS
    )


_GREETING = re.compile(
    r"^\s*(?:dear|hi|hello|hey)\s+([A-Za-z][A-Za-z.'\- ]{1,40}?)\s*[,:\n]", re.I | re.M
)
_GENERIC_GREETINGS = frozenset({"all", "team", "sir", "madam", "everyone", "there", "sirs", "both"})
_GREETING_LINES = 6  # lời chào luôn nằm ở đầu thư, trước phần trích dẫn
_NAME_MATCH_RATIO = 0.8  # chịu được gõ sai tên (Luara ~ Laura)
POINTS_GREETING = 3.0
POINTS_SENDER = 2.0
POINTS_TO = 1.0
POINTS_CC = 0.5


def _greeted_address(email: EmailView) -> str | None:
    """Địa chỉ của người được gọi tên trong lời chào ("Dear Laura,"), nếu khớp được.

    Chỉ xét người nhận (To/Cc). Lời chào chung chung, không có, hoặc tên không có trong header
    thì trả `None`.
    """
    head = "\n".join(email.body_text.strip().splitlines()[:_GREETING_LINES])
    match = _GREETING.search(head)
    if match is None:
        return None
    words = match.group(1).strip().lower().split()
    if not words or words[0] in _GENERIC_GREETINGS:
        return None
    greeted = words[-1] if words[0] in {"mr", "mrs", "ms", "miss"} and len(words) > 1 else words[0]
    addresses = [*email.to_addrs, *email.cc_addrs]
    names = [*email.to_names, *email.cc_names]
    names += [""] * (len(addresses) - len(names))
    best: tuple[float, str] | None = None
    for address, name in zip(addresses, names, strict=False):
        tokens = (name or address.split("@")[0]).lower().replace(".", " ").split()
        for token in tokens:
            ratio = difflib.SequenceMatcher(None, greeted, token).ratio()
            if ratio >= _NAME_MATCH_RATIO and (best is None or ratio > best[0]):
                best = (ratio, address)
    return best[1] if best else None


def group_email(email: EmailView, directory: PartyDirectory) -> EmailGroup:
    """Gán nhóm cho một email bằng cách cho điểm từng nhóm; nhóm điểm cao nhất thắng.

    Baylink có mặt là bình thường nên không tính. Điểm cho nhóm của một người bên ngoài:
    được gọi tên trong lời chào ("Dear Laura") +3; là người gửi +2; ở To +1; ở Cc +0,5.
    Hòa điểm thì conflict. Chưa có nhóm đã biết nào ở người gửi, To hay lời chào mà người gửi
    hoặc To có địa chỉ lạ thì email là unknown (hỏi người dùng), không đoán theo Cc. Mọi địa
    chỉ lạ vẫn được liệt kê để bổ sung bảng. Forward tính theo người trong header, không theo
    nội dung.

    Args:
        email: Email cần gán nhóm.
        directory: Bảng tra nhóm.

    Returns:
        `EmailGroup`; `group` là `None` khi chưa biết (unknown) hoặc hòa điểm (conflict).

    """
    sender = email.from_addr.strip().lower()
    direction = Direction.OUT if sender and is_baylink(sender, directory) else Direction.IN

    scores: defaultdict[Channel, float] = defaultdict(float)
    cc_scores: defaultdict[Channel, float] = defaultdict(float)
    primary_unknown = False
    all_unknown: set[str] = set()
    seen: set[str] = set()
    tiers = ((email.from_addr, POINTS_SENDER), *((a, POINTS_TO) for a in email.to_addrs))
    for raw, points in (*tiers, *((a, POINTS_CC) for a in email.cc_addrs)):
        address = raw.strip().lower()
        if not address or address in seen or is_baylink(address, directory):
            continue
        seen.add(address)
        channel = directory.channel_of(address)
        if channel is None:
            all_unknown.add(address)
            primary_unknown = primary_unknown or points != POINTS_CC
        elif points == POINTS_CC:
            cc_scores[channel] += points
        else:
            scores[channel] += points

    greeted = _greeted_address(email)
    if greeted is not None and not is_baylink(greeted.lower(), directory):
        greeted_channel = directory.channel_of(greeted.lower())
        if greeted_channel is not None:
            scores[greeted_channel] += POINTS_GREETING

    total: dict[Channel, float] = {}
    if scores or not primary_unknown:
        for channel_scores in (scores, cc_scores):
            for channel, points in channel_scores.items():
                total[channel] = total.get(channel, 0.0) + points
    group: Channel | None = Channel.INTERNAL
    status = GroupStatus.OK
    if total:
        ranked = sorted(total.items(), key=lambda item: item[1], reverse=True)[:2]
        if len(ranked) == 2 and ranked[0][1] == ranked[1][1]:
            group, status = None, GroupStatus.CONFLICT
        else:
            group = ranked[0][0]
    elif all_unknown:
        group, status = None, GroupStatus.UNKNOWN
    return EmailGroup(
        group=group,
        status=status,
        direction=direction,
        external_channels=sorted(set(scores) | set(cc_scores)),
        unknown_addresses=sorted(all_unknown),
    )

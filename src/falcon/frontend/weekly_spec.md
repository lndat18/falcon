# Trang danh sách theo tuần

Trạng thái: Approved (user chọn 2026-12-28 giữa các phương án có hình minh họa)

Branch: `web_code_weekly`. Module xác định (test viết trước). Thay phần thẻ KPI của `DESIGN.md` và phần gom theo
ngày, giới hạn 500 của `backend/ingestion/unassigned_spec.md` mục 7.

## 1. Mục tiêu

- Shipments: 4 thẻ là số của tuần này kèm số của cả tuần trước; danh sách gom theo tuần có email cuối.
- Unassigned: gom theo tuần, lọc theo loại email đoán từ subject.

Không làm: biểu đồ, nút chuyển tuần, phần trăm tăng giảm (tuần này chưa hết nên so phần trăm là sai), AI, gom theo
tuần ở trang chi tiết lô.

## 2. Tuần

Tuần từ thứ Hai đến Chủ nhật, theo giờ local của máy chạy web (như `format_datetime`). Nhãn:

| Tuần của ngày | Nhãn |
| --- | --- |
| chứa hôm nay | `This week · 28/12 – 03/01` |
| liền trước | `Last week · 21/12 – 27/12` |
| khác | `Week 14/12 – 20/12` |
| thứ Hai khác năm với hôm nay, và không phải hai dòng đầu | `Week 14/12/2025 – 20/12/2025` |
| không có ngày | `No date` |

Khoảng ngày dùng en dash, có dấu cách hai bên. Tiêu đề nhóm thêm số lượng: `This week · 28/12 – 03/01 (9 shipments)`,
`(1 shipment)`, ở Unassigned là `emails`/`email`.

Nhóm mở sẵn: tuần này và tuần trước. Không có nhóm nào trong hai tuần đó thì mở nhóm đầu tiên. Đang lọc bằng `q`
(cả hai trang) hoặc `kind` thì mở hết. Nhóm khác thu gọn, bấm tiêu đề để mở.

## 3. Interface

`backend/shipments/models.py`, `repository.py`:

```python
class WeekStats(BaseModel):
    new_shipments: int  # lô có email đầu tiên trong khoảng
    active_shipments: int  # lô có ít nhất một email trong khoảng
    emails: int  # email thuộc ít nhất một lô; email chung nhiều lô tính một lần
    unassigned: int  # email không thuộc lô nào


# ShipmentRepository
def week_stats(self, start: datetime, end: datetime) -> WeekStats: ...  # start <= sent_at < end
```

`frontend/weekly.py`:

```python
class WeekGroup[T](NamedTuple):
    label: str  # không kèm số lượng
    items: list[T]
    open: bool


def week_start(day: date) -> date: ...  # thứ Hai của tuần
def week_label(monday: date | None, today: date) -> str: ...
def week_bounds(
    monday: date,
) -> tuple[datetime, datetime]: ...  # 00:00 local thứ Hai, 00:00 local thứ Hai kế
def group_by_week[T](
    items: Sequence[T],
    today: date,
    sent_at: Callable[[T], datetime | None],
    *,
    open_all: bool = False,
) -> list[WeekGroup[T]]: ...  # giữ thứ tự đầu vào; đầu vào mới nhất trước, thiếu ngày ở cuối
```

`frontend/unassigned_kinds.py`:

```python
class UnassignedKind(StrEnum):
    MAWB = "mawb"
    TRUCKING = "trucking"
    INVOICE = "invoice"
    VERIFICATION = "verification"
    OUT_OF_OFFICE = "out_of_office"
    OTHER = "other"


def unassigned_kind(subject: str) -> UnassignedKind: ...
```

`frontend/app.py`: `UNASSIGNED_LIMIT = 5000`; bỏ `list_kpis`.

## 4. Loại email rời

Không phân biệt hoa thường; dòng khớp đầu tiên thắng:

| Loại | Nhãn nút | Subject có |
| --- | --- | --- |
| `verification` | Verification code | `verification code`, `one-time`, hoặc từ riêng `OTP` |
| `out_of_office` | Out of office | `out of office`, `automatic reply` |
| `invoice` | Invoice | `invoice`, `statement` |
| `mawb` | MAWB | số MAWB: 3 chữ số, tùy chọn `-` hoặc dấu cách, 8 chữ số (có thể tách `4 4`), không dính chữ số khác |
| `trucking` | Trucking | `status message`, từ riêng `BOL`, hoặc `PRO#`/`PRO #` |
| `other` | Other | còn lại |

Nút xếp theo thứ tự: All, MAWB, Trucking, Invoice, Verification code, Out of office, Other.

## 5. Trang Shipments

- Tiêu đề: `372 shipments`, giữ bộ đếm khi gõ lọc; thêm `· 7426 emails · 6700 unread` của danh sách đang hiện.
- Bốn thẻ (`section.kpis`): `New shipments`, `Active shipments`, `Emails`, `Unassigned`. Giá trị là tuần này, ghi chú là
  `51 in all of last week`. Trên thẻ có dòng `This week · 28/12 – 03/01` (class `kpis-title`). Số tính trên toàn hộp thư,
  không theo `q`; khi có `q` thì không hiện thẻ.
- Danh sách: mỗi tuần một `tbody.day` có hàng tiêu đề như trang Unassigned, theo `latest_sent_at`. Cột và mật độ giữ nguyên.
- Ô lọc tức thì tìm cả trong tuần đang thu gọn: khi có chữ, mọi hàng khớp đều hiện, tuần không còn hàng nào thì ẩn. Xóa chữ
  thì trở về trạng thái thu gọn trước đó.

## 6. Trang Unassigned

- `GET /unassigned?q=&kind=`: `kind` rỗng là tất cả; giá trị lạ trả 422.
- Hàng nút lọc là link (class `channel-btn`), mỗi nút kèm số email của loại đó trong các email khớp `q` đã nạp; giữ `q` khi
  bấm. Loại đang chọn có `aria-current="true"`. Loại 0 email thì không hiện, trừ khi đang chọn.
- Form lọc giữ `kind` đang chọn. `Clear filter` bỏ `q`, giữ `kind`.
- Có `kind` thì dòng đếm là `182 of 1269 emails without a shipment code`, và ẩn nút đánh dấu đã đọc: nút đó chỉ biết `q`
  nên sẽ đánh dấu cả email không hiện.
- Tổng vượt `UNASSIGNED_LIMIT`: giữ dòng "Showing newest ..."; tuần cuối ghi `(2+ emails)` như cách cũ với ngày.

# Tự lấy giá trucker trên 3 web (code + agent)

Trạng thái: Approved (2026-12-29)

## 1. Mục tiêu, phạm vi

Bấm "Lấy giá" trên trang shipment thì có giá từ myUnishippers, Exfreight, ShipRite, lưu vào
`shipment_quotes` (`backend/shipments/quotes_spec.md`). Code làm bình thường; agent chỉ vào khi
code kẹt.

Xong khi: với một lô đã trích pickup và có kho, một lần bấm cho giá cả 3 web khớp với giá thấy
trên web; web nào lỗi thì nói rõ lỗi, không ảnh hưởng 2 web kia.

Không làm: book, dịch vụ thêm (liftgate, residential...), hàng nguy hiểm,
Priority1, SpeedShip, lô nhiều hơn một nhóm kiện (báo user; làm sau).

Loại module: phần code là xác định (test); phần agent là xác suất (thử bằng cách cố tình làm hỏng
một bước).

## 2. Phương án

| Phương án | Kết luận |
| --- | --- |
| API của từng web | Ổn định nhất, chưa có key. Sau này thay từng adapter được |
| Agent làm toàn bộ mỗi lần | Tốn AI mỗi lần, kết quả không đều, khó chặn thao tác |
| **Code Playwright, agent dự phòng** | Chọn (user, 2026-12-29) |

## 3. Luồng

```
web: form "Lấy giá" → bảng quote_requests
  → `falcon quotes run --loop` (chạy trên máy, ngoài Docker, để mở được Chrome có cửa sổ)
  → mỗi web: hết phiên thì code tự đăng nhập; adapter code điền form, đọc giá
       kẹt một bước → agent làm tiếp → code đối chiếu
       web đòi 2FA/CAPTCHA, hoặc sai mật khẩu → báo user
  → lưu shipment_quotes và ảnh trang kết quả → web tự cập nhật
```

Đăng nhập tự động (user, 2026-12-29): code đọc `MYUNISHIPPERS_USER/PASSWORD`,
`EXFREIGHT_USER/PASSWORD`, `SHIPRITE_USER/PASSWORD` từ `.env` (user tự điền), chỉ nhập vào đúng tên
miền của web đó. Sai mật khẩu thì dừng, không thử lại (tránh khóa tài khoản). Agent không được
đọc hay nhập mật khẩu. Web đòi 2FA/CAPTCHA thì user phải làm tay.

Chrome: bản cài sẵn trên máy, profile riêng `var/browser/` (chứa cookie, ngoài git), cửa sổ thu
nhỏ. Không chạy ngầm: Exfreight trả 403 cho trình duyệt ngầm, và không giả dạng để lách.

## 4. Dữ liệu điền form

| Trường | Nguồn |
| --- | --- |
| Số kiện, bao bì, kích thước, cân, tên hàng | `pickup_extractions` (đổi sang in, lb) |
| ZIP lấy hàng | `pickup_extractions` |
| ZIP giao | kho (`destination.py`) |
| Class | code tính từ tỷ trọng, user sửa được trên form |
| Ngày lấy | user chọn, mặc định ngày làm việc kế tiếp |
| Xếp chồng | theo email; email không nói thì user phải chọn |

Thiếu trường nào thì không hỏi giá, báo user. Email ghi hàng nguy hiểm thì không hỏi giá.

## 5. Interface

`backend/portals/` (không gọi LLM):

```python
class QuoteRequest(BaseModel):
    shipment: str
    quantity: int
    packaging: str
    length_in: float
    width_in: float
    height_in: float
    weight_lb: float  # mỗi kiện
    freight_class: str
    description: str
    origin_zip: str
    dest_zip: str
    ship_date: date
    stackable: bool

def freight_class(length_in: float, width_in: float, height_in: float, weight_lb: float) -> str

class LoginRequired(Exception): ...
class StepFailed(Exception):  # .step: tên bước, không kèm nội dung trang
    ...

class PortalAdapter(Protocol):
    site: str
    def quote(self, page: Page, request: QuoteRequest) -> list[QuoteOption]: ...
```

`agent/quoting/`: `finish_with_agent(page, request, adapter, failed_step) -> list[QuoteOption]`
và `runner.py` (gọi adapter, gọi agent khi `StepFailed`, lưu giá và ảnh); `guard.py` (giới hạn thao tác).

Agent chỉ cần đưa trang tới kết quả: tới nơi thì code đọc giá (`Portal.read_results`); code không đọc
được mới lấy giá agent chép, sau khi đối chiếu với chữ trên trang.

Trước khi bấm Get Quote, adapter đọc lại các ô đã điền; khác `QuoteRequest` thì `StepFailed`.
Cách đọc giá: myUnishippers từ JSON `/svc/shopFlow`; Exfreight và ShipRite từ DOM (ShipRite suy
tên hãng từ file logo; logo lạ thì ghi nguyên mã).

## 6. Giới hạn của agent (chặn bằng code)

- Model không có công cụ: mỗi lượt nhận mô tả trang, trả một thao tác (điền, chọn, bấm, chờ, xong,
  bỏ cuộc) và code kiểm rồi mới làm. Không chạy JavaScript, không mở URL.
- Điền: agent chỉ chỉ ra ô và **tên trường** của `QuoteRequest`; code điền giá trị.
- Bấm: chỉ nút có chữ thuộc danh sách cho phép (quote, rate, rating, next, add...). Chữ chứa book,
  schedule, order, pay, tender, dispatch, confirm, ship now thì luôn chặn, kể cả "Book this quote".
- Rời khỏi tên miền của web đó thì dừng. Ô mật khẩu không điền được.
- Giá agent trả về phải thấy đúng nguyên văn (giá và hãng) trên trang, không thì bỏ.
- Tối đa 20 thao tác mỗi web mỗi lần.
- Giá do agent lấy được ghi chú "AI lấy"; bước code hỏng được log để sửa adapter.
- Model: bắt đầu bằng `haiku`, kẹt lần đầu (thao tác không được, bỏ cuộc, không đọc được giá) thì dùng `claude-sonnet-5-6` cho phần còn lại; `--model` ép một model. Nội dung trang web (có thể gồm thông tin tài khoản) được gửi cho Claude.

## 7. Thứ tự làm

1. `QuoteRequest`, tính class, hàng đợi, form "Lấy giá", `quotes run`, đăng nhập tự động.
2. Adapter myUnishippers → Exfreight → ShipRite, mỗi cái thử trên web thật.
3. Agent dự phòng, thử bằng cách làm hỏng một bước ở từng adapter.

Thư viện mới: `playwright` (dùng Chrome cài sẵn, `channel="chrome"`).

## 8. Giả định

| Giả định | Mức tin |
| --- | --- |
| Chrome do Playwright điều khiển (có cửa sổ) không bị 3 web chặn | đã đo một lần (lấy thử AE-49489) |
| Máy mở được Chrome có cửa sổ (có `DISPLAY`, có `google-chrome`) | đã kiểm |
| Phiên đăng nhập đủ lâu để không phải đăng nhập mỗi lần | chưa biết (hết phiên thì code tự đăng nhập) |
| Form của 3 web giữ nguyên giữa các lô | chưa biết (mới thử một lô) |
| Điều khoản sử dụng của 3 web cho phép tự động hóa | chưa biết, user nên kiểm |

## 9. Nhật ký thiết kế

- 2026-12-29: lấy thử bằng agent trên AE-49489, được 20 (myUnishippers), 23 (Exfreight), 8
  (ShipRite) mức giá. Exfreight tính hàng xếp chồng được; form ShipRite không có ô xếp chồng.
- 2026-12-29: chạy thật bằng code: tự đăng nhập Exfreight và ShipRite được; ShipRite 8/8 giá khớp
  lần thử; Exfreight 18-23 giá vì giá về dần (chờ đến khi số dòng đứng yên 30 giây). Chạy ngầm:
  ShipRite được, Exfreight 403. myUnishippers chưa đăng nhập được (web báo sai tên hoặc mật khẩu).
  Agent dự phòng: làm hỏng nút hỏi giá trên ShipRite và Exfreight, agent bấm đúng, code đọc đủ giá.
- 2026-12-29 (sau khi user sửa tài khoản): myUnishippers chạy thật được. Hai chỗ phải sửa: nhãn
  nổi đè lên ô chọn nên mở danh sách bằng phím Enter; "Clear All" không phải thẻ button nên tìm
  theo chữ. Cả 3 web qua `falcon quotes run`: 20, 24, 8 giá.
- 2026-12-29: nút "Xem tiến trình" trong mục Báo giá: từng bước theo web, ghi Code hay Agent, kèm ảnh
  (`DATA_DIR/quote_progress/<mã>/`, chỉ giữ lần gần nhất). Không chụp trang đăng nhập.
- 2026-12-29: khi đang chạy, khung Tiến trình chiếu trực tiếp Chrome (CDP screencast ghi `live.jpg`,
  web tải lại mỗi 0,25 giây); tạm ngừng ở bước đăng nhập (user yêu cầu).
- 2026-12-29: "Xem tiến trình" đổi thành ô nhỏ "Tiến trình ↗" (kèm trạng thái đang chờ/đang chạy), bấm mở cửa sổ
  nổi; `Esc`, nút Đóng hoặc bấm ra nền để đóng (user chọn).
- 2026-12-30: user chỉ muốn chạy build: `./run.sh up|build` tự (khởi động lại) chương trình lấy giá chạy nền,
  `down` tắt; Chrome bị đóng thì lần lấy giá sau tự mở lại.
- 2026-12-30: không đóng tab sau khi lấy giá xong hay lỗi; mỗi web một tab mới, tab cũ để user xem lại và debug
  (user tự đóng; `./run.sh build` khởi động lại Chrome nên mất các tab).
- 2026-12-30 (AE-49379): "Wooden Crate" không có trong danh sách của myUnishippers và ShipRite nên code kẹt, agent
  cũng không chọn được. Nay đổi về loại chung ("Crate"). Lỗi trên web ghi rõ khi agent đã thử và bỏ cuộc.
- 2026-12-30: không tự thu nhỏ cửa sổ Chrome nữa (user không muốn nó biến mất); cần thì `--minimize`. Log mỗi web ghi số
  khung hình trực tiếp và quãng đứng hình dài nhất, để tìm nguyên nhân web cuối bị trễ (chưa rõ).

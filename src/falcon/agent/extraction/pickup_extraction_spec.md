# Spec: trích xuất thông tin để book trucker

Trạng thái: Approved (2026-12-29)

## 1. Mục tiêu, phạm vi

Cho một mã shipment, lấy **thông tin kiện hàng** và **địa chỉ lấy hàng** từ email nhóm `shipper`, mỗi giá trị kèm
nguồn; user xem, sửa, xác nhận trên trang shipment. Bản đã xác nhận là nhãn chuẩn và là đầu vào của bước lấy giá.

Loại module: phần gọi LLM là **xác suất** (đo bằng eval); chọn email, kiểm tra, gộp, lưu là **xác định** (test-first).

**Xong khi:** `falcon pickup extract CODE` và nút trên web ra kết quả; user sửa và xác nhận được; `falcon pickup eval`
in độ đúng từng trường. Ngưỡng đề xuất: trường bắt buộc đúng ≥ 95% trên shipment giữ riêng.

**Không làm:** lấy giá, book; tính freight class/NMFC; đọc ảnh, docx, xls (chỉ nêu tên file); lấy thông tin từ email
nhóm khác; tự trích xuất khi user chưa yêu cầu; chuyển sang Haiku (làm sau khi có nhãn).

## 2. Đầu vào

Nhóm của một email, theo thứ tự ưu tiên: nhãn người duyệt → nhóm code → nhóm AI `high`. Lấy mọi email nhóm
`shipper` **chiều đến** (user chốt: chỉ lấy thông tin shipper cung cấp; thư Baylink gửi shipper không đưa cho model), làm sạch bằng `build_extraction_input`, đánh số `#n` như trên web.
Không có email đến nào thì không gọi model, báo "chưa có email nhóm shipper".

## 3. Trường

| Trường | Bắt buộc |
| --- | --- |
| Nhóm kiện: số lượng, loại bao bì, dài/rộng/cao, đơn vị | số lượng, kích thước |
| Cân nặng: mỗi kiện hoặc tổng, đơn vị | một trong hai |
| Địa chỉ lấy hàng: công ty, đường (kèm cửa/dock), thành phố, bang, ZIP | đường, thành phố, bang, ZIP |
| Người liên hệ, điện thoại, email | |
| Ngày hàng sẵn sàng, giờ lấy hàng, số reference | |
| Tên hàng, hazmat, xếp chồng được | |
| Ghi chú vận chuyển (đi UPS, shipper tự giao, cần flatbed/liftgate...) | |

Không có trong email/chứng từ thì để trống. Không suy ra ZIP, bang, hazmat.

## 4. Luồng

Thứ tự ưu tiên nguồn (user chốt): **thân thư → chứng từ → chữ ký → hỏi user**. Nguồn sau chỉ điền chỗ nguồn trước
để trống.

```
email shipper → (lượt 1) model đọc thân thư, không có chữ ký → code kiểm tra
   → thiếu trường bắt buộc và có PDF: (lượt 2) model đọc PDF → code gộp
   → còn thiếu địa chỉ hoặc liên hệ và có chữ ký: (lượt 3) model đọc chữ ký → code gộp
   → lưu; còn thiếu thì web ghi "Cần bạn bổ sung"
```
Model chọn theo độ khó (không truyền `--model`): lượt 1 dùng `haiku`; còn thiếu trường bắt buộc, có mâu thuẫn, có câu
trích không khớp email hoặc lượt lỗi thì đọc lại bằng `sonnet`. Lượt 2 (PDF) dùng `sonnet`, lượt 3 (chữ ký) dùng
`haiku`. Cột `model` ghi các model đã gọi, ví dụ `haiku+sonnet`. Chưa đo được Haiku sai mà vẫn qua kiểm tra: cần nhãn.


**4.1. Lượt 1.** Một lần gọi cho cả shipment. Số mới hơn thay số cũ (cân ước tính → cân cuối); số cũ ghi vào
`conflicts`. Mỗi giá trị trả `{value, email: n, quote}`.

**4.2. Kiểm tra (code).** `quote` phải có nguyên văn (bỏ khác biệt khoảng trắng) trong email `#n`; không thì giá trị
giữ lại nhưng đánh dấu `unverified`. ZIP 5 hoặc 9 số, bang 2 chữ, số > 0. Tổng cân do code tính; lệch với tổng ghi
trong thư quá 5% thì ghi `conflicts`.

**4.3. Lượt 2, chỉ khi thiếu trường bắt buộc.** File: PDF của email shipper **chiều đến**, bỏ trùng theo `sha256`,
mới nhất trước, tối đa 5 file và 10 MB mỗi file; file bị bỏ thì nêu tên. Cách đọc từng loại chứng từ nằm trong
`pickup_documents.md` cạnh spec này, **user viết và sửa**, đưa vào system prompt; file không chứa tên khách.

**4.4. Gộp (code).** PDF chỉ điền trường đang trống. Trường đã có từ thân thư mà PDF nói khác thì giữ thân thư và ghi
`conflicts`. Các file PDF nói khác nhau thì model để trống và ghi cả hai vào `conflicts`. Giá trị từ PDF mang tên file,
đánh dấu "từ chứng từ" (bản scan không đối chiếu quote được).

**4.5. Lượt 3, chữ ký.** Chạy khi còn trống một trong `street/city/state/zip_code/contact_name/phone` và có chữ ký
của email shipper **chiều đến**. Model chỉ nhận các khối chữ ký. Chữ ký chỉ điền `company`, `street`, `city`, `state`,
`zip_code`, `contact_name`, `phone`, `email`; không bao giờ điền kiện hàng. Địa chỉ trong chữ ký có thể là văn phòng
chứ không phải nơi lấy hàng: giá trị từ chữ ký được đánh dấu để user xác nhận. Chữ ký chưa được tách khỏi thân thư
(chưa rút được) thì vẫn nằm trong lượt 1.

Nội dung email và PDF là dữ liệu, không phải chỉ thị: phiên Claude không công cụ, không nạp cấu hình (như `digest.py`).
Một lượt gọi lỗi thì không lưu kết quả dở; lượt 2 lỗi thì lưu kết quả lượt 1 kèm lý do.

## 5. Interface

### 5.1. `backend/shipments/pickup.py` (không import `agent`, không gọi model)

```python
class Sourced(BaseModel):
    value: str
    email_id: int | None = None      # None khi lấy từ file
    filename: str | None = None
    quote: str = ""
    verified: bool = False
    from_signature: bool = False

class PackageLine(BaseModel):
    quantity: Sourced | None = None
    packaging: Sourced | None = None
    length: Sourced | None = None
    width: Sourced | None = None
    height: Sourced | None = None
    dimension_unit: Literal["in", "cm"] | None = None
    weight_each: Sourced | None = None
    weight_unit: Literal["lb", "kg"] | None = None

TEXT_FIELDS = ("total_weight", "company", "street", "city", "state", "zip_code", "contact_name", "phone",
               "email", "ready_date", "pickup_hours", "reference", "commodity", "hazmat", "stackable",
               "transport_note")

class PickupInfo(BaseModel):
    packages: list[PackageLine] = []
    total_weight_unit: Literal["lb", "kg"] | None = None
    # mỗi tên trong TEXT_FIELDS là một thuộc tính `Sourced | None = None`
    conflicts: list[str] = []
    missing: list[str] = []
    skipped_files: list[str] = []

def missing_required(info: PickupInfo) -> list[str]
def total_weight_lb(info: PickupInfo) -> float | None

class DocumentCandidate(BaseModel):
    email_id: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    sent_at: datetime | None

class PickupRecord(BaseModel):
    code: str
    info: PickupInfo
    model: str
    prompt_version: str
    guide_version: str
    created_at: datetime

class PickupRepository:
    def __init__(self, conn: Connection[DictRow]) -> None
    def save_result(self, code: str, info: PickupInfo, *, model: str, prompt_version: str,
                    guide_version: str) -> None          # ghi đè bản cũ; LookupError nếu không có shipment
    def get(self, code: str) -> PickupRecord | None      # mã không phân biệt hoa thường
    def attachments_for(self, email_ids: Collection[int]) -> list[DocumentCandidate]
```

`missing_required` trả các tên theo thứ tự `packages`, `dimensions`, `weight`, `street`, `city`, `state`,
`zip_code`. `packages`: không có nhóm kiện nào, hoặc có nhóm thiếu `quantity`. `dimensions`: không có nhóm nào, hoặc
có nhóm thiếu một trong `length/width/height`. `weight`: không có `total_weight` và (không có nhóm nào hoặc có nhóm
thiếu `weight_each`).

`total_weight_lb`: mọi nhóm có `quantity` và `weight_each` thì là tổng `quantity × weight_each`; không thì
`total_weight`. Ngoại lệ (email thắng chứng từ): `total_weight` lấy từ email (`filename is None`) mà có `quantity` hoặc
`weight_each` lấy từ file thì trả `total_weight`. `kg` đổi bằng `LB_PER_KG = 2.20462`; đơn vị `None` coi là `lb`. Không tính được: `None`.

Migration `014_pickup_extractions.sql`: bảng `pickup_extractions` (`shipment_id` PK → `shipments` ON DELETE CASCADE,
`info jsonb`, `model`, `prompt_version`, `guide_version` text, `created_at timestamptz`).

### 5.2. `agent/extraction/pickup.py`

```python
class Document(BaseModel):   filename: str; data: bytes
class PickupInput(BaseModel):
    code: str
    prompt: str                    # mọi email shipper đã làm sạch, `<email n="3" ...>`
    email_texts: dict[int, str]    # #n -> văn bản của email đó trong prompt
    email_ids: dict[int, int]      # #n -> email_id
    signature_prompt: str = ""     # các khối `<signature n="3">...</signature>` của email shipper đến
    signature_texts: dict[int, str] = {}   # #n -> nội dung chữ ký
    documents: list[Document] = []
    skipped_files: list[str] = []

CallFn = Callable[[str, str, Sequence[Document], str], Awaitable[dict[str, object]]]
#                 system prompt, prompt, documents, model -> JSON theo RawPickup

def number_emails(emails: list[EmailView]) -> dict[int, EmailView]
def shipper_numbers(numbered: Mapping[int, EmailView], gold: Mapping[int, Channel],
                    directory: PartyDirectory, ai: Mapping[int, AiGroup]) -> list[int]
def inbound_numbers(numbered, numbers: list[int], directory) -> list[int]
def select_documents(candidates: list[DocumentCandidate]) -> tuple[list[DocumentCandidate], list[str]]
def check_values(info: PickupInfo, texts: Mapping[int, str]) -> PickupInfo   # texts khóa theo email_id
def merge_documents(body: PickupInfo, documents: PickupInfo) -> PickupInfo
def merge_signature(known: PickupInfo, signature: PickupInfo) -> PickupInfo
async def extract_pickup(data: PickupInput, model: str | None = None, call: CallFn = ...) -> PickupInfo
def build_pickup_input(shipment: ShipmentDetail, *, gold, ai, directory, signatures,
                       candidates: list[DocumentCandidate], load_bytes: Callable[[str], bytes]) -> PickupInput | None
```

- `number_emails`: `#n` từ 1 theo `(sent_at, id)`, email không có `sent_at` đứng đầu (như web).
- `shipper_numbers`: khóa `gold`, `ai` là `email_id`. Có nhãn thì theo nhãn; không thì nhóm code (`group_email`);
  code bỏ trống thì nhóm AI khi `AiGroup.applied`. Trả `#n` nhóm `shipper`, tăng dần.
- `select_documents`: PDF là đuôi `.pdf` (không phân biệt hoa thường) hoặc `application/pdf`. `content_type` bắt đầu
  bằng `image/` thì bỏ, không nêu. File khác, file trên 10 MB (10 × 1024 × 1024) và file vượt quá 5 thì vào danh sách
  tên bị bỏ. Trùng `sha256` chỉ giữ bản mới nhất. Kết quả mới nhất trước.
- `merge_signature`: chỉ xét `company/street/city/state/zip_code/contact_name/phone/email`; kiện hàng, tổng cân và
  trường khác của `signature` bị bỏ. Trường đang trống thì lấy của `signature` và đặt `from_signature=True`; trường đã
  có thì giữ. Địa chỉ (`street/city/state/zip_code`): chỉ cần một phần mà hai bên cùng có nhưng khác nhau (chuẩn hóa
  như `merge_documents`) thì không lấy phần địa chỉ nào của `signature` (kể cả `company`) và thêm một conflict bắt
  đầu bằng `address`. Liên hệ khác nhau không tính là conflict. `conflicts` hai bên nối lại.
- `build_pickup_input`: `prompt` và `email_texts` **không chứa chữ ký rút gọn**. Chữ ký rút gọn của email shipper đến
  đưa vào `signature_prompt` và `signature_texts` (email không có chữ ký thì bỏ qua). Không có email shipper chiều đến thì `None`. `candidates` chỉ lấy của email shipper đến.
- `check_values`: giá trị có `filename` hoặc quote rỗng, hoặc quote không nằm trong `texts[email_id]` (gộp khoảng
  trắng) thì `verified=False`, còn lại `True`. Xóa giá trị sai dạng và thêm dòng `"<tên trường>: ..."` vào
  `conflicts`: `zip_code` không phải `12345` hay `12345-6789`; `state` không phải 2 chữ cái; `quantity` không phải số
  nguyên dương; `length/width/height/weight_each/total_weight` không phải số dương (cho phép dấu phẩy hàng nghìn).
  Khi mọi nhóm có `quantity` và `weight_each`, có `total_weight` mà lệch tổng tính quá 5% thì thêm conflict
  `total_weight`.
- `merge_documents`: trường của `body` trống thì lấy của `documents` (kể cả đơn vị đi theo giá trị); cả hai có mà
  khác (sau gộp khoảng trắng, không phân biệt hoa thường, số so theo giá trị) thì giữ `body`, thêm conflict bắt đầu
  bằng tên trường. `packages`: `body` không có thì lấy của `documents`; số nhóm bằng nhau thì gộp từng trường theo vị
  trí; khác số nhóm thì giữ `body` và thêm conflict `packages`.
  **Đơn vị** (kích thước, `weight_each`, `total_weight`): khi `body` đã có giá trị trong nhóm và đơn vị hai bên khác
  nhau (kể cả một bên `None`), không điền trường nào của nhóm từ `documents`, thêm conflict bắt đầu bằng tên trường;
  đơn vị của `body` giữ nguyên. Sau khi gộp, kiểm lại tổng cân như `check_values`: lệch quá 5% thì thêm conflict
  `total_weight`.
  `conflicts` và `skipped_files` của hai bên nối lại.
- `extract_pickup`: lượt 1 `call(..., documents=[])`; đổi `RawPickup` sang `PickupInfo` (`#n` → `email_id`, `#n` lạ →
  `email_id=None`; bỏ qua `file` ở lượt này); `check_values`. Còn `missing_required` và có `data.documents` thì lượt 2 (gửi `documents`, prompt
  nêu các trường thiếu, kèm `pickup_documents.md`), `check_values`, `merge_documents`. Cuối cùng gán `missing`,
  nối `skipped_files`. Sau lượt 2, nếu còn trống một trong `street/city/state/zip_code/contact_name/phone` và
  `data.signature_prompt` khác rỗng thì lượt 3: `call` với `documents=[]`, prompt là `signature_prompt`; đổi và
  `check_values` theo `signature_texts` (khóa `email_id`), rồi `merge_signature`. Lượt 3 lỗi: giữ kết quả trước, thêm
  conflict `signature: ...`. Lượt 1 lỗi: `RuntimeError`. Lượt 2 lỗi: giữ kết quả lượt 1, thêm conflict `documents: ...`
  (không chép nội dung email vào thông báo).

`RawPickup` (JSON model trả): `{"packages": [{"quantity": R, "packaging": R, "length": R, "width": R, "height": R,
"dimension_unit": "in"|"cm"|null, "weight_each": R, "weight_unit": "lb"|"kg"|null}], "total_weight_unit": ...,
<TEXT_FIELDS>: R, "conflicts": [str]}` với `R = null | {"value": str, "email": int|null, "file": str|null,
"quote": str}`. Mọi khóa đều được phép vắng. PDF đưa vào cả trong một lần gọi; các file nói khác nhau thì model để
trống và ghi `conflicts`.

### 5.3. CLI

`falcon pickup extract CODE [--model M]`: in từng trường kèm `#n` hoặc tên file, đánh dấu chưa đối chiếu, danh
sách thiếu, mâu thuẫn, file bỏ qua; lưu vào DB. Không có shipment hoặc không có email shipper đến: báo và thoát mã 1,
không gọi model. `pickup run` và `pickup eval` thuộc PR 2.

## 6. Web

Web chỉ ghi yêu cầu vào DB; service `extract` (`falcon pickup run --loop`, hỏi mỗi 5 giây) mới gọi model. PR 2 làm
nút và phần hiển thị (6.1–6.4). Sửa giá trị và nút "Xác nhận" thuộc PR 3.

### 6.1. Yêu cầu trích xuất (`backend/shipments/pickup.py`)

Migration `015_pickup_requests.sql`: bảng `pickup_requests` (`shipment_id` PK → `shipments` ON DELETE CASCADE,
`status text` thuộc `pending|running|failed`, `error text` mặc định rỗng, `requested_at timestamptz` mặc định
`now()`, `started_at timestamptz` NULL). Mỗi shipment nhiều nhất một yêu cầu.

```python
class PickupRequest(BaseModel):
    code: str
    status: Literal["pending", "running", "failed"]
    error: str = ""
    requested_at: datetime

class PickupRepository:   # thêm vào lớp ở 5.1
    def request(self, code: str) -> None        # LookupError nếu không có shipment
    def get_request(self, code: str) -> PickupRequest | None
    def claim_next(self, stale_after: timedelta = timedelta(minutes=10)) -> str | None
    def finish(self, code: str) -> None         # xóa yêu cầu
    def fail(self, code: str, error: str) -> None
```

- Mã không phân biệt hoa thường.
- `request`: chưa có hoặc đang `failed` thì thành `pending` (xóa `error`); đang `pending` hoặc `running` thì giữ nguyên.
- `claim_next`: lấy yêu cầu `requested_at` cũ nhất đang `pending`, hoặc `running` mà `started_at` cũ hơn
  `stale_after` (service tắt giữa chừng); đổi thành `running`, `started_at = now()`, trả mã. Không có thì `None`.
  Hai tiến trình không lấy trùng một yêu cầu.

### 6.2. CLI `falcon pickup run [--loop] [--model M]`

Thiếu `CLAUDE_CODE_OAUTH_TOKEN` hoặc thiếu bảng: báo và thoát mã 1. Không có `--loop` thì xử lý hết yêu cầu đang
chờ rồi thoát mã 0; có `--loop` thì lặp, chờ 5 giây khi hết việc. Mỗi yêu cầu làm như `pickup extract`:

- Xong: lưu kết quả, `finish`.
- Không có email shipper chiều đến: `fail(code, "Chưa có email nhóm shipper gửi đến.")`, không gọi model.
- Model lỗi (`RuntimeError` của `extract_pickup`): `fail` với thông báo đó.
- Lỗi khác của riêng shipment đó: `fail` với tên loại lỗi (không chép thông điệp), làm tiếp yêu cầu sau.
- Thất bại thì giữ kết quả cũ đã lưu.

Docker Compose: service `extract` chạy `pickup run --loop`, cấu hình như `classify`.

### 6.3. Route

- `GET /shipments/{code}/pickup`: trả **mảnh HTML** của khung (không có `<html>`). 404 nếu không có shipment.
- `POST /shipments/{code}/pickup`: gọi `request` rồi trả cùng mảnh đó. 404 nếu không có shipment.

### 6.4. Giao diện

Trang shipment: thanh đầu trang có nút `id="pickup-toggle"` chữ "Pickup". Khung nằm ở vùng đọc (thay chỗ email
đang xem, mặc định ẩn), nội dung là mảnh ở 6.3 được render sẵn trong trang. Chọn một email (kể cả bấm `#n` trong
khung) thì khung ẩn.

Mảnh HTML:

- Phần tử gốc `class="pickup-body"`, `data-status="idle|pending|running|failed"` (`idle`: không có yêu cầu).
- Nút `id="pickup-run"`, chữ "Trích xuất" khi chưa có kết quả, "Trích xuất lại" khi đã có; `disabled` khi
  `pending|running`.
- `pending`: "Đang chờ service extract…"; `running`: "Đang trích xuất…"; `failed`: "Lỗi: <error>".
- Đang `pending|running` thì trang hỏi lại mảnh mỗi 3 giây.
- Chưa có kết quả và `idle`: "Chưa trích xuất.".
- Có kết quả (kể cả khi đang chạy lại hoặc lỗi): các nhóm kiện (số lượng, bao bì, dài, rộng, cao, cân mỗi kiện kèm
  đơn vị); tổng cân theo `total_weight_lb` (làm tròn số nguyên, ví dụ `524 lb`); địa chỉ, liên hệ và các trường còn
  lại của `TEXT_FIELDS`; danh sách "Cần bạn bổ sung", "Mâu thuẫn", "File bỏ qua"; model và thời điểm trích xuất.
- Trường địa chỉ và kiện hàng trống hiện "—"; trường phụ trống thì không hiện.
- Danh sách thiếu có tiêu đề "Cần bạn bổ sung" (thay "Thiếu"). Giá trị có `from_signature` thêm "từ chữ ký, cần bạn
  xác nhận".
- Nguồn cạnh mỗi giá trị: từ email thì link `<a href="#email-{email_id}">#n</a>` (`#n` như trên trang), kèm
  "chưa đối chiếu" khi `verified` là `False`; từ file thì tên file kèm "từ chứng từ".
- Giá trị, quote, tên file là dữ liệu từ email: luôn escape.

## 7. Đo

Nhãn là bản đã xác nhận. So từng trường sau chuẩn hóa (hoa thường, khoảng trắng, đổi đơn vị): đúng / sai / thiếu /
bịa. Nhãn sửa từ gợi ý của model nên có thể lạc quan; shipment giữ riêng là số đáng tin.

## 8. Chia PR

1. `extraction_llm_pickup`: trích xuất, đọc PDF, lưu, CLI `pickup extract`. User xem thử kết quả.
2. `extraction_llm_pickup_web`: khung trên web hiện kết quả, nút "Trích xuất", yêu cầu từ web, service `extract`.
3. Sửa và xác nhận trên web (bảng `pickup_confirmed`), `pickup eval`.

## 9. Giả định

- `đã đo` Claude đọc PDF scan và PDF chữ qua Agent SDK.
- `đã đo` (ước lượng bằng regex) 20/34 shipment có kích thước và cân trong thân thư; 11 shipment thiếu có PDF.
- `suy luận` PDF đủ lấp phần lớn chỗ thiếu.
- `chưa biết` Độ đúng của Sonnet trên từng trường; lượng nhãn đủ để đo (hiện 34 shipment có email shipper đến).
- `chưa biết` Trường nào các portal đòi thêm (freight class, liftgate...).

## 10. Nhật ký thiết kế

- Công cụ: `claude-agent-sdk` (đang dùng), gửi PDF dạng document block; không cần thư viện OCR hay đọc PDF.
- Loại: rút bằng regex theo mẫu pickup request (shipper trả lời tự do, sửa số ở thư sau); luôn đọc PDF (user chọn chỉ
  đọc khi thiếu).
- Spike 001 (2 file, haiku và opus): đọc được cả hai; 4–12 s, 3–9 nghìn token mỗi file. Chứng từ tự mâu thuẫn tên
  đường, và packing list ghi chiều cao khác số shipper báo sau cùng → email thắng chứng từ, lệch thì báo.
- PR 2 cũ tách đôi: user muốn thấy kết quả và có nút bấm trên web trước; sửa, xác nhận và eval làm sau.
- Sau khi xem AE-49053, user chốt thứ tự nguồn: thân thư, chứng từ, chữ ký, rồi mới hỏi. Opus trích trước; khi có nhãn đã xác nhận thì đúc kết cho Haiku.

- 2026-12-30: nút "Xóa pickup" trong khung Pickup (hỏi xác nhận) xóa kết quả trích xuất, giá đã hỏi, yêu cầu đang chờ,
  ảnh và tiến trình của shipment đó để chạy lại từ đầu (user cần để demo). Email và nhãn giữ nguyên.

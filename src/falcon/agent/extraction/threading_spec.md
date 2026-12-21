# Threading: gán kênh theo thread email của một shipment

Trạng thái: Draft

## 1. Mục tiêu & phạm vi

Một shipment (`AE-xxxxx` trong subject) có nhiều thread song song với Agency, Shipper, Airline và
nội bộ. Hiện `classify_email` gán kênh **từng email** theo From/To, nên khi ai đó reply all rồi bỏ
shipper ra hoặc thêm người nội bộ vào thì email bị đổi kênh. Spec này đổi sang:

- **Kênh là nhãn của cả thread**, quyết định bởi **thư gốc** (thư đầu tiên) của thread.
- Mọi reply trong thread **thừa kế** nhãn đó; không phân loại lại dù người nhận thay đổi.
- Thread ghép bằng header `In-Reply-To` / `References`, chỉ trong phạm vi một shipment.

Đây là **version đầu đơn giản** để người dùng xem kết quả ghép thread và gán nhãn có đúng không,
trên dữ liệu thật, qua lệnh `falcon threads AE-xxxxx`. Không xử lý tình huống phức tạp (mục 9).

Phần việc:

1. DB + ingestion: lưu `In-Reply-To` / `References` cho email mới; lệnh backfill cho email đã sync.
2. Agent: module thuần ghép thread + gán nhãn; `build_extraction_input` dùng nhãn thread.
3. CLI chỉ đọc để xem kết quả.

Tiêu chí hoàn thành: mục 8.

## 2. Không làm (v1)

Xem mục 9 (ngoài phạm vi, để sau). Ngoài ra:

- Không lưu nhãn kênh hay khóa thread vào DB; tính lại mỗi lần đọc.
- Không sửa `classify_email` và `PartyDirectory`.
- Không đổi web UI.
- Không gửi dữ liệu email ra dịch vụ ngoài (không gọi LLM trong spec này).

## 3. Công cụ & công nghệ

Không thêm dependency.

| Việc | Chọn | Lý do |
| --- | --- | --- |
| Đọc header thread | `email` stdlib (`policy.default`), regex `<[^<>\s]+>` lấy message-id | Đã dùng trong `parser.py`; regex đủ cho `<id>` và chịu được header có rác/xuống dòng |
| Backfill header | `imaplib` qua `ImapClient`, `UID FETCH <uid,...> (BODY.PEEK[HEADER.FIELDS (IN-REPLY-TO REFERENCES)])`, parse bằng `email.parser.BytesHeaderParser(policy=policy.default)` | Chỉ tải vài trăm byte mỗi thư; `PEEK` không đánh dấu đã đọc |
| Model | `pydantic` v2 | Theo `coding-convention` |
| CLI | `typer` (thêm lệnh vào `src/falcon/cli.py`) | Theo `coding-convention` |

## 4. Thay đổi DB & ingestion

### 4.1 Migration `009_email_thread_headers.sql`

```sql
-- Header ghép thread. NULL = chưa đọc header (email sync trước migration này, chờ backfill);
-- '' / '{}' = đã đọc nhưng thư không có header đó.
ALTER TABLE emails ADD COLUMN in_reply_to text;
ALTER TABLE emails ADD COLUMN reference_ids text[];
```

- Tên cột `reference_ids` (không phải `references`) vì `REFERENCES` là từ khóa SQL, phải quote ở
  mọi câu truy vấn.
- Không index: chỉ đọc theo shipment (vài chục email), ghép trong Python.

### 4.2 Chuẩn hóa message-id

Hàm thuần mới `src/falcon/backend/ingestion/thread_headers.py`:

```python
def extract_message_ids(raw: str) -> list[str]:
    """Các token `<...>` trong header theo thứ tự xuất hiện, bỏ trùng (giữ lần đầu)."""


def parse_thread_headers(message: Message) -> tuple[str, list[str]]:
    """(in_reply_to, reference_ids) của một thư."""
```

- `in_reply_to` = token đầu tiên của `extract_message_ids(In-Reply-To)`; không có thì `''`.
- `reference_ids` = `extract_message_ids(References)`; không có thì `[]`.
- Token giữ nguyên dấu `<>` và phân biệt hoa/thường, giống cách `emails.message_id` đang lưu
  (`_header_text(message, "Message-ID")`).
- Header hỏng (exception khi đọc) → coi như không có, không làm hỏng cả thư (như `_header_text`).
- Bỏ ký tự NUL như `_clean`.

### 4.3 Sync email mới

- `ParsedEmail` thêm `in_reply_to: str = ""`, `reference_ids: list[str] = []`; `parse_email` điền
  bằng `parse_thread_headers`.
- `IngestionRepository._upsert_email` ghi 2 cột này (luôn khác NULL với email mới).
- `_backfill_email` (email đã có, chạy khi `sync --full`) thêm:
  `UPDATE emails SET in_reply_to = %s, reference_ids = %s WHERE id = %s AND reference_ids IS NULL`.
  Như vậy `sync --full` cũng là một cách backfill, nhưng chậm vì tải cả thư.

### 4.4 Backfill email đã sync: `falcon mail backfill-thread-headers`

Module mới `src/falcon/backend/ingestion/backfill.py`, nhận nguồn IMAP qua Protocol để fake khi test:

```python
class HeaderSource(Protocol):
    def open_folder(self, folder: str) -> FolderStatus: ...
    def fetch_thread_headers(self, uids: list[int]) -> dict[int, tuple[str, list[str]]]: ...


class BackfillResult(BaseModel):
    updated: int  # email đã điền
    missing_on_server: int  # UID không còn trên server
    stale_uidvalidity: int  # nguồn có uidvalidity khác server hiện tại
    failed_folders: list[str]


def backfill_thread_headers(
    repo: IngestionRepository, source: HeaderSource, batch_size: int = 200
) -> BackfillResult: ...
```

Luồng:

1. Repository `emails_missing_thread_headers() -> list[(email_id, folder, uidvalidity, uid)]`:
   mọi email có `reference_ids IS NULL` kèm **tất cả** nguồn trong `email_sources`.
2. Nhóm theo folder. Với từng folder: `open_folder` (readonly). Folder không mở được → ghi vào
   `failed_folders`, sang folder khác. Nguồn có `uidvalidity` khác server → bỏ qua, đếm
   `stale_uidvalidity`.
3. Bỏ email đã được điền ở folder trước (một email có thể ở nhiều folder).
4. `fetch_thread_headers` theo lô `batch_size` UID. `ImapClient.fetch_thread_headers` gửi
   `UID FETCH 1,2,3 (UID BODY.PEEK[HEADER.FIELDS (IN-REPLY-TO REFERENCES)])`, lấy UID từ phần
   metadata của từng phản hồi (regex `UID (\d+)`), parse header bằng `BytesHeaderParser` rồi
   `parse_thread_headers`. UID không có trong phản hồi = không còn trên server.
5. Repository `set_thread_headers(email_id, in_reply_to, reference_ids)`:
   `UPDATE ... WHERE id = %s AND reference_ids IS NULL`. Commit sau mỗi lô.
6. Email còn NULL sau khi duyệt hết nguồn → đếm `missing_on_server` (tính theo email, không theo
   nguồn).

Tính chất:

- **Idempotent**: chỉ chạm dòng `reference_ids IS NULL`; chạy lại khi đã điền hết → `updated = 0`,
  không mở IMAP nếu danh sách rỗng.
- Chỉ ghi 2 cột này; không đổi cột khác, không đụng `sync_state`.
- Không lấy advisory lock của sync: sync và backfill cùng ghi giá trị giống nhau cho cùng thư,
  điều kiện `IS NULL` tránh ghi đè.
- Mailbox không đổi trạng thái (chỉ `PEEK`, `SELECT` readonly).
- Lỗi kết nối/đăng nhập IMAP: thoát mã khác 0, lô đã commit giữ nguyên, chạy lại sẽ làm tiếp.
- CLI in `BackfillResult` một dòng; thoát mã khác 0 nếu `failed_folders` không rỗng.
- Không log nội dung header (message-id chứa domain khách), chỉ log folder + UID khi lỗi.

### 4.5 Read model

`EmailView` (`backend/shipments/models.py`) thêm, đều có mặc định để code/test cũ không vỡ:

- `message_id: str = ""`
- `in_reply_to: str | None = None` (None = chưa backfill)
- `reference_ids: list[str] | None = None`

`ShipmentRepository.get_shipment_detail` SELECT thêm `e.message_id, e.in_reply_to, e.reference_ids`.

## 5. Thuật toán ghép thread & gán nhãn

Module mới `src/falcon/agent/extraction/email_threads.py` (không đặt tên `threading.py` để khỏi trùng
module stdlib). Hàm thuần, không I/O, không đọc DB.

### 5.1 Model

```python
class EmailThread(BaseModel):
    """Một thread trong shipment."""

    key: str  # khóa thread (message-id của thư gốc, hoặc `id:<email.id>`)
    index: int  # 1-based, theo thời gian thư gốc
    channel: Channel | None  # nhãn thread = kênh của thư gốc; None = unknown
    root: EmailView  # thư gốc dùng để gán nhãn
    root_in_db: bool  # False: thư gốc thật không có trong DB, `root` là email sớm nhất
    unknown_addresses: list[str]  # từ EmailLabel của thư gốc, để bổ sung parties.toml
    emails: list[EmailView]  # cũ → mới, gồm cả root nếu root_in_db


def group_threads(emails: list[EmailView], directory: PartyDirectory) -> list[EmailThread]: ...
def thread_channel_by_email(threads: list[EmailThread]) -> dict[int, tuple[int, Channel | None]]:
    """email.id -> (thread.index, thread.channel)."""
```

### 5.2 Các bước

Thứ tự thời gian dùng chung: `(sent_at or datetime.min UTC, id)` như `thread_builder`.

1. **Định danh** của email: `message_id` nếu khác rỗng, ngược lại `id:<email.id>` (email từ test cũ
   hoặc dữ liệu thiếu; tránh gom tất cả email rỗng vào một thread).
2. **Khóa thô**: `reference_ids[0]` nếu có; không thì `in_reply_to` nếu khác rỗng; không thì định
   danh của chính nó. `None` (chưa backfill) coi như rỗng.
3. **Đi theo chuỗi** (bổ sung cho client chỉ gửi `In-Reply-To`): nếu khóa thô là định danh của một
   email E khác trong shipment và khóa thô của E khác chính nó, thay bằng khóa của E; lặp tới khi
   dừng. Có tập `visited` chống vòng lặp (header giả mạo/lỗi): gặp lại thì dừng ở khóa hiện tại.
4. **Gom** email theo khóa cuối.
5. **Thư gốc** của mỗi nhóm: email có định danh bằng khóa (`root_in_db = True`); không có thì email
   sớm nhất trong nhóm (`root_in_db = False`).
6. **Nhãn**: `classify_email(root, directory)` → `channel`, `unknown_addresses`. Chỉ gọi cho thư gốc.
7. Sắp thread theo thời gian thư gốc, đánh `index` từ 1; email trong thread sắp cũ → mới.

Bất biến: mỗi email thuộc đúng một thread; tổng số email của các thread bằng số email đầu vào.

`direction` của từng email **vẫn tính theo chính email đó** (`classify_email(email).direction`):
hướng là thuộc tính của người gửi, không phải của thread.

## 6. Dùng trong `build_extraction_input`

- Gọi `group_threads` một lần; `CleanEmail.channel` = nhãn thread của email (thay cho kênh per email).
- `CleanEmail` thêm `thread: int = 0` (index thread). `render_email` thêm thuộc tính
  `thread="<index>"` vào thẻ `<email …>`.
- `ExtractionInput` thêm `threads: list[ThreadSummary]` (`index`, `channel`, `root_email_id`,
  `email_count`); `render()` in ngay sau thẻ `<shipment>` một dòng mỗi thread:
  `<thread index="1" channel="shipper" root_email="101" emails="6"/>`.
- **Giữ thứ tự email cũ → mới toàn shipment** (không nhóm lại theo thread khi render): logic cắt trích
  dẫn và bỏ dòng đã thấy (`seen_lines`) dựa vào thứ tự thời gian; đổi thứ tự là thay đổi lớn ngoài v1.
- Recipient vẫn hiển thị kênh của từng địa chỉ (`_describe_address`), không đổi.

## 7. CLI xem kết quả: `falcon threads CODE`

Lệnh top-level trong `src/falcon/cli.py`, **chỉ đọc** DB (không IMAP, không ghi). Cần migration đủ
(như `falcon web`); code không tồn tại → in lỗi, thoát mã 1. Đọc `parties.toml` qua
`load_party_directory()`.

Phần định dạng là hàm thuần `format_thread_report(code, threads) -> str` trong `email_threads.py`
để test không cần DB; CLI chỉ đọc dữ liệu rồi `typer.echo`. Giờ in theo UTC (`YYYY-MM-DD HH:MM`).
**Không in thân thư.** Ví dụ:

```
AE-49270: 3 thread, 14 email

[1] shipper  (6 email)
    Gốc: #101 2026-11-02 14:05  ann@baylink.example -> maria@shipper.example
         "AE-49270 pickup request"
    #101 2026-11-02 14:05  ann@baylink.example -> maria@shipper.example  "AE-49270 pickup request"
    #108 2026-11-02 16:40  maria@shipper.example -> ann@baylink.example  "RE: AE-49270 pickup request"
    ...

[2] unknown  (2 email)
    Gốc (không có trong DB, dùng email sớm nhất): #120 ...
    Địa chỉ chưa có trong parties.toml: ops@new-agent.example
    ...

Cảnh báo: 5 email chưa có header thread, chạy `falcon mail backfill-thread-headers`.
```

- Người nhận chỉ in danh sách `To` (nối bằng `, `); không in CC.
- Dòng cảnh báo chỉ có khi có email `reference_ids is None`.

## 8. Test & tiêu chí hoàn thành

Unit (không DB, không IMAP):

- `extract_message_ids` / `parse_thread_headers`: header bình thường; `References` nhiều dòng (folded);
  có rác giữa các token; trùng token; không có header; header hỏng.
- `parse_email` điền 2 trường mới.
- `group_threads` (`tests/agent/test_email_threads.py`), các ca bắt buộc:
  - **Thread bình thường**: gốc Baylink → shipper, 2 reply qua lại → 1 thread nhãn `shipper`, gốc là
    thư đầu, `root_in_db=True`.
  - **Reply all bỏ shipper vẫn giữ nhãn**: reply sau chỉ gửi người nội bộ (classify riêng sẽ ra
    `internal`) → vẫn thuộc thread `shipper`; thêm người nội bộ vào CC/To cũng không đổi nhãn.
  - **Thư gốc không có trong DB**: 2 reply cùng `reference_ids[0]` không khớp email nào → 1 thread,
    `root_in_db=False`, root là email sớm nhất, nhãn theo email đó.
  - **Email không có header** (`None` và rỗng): mỗi email là thread riêng, nhãn theo chính nó;
    email có `message_id=""` không bị gom chung.
  - Hai thread song song (shipper và agency) trong cùng shipment tách đúng, `index` theo thời gian gốc.
  - Reply chỉ có `In-Reply-To` trỏ tới một reply khác → về đúng thread gốc (bước 5.2.3); header vòng
    lặp (A trỏ B, B trỏ A) không treo.
  - `direction` từng email vẫn theo chính email.
- `build_extraction_input`: kênh email reply all bỏ shipper là `shipper`; render có `thread="…"` và
  dòng `<thread …/>`. Test hiện có vẫn qua.
- `format_thread_report`: có nhãn, gốc, số email, cảnh báo chưa backfill; không chứa `body_text`.
- `backfill_thread_headers` với `HeaderSource` giả: điền đúng; chạy lần 2 `updated=0` và không gọi
  IMAP; email ở 2 folder chỉ fetch một lần nếu folder đầu đã có; UID mất → `missing_on_server`;
  `uidvalidity` khác → bỏ qua; folder lỗi → các folder khác vẫn chạy.

Integration (marker `integration`, Postgres thật): migration 009 chạy được; `_upsert_email` lưu 2 cột;
`set_thread_headers` không ghi đè dòng đã có giá trị; `get_shipment_detail` trả 3 trường mới.
Backfill với IMAP thật: chạy tay, không viết test tự động.

Tiêu chí chấp nhận:

- `falcon db migrate` chạy được, chạy lại không lỗi.
- `falcon mail backfill-thread-headers` trên mailbox thật điền header cho email cũ; chạy lần hai báo
  `updated=0`; không email nào trên server đổi trạng thái đã đọc.
- `falcon sync` sau migration lưu header cho email mới.
- `falcon threads AE-49270` in các thread với nhãn; người dùng đối chiếu bằng mắt với Foxmail thấy
  thread và nhãn khớp (ít nhất ca reply all bỏ shipper vẫn mang nhãn shipper).
- `ruff check`, `ruff format --check`, `mypy`, `pytest` (không marker integration) đều qua.

## 9. Ngoài phạm vi (để sau)

- Forward thư sang bên khác (forward tạo/không tạo thread mới, đổi kênh).
- Thread gốc là nội bộ rồi sau đó mới thêm bên ngoài (hiện giữ nhãn `internal`).
- Thư gốc có nhiều bên ngoài cùng lúc (hiện lấy `channel` chính của `classify_email`, bỏ
  `other_channels`).
- Outlook `Thread-Index` / `Thread-Topic`.
- Ghép theo subject hoặc theo nội dung trích dẫn khi thiếu header.
- Thread trải qua nhiều shipment (ghép chỉ trong một shipment).
- Lưu nhãn vào DB, cho người dùng sửa nhãn tay.
- Hiển thị thread/nhãn trên web UI.
- Render input agent nhóm theo thread.

## 10. Giả định cần người dùng xác nhận

1. **Tên cột `reference_ids`** thay cho `references` (từ khóa SQL). NULL nghĩa là chưa backfill.
2. **Bước "đi theo chuỗi"** (5.2.3) là bổ sung ngoài quyết định gốc: chỉ dùng khi khóa thô trỏ vào
   một email khác trong shipment. Không có nó thì client chỉ gửi `In-Reply-To` sẽ làm vỡ thread.
3. **Message-id so khớp chính xác** (giữ `<>`, phân biệt hoa/thường), không chuẩn hóa thêm.
4. **Render giữ thứ tự thời gian** toàn shipment, chỉ thêm `thread="…"` và dòng tóm tắt thread.
5. **`direction` vẫn tính theo từng email**, chỉ `channel` thừa kế từ thread.
6. **Tên lệnh**: `falcon threads CODE` và `falcon mail backfill-thread-headers`; giờ in theo UTC.
7. Backfill dùng mọi folder có trong `email_sources` (kể cả folder không còn trong `SYNC_FOLDERS`).

# Classification v2: gán nhóm cho từng email, LLM chỉ nhận diện địa chỉ lạ

Trạng thái: Đã chốt với người dùng (2026-12-17), chờ implement. Thay `classification_spec.md` (v1: LLM gán kênh theo thread).

## 1. Mục tiêu & phạm vi

Mỗi email của một shipment thuộc **đúng một** trong 6 nhóm: `shipper`, `agency`, `airline`,
`warehouse`, `trucker`, `internal`. Yêu cầu: **từng email đúng**, không phải đúng theo thread.

Quy tắc nghiệp vụ (đã chốt với người dùng):

- Một email chỉ có tối đa **một loại bên ngoài**. Baylink có mặt (To/Cc) là bình thường, không tính.
- Nhóm = loại bên ngoài có trong From/To/Cc của email. Forward theo người trong header.
- Không có bên ngoài nào → `internal`.
- `shipper`: bên Baylink gửi PICK UP REQUEST (kể cả kho/3PL của shipper, ví dụ Acme Group).
  `warehouse`: kho gần sân bay đi, nhận yêu cầu in pouch. `trucker`: chỉ email hỏi/báo đã pickup chưa.
  Hai nhóm sau có thể không có.

Hệ quả: khi `parties.toml` đủ, **phân nhóm hoàn toàn bằng code**. LLM (Opus) chỉ làm một việc:
**đoán nhóm cho địa chỉ lạ**, người dùng xác nhận trên web, code kiểm tra rồi ghi vào `parties.toml`.

Phần việc:

1. Code: `Channel` thêm `TRUCKER`; hàm gán nhóm từng email theo From/To/Cc (mục 4).
2. Opus gợi ý nhóm cho địa chỉ lạ, bấm nút trên web (chạy nền trong container web) hoặc qua CLI;
   ghi file gợi ý (mục 5).
3. Web: khung "Địa chỉ chưa biết" để xác nhận gợi ý; kiểm tra hợp lệ rồi ghi `parties.toml` (mục 6).
4. Web: trang quản lý `parties.toml`: xem, sửa nhóm, xóa mục (mục 6.4).
5. Web: duyệt nhãn gold từng email; CLI đo độ đúng (mục 7).
6. Gỡ phân loại theo thread của v1 khỏi web và agent trích xuất (mục 8).

Tiêu chí hoàn thành: mục 10.

## 2. Không làm (v2)

- Không cho Haiku chạy; không đúc kết rubric tự động. v2 chỉ lưu đủ dữ liệu (input, output,
  `signals`, quyết định của người dùng) để làm sau.
- Không tự chạy gợi ý trong `sync` hay khi mở web; chỉ chạy khi người dùng bấm nút (hoặc CLI).
- Không đụng bước làm sạch email (bước 0) và trích xuất (bước 3).

## 3. Công cụ & công nghệ

| Việc | Chọn | Lý do |
| --- | --- | --- |
| Gọi model | `claude_agent_sdk.query`, khóa như `classifier.py` v1 (`tools=[]`, `setting_sources=[]`, `max_turns=1`, `cwd` tạm rỗng, `output_format` json_schema) | Đã chạy được; email là dữ liệu không tin cậy |
| Ghi `parties.toml` giữ comment | `tomlkit` (dependency mới) | `tomllib` chỉ đọc được |
| Ghi file an toàn | file tạm cùng thư mục + `os.replace` | Web và CLI có thể đọc đúng lúc ghi |
| Docker | Mount `./config:/app/config` (đọc ghi) thay cho mount file `parties.toml:ro` | `os.replace` không làm được trên bind mount một file |
| Web form | Form HTML POST + redirect (303), không thêm JS framework | Giống `mark-all` hiện có |
| Claude trong Docker | CLI Claude Code đi kèm `claude-agent-sdk` (`_bundled/claude`); đăng nhập bằng `CLAUDE_CODE_OAUTH_TOKEN` trong `.env` (lấy bằng `claude setup-token` trên host) | Không phải cài thêm gì vào image, không mount thư mục `~/.claude` |
| Chạy nền trên web | `asyncio` task trong tiến trình web, trạng thái ghi file | Một người dùng, vài khóa mỗi lần; không cần hàng đợi |

## 4. Gán nhóm từng email (code, không LLM)

`backend/shipments/parties.py`:

- `Channel` thêm `TRUCKER = "trucker"`. `parties.example.toml` thêm `[trucker]`, sửa comment theo
  định nghĩa mục 1.
- **Baylink** = `channel_of(addr) is Channel.INTERNAL` hoặc domain trong `INTERNAL_DOMAINS`
  (`baylinkusa.com`). Chuyển `INTERNAL_DOMAINS` từ `agent/extraction/signature.py` sang `parties.py`
  (backend không được import agent); `signature.py` import lại.
- Hàm mới thay cho `classify_email`:

```python
class GroupStatus(StrEnum):
    OK = "ok"  # đúng một loại bên ngoài, hoặc internal
    UNKNOWN = "unknown"  # có địa chỉ lạ và không có bên ngoài đã biết
    CONFLICT = "conflict"  # từ 2 loại bên ngoài trở lên


class EmailGroup(BaseModel):
    group: Channel | None  # None khi UNKNOWN hoặc CONFLICT
    status: GroupStatus
    direction: Direction
    external_channels: list[Channel]  # các loại bên ngoài đã biết có mặt
    unknown_addresses: list[str]  # địa chỉ ngoài Baylink chưa có trong bảng


def group_email(email: EmailView, directory: PartyDirectory) -> EmailGroup: ...
```

Luật (xét **From + To + Cc**):

| Bên ngoài đã biết | Địa chỉ lạ | Kết quả |
| --- | --- | --- |
| 0 loại | 0 | `internal`, `ok` |
| 0 loại | ≥ 1 | `None`, `unknown` |
| 1 loại | bất kỳ | loại đó, `ok`; vẫn liệt kê `unknown_addresses` để bổ sung bảng |
| ≥ 2 loại | bất kỳ | chấm điểm theo lời chào +3, người gửi +2, To +1, Cc +0,5; điểm cao nhất thắng, hòa → `conflict` (xem `group_email`; chốt 2026-12-18) |

`direction`: `out` nếu người gửi là Baylink, ngược lại `in` (như hiện nay).

## 5. Opus gợi ý nhóm cho địa chỉ lạ

Package `agent/classification/` viết lại. Bỏ `thread_input.py`, `review.py`, `runner.py`,
`label_store.py` của v1 (thread_labels không dùng nữa).

### 5.1 Đơn vị hỏi

Gom địa chỉ lạ của một shipment theo **khóa đề xuất**:

- Domain thường → khóa `domain:acmegroup.com` (mọi địa chỉ cùng domain hỏi một lần).
- Domain công cộng (`PUBLIC_DOMAINS`: gmail.com, yahoo.com, hotmail.com, outlook.com, live.com,
  icloud.com, aol.com, qq.com, 163.com, 126.com) → khóa theo từng địa chỉ `address:x@gmail.com`.

### 5.2 Input (mỗi khóa)

```
<party key="domain:agencyco.example">
<addresses>
support@agencyco.example (Support) | xuất hiện: To×5, Cc×2 | gửi: 0
priya@agencyco.example (Priya) | xuất hiện: From×3 | gửi: 3
</addresses>
<signatures>            ← đuôi thư (12 dòng cuối phần viết mới) của email mới nhất mỗi địa chỉ lạ đã gửi
...
</signatures>
<emails>                ← tối đa 5 email có địa chỉ này, mới nhất trước
#12 2026-12-10 From: staff@baylinkusa.com | To: support@agencyco.example | Cc: ... (bên đã biết: không)
Subject: DEBIT NOTE / AE-49471 / ...
Body (đã cắt trích dẫn, ≤ 800 ký tự): Dear Priya, Please find the attached Debit Note...
</emails>
</party>
```

- `#12`: số thứ tự email trong shipment theo thời gian gửi (1-based); code giữ bảng số → `email_id`.
- Mỗi địa chỉ kèm tên hiển thị trong header. Bên đã biết cùng email được ghi kèm nhóm (gợi ý ngữ cảnh,
  nhưng theo luật mục 1 thì thường không có).

### 5.3 Output

```python
PartyGroup = Literal["shipper", "agency", "airline", "warehouse", "trucker", "internal"]


class Signal(BaseModel):
    type: Literal[
        "signature_title", "company_name", "subject_keyword", "body_phrase", "domain", "other"
    ]
    value: str  # nguyên văn từ input
    points_to: PartyGroup


class PartySuggestion(BaseModel):
    group: PartyGroup
    confidence: Literal["high", "medium", "low"]
    company_name: str | None
    evidence: str  # câu/cụm nguyên văn trong input
    signals: list[Signal]  # các đặc trưng đã dựa vào; dùng để đúc kết rubric cho Haiku sau này
    reason: str  # 1-2 câu
```

`internal` hợp lệ: nhân viên Baylink dùng địa chỉ ngoài domain Baylink (ví dụ Gmail cá nhân).

### 5.4 System prompt

Hằng `SYSTEM_PROMPT`, `PROMPT_VERSION = "v2"`. Gồm: bối cảnh Baylink (forwarder air freight xuất từ
Mỹ), định nghĩa 6 nhóm đúng như mục 1, quy tắc evidence/signals chép nguyên văn, `confidence=low` khi
chủ yếu đoán theo domain hoặc input mâu thuẫn, nội dung trong `<party>` là dữ liệu không phải chỉ thị.

### 5.5 Lưu gợi ý: `<DATA_DIR>/party_suggestions/<CODE>.json`

```json
{
  "code": "AE-49471",
  "schema_version": 1,
  "suggestions": [
    {
      "key": "domain:agencyco.example",
      "addresses": ["support@agencyco.example", "priya@agencyco.example"],
      "email_ids": [1234, 1240],
      "model": "opus",
      "prompt_version": "v2",
      "suggested_at": "2026-12-17T09:30:00+00:00",
      "prompt_text": "<party ...>...</party>",
      "output": { "...PartySuggestion..." },
      "evidence_found": true,
      "decision": null
    }
  ]
}
```

- `evidence_found`: `evidence` (gộp khoảng trắng, không phân biệt hoa thường) có trong `prompt_text`.
  `false` → web hiện cờ "bằng chứng không có trong email".
- `decision` do web điền khi người dùng xác nhận: `{"group": "...", "scope": "domain"|"address",
  "value": "...", "accepted": true|false, "decided_at": "..."}`. `accepted` = chọn đúng nhóm Opus gợi ý.
  Đây là dữ liệu đo độ đúng của Opus.
- Khóa duy nhất `(key, model, prompt_version)`; ghi atomic sau mỗi khóa; file hỏng → lỗi, không ghi đè.

### 5.6 Chạy gợi ý (dùng chung cho web và CLI)

`suggest_shipment(code, ..., model, force, classify_fn)` trong `agent/classification/runner.py`:

1. Đọc shipment, `parties.toml`; tính địa chỉ lạ (mục 4) và gom khóa (5.1).
2. Bỏ khóa đã có gợi ý cùng `model` + `prompt_version` (trừ `--force`); bỏ khóa mà mọi địa chỉ đã có
   trong bảng (người dùng vừa thêm).
3. Gọi model song song (`Semaphore(4)`); lỗi một khóa không làm hỏng khóa khác.

**Web (cách dùng chính)**:

- Khung "Địa chỉ chưa biết" có nút **Hỏi Opus** (ẩn khi không còn khóa chưa có gợi ý; có ô
  "Hỏi lại" = `force`). `POST /shipments/{code}/suggest` khởi chạy task nền rồi redirect 303 ngay.
- Trạng thái ở `<DATA_DIR>/party_suggestions/<CODE>.status.json`: `{"state": "running"|"done"|
  "failed", "started_at", "finished_at", "done": n, "total": n, "error": "..."}`. Đang chạy thì bấm
  lại không tạo task mới.
- Khi `running`, trang hiện "Opus đang phân tích n/N…" và tự tải lại mỗi 5 giây
  (`<meta http-equiv="refresh">`); `done`/`failed` thì thôi tải lại. Lỗi hiện thông điệp, không có
  thân thư. Web khởi động lại giữa chừng: file còn `running` quá 10 phút coi là `failed`.
- Thiếu `CLAUDE_CODE_OAUTH_TOKEN` (và `ANTHROPIC_API_KEY`) trong môi trường: nút bị vô hiệu, ghi
  "Chưa cấu hình đăng nhập Claude (xem README)".
- **Chiều phụ thuộc giữ nguyên**: `frontend` không import `agent`. `create_app(..., suggest_fn)`
  nhận hàm chạy gợi ý qua tham số; `cli.py` (đã import cả hai) truyền `suggest_shipment` vào.
  `suggest_fn=None` (test) → không có nút.

**CLI** (chạy tay, ví dụ thử nhiều shipment): `falcon parties suggest CODE [--model opus] [--force]`,
in báo cáo (khóa, nhóm, confidence, công ty, cờ), không in thân thư.

Thay cho `falcon classify-threads` (xóa lệnh này).

**Docker**: thêm `CLAUDE_CODE_OAUTH_TOKEN` vào `.env` (không commit, không log). User `falcon` trong
image cần thư mục home ghi được (CLI Claude ghi cấu hình): `useradd --create-home` hoặc
`HOME=/tmp/falcon`.

## 6. Web: xác nhận địa chỉ lạ, ghi `parties.toml`

### 6.1 Hiển thị

Trang `/shipments/{code}`:

- Tab nhóm: All, Shipper, Agency, Airline, Warehouse, Trucker, Internal; tab `Unknown` và
  `Conflict` chỉ hiện khi có email. Trong tab, email xếp theo ngày như tab All (bỏ dòng tiêu đề thread).
- Mỗi hàng email có nhãn nhóm nhỏ (như hiện nay).
- Khung **"Địa chỉ chưa biết"** (chỉ hiện khi có): mỗi khóa một dòng gồm các địa chỉ, số email, gợi ý
  Opus (nhóm, confidence, công ty, evidence, cờ `evidence_found=false`) nếu có. Chưa có gợi ý thì ghi
  "Chưa có gợi ý" và vẫn cho chọn tay; nút **Hỏi Opus** ở đầu khung (5.6).
- Mỗi dòng: chọn nhóm (mặc định = gợi ý), chọn phạm vi (domain / địa chỉ; domain công cộng chỉ có
  địa chỉ), nút **Lưu**.

### 6.2 `POST /parties`

Form: `code`, `key`, `scope`, `value`, `group`. Luồng: kiểm tra (6.3) → ghi `parties.toml` → điền
`decision` vào file gợi ý (nếu có) → redirect 303 về trang shipment. Lỗi → redirect kèm thông báo lỗi
hiện trên trang, không ghi gì.

### 6.3 Kiểm tra hợp lệ (code, `backend/shipments/parties_writer.py`)

| Kiểm tra | Lỗi khi |
| --- | --- |
| Định dạng | `scope=address` không phải email hợp lệ; `scope=domain` không phải domain hợp lệ (có dấu chấm, ký tự `[a-z0-9.-]`) |
| Nhóm | không thuộc 6 nhóm |
| Domain công cộng | `scope=domain` với domain trong `PUBLIC_DOMAINS` |
| Baylink | domain Baylink (`INTERNAL_DOMAINS`) gán nhóm khác `internal` |
| Trùng | giá trị đã có trong bảng (cùng nhóm: báo "đã có", không ghi; khác nhóm: lỗi mâu thuẫn) |
| Mâu thuẫn domain | thêm `address` thuộc domain đã có với nhóm khác: **cho phép** (địa chỉ cụ thể thắng domain), hiện cảnh báo |

Ghi: `tomlkit` đọc file, thêm vào `[nhóm].domains` hoặc `[nhóm].addresses` (tạo bảng nếu thiếu),
ghi atomic. File chưa có → tạo từ `parties.example.toml` rỗng mục. Đường dẫn theo `PARTIES_FILE`
như `load_party_directory`.

### 6.4 Trang quản lý `/parties`

- Link "Parties" trên thanh trên cùng. Bảng mọi mục, gom theo nhóm: giá trị, loại (domain/địa chỉ),
  nhóm (ô chọn), nút **Lưu** và **Xóa**; ô lọc theo chữ.
- `POST /parties/update` (`value`, `scope`, `group` mới) và `POST /parties/delete` (`value`, `scope`).
  Xóa hỏi xác nhận bằng `confirm()` của trình duyệt.
- Sửa dùng cùng bảng kiểm tra 6.3 (trừ dòng "Trùng" với chính mục đang sửa).
- **Sao lưu trước mỗi lần ghi** (thêm, sửa, xóa): chép file hiện tại sang
  `config/parties_backup/parties-<UTC thời gian>.toml`, giữ 50 bản mới nhất. Trang có nút
  **Hoàn tác lần ghi gần nhất** (`POST /parties/undo`: chép bản sao lưu mới nhất đè lại, rồi xóa bản đó).
  Thêm `config/parties_backup/` vào `.gitignore` (chứa domain khách như `parties.toml`).
- Sau khi ghi chỉ báo "Đã lưu"; v2 không tính email nào bị đổi nhóm, người dùng tự kiểm tra trên
  trang shipment.

## 7. Nhãn gold và đo độ đúng

### 7.1 Web

- Mỗi email trong khung đọc có ô chọn nhóm gold (mặc định trống). `POST /emails/{id}/gold`.
- Nút **"Đúng hết"** trên thanh trên: ghi gold = nhóm hiện tại cho mọi email `ok` chưa có gold.
- Email đã có gold mà khác nhóm code tính → hàng email có dấu cảnh báo.

### 7.2 File `<DATA_DIR>/gold_labels/<CODE>.json`

```json
{"code": "AE-49471", "schema_version": 1,
 "labels": {"1234": {"group": "agency", "labeled_at": "..."}}}
```

Khóa theo `email_id` (ổn định khi sync thêm email).

### 7.3 `falcon parties eval [CODE]`

Với mọi file gold (hoặc một mã): so `group_email` hiện tại với gold, in độ đúng tổng và theo nhóm,
liệt kê email sai (số thứ tự, subject, nhóm code, nhóm gold). Kèm tỷ lệ `accepted` của gợi ý Opus từ
các file `party_suggestions`.

## 8. Gỡ phân loại theo thread

- `threads.py`: `EmailThread` bỏ `channel`, `unknown_addresses`; `group_threads` không nhận
  `directory`; bỏ `thread_channel_by_email`. Ghép chuỗi reply vẫn giữ (agent trích xuất dùng `thread`).
- `classify_email` / `EmailLabel`: thay bằng `group_email` / `EmailGroup`; cập nhật nơi gọi
  (`thread_builder.py`, `channels.py`, `extraction/__init__.py`, test).
- `thread_builder.CleanEmail.channel` = `group_email(...).group` của chính email đó.
- `frontend/channel_view.py`: gom theo nhóm từng email; bỏ `ThreadRow`, nhãn LLM.
  Xóa `frontend/thread_labels.py`.
- `digest_store.relabel_digests` / `falcon digests relabel` dùng nhóm từng email.
  `frontend/digests.CHANNELS` thêm `trucker`.
- `falcon threads CODE` vẫn in chuỗi reply, mỗi email kèm nhóm của nó.
- File `<DATA_DIR>/thread_labels/` cũ: bỏ qua, không đọc, không xóa.

## 9. Test

Unit (không DB, không gọi model thật):

- `group_email`: từng dòng bảng mục 4; Cc được tính; Baylink theo bảng `internal` và theo domain;
  `trucker`; forward (To agency, nội dung shipper) → agency.
- Gom khóa: domain thường gộp; domain công cộng tách theo địa chỉ; địa chỉ đã có trong bảng bị bỏ.
- Input gợi ý: đánh số `#n` đúng thứ tự thời gian; cắt độ dài; chữ ký chỉ của địa chỉ lạ.
- Kho gợi ý: ghi/đọc, upsert theo khóa, `decision` giữ khi chạy lại, file hỏng → lỗi không ghi đè;
  runner với `classify_fn` giả: bỏ khóa đã có, `--force`, một khóa lỗi các khóa khác vẫn lưu.
- `parties_writer`: mọi dòng bảng 6.3; giữ comment và thứ tự file sau khi ghi; tạo bảng `[trucker]`
  khi thiếu.
- Web: khung địa chỉ lạ hiện khi có, ẩn khi không; `POST /parties` hợp lệ ghi file và redirect, không
  hợp lệ không ghi và hiện lỗi; gold ghi đúng file; "Đúng hết" bỏ qua email `unknown`/`conflict`.
- `eval`: đếm đúng/sai, theo nhóm.

## 10. Tiêu chí chấp nhận

- Trên web AE-49471 bấm **Hỏi Opus**: trang hiện tiến độ, xong thì mọi khóa lạ có gợi ý; bấm lần hai
  (không "Hỏi lại") không gọi model. `falcon parties suggest AE-49471` cho kết quả tương tự.
- Trên web AE-49471: xác nhận hết địa chỉ lạ → tab Unknown biến mất, `parties.toml` có mục mới, comment
  cũ còn nguyên; container web ghi được file.
- Người dùng duyệt gold cho AE-49471; `falcon parties eval AE-49471` in độ đúng.
- `ruff check`, `ruff format --check`, `mypy`, `pytest` (không marker integration) đều qua.

## 11. Ngoài phạm vi (để sau)

- Haiku: few-shot/rubric từ gợi ý đã `accepted` và `signals`; đo Haiku so với quyết định người dùng.
- Chạy gợi ý tự động khi có địa chỉ lạ mới (sync).
- Bước 0 (làm sạch, boilerplate, thẻ liên hệ) và bước 3 (trích xuất).

## 12. Giả định

Đã xác nhận (2026-12-17):

1. **Cc được tính** khi gán nhóm (theo quy tắc "phần chi tiết của email"). Khác v1/`classify_email`
   cũ (bỏ Cc).
2. **Email có cả bên đã biết lẫn địa chỉ lạ** → lấy nhóm của bên đã biết, vẫn hỏi địa chỉ lạ.
5. **Web được ghi** `parties.toml`, `party_suggestions/`, `gold_labels/` (trước đây web chỉ ghi dấu
   đã đọc). Không có đăng nhập: chấp nhận vì web chỉ chạy trên máy người dùng.
6. **Tab nhóm xếp email theo ngày** giống tab All, bỏ khối tiêu đề thread trong tab.

3. **Web thêm, sửa, xóa** mục `parties.toml` (mục 6.4), có sao lưu và hoàn tác.
4. **Gợi ý chạy từ web** bằng `claude-agent-sdk` trong container web, đăng nhập bằng
   `CLAUDE_CODE_OAUTH_TOKEN` (mục 5.6). CLI giữ lại để chạy tay.

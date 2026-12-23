# CLAUDE.md

## Mục tiêu dự án (falcon)

Agent hỗ trợ team Baylink (forwarder air freight xuất từ Mỹ) xử lý email theo từng lô hàng, đích cuối là **book trucker**. Nguyên tắc: **code trước, LLM sau**; mỗi bước phải **đo được** trên nhãn người duyệt rồi mới sang bước sau.

| # | Bước | Cách làm | Branch |
| --- | --- | --- | --- |
| 1 | Đọc email IMAP → PostgreSQL, gom theo mã shipment trong subject (`AE-49471`) | code | (đã xong) |
| 2 | Phân nhóm từng email bằng **code**: bảng tra + cho điểm (mục "6 nhóm"); user duyệt nhãn chuẩn trên web, đo độ phủ và độ đúng | code | `classification_code_*` |
| 3 | Chuyển bảng tra (`config/parties.toml`) vào PostgreSQL, kèm lịch sử xác nhận | code | `parties_code_db` |
| 4 | Làm sạch input cho LLM: bỏ trích dẫn, boilerplate, gom chữ ký (mức đủ dùng) | code phục vụ LLM | `classification_llm_*` |
| 5 | Opus gợi ý nhóm cho địa chỉ lạ và email `conflict`, kèm bằng chứng → **user duyệt** (human in the loop) → ghi vào bảng tra | LLM + người | `classification_llm_*` |
| 6 | Opus đúc kết các gợi ý đã duyệt thành rubric markdown (dấu hiệu, ví dụ, có version) → Haiku dùng rubric; không tự tin thì hỏi user. Đo trên shipment giữ riêng | LLM + người | `classification_llm_*` |
| 7 | Phân nhóm đủ chính xác thì dạy Opus **trích xuất** thông tin lô hàng (báo giá trucker, booking airline, AWB, consignee...), rồi chuyển cho Haiku tương tự | LLM | `extraction_llm_*` |
| 8 | Lấy giá 5 broker/portal, so sánh, gợi ý | code | `quote_code_*` |
| 9 | Book theo lựa chọn user (làm sau cùng) | code + xác nhận của user | `booking_code_*` |

Ngưỡng chuyển bước (đề xuất, chỉnh khi có số liệu): code đúng ≥ 98% trên email đã gán nhóm; Haiku đúng ≥ 95% trên shipment giữ riêng.

## Pipeline xử lý email của một shipment

```
Email của 1 shipment (đánh số #1..#N theo thời gian gửi)
  → (1) Gán nhóm bằng code (bảng tra + điểm); địa chỉ lạ/hòa điểm → unknown/conflict
  → (2) Làm sạch input cho LLM (bỏ trích dẫn, boilerplate, gom chữ ký)
  → (3) LLM gợi ý nhóm cho unknown/conflict → user duyệt → bổ sung bảng tra
  → (4) Gọt dữ liệu theo nhóm, agent trích xuất thông tin, mỗi giá trị kèm số email nguồn (#7)
```

### 6 nhóm (party)

| Nhóm (code) | Là ai |
| --- | --- |
| `shipper` | Bên Baylink gửi PICK UP REQUEST; nơi lấy hàng (kể cả kho/3PL của shipper, ví dụ Acme Group) |
| `agency` | Đại lý của Baylink ở nước đến (khách hàng kiểu "Agent" trong logistics). Trong code dùng `agency` để không nhầm với AI agent |
| `airline` | Hãng bay, GSA, bộ phận booking/cargo |
| `warehouse` | Kho gần sân bay đi; Baylink gửi yêu cầu in pouch. Có thể không có |
| `trucker` | Trucker; chỉ email hỏi/báo hàng đã pickup chưa. Có thể không có |
| `internal` | Chỉ khi **toàn bộ** người trong email là team Baylink |

Quy tắc (mỗi email đúng **một** nhóm):

- Baylink có mặt (To/Cc) là bình thường, không tính.
- Nhóm tính bằng **điểm**, nhóm điểm cao nhất thắng. Điểm cho nhóm của một người bên ngoài: được gọi tên trong lời chào (`Dear Laura,`, so tên gần đúng với tên trong To/Cc) **+3**; là người gửi **+2**; ở To **+1**; ở Cc **+0,5**. Ví dụ Baylink gửi pickup request cho shipper, Cc agency → `shipper`; debit note gửi agency, Cc Baylink → `agency`.
- Hòa điểm → `conflict` để người xem. Người gửi/To có địa chỉ lạ mà chưa có nhóm đã biết → `unknown` (hỏi user), không đoán theo Cc. Lời chào chung chung ("Hi all"), không có, hoặc tên không có trong header thì bỏ qua.
- Forward: theo người trong header, không theo nội dung được forward.
- Không có bên ngoài nào → `internal`.

### Quyết định đã chốt

- **Kết hợp code + LLM**: bảng tra `config/parties.toml` xử lý bên đã biết; LLM chỉ xử lý địa chỉ lạ. Opus (model mạnh) tạo nhãn mẫu và đúc kết đặc trưng/rubric; sau đó chuyển cho Haiku.
- **Bổ sung bảng tra qua user**: gặp địa chỉ lạ, agent đoán nhóm kèm bằng chứng và hỏi user; user xác nhận, code kiểm tra hợp lệ rồi ghi vào `parties.toml` (giữ comment, dùng `tomlkit`). Domain công cộng (gmail...) chỉ thêm theo địa chỉ, không theo domain.
- **Nhãn chuẩn (gold)**: user tự duyệt 5–10 shipment trên web để đo độ đúng của Opus/Haiku.
- **Boilerplate** (thông báo nghỉ lễ, khuyến cáo bảo hiểm...) có thể đổi theo thời gian: phát hiện bằng tần suất lặp (đoạn chuẩn hóa, thay số) + fuzzy match với danh sách đã biết; khối mới/khớp thấp thì cho agent/user duyệt rồi cập nhật danh sách.
- **Nguồn trích xuất**: model chỉ thấy/trả số email (`#7`); khi lưu, code đổi sang `email_id` trong DB.
- **Gặp vấn đề kỹ thuật cản goal thì sửa** (ví dụ mount `parties.toml` đang `:ro` trong `docker-compose.yml`).

## Trạng thái hiện tại (2026-12-21)

Mục này chỉ tả hiện trạng, không ghi lịch sử. Xong một feature thì viết lại (xem "Cập nhật tiến độ" trong `.claude/project.md`).

**Đã có trên `main`**

- Sync IMAP → PostgreSQL mọi mail; web xem theo shipment, trang Unassigned, đánh dấu đã đọc.
- Gán nhóm từng email bằng code (`group_email` + `config/parties.toml`), hiện ở tab trên web. Đọc thân thư thô (6 dòng đầu, để tìm lời chào), không dùng LLM.
- Nhãn chuẩn và đo (bước 2, `backend/shipments/classification_eval_spec.md`): user chọn nhóm đúng từng email trên trang shipment (lưu trong PostgreSQL, bảng `email_gold_labels`, `gold_shipments`), nút "Đúng hết", nút "Giữ riêng" (hold-out), nút "Lệch (N)" lọc và tô các email có nhãn khác nhóm code; `falcon parties eval [CODE] [--split all|dev|holdout]` in độ phủ, độ đúng, ma trận nhầm, email sai.
- Làm sạch email cho input trích xuất (`agent/extraction/`).
- Bổ sung bảng tra khi duyệt (`backend/shipments/parties_edit_spec.md`): chọn "Nhóm đúng" cho email có đúng một khóa lạ (domain, hoặc địa chỉ nếu domain công cộng) thì web tự ghi vào `config/parties.toml` (giữ comment, `tomlkit`, ghi nguyên tử, kèm comment ngày + mã shipment) và hiện "Hoàn tác"; từ hai khóa lạ hoặc nhóm `internal` thì hỏi từng khóa; shipment giữ riêng bị chặn. Container `web` ghi được `config/` (chạy với uid của host, `FALCON_UID`), `sync` chỉ đọc. Đổi code thì `./run.sh build` (`up` không build lại image). Số đo `parties eval` trên shipment dev lạc quan sau khi thêm; số đáng tin là hold-out.

**Đang làm và việc kế tiếp** (số bước theo bảng "Mục tiêu dự án")

- Bước 2, việc tiếp: user duyệt 5–10 shipment, chạy `falcon parties eval` lấy số đầu tiên. Đo trước khi có nhãn (2026-12-21): code gán `unknown` cho 83,7% email vì bảng tra mới có 8 domain/1 địa chỉ; 50 domain lạ phổ biến nhất phủ 82% lần xuất hiện, nên bổ sung bảng tra là việc lợi nhất.
- Bước 3: chưa có spec (sẽ thay phần ghi file của `parties_edit.py` bằng bản ghi vào PostgreSQL).
- Bước 4–5: spec `agent/classification/classification_spec_v3.md` (LLM phân loại từng email, header + thân mới + chữ ký một dòng, đọc lùi tối đa 3 email). Đã có code: `falcon parties input CODE` (in input cho LLM) và `falcon parties llm-eval` (đo trên gold, kết quả ghi `DATA_DIR/llm_eval/`). Chưa có số đo từ model thật; việc kế tiếp là chạy `llm-eval` và đọc kết quả. Duyệt email `uncertain` trên web: chưa có spec.
- Bước 6: spec `agent/classification/rubric_spec.md` (Opus đúc kết rubric từ nhãn dev, Haiku đọc rubric trong system prompt). Đã có code: `falcon rubric distill [--from vNNN --errors FILE]` (ghi `DATA_DIR/rubrics/classification/vNNN.md` + `vNNN.domains.json`, code kiểm tra khuôn luật, độ dài, không tên/domain khách), `falcon rubric check vNNN`, `falcon rubric domains vNNN` (user duyệt từng đề xuất domain rồi ghi bảng tra), `falcon parties llm-eval --rubric vNNN` (thêm độ đúng theo luật). Chưa có rubric nào và chưa có số đo; việc kế tiếp: user gán nhãn 10 shipment của spec (bấm "Giữ riêng" 3 shipment trước), chạy `rubric distill` ra v001, rồi đo bốn lần A–D trên giữ riêng.

Chưa làm: bước 7–9.

## Đặt tên branch

`<chức năng>_<code|llm>_<mô tả>`. `code` / `llm` chỉ **cách làm của chức năng mà branch phục vụ**, không phải branch đó viết bằng gì hay được kiểm chứng ra sao. Với classification:

- `classification_code_*`: gán nhóm bằng code và tính điểm (`group_email`, bảng tra).
- `classification_llm_*`: phân nhóm bằng LLM, gồm cả việc viết bằng code để phục vụ nó (làm sạch input cho Opus, lưu gợi ý, CLI).

Ví dụ `classification_llm_input` (làm sạch input cho Opus), `classification_llm_v3` (Opus gợi ý nhóm cho địa chỉ lạ).

## Kiến trúc

Mỗi đầu việc một package. Chi tiết và chiều phụ thuộc: `src/falcon/backend/README.md`.

```
src/falcon/
  cli.py              # falcon db | mail | sync | threads | digests | parties eval|input|llm-eval | rubric distill|check|domains | web
  backend/
    config.py         # đọc .env, config/sync.toml
    storage/          # PostgreSQL, migration, file đính kèm
    ingestion/        # IMAP -> DB, mọi mail kể cả chưa có mã; header thread + backfill
    shipments/        # truy vấn đọc; parties.py (bảng tra nhóm), parties_edit.py (thêm/xóa mục bảng tra), threads.py (ghép chuỗi reply), gold.py + evaluation.py (nhãn chuẩn, đo)
  frontend/           # web UI xem mail, tab theo nhóm (mỗi email một nhóm, xếp theo ngày)
  agent/
    extraction/       # làm sạch email, chữ ký, digest (threading_spec.md)
    classification/   # phân nhóm bằng LLM (classification_spec_v3.md); rubric.py + distill.py: rubric cho Haiku (rubric_spec.md)
    templates/        # mẫu pickup request
```

`agent` đọc dữ liệu qua `backend`; `backend` và `frontend` không import `agent` (web đọc file JSON do agent ghi trong `DATA_DIR`).

Chuỗi reply ghép bằng header `In-Reply-To`/`References`.

## Các portal (5 broker) — cho bước lấy giá/book sau này

| Portal | URL | Ghi chú |
| --- | --- | --- |
| Priority1 | https://dashboard.priority1.com/ltl/quotes/create/<account-id> | LTL (<account-id> là ID gắn với tài khoản) |
| ShipRite | https://ondemand.shiprite.com/quick-quote/new | Hàng quá khổ/quá nặng có thể phải báo giá qua email |
| Exfreight (Flipstone) | https://exfreight.flipstone.com/menu/customer | Vào từ menu customer |
| myUnishippers | https://www.myunishippers.com/ship/ltl | LTL |
| SpeedShip (Worldwide Express) | https://www.speedship.com/ship/ltl | Nhánh LTL |

Adapter thống nhất: `get_quote(QuoteRequest) -> list[Quote]`, `book(Quote) -> Booking`. Ưu tiên: API chính thức > Playwright bắt JSON API ngầm > Playwright đọc DOM.

## Nguyên tắc bắt buộc

- **Book là hành động có tiền, khó hoàn tác.** Không bao giờ book khi chưa có xác nhận rõ ràng của user cho đúng lô hàng, trucker và mức giá. Ngay trước khi submit phải lấy lại giá; lệch thì dừng và hỏi lại.
- Chỉ xử lý đúng shipment ID user yêu cầu.
- Email thiếu thông tin bắt buộc thì **hỏi user**, không tự đoán.
- **Không commit bí mật.** Mật khẩu email, tài khoản portal, cookie/session nằm ngoài repo (`.env`, đã có trong `.gitignore`). `config/parties.toml` cũng ngoài repo (chứa domain khách).
- Nội dung email được phép gửi cho Claude (Anthropic) để phân nhóm/trích xuất. Không gửi cho dịch vụ khác ngoài các portal cần để báo giá/book. Không in thân thư ra log.

## Câu hỏi còn mở

- File đính kèm (PDF/Excel) có cần đọc khi trích xuất không?
- Tài khoản 5 portal, 2FA/CAPTCHA, hạn mức giá được book: chưa xác minh.

## Môi trường

- Python (xem `.python-version`), quản lý bằng `uv` (`pyproject.toml`, `uv.lock`).
- Mã nguồn trong `src/falcon/`. Chạy bằng Docker Compose (`./run.sh`).

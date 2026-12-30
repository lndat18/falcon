# CLAUDE.md

## Mục tiêu dự án (falcon)

Agent hỗ trợ team Baylink (forwarder air freight xuất từ Mỹ) xử lý email theo từng lô hàng, đích cuối là **book trucker**. Nguyên tắc: **code trước, LLM sau**; mỗi bước phải **đo được** trên nhãn người duyệt rồi mới sang bước sau.

| # | Bước | Cách làm | Branch |
| --- | --- | --- | --- |
| 1 | Đọc email IMAP → PostgreSQL, gom theo mã shipment trong subject (`AE-49471`) | code | (đã xong) |
| 2 | Phân nhóm từng email bằng **code**: bảng tra + cho điểm (mục "6 nhóm"); user duyệt nhãn chuẩn trên web, đo độ phủ và độ đúng | code | `classification_code_*` |
| 3 | Chuyển bảng tra (`config/parties.toml`) vào PostgreSQL, kèm lịch sử xác nhận | code | `parties_code_db` |
| 4 | Làm sạch input cho LLM: bỏ trích dẫn, boilerplate, gom chữ ký (mức đủ dùng) | code phục vụ LLM | `classification_llm_*` |
| 5 | Sonnet gợi ý nhóm cho địa chỉ lạ và email `conflict`, kèm bằng chứng → **user duyệt** (human in the loop) → ghi vào bảng tra | LLM + người | `classification_llm_*` |
| 6 | Sonnet đúc kết các gợi ý đã duyệt thành rubric markdown (dấu hiệu, ví dụ, có version) → Haiku dùng rubric; không tự tin thì hỏi user. Đo trên shipment giữ riêng | LLM + người | `classification_llm_*` |
| 7 | Phân nhóm đủ chính xác thì dạy Sonnet **trích xuất** thông tin lô hàng (báo giá trucker, booking airline, AWB, consignee...), rồi chuyển cho Haiku tương tự | LLM | `extraction_llm_*` |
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

- **Kết hợp code + LLM**: bảng tra `config/parties.toml` xử lý bên đã biết; LLM chỉ xử lý địa chỉ lạ. Model chỉ dùng Haiku và Sonnet (user chốt 2026-12-30, không dùng Opus): Haiku cho việc chạy thường xuyên (phân nhóm, rút chữ ký, digest); Sonnet cho trích xuất pickup, đúc kết rubric và agent lấy giá dự phòng.
- **Bổ sung bảng tra qua user**: gặp địa chỉ lạ, agent đoán nhóm kèm bằng chứng và hỏi user; user xác nhận, code kiểm tra hợp lệ rồi ghi vào `parties.toml` (giữ comment, dùng `tomlkit`). Domain công cộng (gmail...) chỉ thêm theo địa chỉ, không theo domain.
- **Nhãn chuẩn (gold)**: user tự duyệt 5–10 shipment trên web để đo độ đúng của Sonnet/Haiku.
- **Boilerplate** (thông báo nghỉ lễ, khuyến cáo bảo hiểm...) có thể đổi theo thời gian: phát hiện bằng tần suất lặp (đoạn chuẩn hóa, thay số) + fuzzy match với danh sách đã biết; khối mới/khớp thấp thì cho agent/user duyệt rồi cập nhật danh sách.
- **Nguồn trích xuất**: model chỉ thấy/trả số email (`#7`); khi lưu, code đổi sang `email_id` trong DB.
- **Gặp vấn đề kỹ thuật cản goal thì sửa** (ví dụ mount `parties.toml` đang `:ro` trong `docker-compose.yml`).

## Trạng thái hiện tại (2026-12-30)

Mục này chỉ tả hiện trạng, không ghi lịch sử. Xong một feature thì viết lại (xem "Cập nhật tiến độ" trong `.claude/project.md`).

**Đã có trên `main`**

- Mọi chữ hiển thị trên web là tiếng Anh (CLI, log, prompt và spec vẫn tiếng Việt).
- Sync IMAP → PostgreSQL mọi mail; web xem theo shipment, trang Unassigned, đánh dấu đã đọc. Hai trang danh sách gom theo tuần (thứ Hai–Chủ nhật), trang Shipments có số tuần này cạnh tuần trước, trang Unassigned lọc theo loại đoán từ subject (`frontend/weekly_spec.md`). Đầu trang shipment có hai hàng: hàng 1 là lô, cụm duyệt nhãn và tab `Email`/`Pickup`; hàng 2 là tìm và lọc nhóm (`frontend/DESIGN.md`).
- Gán nhóm từng email bằng code (`group_email` + `config/parties.toml`), hiện ở tab trên web. Đọc thân thư thô (6 dòng đầu, để tìm lời chào), không dùng LLM.
- Nhãn chuẩn và đo (bước 2, `backend/shipments/classification_eval_spec.md`): user chọn nhóm đúng từng email trên trang shipment (lưu trong PostgreSQL, bảng `email_gold_labels`, `gold_shipments`), nút "All correct", nút "Hold out" (hold-out), nút "Mismatch (N)" lọc và tô các email có nhãn khác nhóm code, ô tìm email (từ khóa hoặc `#n`; `#n` là số thứ tự dùng chung với báo cáo eval); `falcon parties eval [CODE] [--split all|dev|holdout]` in độ phủ, độ đúng, ma trận nhầm, email sai.
- Làm sạch email (`agent/cleaning/cleaning_spec.md`), dùng chung cho phân nhóm và input trích xuất (`agent/extraction/`): code bỏ mã ảnh, đích link, thư cũ (gồm kiểu webmail, header dùng hai chấm kiểu Trung và `On ... wrote:` bị ngắt dòng), khuyến cáo, đuôi quảng cáo, chân thư Baylink và tách khối chữ ký; Haiku rút tên, công ty, địa chỉ, điện thoại của mọi người gửi, thay khối bằng các dòng tên, email, công ty, địa chỉ, điện thoại (code kiểm tra nguyên văn, lưu bảng `email_signatures`; `falcon clean signatures`, `classify run` tự rút). Trang shipment có mục "Cleaned version" dưới mỗi email.
- Bổ sung bảng tra khi duyệt (`backend/shipments/parties_edit_spec.md`): chọn "Correct group" cho email có đúng một khóa lạ (domain, hoặc địa chỉ nếu domain công cộng) thì web tự ghi vào `config/parties.toml` (giữ comment, `tomlkit`, ghi nguyên tử, kèm comment ngày + mã shipment) và hiện "Undo"; từ hai khóa lạ hoặc nhóm `internal` thì hỏi từng khóa; shipment giữ riêng bị chặn và ẩn nút thêm. Container `web` ghi được `config/` (chạy với uid của host, `FALCON_UID`), `sync` chỉ đọc. Đổi code thì `./run.sh build` (`up` không build lại image). Số đo `parties eval` trên shipment dev lạc quan sau khi thêm; số đáng tin là hold-out.
- Phân nhóm bằng LLM (`agent/classification/classification_spec_v3.md`): header + thân mới + chữ ký rút gọn (vài dòng), đọc lùi tối đa 3 email. `falcon parties input CODE` in input cho LLM; `falcon parties llm-eval [--split] [--model] [--rubric vNNN]` đo trên nhãn chuẩn, kết quả ghi `DATA_DIR/llm_eval/`.
- Rubric cho Haiku (bước 6, `agent/classification/rubric_spec.md`): `falcon rubric distill [--from vNNN --errors FILE]` để Sonnet đúc kết nhãn dev thành `DATA_DIR/rubrics/classification/vNNN.md` + `vNNN.domains.json` (code kiểm tra khuôn luật, độ dài, không tên/domain khách); `falcon rubric check vNNN`; `falcon rubric domains vNNN` (user duyệt từng đề xuất domain rồi ghi bảng tra). Bản đang dùng: v002 (v001 sửa tay theo user: subject có `ON HAND`/`ONHAND` là giấy kho xác nhận hàng đã tới → `warehouse`, trừ email toàn Baylink), 10 luật.
- Nhóm AI trên web (`agent/classification/ai_groups_spec.md`): service `classify` cứ 5 phút gọi Haiku + v002 cho email code để `unknown`/`conflict` (14 ngày gần nhất, chưa có nhãn, không thuộc shipment giữ riêng), lưu bảng `email_ai_groups`. Web: AI chắc (`high`) thì email vào thẳng nhóm, dấu `AI`; `medium`/`uncertain` ở lại Unknown/Conflict với gợi ý `AI? <nhóm>`, chờ user chọn "Correct group". Cần `CLAUDE_CODE_OAUTH_TOKEN` trong `.env`. `falcon classify run --rubric vNNN [--days] [--limit] [--loop]` chạy tay; `falcon classify report` so với nhãn, nếu `high` đúng dưới 95% thì xem lại việc vào thẳng nhóm.
- Số đo trên giữ riêng (3 shipment, 68 email): code đúng 46/46 email gán được (phủ 67,6%); Haiku + v001 đúng 64/66 = 97,0% (phủ 97,1%), đạt ngưỡng 95%; code trước rồi Haiku cho `unknown`/`conflict` đúng 68/68. v002 chạy cùng bộ: đúng 64/67, v001 chạy lại 65/67; lặp 3 lần trên shipment có lỗi thì ngang nhau (55/62 và 55/63). Lỗi còn lại đều là `warehouse` bị gán `trucker`. Bộ đo còn nhỏ, nên thêm shipment giữ riêng mới trước khi đổi rubric hay bảng tra.
- Sau khi đổi cách làm sạch email (cùng ngày, cùng dữ liệu, Haiku + v002): bản mới và bản cũ đều đúng 64/67 trên giữ riêng, cùng 3 email sai.
- Bảng kho gần sân bay đi (`backend/shipments/warehouses_spec.md`): sân bay, tên kho, email liên hệ, địa chỉ, điện thoại, chữ trong subject email ONHAND. User sửa `config/warehouses.toml` (ngoài git), `falcon warehouses import` nạp vào PostgreSQL, `falcon warehouses list` xem.
- Kho giao hàng theo shipment (cùng spec, mục 3): `falcon pickup destination CODE` lấy "Airport of Departure" trong bảng báo giá ở thân HTML thô của email agency đầu tiên có bảng (code, không LLM), rồi tra bảng kho; nhiều sân bay hoặc chưa có kho thì báo user. Trên web là mục "Deliver to" trong khung Pickup.
- Trích xuất pickup (bước 7, phần 1; `agent/extraction/pickup_extraction_spec.md`): `falcon pickup extract CODE` đọc email nhóm `shipper` (nhãn người duyệt, rồi code, rồi AI `high`) bằng Haiku (chưa đạt kiểm tra thì Sonnet; PDF luôn Sonnet), lấy kiện hàng và địa chỉ lấy hàng, mỗi giá trị kèm `#n` và câu nguyên văn (code đối chiếu). Thứ tự nguồn: thân thư, rồi PDF của email đến (chỉ khi thiếu trường bắt buộc, tối đa 5 file), rồi chữ ký (chỉ địa chỉ và liên hệ, đánh dấu để user xác nhận), còn thiếu thì hỏi user; nguồn sau chỉ điền chỗ trống. Cách đọc chứng từ: `agent/extraction/pickup_documents.md` (user sửa). Kết quả lưu bảng `pickup_extractions`. Chưa đo độ đúng (chưa có nhãn).
- Pickup trên web (spec mục 6): nút "Pickup" trên trang shipment mở khung kết quả, mỗi giá trị kèm link `#n`; nút "Extract" ghi yêu cầu vào `pickup_requests`, service `extract` (`falcon pickup run --loop`) gọi Sonnet, khung tự cập nhật. Chưa sửa/xác nhận được trên web.
- Báo giá trucker (`backend/shipments/quotes_spec.md`): bảng `shipment_quotes`; mục "Quotes" trong khung Pickup gộp giá các web, rẻ trước, ghi "suggested" cạnh trucker có trong `config/truckers.toml` (chỉ được gợi ý các hãng này; chưa tự chọn mức giá), kèm ảnh trang kết quả từng web để đối chiếu; `falcon quotes import` nạp tay.
- Tự lấy giá (`agent/quoting/quoting_spec.md`): nút "Get quotes" (chọn ngày lấy, class, xếp chồng) ghi `quote_requests`; `./run.sh up|build` tự bật `falcon quotes run --loop` chạy nền (ngoài Docker vì cần Chrome có cửa sổ, log `var/quotes.log`, Chrome bị đóng thì tự mở lại) tự đăng nhập bằng tài khoản trong `.env`, điền form trên myUnishippers, Exfreight, ShipRite; code kẹt thì agent làm tiếp (Haiku, kẹt thì Sonnet; không bấm được book/pay). Đã chạy thật cả 3 web (AE-49489). Ô "Progress ↗" trên web mở cửa sổ nổi hiện từng bước (Code hay Agent) kèm ảnh của lần lấy gần nhất (`shipments/quote_progress.py`). Tab Chrome để mở sau khi lấy giá (để debug). Bao bì trong email đổi về loại chung (`Wooden Crate` → `Crate`). Nút "Delete pickup" trên web xóa trích xuất, giá và tiến trình của một lô để chạy lại từ đầu. Chưa làm lô nhiều nhóm kiện, hàng nguy hiểm, dịch vụ thêm.
- Pickup chỉ đọc email do shipper gửi đến (không đọc thư Baylink gửi).
- Theo dõi LLM (`agent/tracing_spec.md`): token, chi phí ước tính, thời gian của từng lượt gọi, theo bước và shipment, trên Langfuse self-host (`docker-compose.langfuse.yml`, bật bằng `./run.sh langfuse-env >> .env` rồi `./run.sh build`, mở `http://localhost:3000`). Chỉ gửi số liệu, không gửi prompt, email hay câu trả lời.

**Đang làm và việc kế tiếp** (số bước theo bảng "Mục tiêu dự án")

- Bước 2, việc tiếp: email người ngoài gửi mà có từ hai nhóm bên ngoài thì dùng email trước (tối đa 3) để chọn giữa các nhóm đó. Đã đo thử, chưa có spec; lấy thẳng nhóm của email trước thì sai nhiều hơn.
- Bước 7, việc tiếp (PR 3 theo spec): sửa và xác nhận thông tin pickup trên web (bảng `pickup_confirmed`), `falcon pickup eval`; có nhãn xác nhận thì Sonnet đúc kết hướng dẫn cho Haiku.
- Bước 7, địa chỉ giao (kho): việc tiếp là thêm kho cho các sân bay còn thiếu.
- Bước 3: chưa có spec (sẽ thay phần ghi file của `parties_edit.py` bằng bản ghi vào PostgreSQL).

- Bước 8, việc tiếp: theo dõi phiên đăng nhập và độ ổn định; thêm Priority1, SpeedShip; chọn mức giá gợi ý.

Chưa làm: phần còn lại của bước 7 (ngoài pickup: booking airline, AWB, consignee...), phần còn lại của bước 8, bước 9.

## Đặt tên branch

`<chức năng>_<code|llm>_<mô tả>`. `code` / `llm` chỉ **cách làm của chức năng mà branch phục vụ**, không phải branch đó viết bằng gì hay được kiểm chứng ra sao. Với classification:

- `classification_code_*`: gán nhóm bằng code và tính điểm (`group_email`, bảng tra).
- `classification_llm_*`: phân nhóm bằng LLM, gồm cả việc viết bằng code để phục vụ nó (làm sạch input cho Opus, lưu gợi ý, CLI).

Ví dụ `classification_llm_input` (làm sạch input cho Opus), `classification_llm_v3` (Opus gợi ý nhóm cho địa chỉ lạ).

## Kiến trúc

Mỗi đầu việc một package. Chi tiết và chiều phụ thuộc: `src/falcon/backend/README.md`.

```
src/falcon/
  cli.py              # falcon db | mail | sync | threads | digests | warehouses import|list | quotes import|run | parties eval|input|llm-eval | classify run|report | clean signatures | rubric distill|check|domains | pickup extract|run | web
  backend/
    config.py         # đọc .env, config/sync.toml
    storage/          # PostgreSQL, migration, file đính kèm
    ingestion/        # IMAP -> DB, mọi mail kể cả chưa có mã; header thread + backfill
    shipments/        # truy vấn đọc; parties.py (bảng tra nhóm), parties_edit.py (thêm/xóa mục bảng tra), threads.py (ghép chuỗi reply), gold.py + evaluation.py (nhãn chuẩn, đo), ai_groups.py (đọc/ghi nhóm AI), pickup.py (thông tin pickup và yêu cầu trích xuất), warehouses.py (bảng kho), quotes.py (giá đã hỏi), destination.py (kho giao hàng theo shipment)
    portals/          # điều khiển web báo giá bằng Playwright (không LLM)
  frontend/           # web UI xem mail, tab theo nhóm (mỗi email một nhóm, xếp theo ngày)
  agent/
    tracing.py        # số liệu các lượt gọi LLM gửi Langfuse (tracing_spec.md)
    cleaning/         # làm sạch thân email, chữ ký, mẫu thư cố định (dùng chung)
    extraction/       # input và digest cho trích xuất (threading_spec.md); pickup.py: trích xuất thông tin book trucker (pickup_extraction_spec.md)
    quoting/          # lấy giá: chạy portal, agent dự phòng (quoting_spec.md)
    classification/   # phân nhóm bằng LLM (classification_spec_v3.md); rubric.py + distill.py: rubric cho Haiku (rubric_spec.md); ai_groups.py: nhóm AI cho web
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
- **Không commit bí mật.** Mật khẩu email, tài khoản portal, cookie/session nằm ngoài repo (`.env`, đã có trong `.gitignore`). `config/parties.toml` cũng ngoài repo (chứa domain khách), `config/warehouses.toml` cũng vậy (email liên hệ).
- Nội dung email được phép gửi cho Claude (Anthropic) để phân nhóm/trích xuất. Không gửi cho dịch vụ khác ngoài các portal cần để báo giá/book. Không in thân thư ra log.

## Câu hỏi còn mở

- Trích xuất pickup chỉ đọc PDF; Word/Excel/ảnh có cần đọc không?
- Tài khoản 5 portal, 2FA/CAPTCHA, hạn mức giá được book: chưa xác minh.

## Môi trường

- Python (xem `.python-version`), quản lý bằng `uv` (`pyproject.toml`, `uv.lock`).
- Mã nguồn trong `src/falcon/`. Chạy bằng Docker Compose (`./run.sh`).

# Tracking: đồng bộ email Foxmail (IMAP) vào PostgreSQL, xem theo shipment

Trạng thái: Approved (2026-11-23); cập nhật cấu trúc và hành vi sync/web ngày 2026-11-30; thêm dấu chưa đọc ngày 2026-12-01

> Từ 2026-12-18, `unassigned_spec.md` sửa các mục 2, 6, 7, 8, 10: sync mọi mail (kể cả không có mã) ở mọi folder trừ Spam/Trash và có trang Unassigned.

## 1. Mục tiêu & phạm vi

Xây hệ thống đơn giản để **track từng shipment**, trong mỗi shipment có **toàn bộ email** của shipment đó.

- Foxmail chỉ là client. Nguồn dữ liệu là mailbox IONOS đọc qua **IMAP** (`imap.ionos.com:993` SSL, theo tab Server trong Foxmail). Dùng `ingestion/imap_client.py` (chỉ đọc, `BODY.PEEK`).
- Một **sync worker** định kỳ kéo mail mới, nhận diện shipment ID, lưu vào **PostgreSQL** cài trên máy này.
- Một **web UI tối giản** (chỉ đọc mail; chỉ ghi dấu đã đọc của chính nó):
  - Trang danh sách: mỗi hàng là một shipment (vd. `AE-49270`).
  - Bấm vào một hàng: trang chi tiết liệt kê các email của shipment đó (như danh sách mail trong Foxmail).
- Trọng tâm là backend: sync đúng, idempotent, không mất mail. UI chỉ đủ để xem.

Tiêu chí hoàn thành: xem mục 9.

## 2. Không làm (v1)

- Không trích xuất dữ liệu lô hàng (ZIP, trọng lượng...), không lấy giá, không book: thuộc spec khác.
- Không gửi/trả lời mail, không thay đổi mailbox (không đánh dấu đã đọc, không xóa, không di chuyển).
- Không đồng bộ xóa/di chuyển/flag: mail đã lưu thì giữ nguyên (append-only).
- Không tìm shipment ID trong thân thư hoặc nội dung file đính kèm (xem mục 10).
- Không IMAP IDLE, không hàng đợi/Celery, không async.
- Không đăng nhập/phân quyền cho web (chỉ bind `127.0.0.1`), không phân trang, không JS framework.
- Không tải nội dung từ xa trong mail, trừ ảnh `https` (xem mục 7; đổi ngày 2026-12-01).
- Không lưu file `.eml` gốc; không tải lại file đính kèm quá lớn có chính sách riêng.
- Không ORM, không Alembic.

## 3. Công cụ & công nghệ

| Việc | Chọn | Lý do |
| --- | --- | --- |
| DB | PostgreSQL (cài sẵn trên máy), kết nối qua `DATABASE_URL` | Người dùng đã chọn |
| Driver | `psycopg` 3 (`psycopg[binary,pool]`), SQL thuần | Ít bề mặt lỗi hơn ORM cho 5 bảng; sync khớp với `imaplib` đồng bộ. Developer xác nhận wheel hỗ trợ Python 3.14 qua context7/`uv` trước khi chốt |
| Migration | File `migrations/NNN_*.sql` đánh số + bảng `schema_migrations`, file nằm ở `backend/storage/migrations/`, chạy bằng `falcon db migrate` | Đủ cho v1, không kéo thêm Alembic |
| Web | `fastapi` + `uvicorn` + `jinja2` (render server, autoescape bật) | Người dùng đã chọn; 2 trang, không build step |
| CLI | `typer` | Theo `coding-convention` |
| Model dữ liệu | `pydantic` v2 | Theo `coding-convention` |
| Parse mail | `email` stdlib (`policy.default`) | Đã dùng trong `ImapClient.fetch` |
| Lưu file đính kèm | Ổ đĩa ngoài repo, `DATA_DIR/attachments/<sha256>` | Người dùng đã chọn; DB chỉ giữ metadata |
| Đồng bộ | Polling theo UID | Người dùng đã chọn; đơn giản, chạy lại an toàn |

Dependency mới cần thêm vào `pyproject.toml`: `psycopg[binary,pool]`, `fastapi`, `uvicorn`, `jinja2`, `typer`, `pydantic`. Dev: `pytest`, `httpx` (test web).

## 4. Cấu hình & cấu trúc code

Biến môi trường (thêm vào `.env.example`; không commit giá trị thật):

| Biến | Ý nghĩa | Mặc định |
| --- | --- | --- |
| `IMAP_HOST/PORT/USER/PASSWORD` | Đã có | — |
| `DATABASE_URL` | vd. `postgresql://user:pass@localhost:5432/falcon` | bắt buộc |
| `DATA_DIR` | Thư mục gốc lưu file đính kèm, **ngoài repo** | `~/falcon_data` |
| `SYNC_FOLDERS` | Danh sách folder IMAP, phân cách bằng dấu phẩy | `INBOX,Sent Items` (xem mục 10) |
| `SYNC_INTERVAL_SECONDS` | Chu kỳ polling | `300` |
| `SYNC_SINCE` | `YYYY-MM-DD`: chỉ lấy mail server nhận từ ngày này (IMAP `SINCE`, gồm cả ngày đó). Lùi ngày sau khi đã sync thì phải chạy `falcon sync --full` | trống (lấy tất cả) |

Cấu trúc (mỗi đầu việc một package, xem `backend/README.md`):

```
src/falcon/
  cli.py                   # typer: db migrate | mail folders|peek | sync [--loop] [--full] | web
  backend/
    config.py              # ImapConfig, DatabaseConfig, SyncConfig
    storage/
      connection.py, migrate.py, migrations/001_init.sql
      attachments.py       # ghi file đính kèm ra đĩa theo sha256
    ingestion/
      ingestion_spec.md
      imap_client.py       # IMAP chỉ đọc
      shipment_code.py     # extract_shipment_codes(subject) -> list[str]  (hàm thuần)
      parser.py            # EmailMessage -> ParsedEmail (hàm thuần)
      models.py
      repository.py        # SQL ghi: lock, sync_state, ingest email
      sync.py              # sync_folder / sync_all, nhận MailSource (Protocol) để fake khi test
    shipments/
      models.py, repository.py   # SQL đọc cho web và các bước sau
  frontend/
    app.py, formatting.py, templates/
```

## 5. Mô hình dữ liệu

Một email có thể xuất hiện ở nhiều folder (Foxmail copy/move) và có thể nhắc nhiều shipment ID → tách bảng nguồn và bảng liên kết.

```sql
shipments(
  id bigserial PK,
  code text UNIQUE NOT NULL,            -- 'AE-49270' (chuẩn hóa in hoa)
  created_at timestamptz NOT NULL DEFAULT now(),
  last_read_email_id bigint NOT NULL DEFAULT 0  -- dấu đã đọc của web (migration 006)
)

emails(
  id bigserial PK,
  message_id text UNIQUE NOT NULL,      -- header Message-ID; thiếu thì 'sha256:<hash nội dung>'
  subject text NOT NULL DEFAULT '',
  from_addr text NOT NULL DEFAULT '',
  to_addrs text[] NOT NULL DEFAULT '{}',
  cc_addrs text[] NOT NULL DEFAULT '{}',
  from_name text NOT NULL DEFAULT '',   -- tên hiển thị (migration 004)
  to_names text[] NOT NULL DEFAULT '{}', -- cùng thứ tự với to_addrs
  cc_names text[] NOT NULL DEFAULT '{}',
  sent_at timestamptz,                  -- NULL nếu header Date hỏng
  body_text text NOT NULL DEFAULT '',   -- ưu tiên text/plain; chỉ có HTML thì strip tag
  body_html text NOT NULL DEFAULT '',   -- HTML gốc, chưa lọc (migration 002)
  created_at timestamptz NOT NULL DEFAULT now()
)

email_sources(                          -- email nằm ở folder/UID nào
  email_id bigint FK, folder text, uidvalidity bigint, uid bigint,
  UNIQUE(folder, uidvalidity, uid)
)

shipment_emails(
  shipment_id bigint FK, email_id bigint FK,
  PRIMARY KEY(shipment_id, email_id)
)

attachments(
  id bigserial PK, email_id bigint FK,
  filename text, content_type text, size_bytes bigint,
  sha256 text NOT NULL,                 -- đường dẫn = DATA_DIR/attachments/<sha256>
  content_id text NOT NULL DEFAULT ''   -- ảnh nhúng `cid:` (migration 003)
)

sync_state(
  folder text PRIMARY KEY, uidvalidity bigint NOT NULL, last_uid bigint NOT NULL
)

sync_status(                            -- một dòng (id = 1), migration 005
  last_attempt_at timestamptz NOT NULL,
  last_success_at timestamptz,          -- giữ nguyên khi lượt sau lỗi
  last_error text NOT NULL DEFAULT ''   -- chỉ kiểu lỗi / folder + UID, không có nội dung mail
)

schema_migrations(version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())
```

Index: `shipment_emails(email_id)`, `emails(sent_at)`, `attachments(email_id)`, `email_sources(email_id)`.

Bên cạnh đó: file đính kèm trùng nội dung (cùng sha256) dùng chung một file trên đĩa.

## 6. Luồng sync

`falcon sync` chạy một lượt; `falcon sync --loop` lặp mỗi `SYNC_INTERVAL_SECONDS`; `falcon sync --full` bỏ qua con trỏ đã lưu và quét lại từ đầu (không tạo trùng).

1. Lấy `pg_try_advisory_lock`; không lấy được (đã có worker khác chạy) thì thoát êm.
2. Mở một kết nối IMAP. Với từng folder trong `SYNC_FOLDERS`:
   1. `SELECT` readonly, đọc `UIDVALIDITY` và `UIDNEXT`.
   2. So `UIDVALIDITY` với `sync_state`. Khác hoặc chưa có → coi `last_uid = 0` (quét lại từ đầu). An toàn vì ingest idempotent (dedupe theo `message_id`).
   3. `UID SEARCH UID {last_uid+1}:* SUBJECT "AE-"`. Lọc bỏ UID `<= last_uid` (IMAP luôn trả ít nhất mail cuối với cú pháp `N:*`).
   4. Với mỗi UID: `fetch` → `parser` → `extract_shipment_codes(subject)`. Không có code hợp lệ thì bỏ qua (SEARCH chỉ là bộ lọc thô, substring).
   5. Ghi DB trong **một transaction mỗi email**: upsert `emails` theo `message_id` (`ON CONFLICT DO NOTHING` rồi lấy id), insert `email_sources`, upsert `shipments`, insert `shipment_emails`, lưu file đính kèm và insert `attachments` (chỉ khi email mới). Email đã có mà `body_html` còn rỗng thì được bổ sung (dùng `sync --full` cho mail cũ). Tên hiển thị của mail cũ cũng được bổ sung theo cách này. Tương tự, ảnh nhúng của email đã có được gắn `content_id`, hoặc thêm mới nếu trước đó chưa lưu. Đây là các ngoại lệ duy nhất của append-only. Phần ảnh có `Content-ID` được coi là file đính kèm dù không có tên file.
   6. Sau mỗi email thành công lưu `last_uid = UID` đó (đứt giữa chừng thì chạy tiếp). Sau khi cả folder xử lý xong: `sync_state.last_uid = UIDNEXT - 1` đã đọc ở bước (i), trước khi SEARCH. Mail đến giữa chừng sẽ được lấy ở lượt sau.
3. Nhả advisory lock, đóng kết nối.
4. Ghi kết quả lượt vào `sync_status` (lượt bị bỏ qua vì worker khác giữ lock thì không ghi).

Folder không mở được (sai tên) được báo trong kết quả và lệnh thoát mã khác 0, các folder còn lại vẫn đồng bộ.

Nhận diện shipment ID:

- Regex `(?<![A-Za-z0-9])[AB]?AE-\d{5}(?!\d)`, không phân biệt hoa/thường, lưu dạng in hoa. Ba dạng mã của Baylink: `AE-12345`, `BAE-12345`, `AAE-12345`; mỗi mã là một shipment riêng (`BAE-12345` khác `AE-12345`). Không khớp `AE-1234`, `AE-123456`, `XAE-12345`, `XBAE-12345`.
- Subject chứa nhiều ID → mail thuộc tất cả các shipment đó. Giữ nguyên `Re:`/`Fw:` vì ID vẫn nằm trong subject.

Ghi file đính kèm: ghi ra file tạm rồi `rename` sang `<sha256>` (atomic); đã tồn tại thì bỏ qua. Tên file người gửi chỉ lưu trong DB, **không bao giờ** dùng để dựng đường dẫn.

## 7. Web UI

Không sửa mail, bind `127.0.0.1` (trong Docker bind `0.0.0.0` nhưng compose chỉ mở cổng trên `127.0.0.1` của máy), hàm route đồng bộ (`def`, không `async`). Lệnh `falcon web`. Toàn bộ chữ trên giao diện và thông báo lỗi HTTP dùng tiếng Anh.

- `GET /`: bảng shipment, sắp theo mail mới nhất giảm dần. Cột: code, số email, số file đính kèm, thời điểm email đầu và mới nhất, người gửi và subject mới nhất. Ô lọc `?q=` khớp một phần `code`.
- Chưa đọc: mã shipment ở `/` màu đỏ (thay vì xanh) khi có email `id > shipments.last_read_email_id` không nằm trong folder `Sent Items`. Mở `/shipments/{code}` đặt dấu bằng id lớn nhất đã hiển thị (chỉ tăng). Dấu dùng chung cho mọi người xem web, độc lập với trạng thái đã đọc của mail server. Migration 006 coi mail đã có là đã đọc. `/` trả `Cache-Control: no-store`.
- `GET /shipments/{code}`: danh sách email mới nhất ở trên (`sent_at DESC NULLS LAST, id DESC`), email đầu mở sẵn. Mỗi email: ngày, from, subject; bấm mở `<details>` để xem header kiểu Foxmail (From, To, Cc dạng `Tên<địa chỉ>`, Time đầy đủ; không hiện Size), rồi danh sách file đính kèm, rồi nội dung. Ảnh nhúng đã hiện trong thân mail không liệt kê và không tính vào số file. Code không tồn tại → 404.
- Ngày giờ hiển thị theo múi giờ của máy chạy web (trong Docker: biến `TZ`, mặc định `America/New_York`).
- `GET /view/{id}`: bấm tên file mở tab mới. PDF, ảnh raster và text (xét theo đuôi file) trả `inline` kèm `nosniff` (trừ PDF còn kèm CSP sandbox); loại khác tải về như `/attachments/{id}`. Không bao giờ trả inline HTML, SVG, XML.
- `GET /attachments/{id}`: `FileResponse` từ `DATA_DIR/attachments/<sha256>` với `Content-Disposition: attachment` và tên file đã làm sạch. Không tồn tại → 404.
- Jinja2 autoescape bật. Mail có `body_html` hiển thị giữ màu/định dạng trong `<iframe srcdoc>` với `sandbox` **không có** `allow-scripts` / `allow-forms`, kèm CSP `default-src 'none'; style-src 'unsafe-inline'; img-src data: https: <origin>/inline/`. Ảnh `https` từ server ngoài tự tải như trong Foxmail: chấp nhận người gửi biết mail được mở, lúc nào và từ IP nào. Không gửi referrer; thẻ `meta` và `referrerpolicy` trong HTML mail bị vô hiệu. Ảnh `http` vẫn bị chặn. Không chèn HTML mail trực tiếp vào trang.
- `cid:` trong HTML được đổi thành `/inline/{id}` của file cùng email. Route này chỉ trả PNG, JPEG, GIF, BMP, WebP (không SVG), loại khác → 404.
- Header của các mail có hai màu luân phiên (đếm từ mail cũ nhất). Khối header trích dẫn trong thân HTML (Foxmail, Outlook) dùng cùng màu với mail chứa nó.
- Header mọi trang hiện lần sync thành công gần nhất (`Synced 5 min ago`); đỏ khi chưa sync lần nào, lượt gần nhất có lỗi, hoặc quá `max(3 × SYNC_INTERVAL_SECONDS, 15 phút)` không thành công.
- `GET /health`: JSON `{web, sync: ok|stale, last_success_at, last_error}`, dùng cho Docker healthcheck.
- Mail chỉ có text: `body_text` escape, hiển thị `white-space: pre-wrap`.

## 8. Lỗi & trường hợp biên (phần lõi)

- **Chạy lại / chạy chồng**: sync 2 lần liên tiếp không tạo bản ghi trùng (UNIQUE `message_id`, `(folder, uidvalidity, uid)`, `(shipment_id, email_id)`). Hai worker không chạy song song nhờ advisory lock.
- **Cùng mail ở 2 folder** (hoặc bị move): một dòng `emails`, hai dòng `email_sources`.
- **`UIDVALIDITY` đổi**: quét lại folder từ đầu, không tạo trùng.
- **Một email lỗi parse/ghi** (hỏng MIME, lỗi DB): rollback transaction của email đó, log lỗi kèm folder + UID (không log nội dung mail), dừng folder đó, `last_uid` **không vượt qua** email lỗi, các folder khác vẫn chạy. Lượt sau thử lại. Hạn chế đã biết: một mail "độc" sẽ chặn folder cho tới khi sửa; chấp nhận ở v1.
- **IMAP lỗi kết nối/đăng nhập**: lượt sync fail, thoát mã khác 0; ở chế độ `--loop` log rồi thử lại ở chu kỳ sau. Không để lộ mật khẩu trong log.
- **Mail thiếu `Message-ID`**: dùng `sha256:<hash nội dung>` để vẫn dedupe được.
- **Header Date hỏng**: `sent_at = NULL`, vẫn lưu.
- **Charset lạ / không có text/plain**: dùng `policy.default`; chỉ có HTML thì strip tag bằng `html.parser`; không crash.
- **Mail không có ID hợp lệ trong subject** dù SEARCH khớp: bỏ qua, không lưu.
- **Đĩa/DB đầy**: coi như lỗi email (rollback, dừng folder).
- **Bảo mật**: `DATABASE_URL`, mật khẩu IMAP chỉ ở `.env`; `DATA_DIR` ngoài repo; email thật không gửi ra dịch vụ ngoài (theo CLAUDE.md).

Phần ngoài lõi (UI trình bày, thứ tự cột, phân trang): ghi "Không làm", không mô tả.

## 9. Tiêu chí hoàn thành

- `falcon db migrate` tạo đủ bảng; chạy lại không lỗi.
- `falcon sync` với mailbox thật kéo được các mail có `AE-xxxxx` trong subject (vd. `AE-49270`); chạy lần hai không tăng số dòng.
- `falcon web`: `/` liệt kê shipment; bấm vào `AE-49270` thấy đủ email của shipment, mở được thân thư và tải được file đính kèm.
- Mailbox không bị thay đổi (không mail nào đổi trạng thái đã đọc).
- Test: unit cho `shipment_code`, `parser`; `sync` với `MailSource` giả (fake) kiểm tra idempotent, `UIDVALIDITY` đổi, mail ở 2 folder, mail lỗi không nâng cursor; integration thật với Postgres đánh marker `integration` (job CI cho Postgres do người dùng làm tay trong PR `chore` riêng); web test bằng `httpx`/`TestClient`.

## 10. Giả định cần người dùng xác nhận

1. **Folder cần sync**: mặc định `INBOX` + thư đã gửi. Chạy `scripts/test_imap.py` để lấy tên folder IMAP thật (Foxmail có folder `AE`, `AES`, `NOTI EXFREIGHT`...; chúng có thể là rule cục bộ của Foxmail chứ không tồn tại trên server).
2. **ID chỉ nằm trong subject**: mail có `AE-xxxxx` chỉ trong thân thư sẽ bị bỏ sót. Nếu cần, thêm `OR SUBJECT "AE-" BODY "AE-"` ở bước 6.2.iii và quét thân thư (chậm hơn, nhiều false positive hơn).
3. **Mail không có ID** (vd. "TRAINING VICTOR 2026") không được lưu vì không thuộc shipment nào.

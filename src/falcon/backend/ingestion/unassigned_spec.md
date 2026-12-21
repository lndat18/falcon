# Email chưa có mã shipment ("Unassigned"): đồng bộ hết mail, xem rời như Foxmail

Trạng thái: Approved (2026-12-18)

Bổ sung và sửa `ingestion_spec.md` ở các mục 2 (bỏ "không lưu mail không có ID"), 6 (luồng sync), 7 (web), 8 (biên), 10 (giả định 3). Số mục của spec gốc giữ nguyên.

## 1. Mục tiêu & phạm vi

Lô hàng mới thường có mail đến trước khi được mở số `AE-xxxxx`; hiện nay các mail đó bị bỏ vì subject không có mã. Cần:

- Sync **mọi** email kể từ `SYNC_SINCE` (`config/sync.toml`), ở **mọi folder trừ Spam, Trash và Drafts**, kể cả mail không có mã.
- Mail không có mã nằm "rời", không thuộc shipment nào. Trang web mới **Unassigned** liệt kê từng mail một như danh sách Foxmail (không gom thành lô tạm, không gom thread). Bấm vào một mail thì mở khung xem mail hai bên như trang chi tiết shipment.
- Khi một mail rời nằm cùng chuỗi reply với mail đã có mã (shipment mới được mở số, hoặc mail có mã đến sau), mail rời **tự được gắn** vào shipment đó và biến khỏi Unassigned.

Tiêu chí hoàn thành: mục 9.

## 2. Không làm

- Không gom mail rời thành lô tạm hay thread trên UI; không nút gán mã bằng tay (có thể làm sau).
- Không đọc mã trong thân thư hay file đính kèm (giữ nguyên quyết định của spec gốc).
- Không phân trang (chỉ cắt `LIMIT` mục 7), không tìm toàn văn thân thư.
- Không xóa/sửa mailbox; vẫn `BODY.PEEK`, readonly.
- Không phân loại nhóm (party) cho mail rời, không trích xuất: thuộc pipeline agent.
- Không đổi cách ghép thread trong shipment (`threads.py`).

## 3. Loại module và công cụ

Xác định (test-first). Không thêm thư viện mới. Một migration SQL mới `010_unassigned.sql`.

## 4. Cấu hình

`config/sync.toml` (không bí mật, nạp qua `config.py` như cũ):

| Biến | Ý nghĩa | Mặc định |
| --- | --- | --- |
| `SYNC_FOLDERS` | Danh sách folder phân cách dấu phẩy, hoặc `*` = mọi folder server báo trừ loại trừ | `*` (đổi từ `INBOX,Sent Items`) |
| `SYNC_EXCLUDE_FOLDERS` | Folder loại khỏi `*`, so khớp tên không phân biệt hoa/thường | `Spam,Trash,Drafts` |
| `SYNC_SINCE` | giữ nguyên | |

- Folder có cờ đặc biệt `\Trash` hoặc `\Junk` do server báo cũng bị loại khi dùng `*`, dù tên khác.
- Khi dùng `*`, tên folder lấy nguyên văn từ server, **không `strip`** (folder thật tên `Onhand ` có dấu cách cuối). Với danh sách tường minh vẫn `strip` như cũ.
- Folder trong `SYNC_FOLDERS` tường minh mà cũng nằm trong `SYNC_EXCLUDE_FOLDERS`: loại (loại trừ thắng).

## 5. Mô hình dữ liệu (migration `010_unassigned.sql`)

- `emails.thread_key text GENERATED ALWAYS AS (coalesce(reference_ids[1], nullif(in_reply_to, ''), message_id)) STORED`, kèm index `emails(thread_key)`. Cùng quy tắc `_raw_key` của `threads.py`; mail chưa có header thread (`reference_ids IS NULL`) rơi về `message_id`.
- `sync_state.all_mail boolean NOT NULL DEFAULT false`: `false` = con trỏ cũ (chỉ quét mail có `AE-`), **không được dùng để resume**.
- Index `shipment_emails(email_id)` đã có; mail rời là `NOT EXISTS (SELECT 1 FROM shipment_emails WHERE email_id = e.id)`.
- Không thêm bảng. `SENT_FOLDERS` giữ nguyên `{"Sent Items"}` (Drafts không được sync).

## 6. Luồng sync (thay các bước 6.2.iii–6.2.vi của spec gốc)

Với mỗi folder đã resolve (mục 4):

1. `SELECT` readonly, đọc `UIDVALIDITY`, `UIDNEXT`.
2. `state` dùng để resume chỉ khi: không `--full`, `uidvalidity` khớp **và `state.all_mail` là true**; ngược lại `last_uid = 0`.
3. `UID SEARCH UID {last_uid+1}:* [SINCE d]` (không còn `SUBJECT "AE-"`). Lọc UID `<= last_uid`.
4. Khi không `--full`, bỏ các UID đã có trong `email_sources` của `(folder, uidvalidity)`: không fetch lại. Nhờ vậy lượt quét lại đầu tiên sau khi nâng cấp chỉ tải mail rời (~1 200 mail, xem nhật ký), không tải lại ~6 000 mail đã có. `--full` giữ nguyên nghĩa cũ (fetch lại, bổ sung cột thiếu).
5. Mỗi UID: `fetch` → `parse_email` → `extract_shipment_codes(subject)` (có thể rỗng) → `ingest_email`. Mail không có mã vẫn được ghi (emails, email_sources, attachments) nhưng không có dòng `shipment_emails`.
6. Con trỏ lưu sau từng mail thành công kèm `all_mail = true`; hết folder lưu `UIDNEXT - 1` (như cũ).
7. Sau khi mọi folder xong (kể cả khi có folder lỗi), gọi `attach_threads_to_shipments()` (mục 8) một lần.

`FolderSyncResult`: `skipped_no_code` bỏ, thay bằng `stored_unassigned: int` (mail mới không có mã). `stored` vẫn là tổng mail mới.

## 7. Web

- Sidebar thêm mục **Unassigned** dưới Shipments, kèm số mail chưa đọc nếu > 0 (cách hiển thị số đếm theo kiểu huy hiệu mà sidebar/bảng hiện đã dùng; implement chạy `ui-consistency:finding-patterns` trước khi viết template).
- `GET /unassigned`: bảng mỗi hàng một mail rời, mới nhất trên đầu (`sent_at DESC NULLS LAST, id DESC`). Cột: người gửi (tên hiển thị, không có thì địa chỉ), subject, folder (tên folder nguồn, nhiều folder thì nối bằng `, `), số file (không tính ảnh nhúng), thời điểm. Hàng chưa đọc in đậm/đỏ theo quy ước hiện có của trang Shipments. Ô lọc `?q=` khớp một phần không phân biệt hoa/thường trên `subject`, `from_addr`, `from_name`. Tối đa `UNASSIGNED_LIMIT = 500` hàng; vượt thì hiện dòng "Showing newest 500 of N". `Cache-Control: no-store`. Toàn bộ chữ tiếng Anh.
- `GET /unassigned/{email_id}`: cùng bố cục hai khung và thẻ mail như `shipment_detail.html` nhưng chỉ có mail này (cùng cách xem header, file đính kèm, `iframe srcdoc` sandbox, ảnh nhúng). Mở trang thì đánh dấu mail đã đọc (dùng `POST /emails/{id}/read` có sẵn). `email_id` không tồn tại: 404. Mail đã thuộc shipment: redirect 303 tới `/shipments/{code}` đầu tiên theo thứ tự code.
- Mọi route file (`/view`, `/attachments`, `/inline`) dùng chung, không đổi.
- Trang `/` và `/api/shipment-codes` **không** đổi và không tính mail rời.

## 8. Interface

```python
# ingestion/folders.py  (hàm thuần)
class FolderInfo(BaseModel):          # frozen
    name: str                         # nguyên văn, không strip
    flags: frozenset[str]             # chữ thường, vd. {"\\hasnochildren", "\\junk"}

def resolve_folders(
    configured: Sequence[str],        # ("*",) hoặc tên tường minh
    available: Sequence[FolderInfo],
    exclude: Sequence[str],
) -> list[str]:
    """`*` -> mọi folder trong `available` giữ thứ tự server, trừ tên nằm trong `exclude`
    (casefold) hoặc có cờ \\trash/\\junk. Tên tường minh giữ thứ tự cấu hình, loại tên trong
    `exclude`; tên không có trong `available` vẫn trả lại (để sync báo `unavailable`).
    Không trùng lặp. Không ném lỗi."""

# imap_client.py
ImapClient.list_folder_infos(self) -> list[FolderInfo]
ImapClient.search_since(self, min_uid: int) -> list[int]       # thay search_subject_since
# MailSource Protocol (sync.py): open_folder, search_since, fetch

# config.py
SyncConfig.exclude_folders: tuple[str, ...]        # từ SYNC_EXCLUDE_FOLDERS, mặc định ("Spam","Trash","Drafts")
SyncConfig.folders: tuple[str, ...]                # mặc định ("*",)

# ingestion/repository.py  (IngestionRepository)
get_sync_state(folder) -> FolderSyncState | None   # FolderSyncState thêm trường all_mail: bool
save_sync_state(folder, uidvalidity, last_uid) -> None   # luôn ghi all_mail = true
known_uids(folder: str, uidvalidity: int) -> set[int]
ingest_email(parsed, shipment_codes: list[str], folder, uidvalidity, uid, store_attachment) -> bool
    # shipment_codes được phép rỗng
attach_threads_to_shipments() -> int
    # Với mỗi thread_key có mail rời VÀ có mail đã gắn đúng MỘT shipment (distinct shipment_id = 1):
    # chèn shipment_emails cho mọi mail rời cùng thread_key. Thread có mail ở >= 2 shipment
    # thì để nguyên (không đoán). Idempotent. Trả về số dòng shipment_emails mới.

# sync.py
sync_all(source, repository, folders, data_dir, full=False) -> list[FolderSyncResult]   # folders đã resolve
run_sync(...) -> list[FolderSyncResult] | None     # gọi attach_threads_to_shipments sau sync_all

# shipments/models.py + repository.py
class UnassignedSummary(BaseModel):
    id: int; subject: str; from_addr: str; from_name: str
    sent_at: datetime | None; folders: list[str]; attachment_count: int; is_read: bool
class UnassignedList(BaseModel):
    items: list[UnassignedSummary]; total: int; unread_total: int

ShipmentRepository.list_unassigned(query: str | None = None, limit: int = 500) -> UnassignedList
ShipmentRepository.count_unassigned_unread() -> int            # cho sidebar
ShipmentRepository.get_unassigned_email(email_id: int) -> EmailView | None   # None nếu không có HOẶC đã thuộc shipment
ShipmentRepository.get_email_shipment_code(email_id: int) -> str | None      # code đầu tiên theo thứ tự, None nếu rời/không có
```

Lỗi: `resolve_folders` và truy vấn đọc không ném lỗi nghiệp vụ; lỗi DB/IMAP truyền lên như cũ. `limit` phải >= 1 (ném `ValueError`).

## 9. Hành vi, biên và tiêu chí hoàn thành

- Mail không mã được lưu một dòng (dedupe `message_id`), có `email_sources` cho mọi folder nó nằm; không có `shipment_emails`; `list_unassigned` trả nó, `get_unassigned_email` trả nó.
- Mail ở `AE` và `INBOX` cùng `message_id` chỉ là một dòng, `folders` liệt kê cả hai.
- Mail có mã trong subject vẫn gắn shipment như cũ và **không** xuất hiện ở Unassigned.
- Mail rời `R` có `thread_key = K`; sau đó mail `M` có mã `AE-1` cùng `thread_key K` được ingest; sau `attach_threads_to_shipments`, `R` thuộc `AE-1` và không còn ở Unassigned. Thứ tự đến ngược lại (mã đến trước) cho cùng kết quả. Chạy lại: không đổi gì, trả 0.
- Thread có hai shipment khác nhau: mail rời giữ nguyên.
- Nâng cấp từ DB cũ: sau `falcon db migrate`, `falcon sync` (không `--full`) quét lại cả 3 folder cũ từ UID 1 nhưng chỉ fetch UID chưa có trong `email_sources`; kết thúc `all_mail = true`; lượt sau không fetch gì mới. Không tạo trùng.
- Folder `Spam`, `Trash`, `Drafts` (và cờ `\Junk`/`\Trash`) không bao giờ được quét khi dùng `*`.
- Một mail lỗi vẫn dừng folder đó như spec gốc mục 8.
- `falcon sync` thật: số mail trong `emails` tăng thêm xấp xỉ số mail rời đo ở nhật ký; `/unassigned` mở được, bấm vào một mail thấy đủ header, thân thư và file đính kèm; mailbox không bị đổi cờ.
- Test: unit cho `resolve_folders` (kể cả `Onhand ` có dấu cách, cờ `\Junk`, loại trừ thắng tên tường minh); sync với `MailSource` giả (mail không mã được lưu, bỏ UID đã biết, `all_mail=false` thì quét lại, con trỏ không vượt mail lỗi); integration Postgres cho `attach_threads_to_shipments` (hai thứ tự đến, hai shipment, idempotent), `list_unassigned`, migration 010 trên DB có dữ liệu; web test bằng `TestClient` cho `/unassigned`, `/unassigned/{id}` (200, 404, redirect khi đã thuộc shipment).

## 10. Giả định

| Giả định | Mức tin cậy |
| --- | --- |
| Server có các folder `AE, AES, Drafts, INBOX, NOTI EXFRIEGHT, No Reply, Onhand␠, Sent Items, Spam, Trash` (folder `Onhand ` có dấu cách cuối) | đã đo |
| Khối lượng rời kể từ 2026-09-11 nhỏ (~1 200 mail, xem nhật ký), quét một lượt không vấn đề; `/unassigned` không cần phân trang ngoài LIMIT 500 | đã đo |
| `\Trash`/`\Junk` được IONOS báo trong LIST | chưa biết (không ảnh hưởng: tên `Spam`, `Trash` đã loại theo tên) |
| `thread_key` (References[1] hoặc In-Reply-To hoặc Message-ID) đủ để nhận ra "cùng chuỗi" cho việc tự gắn; reply chỉ có In-Reply-To (không References) tới một mail không phải gốc có thể lệch khóa và không tự gắn | suy luận (cần đo tỉ lệ khi có dữ liệu thật; lệch chỉ làm mail ở lại Unassigned, không gắn sai) |
| `Drafts` bị loại như Spam/Trash (user chốt 2026-12-18, thư nháp không phải mail thật) | user đã chốt |
| `AE-` trong subject vẫn là cách duy nhất gắn mã trực tiếp | giữ từ spec gốc |

## Nhật ký thiết kế

**Spike 001 – khối lượng** (`var/spikes/unassigned_spec/001-volume/count.py`; chỉ đếm bằng `UID SEARCH`, không đọc thân thư): hỏi "kể từ 2026-09-11 mỗi folder có bao nhiêu mail, bao nhiêu có `AE-` trong subject". Kết quả (all / có `AE-`): AE 6163/6163, INBOX 1115/49, No Reply 136/73, Onhand 54/3, Sent Items 80/75, Drafts 2/2, Spam 13/0, Trash 1/1, AES 0, NOTI EXFRIEGHT 0. Mail rời ước tính (trừ Spam/Trash): INBOX ~1 066, No Reply ~63, Onhand ~51, Sent ~5: **~1 190 mail**, trước khi dedupe giữa folder. DB hiện 4 976 email, `reference_ids` đã đủ, `sync_state`: INBOX 8487, Sent Items 161, AE 6190 (AES, No Reply... chưa có state). Kết luận: các folder `AE`, `No Reply`, `Onhand` đều là folder thật trên server, nên "mọi folder" phải liệt kê động, không phải danh sách cứng; khối lượng nhỏ.

**Phương án đã loại**
- *Gom mail rời thành lô tạm theo thread/subject*: user chọn để nguyên từng mail như Foxmail.
- *Đặt lại `sync_state` bằng migration* (xóa state): sẽ tải lại ~6 000 mail; thay bằng cờ `all_mail` + bỏ UID đã biết.
- *Cột `shipment_id` NULL trên `emails`*: mail có thể thuộc nhiều shipment, giữ bảng liên kết; "rời" = không có dòng liên kết.
- *Gắn thủ công bằng nút trên web*: ngoài phạm vi, chưa cần.
- *Tự gắn khi thread có nhiều shipment*: dễ gắn sai; để nguyên.

## Bổ sung: nút "Mark all as read" ở trang Unassigned

User yêu cầu ngày 2026-12-21.

Interface:

- `ShipmentRepository.mark_unassigned_read(query: str | None = None) -> int`: đánh dấu đã đọc mọi email chưa thuộc shipment nào và khớp `query` (cùng cách khớp với `list_unassigned`, không bị giới hạn số dòng hiển thị). Email đã đọc giữ nguyên `read_at`; email đã thuộc shipment không bị đụng. Trả số email vừa được đánh dấu.
- `POST /unassigned/read?q=<lọc>` (`q` tùy chọn, tối đa 64 ký tự): gọi hàm trên với `q`, trả 303 về `/unassigned`, giữ `q` (đã mã hóa URL) nếu khác rỗng.

Giao diện: nút nằm trong form `id="mark-all"` (method post) ở đầu trang `/unassigned`, giống nút ở trang shipment. Nhãn `Mark all as read`; khi đang lọc là `Mark matching as read` và `action` mang theo `q`. Form có thuộc tính `hidden` khi `unread_total` bằng 0.

## Bổ sung: nhóm theo ngày ở trang Unassigned

User yêu cầu ngày 2026-12-21, giống danh sách mail ở trang shipment.

Interface: dùng lại `falcon.frontend.formatting.group_emails_by_day(emails, today)`, nay nhận mọi đối tượng có `sent_at` (gồm `UnassignedSummary`); nhãn và thứ tự không đổi (`Today (3 messages)`, `Yesterday (1 message)`, `19/12/2026 (5 messages)`, `No date (...)`), ngày tính theo giờ local.

Giao diện `/unassigned`:

- Mỗi nhóm là một `<tbody class="day">`, hàng đầu chứa nút `<button type="button" aria-expanded="true">` có nhãn nhóm. Bấm nút thì ẩn/hiện các dòng mail của nhóm và đổi `aria-expanded`.
- Khi danh sách bị cắt (`total` lớn hơn số dòng hiển thị), số của nhóm cuối cùng có dấu `+` (ví dụ `19/12/2026 (5+ messages)`) vì nhóm có thể chưa đủ.
- Danh sách rỗng giữ nguyên thông báo như cũ, không có nhóm.

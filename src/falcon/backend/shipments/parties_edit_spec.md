# Parties edit: thêm địa chỉ lạ vào bảng tra khi duyệt shipment (tự thêm khi không mơ hồ, có hoàn tác)

Trạng thái: Approved (2026-12-23; bản sửa tự thêm khi không mơ hồ được duyệt cùng ngày)

Branch: `classification_code_parties_edit`. Cầu nối giữa bước 2 (nhãn chuẩn, `classification_eval_spec.md`)
và bước 5 (LLM gợi ý rồi người duyệt) trong `CLAUDE.md`. Bước 3 (chuyển bảng tra vào PostgreSQL) sẽ thay
phần ghi file của spec này; vì vậy phần ghi nằm sau hàm `add_party_entry` / `remove_party_entry` (mục 6).

## 1. Mục tiêu, phạm vi, loại module

User chỉ sửa những email code gán sai (thường là `unknown`), rồi bấm "Đúng hết" cho phần còn lại.
Khi user chọn "Nhóm đúng" cho một email có địa chỉ lạ, hệ thống tự thêm địa chỉ đó vào
`config/parties.toml` nếu **không mơ hồ**, và hỏi user nếu mơ hồ. Email sau đó tự được gán nhóm.
Không cần chạy lại gì: web đọc bảng tra mỗi lần mở trang. Mục đích: tăng độ phủ của bảng tra, là điểm
nghẽn đã đo ở `classification_eval_spec.md` mục 2 (83,7% email `unknown`).

Nguyên tắc đã chốt với user (2026-12-23):

- **Tự thêm khi không mơ hồ.** Email chỉ có đúng một khóa lạ (xem mục 5) thì không có gì để đoán
  sai: khóa đó thuộc nhóm user vừa chọn. Thêm ngay, hiện thông báo kèm nút **Hoàn tác**.
- **Hỏi khi mơ hồ.** Email có từ hai khóa lạ trở lên: việc chọn nhóm cho email không cho biết khóa nào
  thuộc nhóm nào (ví dụ gửi trucker, Cc một agency lạ). Web liệt kê từng khóa, user chọn nhóm và bấm
  "Thêm" cho từng khóa.
- **Nhóm `internal` luôn hỏi.** Thêm domain vào `internal` nhầm sẽ biến người ngoài thành người Baylink
  cho mọi email, nên không tự thêm.
- **Chặn shipment giữ riêng (hold-out).** Shipment hold-out vẫn lưu nhãn để đo, nhưng không được dùng
  làm nguồn thêm vào bảng tra, kể cả tự động. Nếu không, code đã thấy đáp án và số đo trên hold-out mất
  nghĩa.
- "Đúng hết" không đổi: nó chỉ ghi nhãn cho email code đã gán nhóm, nên không thêm gì vào bảng tra.

Loại module: **xác định** (đọc/ghi file, kiểm tra hợp lệ, quyết định tự thêm hay hỏi, route web).
Kiểm chứng bằng test-first (`tester`).

Tiêu chí hoàn thành:

- Chọn "Nhóm đúng" cho email có đúng một khóa lạ, shipment không giữ riêng, nhóm khác `internal`: khóa
  được ghi vào `parties.toml`, thấy thông báo "Đã thêm … → …" kèm "Hoàn tác", email đổi nhóm.
- Email có từ hai khóa lạ, hoặc nhóm `internal`: không ghi gì, hiện từng khóa với ô chọn nhóm (mặc định =
  nhãn) và nút "Thêm".
- Shipment giữ riêng: không ghi gì, hiện dòng giải thích; server từ chối cả khi giao diện bị gọi tay.
- "Hoàn tác" xóa đúng mục vừa thêm, mọi comment khác còn nguyên.
- Domain công cộng (gmail...) chỉ thêm theo địa chỉ; khóa đã có nhóm, domain Baylink, địa chỉ không nằm
  trong email đều bị từ chối.
- Trong container, web ghi được `config/parties.toml`; `sync` vẫn chỉ đọc.

Không làm: sửa mục đã có, đổi nhóm của khóa đã biết (user sửa tay file), nút "thêm hết", gợi ý nhóm
bằng LLM (bước 5), lưu lịch sử xác nhận trong DB (bước 3), hoàn tác sau khi thông báo đã đóng (sửa tay
file), email Unassigned, rút gọn subdomain về domain gốc, nhiều người dùng cùng lúc.

## 2. Hiện trạng

- `load_party_directory()` được gọi mỗi lần mở trang shipment (`frontend/app.py`), nên file đổi là
  trang sau thấy ngay, không cần khởi động lại hay chạy lại gì.
- `group_email(...).unknown_addresses` đã liệt kê địa chỉ ngoài Baylink chưa có trong bảng.
- `POST /emails/{id}/gold` trả 204 và do JS gọi khi đổi ô "Nhóm đúng"; spec này không đổi hợp đồng đó.
- `docker-compose.yml` mount `./config:/app/config:ro` cho mọi service dùng chung; ghi từ web cần bỏ
  `:ro` riêng cho `web`.
- `tomlkit` chưa nằm trong `pyproject.toml` (đã kiểm tra: không import được trong môi trường hiện tại).
- `parties.toml` có comment đầu mỗi nhóm và comment ngay trong mảng `domains` nhiều dòng; cần giữ
  nguyên khi ghi.

## 3. Luồng người dùng

1. User chọn "Nhóm đúng" cho email (như hiện nay, `POST /emails/{id}/gold`).
2. Ngay sau khi nhãn lưu xong, trang gọi `POST /shipments/{code}/parties/auto` và xử lý theo `status`
   (mục 4):
   - `added`: thông báo "Đã thêm domain texasalmet.com → trucker" kèm **Hoàn tác**. Danh sách và tab
     phản ánh nhóm mới (tải lại trang được, miễn thông báo vẫn còn thấy).
   - `ask`: dưới ô "Nhóm đúng" hiện từng khóa lạ: `[địa chỉ] [nhóm ▾] [Thêm domain X]`; user chỉnh nhóm
     rồi bấm. Thêm xong cũng có thông báo và Hoàn tác như trên.
   - `blocked`: dòng "Shipment giữ riêng: không thêm vào bảng tra".
   - `none`: không hiện gì thêm.
3. Muốn tránh nhiễm số đo hold-out thì bật "Giữ riêng" **trước** khi duyệt shipment đó. Bật sau khi
   đã thêm khóa từ chính shipment này thì không gỡ lại được (mục 8).

## 4. Web

| Route | Input | Kết quả |
| --- | --- | --- |
| `POST /shipments/{code}/parties/auto` | form `email_id` | 200 JSON `{"status", "entries"}` |
| `POST /shipments/{code}/parties` | form `email_id`, `address`, `party` ∈ 6 nhóm | 200 JSON `{"status": "added", "entries": [entry]}` |
| `POST /shipments/{code}/parties/undo` | form `kind`, `value`, `party` | 200 JSON `{"removed": bool}` |

`entry` = `{"kind": "domain"|"address", "value": str, "party": str}`.

`/parties/auto` (email phải đã có nhãn; nhóm = nhãn đã lưu, không lấy từ form):

| `status` | Khi nào | `entries` | Ghi file |
| --- | --- | --- | --- |
| `blocked` | shipment đang giữ riêng | `[]` | không |
| `none` | email không có khóa lạ (kể cả vừa được thêm bởi request khác) | `[]` | không |
| `added` | đúng một khóa lạ và nhóm khác `internal` | khóa vừa thêm | có |
| `ask` | từ hai khóa lạ, hoặc nhóm `internal` | các khóa lạ, theo thứ tự xuất hiện | không |

Lỗi (mọi route):

| Tình huống | Mã |
| --- | --- |
| Shipment không có; email không có hoặc không thuộc shipment | 404 |
| `/parties/auto`: email chưa có nhãn | 409 |
| `party`/`kind` sai; `address`/`value` sai dạng; `address` không có trong From/To/Cc của email; domain Baylink | 422 |
| `/parties` (thêm tay): shipment đang giữ riêng | 409 |
| `/parties` (thêm tay): khóa đã có nhóm (kể cả qua domain đã biết) | 409 |
| Không ghi được file (quyền, ổ đọc-chỉ) | 503, nội dung nói rõ file nào không ghi được |

- Server **không** tin giao diện: kiểm tra mọi điều kiện trên bất kể nút đã ẩn hay chưa.
- `/parties/undo` chỉ xóa đúng mục khớp `kind`, `value` và nhóm (section) đã gửi; không khớp thì
  `{"removed": false}`.
- `ChannelView` có thêm `unknown_by_email: dict[int, list[str]]` để template biết email nào còn khóa lạ
  (mục 6).
- Theo mẫu trang hiện có: implement chạy `ui-consistency:finding-patterns` trước khi sửa template.

## 5. Quy tắc

**Khóa lạ.** Mỗi địa chỉ lạ của email quy ra một khóa bằng `entry_for` (mục 6): domain, hoặc địa chỉ nếu
domain công cộng. Hai địa chỉ cùng domain là **một** khóa. "Một khóa lạ" là điều kiện tự thêm.

**Ghi.**
- Ghi vào `[<party>]`, mảng `domains` hoặc `addresses`; thiếu section hoặc mảng thì tạo.
- Giá trị chuyển chữ thường, bỏ khoảng trắng hai đầu.
- Dòng mới kèm comment `# <YYYY-MM-DD> <mã shipment>` (ngày theo máy chạy web) để lần sau biết mục
  nào xuất phát từ shipment nào. Không ghi tên khách, subject hay nội dung thư.
- Ghi nguyên tử: viết file tạm cùng thư mục rồi `os.replace`, giữ quyền file. Mount cả thư mục nên
  inode mới không làm container đọc bản cũ.
- Đọc lại file ngay trước khi ghi và kiểm tra lại "đã có nhóm chưa", tránh ghi đè khi user vừa sửa
  tay file trong lúc trang đang mở.

**Xóa (hoàn tác).** Chỉ xóa phần tử khớp đúng trong đúng section; bỏ luôn comment cùng dòng của nó;
phần còn lại của file không đổi.

## 6. Interface

`backend/shipments/parties_edit.py` (mới)

- `PUBLIC_EMAIL_DOMAINS: frozenset[str]`: ít nhất `gmail.com`, `yahoo.com`, `outlook.com`,
  `hotmail.com`, `icloud.com`, `aol.com`, `qq.com`, `163.com`, `126.com`, `proton.me`, `protonmail.com`.
- `PartyEntry(kind: Literal["domain", "address"], value: str, party: Channel)` (pydantic, frozen).
- `class PartyEditError(Exception)`; `class InvalidEntryError(PartyEditError, ValueError)`;
  `class AlreadyKnownError(PartyEditError)` với thuộc tính `existing: Channel`.
- `entry_for(address: str, party: Channel) -> PartyEntry`: chọn `kind` theo mục 5. Địa chỉ sai dạng
  (thiếu `@`, thiếu dấu chấm ở domain, có khoảng trắng) hoặc domain thuộc `INTERNAL_DOMAINS` →
  `InvalidEntryError`.
- `AutoPlan(status: Literal["none", "add", "ask"], entries: list[PartyEntry])` (pydantic, frozen).
- `plan_auto_add(unknown_addresses: list[str], party: Channel) -> AutoPlan` (thuần, không đọc file):
  - Quy mỗi địa chỉ bằng `entry_for`; bỏ địa chỉ sai dạng hoặc domain Baylink; bỏ trùng, giữ thứ tự.
  - Không còn khóa nào → `none`, `entries=[]`.
  - Đúng một khóa và `party` khác `internal` → `add` với khóa đó.
  - Còn lại (từ hai khóa, hoặc `party` là `internal`) → `ask` với mọi khóa.
- `add_party_entry(entry: PartyEntry, *, path: Path | None = None, note: str | None = None) -> None`:
  - `path` mặc định như `load_party_directory` (`PARTIES_FILE` hoặc `config/parties.toml`).
  - Khóa đã có nhóm (theo `PartyDirectory.channel_of`, tính cả domain cha) → `AlreadyKnownError`.
  - Giữ nguyên mọi comment, thứ tự và định dạng của phần không đụng tới; chỉ thêm giá trị mới
    (kèm `note` thành comment cùng dòng nếu có).
  - File không tồn tại → tạo file mới chỉ có section đó. Lỗi ghi → `OSError` truyền lên.
  - Sau khi ghi, `load_party_directory(path).channel_of(...)` trả đúng nhóm vừa thêm.
- `remove_party_entry(entry: PartyEntry, *, path: Path | None = None) -> bool`: xóa theo mục 5; `True`
  nếu đã xóa, `False` nếu không có mục khớp (file không đổi); lỗi ghi → `OSError`. Sau khi xóa mục cuối của
  một mảng, mảng rỗng được giữ (`[]`), không xóa section.

`frontend/channel_view.py`: `ChannelView` thêm `unknown_by_email: dict[int, list[str]]` (email nào
không có địa chỉ lạ thì không có khóa).

`frontend/app.py`: ba route ở mục 4, dùng `plan_auto_add`, `add_party_entry`, `remove_party_entry`,
`GoldRepository.get_labels` và `is_holdout`; `note = f"{today:%Y-%m-%d} {code}"`.

Nếu `add_party_entry` / `remove_party_entry` bị thay bằng bản ghi vào DB (bước 3), chỉ hai hàm này đổi;
route và giao diện giữ.

## 7. Công cụ & công nghệ

- `tomlkit` (thêm vào `pyproject.toml`): thư viện TOML giữ comment và định dạng; `tomllib` chuẩn chỉ
  đọc. Đã chốt trong `CLAUDE.md`. Không thêm thư viện nào khác.
- `docker-compose.yml`: `web` mount `./config:/app/config` (không `:ro`); `sync` giữ `:ro`. Lưu ý
  khi ghi đè `volumes` trong YAML anchor, danh sách bị thay cả khối, phải liệt kê lại mount `DATA_DIR`.
- Test: `entry_for`, `plan_auto_add` là hàm thuần; `add_party_entry` và `remove_party_entry` dùng file
  tạm (`tmp_path`), không cần DB; route web test bằng fake như `tests/frontend/test_web.py`. Test round
  trip phải chạy trên một bản mẫu có cùng kiểu comment với `parties.toml` thật (comment đầu section,
  comment trong mảng nhiều dòng, mảng một dòng).

## 8. Trường hợp biên và giới hạn

- Hai địa chỉ cùng domain lạ trong một email: một khóa, tự thêm domain một lần.
- Một địa chỉ công cộng và một địa chỉ công ty trong cùng email: hai khóa, hỏi.
- Domain đã thuộc nhóm khác (kho/3PL của shipper vừa là domain của nhóm khác): không tự ghi đè, user
  sửa tay. Địa chỉ cụ thể thắng domain, nhưng `AlreadyKnownError` vẫn chặn vì `channel_of` đã trả
  nhóm; muốn ngoại lệ thì sửa tay.
- Tự thêm nhầm (domain dùng chung nhiều vai trò): có Hoàn tác khi thông báo còn hiện. Thông báo đóng
  rồi, hoặc user đổi nhãn email sau đó (khóa đã vào bảng nên email không còn khóa lạ, hệ thống không
  làm gì thêm), thì phải sửa tay `parties.toml`; comment `# <ngày> <mã>` giúp tìm mục.
- Bật hold-out sau khi đã thêm khóa từ shipment đó: không phát hiện, không gỡ. Số đo hold-out khi đó
  lạc quan; user cần tự loại các mục này.
- Thêm vào bảng tra làm số đo trên shipment **dev** lạc quan (code đã thấy đáp án); số đáng tin là
  hold-out. Không đổi `falcon parties eval`; chỉ ghi chú vào báo cáo kết quả khi nhắc số.
- Một domain thêm từ shipment dev vẫn phủ email của shipment hold-out cùng domain. Đó là mong muốn
  (tổng quát hóa), không phải rò rỉ: nguồn học là shipment dev, hold-out chỉ dùng để đo.
- Nhiều tab hoặc nhiều người ghi cùng lúc: đọc-sửa-ghi trong một khóa của tiến trình web; ghi nguyên
  tử. Không bảo đảm khi hai tiến trình khác nhau cùng ghi (ngoài phạm vi: một user, một web).

## 9. Thước đo thành công

Đo trên bộ nhãn của bước 2, không đo bằng cảm giác:

1. Trước khi thêm: ghi lại `falcon parties eval --split holdout` (độ phủ, độ đúng trên email đã gán).
2. Duyệt các shipment dev (sửa email sai, "Đúng hết" phần còn lại); tính năng này tự thêm khóa.
3. Sau khi thêm: chạy lại. Kỳ vọng độ phủ hold-out tăng; độ đúng trên email đã gán không rơi dưới ngưỡng
   98% của `CLAUDE.md`. Nếu độ phủ tăng mà độ đúng giảm, nguyên nhân thường là domain dùng chung nhiều
   vai trò (mục 8): hoàn tác hoặc xóa tay mục đó, chuyển sang thêm theo địa chỉ.
4. Đếm số lần tự thêm bị hoàn tác trong lúc duyệt (user ghi nhận). Nhiều hơn khoảng 1/10 số lần tự thêm
   thì quay lại bàn việc tự thêm (xem Giả định).

## 10. Giả định

| Giả định | Mức tin cậy |
| --- | --- |
| Bảng tra là điểm nghẽn: 50 domain lạ phổ biến nhất phủ 82% lần xuất hiện | đã đo (`classification_eval_spec.md` mục 2) |
| Email chỉ có một khóa lạ thì khóa đó thuộc nhóm user chọn (tự thêm an toàn) | suy luận. Rủi ro còn lại: domain dùng chung nhiều vai trò (3PL, kho của shipper); giảm bằng Hoàn tác và `internal` luôn hỏi. Chưa đo tỉ lệ email chỉ có một khóa lạ; `falcon parties eval` sau đợt đầu cho biết |
| `tomlkit` giữ nguyên comment, thứ tự và mảng nhiều dòng khi thêm hoặc xóa một giá trị, kể cả gắn/bỏ comment cùng dòng cho phần tử | **chưa biết**; chưa spike vì `tomlkit` chưa được cài và spec này không cài package. Việc đầu tiên của implement là test round trip (thêm rồi xóa) trên bản mẫu `parties.toml`. Nếu comment cùng dòng không đặt hoặc bỏ được, bỏ `note` và chỉ giữ comment cũ; hoàn tác vẫn phải xóa được giá trị |
| Mount `./config` ghi được từ container `web` (WSL2, thư mục trong home) không đổi quyền hay chủ file | suy luận; kiểm tra khi chạy thật |
| Danh sách `PUBLIC_EMAIL_DOMAINS` đủ cho dữ liệu hiện tại | suy luận; địa chỉ ở domain công cộng sót sẽ bị thêm theo domain, thông báo ghi rõ "domain" và có Hoàn tác |
| User bật "Giữ riêng" trước khi duyệt | suy luận; có comment trong file để kiểm tra lại |

## 11. Nhật ký thiết kế

- 2026-12-23, phương án ghi bảng tra khi user chọn nhóm:
  - A. Ghi tự động mọi trường hợp: loại. Email nhiều khóa lạ làm việc chọn nhóm không xác định khóa nào
    thuộc nhóm nào; đoán sai ghi sai bảng, ảnh hưởng mọi email sau.
  - B. Bấm xác nhận từng địa chỉ: đã chọn lần đầu cùng user, rồi **bỏ** cùng ngày: user muốn chỉ sửa
    email sai rồi bấm "Đúng hết", không muốn bấm thêm cho từng địa chỉ.
  - B'. Tự thêm khi chỉ có một khóa lạ, hỏi khi mơ hồ, có Hoàn tác: **chọn**. Phần lớn email gửi cho
    một bên lạ nên không phải bấm; trường hợp mơ hồ vẫn do người quyết, khớp nguyên tắc "địa chỉ nghi
    ngờ thì người duyệt" trong `CLAUDE.md`.
  - C. Ghi thẳng vào PostgreSQL: hoãn sang bước 3; cần schema và lịch sử xác nhận.
- 2026-12-23, `internal` luôn hỏi: thêm nhầm domain khách vào `internal` làm email của khách bị coi là
  nội bộ, âm thầm sai và ảnh hưởng điểm cho mọi email sau.
- 2026-12-23, chặn hold-out kể cả tự động: không chặn thì số đo hold-out phản ánh bảng tra đã học từ
  chính shipment đó, và không còn cách đo khả năng tổng quát hóa với shipment mới.
- 2026-12-23, tách `/parties/auto` khỏi `POST /emails/{id}/gold`: giữ nguyên hợp đồng 204 của spec bước 2
  (đã có test); nhãn là dữ liệu đo, việc ghi bảng tra là hành động riêng.
- 2026-12-23, server đọc nhãn đã lưu thay vì lấy nhóm từ form ở `/parties/auto`: nhóm tự thêm luôn khớp
  nhãn đã duyệt, không thể bị gọi tay với nhóm khác.
- 2026-12-23, kiểm tra ở server thay vì chỉ ẩn nút: giao diện có thể cũ (tab mở lâu) hoặc bị sửa.
- 2026-12-23, thêm domain thay vì địa chỉ làm mặc định: khớp cách `parties.toml` đang dùng và độ phủ
  (50 domain phủ 82%); ngoại lệ công cộng theo quyết định trong `CLAUDE.md`.
- Chưa có spike (mục 10, dòng `tomlkit`): môi trường chưa có thư viện và quy tắc của skill không cho
  cài package.

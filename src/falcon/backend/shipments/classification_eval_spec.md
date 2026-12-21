# Classification eval: nhãn chuẩn do người duyệt và đo độ đúng của phân nhóm bằng code

Trạng thái: Approved (2026-12-21)

Branch: `classification_code_eval`. Bước 1 của lộ trình trong `CLAUDE.md`. Thay mục 7 của
`agent/classification/classification_spec_v2.md` (nhãn lưu file JSON) bằng nhãn lưu trong PostgreSQL.

## 1. Mục tiêu, phạm vi, loại module

Có một thước đo cố định cho phân nhóm email: user tự gán nhóm đúng cho từng email trên web, nhãn
lưu trong DB; lệnh `falcon parties eval` so `group_email` hiện tại với nhãn đó. Mọi bước sau (sửa
luật điểm, bảng tra trong DB, Opus, Haiku) dùng cùng bộ nhãn này để đo.

Loại module: **xác định** (DB, web, phép đếm). Kiểm chứng bằng test-first (`tester`).

Tiêu chí hoàn thành:

- Trên trang shipment: chọn nhóm đúng cho một email, chấp nhận hàng loạt nhóm code đã gán, đánh
  dấu shipment là giữ riêng (hold-out), thấy tiến độ duyệt và email lệch với code.
- `falcon parties eval` in độ phủ, độ đúng, chỉ số từng nhóm, ma trận nhầm và danh sách email sai,
  lọc được theo shipment và theo dev/hold-out.
- Không in thân thư hay subject ra terminal/log.

Không làm: gợi ý của LLM, sửa luật điểm, chuyển `parties.toml` vào DB, ghi bảng tra từ web, nhãn
cho email chưa có mã shipment (Unassigned), nhiều người duyệt cùng lúc / phân quyền.

## 2. Hiện trạng đo được (spike 001, 2026-12-21)

6.856 email / 327 shipment. Code gán: `unknown` 83,7%, airline 7,3%, internal 5,1%, warehouse
2,5%, agency 1,1%, shipper 0,3%, conflict 0. Bảng tra có 8 domain và 1 địa chỉ; có 248 khóa lạ
(domain, hoặc địa chỉ ở domain công cộng), 50 khóa phổ biến nhất phủ 82% lần xuất hiện.

Hệ quả cho thiết kế: điểm nghẽn là **độ phủ** của bảng tra, không phải luật cho điểm. Vì vậy eval
báo riêng hai số: độ phủ (code có gán nhóm không) và độ đúng trên email code đã gán.

## 3. Dữ liệu (migration `011_gold_labels.sql`)

```sql
-- Nhãn nhóm đúng của từng email do người duyệt (classification_eval_spec.md mục 3).
CREATE TABLE email_gold_labels (
    email_id bigint PRIMARY KEY REFERENCES emails (id) ON DELETE CASCADE,
    party text NOT NULL CHECK (party IN ('shipper', 'agency', 'airline', 'warehouse', 'trucker', 'internal')),
    labeled_at timestamptz NOT NULL DEFAULT now()
);

-- Shipment giữ riêng để đo model chưa từng thấy; không có dòng = thuộc tập dev.
CREATE TABLE gold_shipments (
    shipment_id bigint PRIMARY KEY REFERENCES shipments (id),
    holdout boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now()
);
```

- Nhãn thuộc **email**, không thuộc shipment (nhóm không đổi theo shipment chứa nó).
- Một shipment thuộc bộ nhãn khi có ít nhất một email đã gán nhãn.
- Nhãn chỉ là một trong 6 nhóm; `unknown`/`conflict` không phải nhãn hợp lệ.

## 4. Web (trang `/shipments/{code}`)

- Khung đọc mỗi email: ô chọn "Nhóm đúng" gồm 6 nhóm và "(chưa duyệt)". Đổi giá trị là gửi
  `POST /emails/{id}/gold` ngay, không cần nút lưu.
- Danh sách email: hàng đã duyệt có dấu ✓; nhãn khác nhóm code gán có dấu ⚠ (`title` ghi cả hai nhóm).
- Thanh trên: `Đã duyệt x/y`, nút **"Đúng hết"** và ô **"Giữ riêng"**.
  - "Đúng hết": gán nhãn = nhóm code cho mọi email có nhóm (không phải `unknown`/`conflict`) mà
    chưa có nhãn. Không đụng email đã có nhãn. Có hộp xác nhận ghi số email sẽ được gán.
  - "Giữ riêng": bật/tắt hold-out của shipment.
- Theo mẫu trang hiện có: implement chạy `ui-consistency:finding-patterns` trước khi sửa template.

| Route | Input | Kết quả |
| --- | --- | --- |
| `POST /emails/{email_id}/gold` | form `party` ∈ 6 nhóm hoặc `""` (xóa nhãn) | 204; nhóm sai → 422; email không có → 404 |
| `POST /shipments/{code}/gold/accept` | — | 303 về `/shipments/{code}`; shipment không có → 404 |
| `POST /shipments/{code}/gold/holdout` | form `holdout` ∈ `1`, `0` | 303 về `/shipments/{code}`; giá trị sai → 422; không có → 404 |

Web chỉ mở trên máy này (chưa có đăng nhập, như hiện nay).

## 5. CLI `falcon parties eval [CODE] [--split all|dev|holdout]`

- Mặc định mọi shipment có nhãn, `--split all`. Có `CODE` thì chỉ shipment đó (bỏ qua `--split`).
- Chỉ email **có nhãn** được tính. Nhóm code tính lại bằng `group_email` với bảng tra hiện tại.
- In (ví dụ):

```
Bộ nhãn: 7 shipment (dev 5, giữ riêng 2), 312 email có nhãn
Độ phủ: 241/312 = 77,2%   (unknown 71, conflict 0)
Đúng trên email code đã gán: 236/241 = 97,9%
Đúng trên tất cả email có nhãn: 236/312 = 75,6%

nhóm       precision  recall   nhãn
shipper       100,0%   60,0%     20
...
Ma trận (hàng = nhãn, cột = code): shipper agency airline warehouse trucker internal unknown conflict
...
Email sai (5): AE-49471 #12 email 8378: code=agency nhãn=shipper
```

- Email sai in `mã shipment`, `#n` (thứ tự trong shipment theo `(sent_at, id)`, từ 1) và `email_id`;
  không in subject, thân thư hay địa chỉ.
- Không có nhãn nào khớp bộ lọc: in `Chưa có email nào có nhãn.` và thoát mã 1. Shipment `CODE`
  không có: thoát mã 1. Lỗi DB: như các lệnh hiện có (`_friendly_errors`).

## 6. Interface

`backend/shipments/gold.py`

- `GoldShipment(code: str, holdout: bool, labeled: int, total: int)` (pydantic).
- `class GoldRepository(conn: Connection[DictRow])`:
  - `get_labels(code: str) -> dict[int, Channel]`: nhãn của các email trong shipment; shipment không có → `{}`.
  - `set_label(email_id: int, party: Channel | None) -> None`: ghi đè nhãn và `labeled_at`; `None` xóa nhãn.
    Email không có → `LookupError`.
  - `accept_groups(code: str, groups: dict[int, Channel]) -> int`: ghi nhãn cho các email trong
    `groups` **chưa có nhãn** và thuộc shipment; trả số dòng đã ghi. Shipment không có → `LookupError`.
  - `set_holdout(code: str, holdout: bool) -> None`. Shipment không có → `LookupError`.
  - `is_holdout(code: str) -> bool`: không có dòng → `False`.
  - `list_gold_shipments() -> list[GoldShipment]`: shipment có ≥ 1 nhãn, xếp theo `code`.

`backend/shipments/evaluation.py` (thuần, không DB)

- `PREDICTION_KEYS = ("shipper", "agency", "airline", "warehouse", "trucker", "internal", "unknown", "conflict")`.
- `EvalRow(code: str, number: int, email_id: int, predicted: str, gold: Channel)`; `predicted` ∈ `PREDICTION_KEYS`.
- `GroupStats(support: int, predicted: int, correct: int)`; property `precision: float | None`
  (`None` khi `predicted == 0`), `recall: float | None` (`None` khi `support == 0`).
- `EvalReport(total: int, covered: int, correct: int, unknown: int, conflict: int,
  per_group: dict[Channel, GroupStats], confusion: dict[tuple[Channel, str], int], errors: list[EvalRow])`;
  property `coverage`, `accuracy_covered`, `accuracy_all`: `float | None` (`None` khi mẫu số 0).
  - `covered` = số dòng có `predicted` là một trong 6 nhóm; `correct` = số dòng `predicted == gold`.
  - `errors` = dòng `predicted != gold` (kể cả unknown/conflict), xếp theo `(code, number)`.
  - `per_group` có đủ 6 nhóm (nhóm không có dữ liệu thì toàn 0).
- `evaluate(rows: list[EvalRow]) -> EvalReport`.
- `prediction_key(group: EmailGroup) -> str`: tên nhóm, hoặc `unknown`/`conflict`.
- `format_report(report: EvalReport, header: str) -> str`: văn bản như mục 5, phần trăm 1 chữ số
  thập phân dấu phẩy; `None` in `-`.

CLI: lệnh `eval` trong nhóm `falcon parties` (`src/falcon/cli.py`) ráp `GoldRepository`,
`ShipmentRepository`, `group_email`, `evaluate`, `format_report`.

## 7. Trường hợp biên

- Email thuộc nhiều shipment: nhãn dùng chung; trong eval toàn bộ, email chỉ được tính một lần
  (theo shipment có `code` nhỏ nhất). Có `CODE` thì tính trong shipment đó.
- Email đã có nhãn mà bị xóa khỏi DB: nhãn bị xóa theo (`ON DELETE CASCADE`).
- Bảng tra đổi sau khi duyệt: eval luôn tính lại nhóm code, nhãn giữ nguyên.
- "Đúng hết" khi mọi email đã có nhãn hoặc đều unknown: ghi 0 dòng, không lỗi.

## 8. Công cụ

PostgreSQL + psycopg như repository hiện có; FastAPI form như các route `POST` hiện có; typer cho
CLI. Không thêm thư viện. Test `GoldRepository` là integration (`TEST_DATABASE_URL`); `evaluation`
và route web test bằng fake như `tests/frontend/test_web.py`.

## 9. Giả định

| Giả định | Mức tin cậy |
| --- | --- |
| User duyệt được 5–10 shipment; trung vị 8 email/shipment nên vài trăm email là đủ để thấy xu hướng | suy luận |
| Gán nhãn theo email là đúng đơn vị (nhóm không phụ thuộc shipment) | suy luận, khớp quy tắc trong `CLAUDE.md` |
| Độ phủ thấp do bảng tra thiếu, không do luật điểm | đã đo (spike 001) |
| Hold-out do user chọn tay là đủ; chưa cần chia ngẫu nhiên | suy luận |

## 10. Nhật ký thiết kế

- 2026-12-21, spike 001 (`var/spikes/classification_eval_spec/001-baseline`): số liệu ở mục 2.
  Kết luận: eval tách độ phủ và độ đúng.
- Lưu nhãn trong DB thay vì file JSON (spec v2 mục 7.2): user muốn dữ liệu nằm trong PostgreSQL;
  ghi đồng thời an toàn và đi cùng bản sao lưu DB.
- Hold-out chọn tay trên web thay vì chia theo hash mã shipment: bộ nhãn nhỏ (5–10 shipment), chia
  hash có thể ra 0 shipment giữ riêng.
- Phương án bị loại: chỉ đo bằng tỉ lệ unknown (không cần nhãn): không phát hiện được email code
  gán `ok` nhưng sai.

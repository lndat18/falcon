# AI groups: Haiku gán nhóm cho email code bỏ trống, hiện trên web

Trạng thái: Approved (user duyệt 2026-12-28; nhóm AI mức `medium` phải chờ người duyệt)

Branch: `classification_llm_web`. Bước 5–6 trong `CLAUDE.md`. Dùng lại `classify_email`
(`classification_spec_v3.md`) và rubric (`rubric_spec.md`); spec này chỉ thêm phần chạy nền, lưu và hiện.

## 1. Mục tiêu, phạm vi, tiêu chí hoàn thành

Code gán nhóm trước. Email code để `unknown`/`conflict` thì Haiku + rubric gán, chạy nền, lưu vào
PostgreSQL. Email AI chắc (`high`) vào thẳng nhóm kèm dấu "AI"; còn lại ở Unknown/Conflict kèm gợi ý, chờ
người duyệt.

| AI trả về | Web hiện |
| --- | --- |
| `classified`, tin cậy `high` | Vào thẳng nhóm, dấu `AI` |
| `classified`, tin cậy `medium` | Giữ ở tab Unknown/Conflict, dấu `AI? agency` (gợi ý), chờ người duyệt |
| `uncertain` | Giữ ở tab Unknown/Conflict; có gợi ý thì dấu `AI? agency`, không thì không có dấu |

Tiêu chí hoàn thành:

- Email mới sync, code bỏ trống: có nhóm hoặc gợi ý AI trên web trong một chu kỳ chạy nền (mặc định 5 phút) cộng
  thời gian gọi model, không cần ai bấm gì.
- Mở email thấy lý do và câu trích làm bằng chứng của AI.
- Shipment giữ riêng không bao giờ được gửi đi gán, và web không hiện nhóm AI cho nó.
- Một email lỗi không làm dừng các email khác; service chạy lại không gọi model cho email đã có kết quả.
- `falcon classify report` in độ đúng của AI so với nhãn người duyệt.

## 2. Không làm

- Không đổi `group_email`, prompt v3 hay rubric; không gọi AI cho email code đã gán được nhóm.
- Không tự ghi bảng tra từ kết quả AI: `parties.toml` chỉ đổi khi người duyệt chọn "Nhóm đúng".
- Không có nút gọi AI trên web, không gán email Unassigned, không tự chạy lại khi đổi rubric.
- Không dùng email trước để phá thế hòa ở phía code (spec riêng, xem CLAUDE.md).

## 3. Hiện trạng đã đo (2026-12-28)

| Phạm vi | Email cần AI (code bỏ trống, chưa có nhãn) |
| --- | --- |
| Toàn bộ, 372 shipment, 6.817 email | 1.357 (20%) |
| Gửi trong 30 ngày | 945 |
| Gửi trong 14 ngày | 252 |
| Mỗi ngày làm việc gần đây | 10–46 |

- Haiku + v001 trên giữ riêng: 22/22 email code bỏ trống được gán đúng (13 `high`, 9 `medium`).
- Tính cả email code đã gán được: `high` đúng hết, `medium` đúng 12/14. Vì vậy `medium` không tự vào nhóm.
- Tốc độ: 334 email trong 5,5 phút, khoảng 1 email/giây. 14 ngày mất khoảng 4 phút, toàn bộ khoảng 23 phút.

## 4. Kiến trúc

```
sync ──> PostgreSQL <── classify (service mới, package agent): đọc email, gọi Haiku, ghi email_ai_groups
                    <── web: đọc email_ai_groups, không gọi model
```

- `backend` và `frontend` không import `agent`, nên việc gọi model nằm ở service riêng. Model chậm hay
  lỗi không ảnh hưởng `sync` và `web`.
- Lưu trong PostgreSQL thay vì file JSON trong `DATA_DIR`: web cần tra theo shipment ở mỗi lần mở trang
  và service cần biết email nào đã xong.

## 5. Dữ liệu

Migration `012_email_ai_groups.sql`:

```sql
CREATE TABLE email_ai_groups (
    email_id bigint PRIMARY KEY REFERENCES emails (id) ON DELETE CASCADE,
    status text NOT NULL CHECK (status IN ('classified', 'uncertain', 'error')),
    party text CHECK (party IN ('shipper','agency','airline','warehouse','trucker','internal')),
    confidence text CHECK (confidence IN ('high', 'medium', 'low')),
    reason text,
    evidence text,
    rules text[] NOT NULL DEFAULT '{}',
    model text NOT NULL,
    prompt_version text NOT NULL,
    rubric_version text,
    attempts integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'classified' OR (party IS NOT NULL AND confidence IN ('high', 'medium')))
);
```

`party` là nhóm khi `classified`, là gợi ý (có thể `NULL`) khi `uncertain`, `NULL` khi `error`. `reason`
của dòng `error` là tên loại lỗi, không chứa nội dung email.

## 6. Interface

`backend/shipments/ai_groups.py`:

```python
class AiGroup(BaseModel):
    email_id: int
    status: Literal["classified", "uncertain", "error"]
    party: Channel | None
    confidence: Literal["high", "medium", "low"] | None
    reason: str | None
    evidence: str | None
    rules: list[str]
    model: str
    prompt_version: str
    rubric_version: str | None
    attempts: int = 1

    @property
    def applied(self) -> bool: ...  # classified + high: được vào thẳng nhóm


class AiGroupRepository:
    def __init__(self, conn: Connection[DictRow]) -> None: ...
    def get_for_shipment(self, code: str) -> dict[int, AiGroup]: ...  # {} khi không có
    def get_many(self, email_ids: Collection[int]) -> dict[int, AiGroup]: ...
    def save(self, group: AiGroup) -> None: ...  # ghi đè; dòng cũ là `error` thì attempts = cũ + 1
    def list_labeled(
        self,
    ) -> list[tuple[AiGroup, Channel]]: ...  # dòng AI của email có nhãn, theo email_id
    def candidate_codes(self, since: datetime | None, max_attempts: int) -> list[str]: ...
    # Mã (xếp tăng dần) có ít nhất một email thỏa điều kiện 2-5 của mục 7; lọc bằng SQL để không nạp mọi shipment
    def pending_email_ids(
        self, code: str, since: datetime | None, max_attempts: int
    ) -> set[int]: ...

    # Email của mã đó thỏa điều kiện 2-5
```

`GoldRepository` thêm `holdout_email_ids() -> set[int]`: id mọi email nằm trong ít nhất một shipment giữ riêng.

`agent/classification/ai_groups.py`:

```python
MAX_ATTEMPTS = 3


class Job(NamedTuple):
    code: str
    email_id: int
    emails: list[EmailView]


def pending_jobs(conn, directory, *, now: datetime, days: int, limit: int) -> list[Job]: ...
async def run_jobs(
    jobs,
    directory,
    *,
    model,
    rubric,
    classify_fn,
    save: Callable[[AiGroup], None],
    parallel: int = 4,
) -> RunSummary: ...
def format_ai_report(rows: Sequence[tuple[AiGroup, Channel]]) -> str: ...
```

`model` là chuỗi, `rubric` là `Rubric | None`, `classify_fn` là `ClassifyFn` của `email_classifier`.

`RunSummary`: số `classified`, `uncertain`, `error`, và `aborted: bool`.

`frontend/channel_view.py`: `build_channel_view(emails, directory, ai: Mapping[int, AiGroup] | None = None)`.
`ChannelView` thêm `ai_by_email: dict[int, AiGroup]`: chỉ các email code bỏ trống và dòng AI là `classified`
hoặc `uncertain`. `channel_by_email` là nhóm AI chỉ khi `applied`; ngược lại giữ `unknown`/`conflict`.

## 7. Hành vi

**Chọn email (`pending_jobs`).** Email được chọn khi thỏa mọi điều sau:

1. `group_email` trả `group=None` với bảng tra hiện tại.
2. Chưa có nhãn người duyệt.
3. Không nằm trong shipment giữ riêng nào (email có thể thuộc nhiều shipment).
4. Gửi trong `days` ngày gần nhất; `days=0` là không giới hạn. Email không có ngày gửi chỉ vào khi `days=0`.
5. Chưa có dòng trong `email_ai_groups`, hoặc dòng là `error` với `attempts < MAX_ATTEMPTS`.

Email chung nhiều shipment chỉ chạy một lần, lấy ngữ cảnh ở mã nhỏ nhất (như `llm-eval`). Xếp mới nhất
trước (email không có ngày gửi ở cuối), cắt ở `limit`; `limit=0` là không giới hạn.

`Job.emails` là email của shipment đó, đã bỏ các email cũng nằm trong shipment giữ riêng, để chúng không bị gửi
đi làm ngữ cảnh khi đọc lùi.

**Chạy (`run_jobs`).** Kết quả `classified`/`uncertain` lưu ngay sau từng email, để dừng giữa chừng không mất.
`party` khi `uncertain` là `suggested_group`. Lỗi từ `classify_fn` ở một email thì chạy tiếp, và dòng `error`
(`reason` là tên lớp lỗi) chỉ lưu ở cuối lượt, khi lượt không bị dừng **và có ít nhất một email gọi model thành công**
(`classified` hoặc `uncertain`). Lỗi từ `save` thì ném ra ngoài. Năm email lỗi liên tiếp thì dừng lượt
(`aborted=True`), chờ chu kỳ sau: đó thường là hết hạn mức hoặc mất mạng. Lỗi của lượt bị dừng, hoặc của lượt không
có lần gọi nào thành công (kể cả lượt chỉ 1–4 email), **không** được lưu nên không tính vào `attempts`: sự cố chung
không được làm email bị bỏ hẳn. Email hỏng riêng mà đứng một mình trong lượt thì được thử lại mỗi chu kỳ cho tới khi
chạy cùng một email thành công hoặc ra khỏi khoảng `days`; chấp nhận. `RunSummary.error` vẫn đếm mọi lỗi. Sau khi
dừng không bắt đầu email mới; email đang chạy dở được chạy nốt và lưu nếu thành công. "Liên tiếp" tính theo thứ tự
hoàn thành; một email thành công đưa bộ đếm về 0.

**Nhóm hiện trên web.** Code gán được thì dùng nhóm của code và bỏ qua dòng AI, kể cả khi dòng AI có từ
trước (bảng tra vừa được bổ sung). Ngược lại dùng bảng ở mục 1. Shipment giữ riêng: web không đọc dòng AI,
vì thấy đáp án của AI khi duyệt sẽ làm nhãn đo bị thiên lệch.

**Tác động lên phần có sẵn:**

- "Lệch (N)" so nhãn với nhóm đang hiện (code hoặc AI). Email `medium`/`uncertain` không có nhóm nên vẫn tính lệch
  như `unknown` hiện nay.
- "Đúng hết" gồm cả email AI đã vào nhóm (`high`). Hộp xác nhận ghi rõ số email do AI gán. Email `medium` và
  `uncertain` không gồm: phải chọn "Nhóm đúng" cho từng email.
- Chọn "Nhóm đúng" và tự bổ sung bảng tra giữ nguyên.
- `parties eval` và `llm-eval` không đổi, vẫn đo code và LLM riêng.

**Giao diện.** Hàng danh sách: dấu `AI` cạnh chip nhóm khi AI đã vào nhóm; `AI? <nhóm>` cạnh chip
`unknown`/`conflict` khi chỉ là gợi ý. Khung đọc có một mục "AI:" gồm nhóm (hoặc "không rõ"), mức chắc ("chắc",
"khá chắc, chờ duyệt", "không chắc, chờ duyệt"), lý do và câu trích. Lý do và câu trích là chữ do model viết từ email không tin cậy: luôn escape, không bao giờ
`| safe`. Implement chạy `ui-consistency:finding-patterns` trước khi sửa template.

## 8. Lệnh và service

| Lệnh | Việc |
| --- | --- |
| `falcon classify run --rubric vNNN [--days 14] [--limit 200] [--model haiku] [--loop]` | Gán email còn thiếu; `--loop` lặp mỗi 300 giây |
| `falcon classify report` | So kết quả AI đã lưu với nhãn: tổng, theo `high`/`medium`, theo nhóm; số `uncertain`, `error`. Chưa có dòng nào thì báo và thoát mã 0 |

- `--rubric` bắt buộc, không tự lấy bản mới nhất: bản chưa đo không được tự chạy thật.
- Chỉ in số đếm và mã lỗi, không in subject, thân thư, lý do hay câu trích.
- `docker-compose.yml` thêm service `classify` chạy `classify run --loop --rubric v002`, cùng uid với `web`,
  `config` chỉ đọc, `CLAUDE_CONFIG_DIR` trỏ vào thư mục tạm trong container (hết cảnh báo EACCES).
- Thiếu `CLAUDE_CODE_OAUTH_TOKEN` hoặc thiếu rubric: báo lỗi rõ và thoát, `sync` và `web` vẫn chạy.
- Email cũ hơn 14 ngày: chạy tay một lần `classify run --days 0 --limit 0` nếu cần.

## 9. Loại module và kiểm chứng

| Phần | Loại | Kiểm chứng |
| --- | --- | --- |
| Chọn email, lưu, xử lý lỗi, dựng tab, route, lệnh | Xác định | Test viết trước (`tester`), `classify_fn` giả, integration với PostgreSQL |
| Chất lượng nhóm AI | Xác suất | Đã đo ở `rubric_spec.md` mục 13; theo dõi bằng `classify report` |

Test bắt buộc, ngoài các luật ở mục 7: email giữ riêng không tới `classify_fn` kể cả khi nằm chung với một
shipment dev; năm lỗi liên tiếp dừng lượt và không tăng `attempts`; `<script>` trong `reason`/`evidence`
được escape; dòng AI cũ bị bỏ qua khi code đã gán được.

## 10. Công cụ

Không thêm thư viện. Hàng đợi (Celery, Redis) bị loại: vài chục email mỗi ngày, một tiến trình lặp là đủ.

## 11. Giả định

| Giả định | Tin cậy |
| --- | --- |
| 10–46 email cần AI mỗi ngày làm việc | đã đo, 2 tuần gần nhất |
| Haiku đúng ≥ 95% trên email code bỏ trống | đã đo nhưng mẫu nhỏ: 22 email, 3 shipment |
| Hạn mức của token đủ cho khối lượng này | chưa biết; hết hạn mức thì lượt dừng và chạy lại sau |
| Lỗi do hết hạn mức làm nhiều email lỗi liên tiếp | suy luận |
| Không có năm email mới nhất cùng lỗi vĩnh viễn (nếu có, mọi lượt đều dừng; thấy qua log `aborted`) | suy luận |

## 12. Nhật ký thiết kế

**2026-12-28, nơi gọi model.**
- *Service riêng* (chọn): giữ chiều phụ thuộc, lỗi model không ảnh hưởng `web`/`sync`.
- *Nút trên web* (loại): web không được import `agent`, và người dùng phải bấm rồi chờ.
- *Gọi ngay trong `sync`* (loại): `backend` không được import `agent`; model chậm sẽ chặn sync.

**2026-12-28, nhóm AI vào thẳng hay chờ xác nhận.** User chốt: `high` vào thẳng, `medium` chờ duyệt.
- *Cả hai vào thẳng* (loại): `medium` chỉ đúng 12/14 trên giữ riêng, và email không rõ phải có người duyệt.
- *Cả hai chờ duyệt* (loại): 10-46 lần bấm mỗi ngày trong khi `high` chưa sai lần nào.
Đổi lại quyết định nếu `classify report` cho độ đúng của `high` dưới 95%.

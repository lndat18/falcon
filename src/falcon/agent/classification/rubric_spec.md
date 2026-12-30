# Rubric phân loại: Opus đúc kết từ nhãn dev, Haiku áp dụng

Trạng thái: Approved (2026-12-23)

Bước 6 trong bảng "Mục tiêu dự án" (`CLAUDE.md`). Branch: `classification_llm_rubric`.

Dựa trên `classification_spec_v3.md`: dùng lại khuôn input (mục 3), đọc lùi (mục 4), vòng phân loại
(mục 5) và `falcon parties llm-eval` (mục 7.2). Spec này thêm **rubric**, tức một file markdown có
version mà Opus viết ra từ nhãn người duyệt, rồi Haiku đọc trong system prompt khi phân loại.

## 1. Mục tiêu và phạm vi

Vì sao cần: Opus phân loại tốt nhưng đắt. Haiku rẻ nhưng không biết các dấu hiệu riêng của nghề
(PICK UP REQUEST, in pouch, hỏi đã pickup chưa...). Ta cho Opus đọc email dev đã có nhãn và viết
thành luật, để Haiku dùng lại các luật đó.

Trong phạm vi:

1. **Distill** (mục 5): Opus đọc email dev có nhãn và viết ra rubric version mới, kèm đề xuất thêm
   domain vào bảng tra. Ở vòng sửa, Opus đọc thêm rubric cũ và lỗi của Haiku **trên dev**.
2. **Kiểm tra rubric bằng code** (mục 4): định dạng, mã luật, độ dài, và không chứa tên hay domain
   khách. Không đạt thì không ghi file.
3. **Haiku dùng rubric** (mục 6): rubric nối vào system prompt v3. Haiku trả thêm mã luật đã dùng.
4. **Đo** (mục 7): `llm-eval --rubric vNNN` in thêm độ đúng theo luật, ghi version rubric vào file
   kết quả.
5. **Duyệt đề xuất domain** (mục 8): CLI hỏi user từng mục, đồng ý thì ghi `parties.toml`.

Bộ mẫu (đã chốt với user, 2026-12-23):

- Dev, cho Opus học: AE-49430, AE-49313, AE-49472, BAE-55024, AE-49665, AE-49596, AE-49476.
- Giữ riêng, để chấm: AE-49492, AE-49288, BAE-54935. User bấm "Giữ riêng" **trước** khi duyệt.

Code không ghi cứng danh sách này. Dev là các shipment gold có `holdout=false`, giữ riêng là các
shipment có `holdout=true`, như `parties eval`.

Tiêu chí hoàn thành: mục 11.

## 2. Không làm

- Không dùng Skill, few-shot động hay fine-tune (cách B, C ở mục 13). Chỉ cân nhắc lại khi số đo
  cho thấy cần.
- Không sửa web. Gợi ý của Haiku chưa hiện trên trang shipment; đó là spec riêng, đọc file của mục 7.
- Không đưa email của shipment giữ riêng cho Opus dưới bất kỳ dạng nào: không làm input distill,
  không làm lỗi ở vòng sửa, không làm ví dụ trong rubric.
- Không để rubric tự cập nhật. Mỗi version do user chạy lệnh tạo ra và chọn khi đo.
- Không tự ghi đề xuất domain của Opus vào bảng tra. User duyệt từng mục (mục 8).
- Không chọn version rubric dùng trong vận hành; việc này làm sau khi có số đo.
- Không sửa `group_email`, không sửa vòng đọc lùi.

## 3. Định dạng rubric

File `<DATA_DIR>/rubrics/classification/vNNN.md` (ngoài git), `NNN` gồm 3 chữ số, tăng dần từ `v001`.

```markdown
---
version: v002
parent: v001            # null ở v001
created: 2026-12-24T03:10:00Z
model: opus
dev_shipments: 7
dev_emails: 175
---
# Rubric phân loại email

## Thứ tự quyết định
1. Địa chỉ đã biết trong header ([nhóm]) ...
2. Tag subject ...
...

## Luật
### R1 [shipper] Pick up request gửi đi
Dấu hiệu: ...
Ví dụ: dev 3#12, dev 5#4
Phản ví dụ: ... → trucker (R7)

### R2 [trucker] ...

## Khi nào trả need_context
...
```

Quy ước:

- Luật có mã `R<số>` và đúng một nhóm trong 6 nhóm (hoặc `[any]` cho luật chung như thứ tự quyết
  định). Mã ổn định qua các version: luật giữ nguyên ý thì giữ mã, luật mới lấy số lớn nhất + 1, mã
  đã xóa không dùng lại.
- Ví dụ dẫn bằng **chỉ số dev** (`dev <k>#<n>`: shipment dev thứ k theo thứ tự mã, email #n), không
  dùng mã shipment, tên người hay domain.
- Được chép cụm từ chung của nghề ("ready for pickup", "POD", "pouch"); không chép tên công ty,
  tên người, địa chỉ email, số AWB/booking.

## 4. Kiểm tra rubric bằng code

```python
RULE_ID = re.compile(r"^### (R\d+) \[(shipper|agency|airline|warehouse|trucker|internal|any)\] ")
MAX_RUBRIC_CHARS = 24_000  # ~6k token


class RubricMeta(BaseModel):
    version: str  # "v001"
    parent: str | None
    created: datetime
    model: str
    dev_shipments: int
    dev_emails: int


class Rubric(BaseModel):
    meta: RubricMeta
    body: str  # markdown sau front matter
    rule_ids: list[str]  # theo thứ tự xuất hiện


class RubricError(ValueError):
    """Rubric không đạt kiểm tra; thông điệp nêu lý do, không chép nội dung email."""


def parse_rubric(text: str) -> Rubric: ...
def validate_rubric(
    rubric: Rubric, forbidden: Iterable[str], previous: Rubric | None = None
) -> None: ...
def forbidden_terms(emails: list[EmailView], directory: PartyDirectory) -> set[str]: ...
def next_version(folder: Path) -> str: ...
def save_rubric(rubric: Rubric, folder: Path) -> Path: ...
def load_rubric(folder: Path, version: str) -> Rubric: ...
```

`validate_rubric` ném `RubricError` khi:

1. Front matter thiếu trường hoặc sai kiểu.
2. Không có luật nào; mã luật trùng; dòng `### R...` sai khuôn `RULE_ID`.
3. `previous` khác `None` và rubric dùng lại một mã đã bị xóa ở `previous`. Quy tắc "mã xóa không
   dùng lại" chỉ kiểm được giữa hai version liền nhau; đủ cho vòng sửa.
4. Độ dài body vượt `MAX_RUBRIC_CHARS`.
5. Body chứa (không phân biệt hoa thường) một mục trong `forbidden`.

`forbidden_terms`: mọi địa chỉ email và domain trong From/To/Cc của các email đưa cho Opus, mọi mục
trong bảng tra, và tên hiển thị trong header (từ 4 ký tự trở lên, bỏ các từ chung như "team",
"cargo", "logistics", "export"). Domain Baylink và domain công cộng (`PUBLIC_EMAIL_DOMAINS`) bị loại
khỏi danh sách vì không phải tên khách. Pure, không I/O.

`next_version`: `v001` khi thư mục rỗng hoặc chưa có, ngược lại số lớn nhất + 1. `save_rubric` ghi
nguyên tử (file tạm rồi rename); file đã tồn tại thì ném `FileExistsError`, không ghi đè.
`load_rubric`: thiếu file thì `FileNotFoundError`; nội dung sai thì `RubricError`.

## 5. Distill (Opus)

```python
class DomainProposal(BaseModel):
    key: str  # domain, hoặc địa chỉ nếu domain công cộng
    party: Group
    examples: list[str]  # "dev 3#12"
    reason: str  # 1 câu


class DistillOutput(BaseModel):
    rubric_body: str  # markdown, không có front matter (code thêm)
    domain_proposals: list[DomainProposal]
    notes: str  # Opus tự nêu chỗ chưa chắc, ca hiếm


class DevEmail(BaseModel):
    ref: str  # "dev 3#12"
    block: str  # khối email khuôn v3 (mục 3.1 v3), role="current"
    gold: Group
    code_prediction: str  # nhóm do group_email gán, hoặc unknown/conflict


class DevError(BaseModel):
    ref: str
    gold: Group
    predicted: str  # nhóm Haiku gán, hoặc "uncertain"
    rules: list[str]  # mã luật Haiku đã dẫn
    reason: str  # lý do Haiku đưa ra


DistillFn = Callable[[str, str], Awaitable[DistillOutput]]
"""`(prompt_text, model) -> output`. Test thay bằng hàm giả."""


def build_dev_set(
    shipments: list[ShipmentDetail],
    labels: dict[int, Channel],
    holdout_email_ids: frozenset[int],
    directory: PartyDirectory,
) -> list[DevEmail]: ...


def render_distill_prompt(
    dev: list[DevEmail], previous: Rubric | None = None, errors: list[DevError] | None = None
) -> str: ...


async def distill_rubric(
    dev: list[DevEmail],
    *,
    model: str,
    distill_fn: DistillFn,
    forbidden: set[str],
    previous: Rubric | None = None,
    errors: list[DevError] | None = None,
) -> tuple[Rubric, list[DomainProposal], str]: ...
```

Hành vi:

1. `build_dev_set` chỉ lấy email **có nhãn gold**. Shipment sắp theo mã để chỉ số `dev k` ổn định
   giữa các lần chạy, k bắt đầu từ 1, `#n` là số thứ tự email trong shipment như trên web. Email nào
   có `id` trong `holdout_email_ids` thì ném `ValueError` (chặn rò dữ liệu giữ riêng, kể cả khi một
   email nằm trong hai shipment).
2. Prompt distill gồm: định nghĩa 6 nhóm và quy tắc như `SYSTEM_PROMPT` v3; định dạng rubric
   (mục 3); mọi `DevEmail` (khối, nhãn gold, nhóm code); nếu có, rubric cũ và danh sách `DevError`.
   Yêu cầu Opus: viết luật khái quát (không thuộc lòng từng email); ưu tiên luật cho các email code
   gán sai hoặc `unknown`; nêu cả phản ví dụ; ở vòng sửa thì giữ mã luật cũ, chỉ sửa luật gây lỗi.
3. `errors` chỉ được tạo từ kết quả đo trên dev. Ref nào không có trong `dev` thì ném `ValueError`.
4. Code thêm front matter (version kế tiếp, `parent`, thời gian UTC, model, số shipment và số email
   dev) rồi gọi `validate_rubric` với `forbidden` và `previous`. Không đạt thì ném `RubricError` và
   không ghi file. User chạy lại, hoặc sửa tay file rồi chạy `falcon rubric check`.
5. `domain_proposals`: bỏ những mục đã có trong bảng tra, và những mục có `key` là domain Baylink.
6. `distill_fn` lỗi thì ném lỗi; thông điệp không chứa nội dung email.

`distill_with_claude` là `distill_fn` thật, khóa phiên như `classify_with_claude`: `tools=[]`,
`setting_sources=[]`, `max_turns=3` (như spec v3 mục 6), `cwd` tạm rỗng, `output_format` json_schema của `DistillOutput`.
Mặc định model `sonnet` (đổi từ `opus` ngày 2026-12-30; các số đo và quyết định ghi "Opus" bên dưới giữ nguyên).

Cỡ input: 175 email dev ≈ 57k token (spike 001), vừa một lần gọi.

## 6. Haiku dùng rubric

Thay đổi ở `email_classifier.py`:

```python
class EmailVerdict(BaseModel):
    ...  # như v3
    rules: list[str] = []  # mã luật rubric đã dựa vào; rỗng khi không có rubric


class EmailClassification(BaseModel):
    ...  # như v3
    rules: list[str] = []
    unknown_rules: list[str] = []  # mã Haiku dẫn nhưng không có trong rubric
    rubric_version: str | None = None


def build_system_prompt(rubric: Rubric | None) -> str:
    """SYSTEM_PROMPT v3, cộng phần rubric (nếu có) đặt cuối, trong thẻ <rubric version="...">."""


def make_claude_classify_fn(rubric: Rubric | None) -> ClassifyFn:
    """`classify_fn` thật dùng `build_system_prompt(rubric)`."""


async def classify_email(..., rubric: Rubric | None = None) -> EmailClassification: ...
```

- Không có rubric thì hành vi và `PROMPT_VERSION` giữ như v3. Code cũ chạy như cũ.
- Có rubric: system prompt dặn "dùng các luật trong rubric; điền `rules` bằng mã luật đã dựa vào;
  không luật nào khớp thì dựa vào định nghĩa nhóm và nêu rõ trong `reason`". Phần rubric đặt cuối
  system prompt và giống nhau ở mọi lần gọi, nên được prompt caching.
- Mã luật không có trong `rubric.rule_ids` thì ghi vào `unknown_rules`. Nếu **mọi** mã luật Haiku
  dẫn đều không có trong rubric (và danh sách không rỗng) thì `final_status="uncertain"`, giống
  bằng chứng bịa ở v3.
- Vòng đọc lùi, ngưỡng `high/medium`, kiểm tra `evidence` giữ nguyên như v3.

## 7. Đo

`falcon parties llm-eval [CODE] [--split ...] [--model haiku] [--limit N] [--rubric vNNN]`

- `--rubric` nạp `<DATA_DIR>/rubrics/classification/vNNN.md`; thiếu file thì báo lỗi rõ và thoát.
- Báo cáo thêm (khi có rubric): với mỗi mã luật, số email dẫn luật đó và số đúng. Thêm số email có
  `unknown_rules`.
- File kết quả `<DATA_DIR>/llm_eval/<UTC>.json` thêm `rubric_version`, `rules`, `unknown_rules` trong
  từng bản ghi, và `split` ở cấp file. Vòng sửa đọc file này để lấy lỗi dev.

Các lần đo cần có trên **giữ riêng** (`--split holdout --limit 0`), để so sánh:

| Lần | Model | Rubric | Để trả lời |
| --- | --- | --- | --- |
| A | code (`parties eval`) | — | mốc |
| B | haiku | không | Haiku tự làm được bao nhiêu |
| C | opus | không | trần trên khi không có rubric |
| D | haiku | vNNN | rubric giúp Haiku bao nhiêu |

## 8. Lệnh

```
falcon rubric distill [--from vNNN] [--errors FILE] [--model sonnet]
falcon rubric check vNNN
falcon rubric domains vNNN
```

- `distill`: dựng bộ dev từ DB (gold, `holdout=false`), gọi Opus, ghi `vNNN.md` và
  `vNNN.domains.json` (đề xuất domain kèm `notes`). In version mới, số luật và số đề xuất. Không in
  nội dung rubric ra log; user mở file để đọc.
  - `--from` là rubric cũ cho vòng sửa. `--errors` là file `llm_eval` chạy trên `--split dev` với
    rubric `--from`. File có `split` khác `dev` thì báo lỗi và thoát; file có `rubric_version` khác
    `--from` cũng vậy.
  - Có `--errors` mà không có `--from` thì báo lỗi.
- `check`: chạy `validate_rubric` trên file (sau khi user sửa tay); in "OK" hoặc lý do lỗi.
- `domains`: với từng đề xuất còn chưa có trong bảng tra, in `key → party` và ví dụ (`dev k#n` kèm
  mã shipment để user mở web), hỏi `y/n/s(kip)`. `y` gọi `add_party_entry` (`parties_edit.py`) với
  comment `# <ngày> rubric vNNN`. Shipment giữ riêng không liên quan ở bước này vì đề xuất chỉ đến
  từ dev.

Chu trình user chạy:

```
falcon rubric distill                                 # → v001
falcon parties llm-eval --split dev --model haiku --rubric v001 --limit 0
falcon rubric distill --from v001 --errors <file vừa ghi>   # → v002
falcon parties llm-eval --split holdout --model haiku --rubric v002 --limit 0
```

Lặp vòng sửa khi số đo dev còn tăng. Số trên giữ riêng chỉ để báo cáo, **không** đưa ngược lại.

## 9. Loại module và cách kiểm chứng

| Phần | Loại | Kiểm chứng |
| --- | --- | --- |
| `parse_rubric`, `validate_rubric`, `forbidden_terms`, `next_version`, `save_rubric`, `load_rubric`, `build_dev_set`, `render_distill_prompt`, `distill_rubric` với hàm giả, `build_system_prompt`, xử lý `rules`/`unknown_rules` trong `classify_email`, phần báo cáo theo luật, các lệnh CLI với hàm giả | Xác định | Test viết từ spec trước (`tester`) |
| Prompt distill, chất lượng rubric, độ đúng Haiku + rubric | Xác suất / LLM | Eval trên gold (`eval-pipeline`), bảng ở mục 7 |

Test cần có (phần xác định):

- `parse_rubric`/`validate_rubric`: rubric hợp lệ; thiếu front matter; mã luật trùng; dòng luật sai
  khuôn; không có luật; dùng lại mã đã xóa ở `previous`; quá dài; chứa domain khách (khác hoa
  thường); chứa domain Baylink hay `gmail.com` thì **không** lỗi.
- `forbidden_terms`: lấy địa chỉ, domain, tên hiển thị; bỏ tên ngắn và từ chung; bỏ Baylink và
  domain công cộng.
- `next_version`: thư mục không có, rỗng, có `v001` và `v003` (→ `v004`); bỏ qua file
  `*.domains.json`.
- `save_rubric`: không ghi đè; không để file dở khi lỗi.
- `build_dev_set`: chỉ email có nhãn; thứ tự `dev k` theo mã shipment; `#n` khớp thứ tự trên web;
  email giữ riêng lọt vào → `ValueError`.
- `render_distill_prompt`: có đủ ref, nhãn, nhóm code; có rubric cũ và lỗi khi truyền; không có khi
  không truyền.
- `distill_rubric` với hàm giả: front matter đúng (version, parent); rubric chứa tên khách →
  `RubricError` và không có file; error có ref lạ → `ValueError`; đề xuất đã có trong bảng tra bị bỏ.
- `build_system_prompt`: không rubric thì đúng bằng `SYSTEM_PROMPT` v3; có rubric thì rubric nằm cuối,
  kèm version.
- `classify_email`: `rules` được chép sang kết quả; mã lạ vào `unknown_rules`; mọi mã đều lạ →
  `uncertain`; không có rubric thì `rules` rỗng, hành vi như v3.
- CLI: `--errors` không có `--from` → lỗi; file lỗi có `split` khác `dev` → lỗi; `domains` với `n`
  không ghi bảng tra, với `y` thì ghi.

## 10. Giả định

| # | Giả định | Mức tin cậy |
| --- | --- | --- |
| 1 | Toàn bộ email dev vừa một lần gọi Opus | `đã đo`: ~57k token (spike 001) |
| 2 | 175 email dev đủ để rút luật khái quát cho cả 6 nhóm | `chưa biết`: warehouse và trucker ít email; đo trên giữ riêng |
| 3 | Haiku làm theo rubric và dẫn đúng mã luật | `chưa biết`: đo bằng `unknown_rules` và độ đúng theo luật |
| 4 | Rubric ≤ 6k token đủ chứa luật cần thiết | `suy luận` |
| 5 | Kiểm tra `forbidden` bằng so chuỗi bắt đủ tên khách | `suy luận`: không bắt được tên viết tắt hay tên viết khác; user vẫn đọc rubric trước khi dùng |
| 6 | 68 email giữ riêng đủ để so sánh các lần A–D | `suy luận`: mỗi email ≈ 1,5 điểm %; chỉ đủ thấy khác biệt lớn |
| 7 | Chi phí chấp nhận được | `chưa biết`: một lần distill ≈ 60–80k token input Opus; Haiku tối đa 4 lần gọi/email |
| 8 | Gửi nội dung email dev cho Opus được phép | `đã xác nhận` (`CLAUDE.md`) |

## 11. Tiêu chí hoàn thành

- Test phần xác định xanh; 4 gate local qua.
- User đã gán nhãn 10 shipment ở mục 1 (3 shipment giữ riêng được bấm "Giữ riêng" trước khi duyệt).
- Đã chạy `falcon rubric distill` ra `v001` và kiểm tra đạt; user đã đọc rubric.
- Có số đo cho bốn lần A–D (mục 7) trên giữ riêng, ghi vào mục "Nhật ký thiết kế".
- Ngưỡng chuyển bước (theo `CLAUDE.md`): Haiku + rubric đúng ≥ 95% trên email `classified` của
  giữ riêng. Chưa đạt thì ghi lại lỗi chính và quyết định vòng sau (thêm luật, thêm dev, cách C).

## 12. Câu hỏi còn mở

1. Khi giữ riêng chỉ có 68 email, nên thêm shipment giữ riêng sau khi có v001 không? Đề xuất: có,
   nếu số D gần ngưỡng 95%.
2. Haiku chạy trên mọi email hay chỉ email code gán `unknown`/`conflict`? Giống câu hỏi mở của v3;
   quyết định sau khi có số đo.

## 13. Nhật ký thiết kế

**2026-12-23, chọn cách đưa rubric cho Haiku.** User chọn cách A (rubric trong system prompt).

- *A. Rubric trong system prompt* (chọn): bài toán là một tác vụ cố định, lần nào cũng cần toàn bộ
  luật; prompt caching làm phần rubric rẻ; một biến duy nhất để đo.
- *B. Skill (SKILL.md)* (loại ở đợt này): progressive disclosure chỉ có lợi khi rubric lớn và mỗi
  email chỉ cần một phần. Thêm một lượt gọi tool; Haiku có thể quên mở skill; khó đo. Quay lại nếu
  rubric vượt `MAX_RUBRIC_CHARS` mà vẫn cần thêm luật.
- *C. Rubric + ví dụ tương tự* (hoãn): cần cơ chế chọn ví dụ và ví dụ chứa nội dung khách. Thêm khi
  số đo cho thấy một nhóm ca khó rubric không gỡ được.
- *Fine-tune Haiku*: loại; ~200 email quá ít.

**2026-12-23, output của Opus tách làm hai.** Sự thật về từng domain đi vào bảng tra (code xử lý,
không tốn token, user duyệt). Dấu hiệu chung đi vào rubric (không tên khách, theo `CLAUDE.md`).

**Spike 001 (input-size), VALIDATED.** `build_email_blocks` trên 7 shipment dev: 175 email, 227.712
ký tự, ~57k token, khối lớn nhất 4.269 ký tự. Giữ riêng: 68 email, ~22k token. Một lần gọi Opus là
đủ; không cần chia lô. Sắc thái: số email tăng theo sync, chỉ email có nhãn mới vào input.

**2026-12-25, số đo A–D trên giữ riêng (3 shipment, 68 email).** Rubric v001: Opus đọc 334 email dev
(10 shipment không giữ riêng, gồm 7 shipment của spec và 3 shipment duyệt trước), 10 luật.

| Lần | Cách | Gán được | Đúng trên đã gán |
| --- | --- | --- | --- |
| A | code (bảng tra + điểm) | 46/68 = 67,6% | 46/46 = 100% |
| B | Haiku, không rubric | 61/68 = 89,7% | 58/61 = 95,1% |
| C | Opus, không rubric | 68/68 = 100% | 67/68 = 98,5% |
| D | Haiku + rubric v001 | 66/68 = 97,1% | 64/66 = 97,0% |
| A+D | code trước, Haiku + v001 cho unknown/conflict | 68/68 | 68/68 |

- Dev (tập Opus học, lạc quan): Haiku + v001 gán 330/334, đúng 330/330.
- Hai lỗi của D (AE-49288 #9, #12: kho bị gán trucker) đều thuộc email code đã gán đúng nhờ bảng tra.
- Vòng v002 bỏ qua: v001 không sai email dev nào, chỉ 4 `uncertain`, không có lỗi để Opus sửa.
- Hai sửa khi chạy thật: bộ lọc tên khách bắt nhầm chữ chung trong tên hiển thị ("email", "from",
  "shipping", tên nước), đã thêm vào danh sách bỏ qua; `max_turns` 1 → 3 (mục 5, spec v3 mục 6).
- Số liệu: `DATA_DIR/llm_eval/20261225T082212Z.json` (dev), `20261225T082352Z.json` (giữ riêng).
- Sắc thái: 68 email chỉ từ 3 shipment, mỗi lần đo chạy một lượt; chênh lệch 1–2 email giữa các lần
  chưa đủ để kết luận. Tập giữ riêng không có email nhãn `trucker`.

# Spec: làm sạch email (code + LLM)

Trạng thái: Approved (2026-12-28).

## 1. Mục tiêu

Mỗi email sau khi làm sạch chỉ còn:

1. Header: người gửi, người nhận, tiêu đề, tên file đính kèm.
2. Phần viết mới nhất, không còn các thư trả lời trước đó.
3. Chữ ký rút gọn, giống nhau cho người ngoài và nhân viên Baylink, mỗi trường một dòng, đúng thứ tự:

```
Alex Tran (Mr)
Email: alex@baylinkusa.com
BAYLINK SHIPPING INC.
SPRINGFIELD, NY 10000 USA
Tel: 1-555-010-0100 (Office direct phone)
```

(tên, email người gửi, công ty, địa chỉ, điện thoại; trường không có thì bỏ dòng đó). Câu chào kết, ghi chú,
khuyến cáo không còn.

Bỏ: mã ảnh `[cid:...]`, khuyến cáo, fax, website, mạng xã hội.

**Thư cũ.** Trích xuất vẫn giữ những dòng trích dẫn mà không email nào trước đó có (`quoted_extra`, như hiện nay).
Phân nhóm chỉ đọc phần mới.

## 2. Lỗi của bản hiện tại

- Chữ ký tìm bằng dòng cuối lặp lại: dòng `[cid:...]` khác nhau ở mỗi email nên không tìm ra chữ ký.
- Không cắt được thư cũ kiểu webmail `Sender: / Send Time: / Receiver: / Subject:` (156 trên khoảng 8.100 email).

## 3. Luồng

```
thân thư → bỏ mã ảnh → cắt thư cũ → tách khối chữ ký (code)
         → rút trường từ khối (Haiku, lưu lại) → kiểm tra từng trường (code) → chữ ký rút gọn
```

## 4. Phần code (xác định, test-first)

**4.1. Mã ảnh.** Bỏ mọi `[cid:...]` và `[image: ...]`. Dòng chỉ còn khoảng trắng thì coi là dòng trống. Làm trước
mọi bước khác.

**4.1b. Đích của link.** Bỏ phần `<http://...>`, `<https://...>`, `<mailto:...>` (kể cả khi bị xuống dòng giữa
link), giữ chữ đứng trước. Link viết trần, không nằm trong `<...>`, được giữ. `<địa chỉ@email>` không phải link.

**4.2. Cắt thư cũ.** Dòng `-------- Original Message --------` có chữ dính liền phía sau (vd. `From: ...`) vẫn là điểm cắt. `split_reply` nhận thêm mẫu webmail: dòng `Sender:` mà trong 5 dòng sau có `Send Time:`. Các
mẫu đang có giữ nguyên.
Ở mọi header của thư trích dẫn (`From`/`发件人`, `Sent`/`发送时间`, `To`/`收件人`, `Cc`/`抄送`, `Subject`/`主题`...),
dấu hai chấm kiểu Trung `：` (U+FF1A) được coi như `:`; `split_reply` và `is_header_line` đều nhận.

Mở đầu `On ... wrote:` có thể bị ngắt thành nhiều dòng (`On <ngày>,` / `<tên> <địa chỉ>` / `wrote:`): nếu dòng
`On ...` có chữ số (ngày giờ) thì `wrote:` được phép nằm ở một trong **hai dòng không trống** kế tiếp. Dòng `On ...`
không có chữ số thì như cũ (cùng dòng hoặc dòng ngay sau).

**4.3. Khuyến cáo.** Bỏ đoạn khuyến cáo đã biết (cảnh báo đổi tài khoản ngân hàng, điều khoản dịch vụ, thông báo
bảo mật), thông báo nghỉ lễ của Baylink ("Our office will be closed ... in observance of ..."), khuyến cáo mua bảo hiểm
("We highly recommend you/your customer to purchase cargo insurance") và dòng kẻ toàn `*`, `-`, `=`.
Cũng bỏ: khuyến cáo mở đầu "The information contained in this email/e-mail ...", lời mời đánh giá dịch vụ
("Has anyone from <công ty> impressed you ..."). Câu mở đầu vẫn nhận ra khi có `*` đứng trước (`*** All services
...`). Lịch nghỉ lễ của bên ngoài được giữ (ảnh hưởng lịch lấy hàng).
Cũng bỏ đoạn đuôi quảng cáo: "Any shipments destined to the following countries ..." và dòng "Member of ...
Network ..." (hiệp hội logistics).
Cũng bỏ hai đoạn chân thư của Baylink: khuyến cáo "Warning : The information contained in this message ..." (`:` hoặc
`：`, có hoặc không có khoảng trắng trước) và dòng "*** Notes: all air shipments will be subject to search and
inspect. ***". Chữ "warning" hay "notes" trong câu khác được giữ.

Mẫu gồm hai vế ("This e-mail ... confidential", "Member of ... Network") chỉ khớp khi hai vế nằm trong **cùng một
câu**: giữa chúng không có dấu `.`, `!`, `?`, và cách nhau không quá 120 ký tự. Câu bị xuống dòng vẫn khớp. Nhắc
chữ "confidential" hay "network" ở câu khác không được làm mất đoạn.
Cũng nhận câu mở đầu khuyến cáo "This email ... is/are intended only/solely for ..." (cả "The contents of this
e-mail ... are intended solely for ..."), hai vế trong cùng một câu như trên.

**4.4. Tách khối chữ ký.**

- Điểm cắt là dòng **cuối cùng** (có dấu hiệu chữ ký phía sau) **chỉ gồm** câu chào kết (`Regards`, `Best Regards`, `Kind Regards`, `Warm Regards`,
  `Thanks`, `Thanks & Regards`, `Thank you`, `Sincerely`, `Cheers`, `Best`, `Rgds`, `B.Rgds`), cho phép dấu câu.
- Chỉ cắt khi phía sau có dấu hiệu chữ ký: số điện thoại, tên công ty, địa chỉ email hoặc website. Không có thì
  giữ nguyên, để "Thanks." giữa thư không làm mất nội dung.
- Dòng phía sau có số đo, cân nặng, số tiền hoặc giờ hẹn, hoặc bắt đầu bằng `P.S`,
  kết thúc bằng `?`, hoặc có chữ `please`/`pls`/`kindly`, được giữ trong thân.
- Cũng giữ trong thân: dòng có chữ `driver` (và dòng ngay sau nếu dòng đó chỉ là số điện thoại), và dòng có số tham
  chiếu lô hàng: `AWB`/`MAWB`/`HAWB`/`BOL`/`PRO`/`PO`/`tracking`, có thể kèm `#`, `no.`, `number`, `:`, rồi tới mã có
  ít nhất 4 chữ số (`PO Box 1234` không tính).
- Không có câu chào kết thì dùng cách tìm dòng cuối lặp lại như hiện nay, với cùng điều kiện: khối phải có dấu hiệu
  chữ ký, dòng nội dung (số đo, tiền, giờ, `?`, please...) ở lại thân.
- **Không bao giờ cắt hết nội dung:** nếu cắt xong thân rỗng nhưng phía trước câu chào không có gì vì lý do cả thư
  lặp lại (cách tìm dòng lặp) thì không cắt. Khối dài hơn 40 dòng không trống thì không cắt (đó là nội dung, không
  phải chữ ký).

## 5. Phần LLM

- Model Haiku, không tool; khối chữ ký là dữ liệu không tin cậy.
- Input: chỉ khối chữ ký. Output theo schema: `name`, `company`, `address`, `phone`, mỗi trường có thể `null`.
- Gọi cho mọi người gửi, kể cả nhân viên Baylink. Tên và điện thoại chép cả phần ghi chú đi kèm trong ngoặc
  (`(Mr)`, `(Office direct phone)`).
- **Kiểm tra bằng code:** giá trị phải nằm trong khối (so sau khi gộp khoảng trắng và xuống dòng, không phân biệt
  hoa thường), không thì bỏ trường đó. Điện thoại nằm trên dòng `Fax` thì bỏ.
- Lưu bảng `email_signatures` (migration 013), khóa là hash của địa chỉ gửi và khối đã chuẩn hóa. Một khối chỉ gọi
  một lần.
- Gọi lỗi, chưa gọi, hoặc không rút được trường nào: **giữ nguyên khối chữ ký** (đã qua 4.1 và 4.3).
- Lệnh `falcon clean signatures [--days N] [--limit N]` rút cho email chưa có. Service `classify` rút cho email của
  lượt chạy trước khi phân nhóm.
- Không ghi nội dung email hay khối chữ ký ra log.

## 6. Tác động

- `email_input` (phân nhóm) và `thread_builder` (trích xuất) dùng chung các bước trên.
- Chữ ký trong input phân nhóm đổi từ một dòng `tên | công ty | email` sang định dạng nhiều dòng ở mục 1.

## 7. Nghiệm thu

1. Test phần code và phần kiểm tra trường, trên dữ liệu bịa.
2. **User duyệt mẫu:** khoảng 20 email (shipper, đại lý, hãng bay, webmail, forward), xem trước/sau và đánh dấu email
   sai. Không được mất dòng nội dung nào; trường chữ ký sai phải được sửa trước khi mở PR.
3. **Phân nhóm không tệ đi:** `llm-eval --split holdout --rubric v002` so với bản cũ chạy cùng ngày. Chênh một email
   thì chạy lặp 3 lần trước khi kết luận.

## 8. Ngoài phạm vi

Đọc nội dung file đính kèm; trích xuất thông tin lô hàng.

## 9. Giao diện mã

**`backend/shipments/models.py`**

```python
class SignatureFields(BaseModel):  # name, company, address, phone: str | None = None
```

**`agent/cleaning/email_cleaner.py`**

- `strip_media_refs(body: str) -> str` (4.1).
- `strip_link_targets(body: str) -> str` (4.1b); `split_parts` áp dụng cùng `strip_media_refs`.
- `split_reply(body)` giữ chữ ký hàm, nhận thêm mẫu webmail (4.2).
- `strip_disclaimers(body: str) -> str` (4.3). Đoạn đã biết nhận ra theo câu mở đầu: "... has no intention to change
  our bank accounts", "All services and transactions are subject to", "This e-mail/This email ... confidential",
  "CONFIDENTIALITY NOTICE". Bỏ cả đoạn (đến dòng trống hoặc dòng kẻ).

**`agent/cleaning/signature.py`** (thay `Signature`, `extract_signature`, `format_signature`; `is_internal` giữ nguyên)

- `split_signature(body: str) -> tuple[str, str]`: `(thân, khối)` theo 4.4 bằng câu chào kết; `khối` rỗng nếu không
  cắt. Khối bắt đầu từ dòng câu chào. Dòng được giữ lại nằm trong `thân`. Phần tìm dòng lặp do nơi gọi làm khi `khối`
  rỗng.
- `block_key(from_addr: str, block: str) -> str`: không đổi khi khác hoa thường của địa chỉ, khoảng trắng thừa hay
  dòng trống; khác người gửi hoặc khác nội dung thì khác.
- `verify_fields(fields: SignatureFields, block: str) -> SignatureFields` (mục 5).
- `signature_text(from_name: str, from_addr: str, fields: SignatureFields | None) -> str` (thay `signature_line`):
  các dòng ở mục 1 nối bằng `\n`: tên, `Email: <from_addr>`, công ty, địa chỉ, `Tel: <điện thoại>`; khoảng trắng và
  xuống dòng trong một trường gộp thành một dấu cách; bỏ dòng của trường trống. Tên lấy `fields.name`; không có thì
  lấy tên header; header cũng không có (rỗng hoặc là địa chỉ email) thì dựng từ phần trước `@`. `fields` là `None`
  hoặc mọi trường đều trống thì trả chuỗi rỗng (chỉ rút được tên cũng rút gọn còn tên và email): nơi gọi giữ nguyên khối.

**`agent/cleaning/signature_llm.py`**

- `ExtractFn = Callable[[str, str], Awaitable[SignatureFields]]` nhận `(block, model)`.
- `pending_blocks(emails: list[EmailView], known: Collection[str], only: Collection[int] | None = None) -> list[tuple[str, str]]`:
  `(key, block)` của mọi người gửi (bỏ tham số `internal_addresses`), khối lấy sau 4.1–4.4 trên phần viết mới, không trùng key, bỏ key đã biết.
- `async resolve_signatures(pending, extract_fn, model, save: Callable[[str, SignatureFields], None]) -> ResolveSummary`
  (`extracted`, `empty`, `error`): kiểm tra bằng `verify_fields` rồi mới `save`. Kết quả rỗng vẫn lưu (để không gọi lại),
  đếm `empty`. Lỗi của `extract_fn` thì không lưu, đếm `error`, chạy tiếp; năm lỗi liên tiếp thì dừng lượt.
- `extract_with_claude(block: str, model: str) -> SignatureFields`: hàm thật.

**Nơi dùng.** `build_email_blocks(emails, directory, internal_addresses=frozenset(), signatures=None)` và
`build_extraction_input(..., signatures=None)`, `signatures: Mapping[str, SignatureFields] | None` theo `block_key`.
Có chữ ký rút gọn thì in một dòng `--` rồi các dòng đó; không thì khối chữ ký nằm lại cuối thân.

**Lưu.** `backend/shipments/signatures.py`: `SignatureRepository(conn)` với `get(keys) -> dict[str, SignatureFields]`,
`all_keys() -> set[str]`, `save(key, fields, model)` (ghi đè). Bảng `email_signatures` (migration 013).

**CLI.** `falcon clean signatures [--days 14] [--limit 200] [--model haiku]` in số khối `extracted`, `empty`, `error`.
`classify run` rút chữ ký cho email của các job trước khi phân nhóm; lỗi rút chữ ký không làm dừng phân nhóm.

**Cùng một input khi đo và khi chạy.** `classify run`, `parties input`, `parties llm-eval` và `rubric distill` đều đọc
`email_signatures` và truyền `signatures=` vào `build_email_blocks`. `run_jobs` nhận `signatures=` (tùy chọn) và truyền
tiếp tới `classify_email`. `parties input`, `llm-eval`, `distill` chỉ đọc, không gọi model để rút thêm.

## 10. Xem trên web

Trang shipment, khung đọc của mỗi email, ngay trước thân thư: `<details class="cleaned">` mặc định đóng, tiêu đề
`Bản đã làm sạch`, bên trong `<pre>` là đúng nội dung khối model nhận (`EmailBlock.text`, gồm header, tên file, phần
mới, chữ ký). Nội dung được escape như văn bản thường. Ô tìm email không tính chữ trong mục này.

- `create_app(pool, data_dir, sync_interval_seconds=300, cleaned_texts=None)`;
  `cleaned_texts: Callable[[Connection[DictRow], list[EmailView]], Mapping[int, str]] | None`, khóa là `email_id`.
  `frontend` không import `agent`.
- `None`, email không có khóa trong kết quả, hoặc hàm ném lỗi: trang vẫn hiện như cũ, không có mục này; lỗi chỉ ghi
  log tên loại lỗi.
- `falcon web` (`cli.py`) truyền hàm dùng `build_email_blocks` với bảng tra và chữ ký đã lưu; không gọi model.

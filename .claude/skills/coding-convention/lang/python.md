# Quy ước riêng cho Python (phụ lục của `coding-convention`)

Chỉ phần đặc thù Python; nguyên tắc chung ở `../SKILL.md`. Công cụ cụ thể (formatter, linter, type checker), đường dẫn và lựa chọn thư viện của project nằm trong tài liệu stack của project (khai báo ở `project.md`). Điều gì máy kiểm tra được (format, import order, lint) thì để công cụ kiểm tra, không viết lại ở đây.

## Cấu trúc

- Mỗi đầu việc một package riêng; trong package chia module theo logic, không gộp vào một file.
- Tách I/O (mạng, DB, file) khỏi logic thuần để logic test được mà không cần dịch vụ thật.
- Ranh giới package và chiều phụ thuộc ghi ở tài liệu của project; không import ngược chiều.
- Spec không liệt kê test cụ thể (agent `tester` lo) nhưng phải có mục Interface (chữ ký public) và mô tả đủ hành vi quan trọng, gồm lỗi và trường hợp biên, vì `tester` viết test từ spec và `reviewer` đối chiếu lại.
- Phụ thuộc dịch vụ ngoài: spec ghi rõ dùng fake qua interface mỏng hay cần integration thật.

## Naming

- Module/file `snake_case.py`; class `PascalCase`; function/variable `snake_case`; constant `UPPER_SNAKE_CASE`; private `_underscore`.
- Tên mô tả rõ hành vi, tránh viết tắt tối nghĩa (`strip_quoted_reply`, không `proc`).

## Hàm và kiểu

- Type hint bắt buộc cho mọi function signature (tham số và return).
- Mỗi function làm một việc, khoảng 40–50 dòng trở xuống; tách nhỏ khi logic phức tạp.
- Cấu trúc dữ liệu trao đổi giữa các package dùng model có kiểm tra kiểu lúc chạy (loại model do project chọn), không dùng `dict` thô.

## Comment

- Giải thích **tại sao**, không giải thích **cái gì**. Không comment lặp tên hàm.
- Việc chưa xong: `# TODO:` / `# FIXME:` kèm ngữ cảnh ngắn. Reviewer coi TODO còn sót là lỗi.

## Docstring (PEP 257)

- Mọi module, class, public function đều có docstring; module-level đặt ngay dòng đầu file, trước import.
- Format: dòng tóm tắt → dòng trống → mô tả chi tiết (nếu cần) → `Args:` / `Returns:` / `Raises:`.

```python
def strip_quoted_reply(body: str, max_lines: int = 500) -> str:
    """Bỏ phần trích dẫn thư trước khỏi thân thư.

    Args:
        body: Thân thư thô.
        max_lines: Số dòng tối đa được quét tìm điểm bắt đầu phần trích dẫn.

    Returns:
        Phần nội dung mới.
    """
```

## Chọn thư viện cho bài toán cụ thể

- Quyết định mở theo từng bài toán; không có danh sách "luôn dùng X cho Y" ngoài những gì project đã chốt.
- Ưu tiên phương án đo được là hiệu quả nhất cho đúng bài toán (code ngắn hơn, ít bề mặt lỗi, ít I/O, dễ test), dựa trên bằng chứng (tài liệu chính thức, benchmark), không dựa thói quen.
- Cân nhắc: cộng đồng lớn và dùng trong production, hiệu năng, miễn phí/open-source, hợp với stack hiện tại.
- Không suy diễn một quyết định thành rule chung: lựa chọn tốt cho bài toán này có thể không tốt cho bài toán trông giống nó.
- Quyết định cụ thể kèm lý do so sánh ghi trong `*_spec.md` (mục "Công cụ & công nghệ").

## Quy tắc Python bổ sung (từ PEP 8/257/484, Google Python Style Guide, typing best practices)

- Không dùng giá trị mặc định mutable cho tham số (`def f(x=[])`); dùng `None` rồi tạo bên trong.
- Không dùng `assert` để kiểm tra đầu vào hay điều kiện nghiệp vụ; ném exception cụ thể.
- Không dùng `except:` trần; nêu loại exception. So sánh `None` bằng `is`/`is not`.
- Tránh trạng thái global thay đổi được. Logic chính của script đặt trong `main()`.
- Comprehension chỉ một `for` và một điều kiện đơn giản; phức tạp hơn thì viết vòng lặp.
- Type hint: tham số dùng kiểu trừu tượng (`Sequence`, `Mapping`, `Iterable`), giá trị trả về dùng kiểu cụ thể; viết `X | None`, `list[str]`; tránh union làm kiểu trả về; dùng `object` thay `Any` khi hàm nhận mọi thứ. Tham số có thể `None` phải khai báo rõ. Annotation không kiểm lúc chạy, cần công cụ kiểm kiểu ở gate.
- Docstring: dòng tóm tắt dạng mệnh lệnh, kết thúc bằng dấu chấm; không lặp lại signature; hàm công khai ghi lỗi và side effect.
- Logging: truyền chuỗi literal kèm tham số, không dùng f-string làm chuỗi chính. Không nối chuỗi bằng `+=` trong vòng lặp.
- Độ dài dòng và kiểu format: chọn một con số, cấu hình ở công cụ; không tranh luận trong review.

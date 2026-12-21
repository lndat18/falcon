---
name: coding-convention
description: Quy ước coding dùng chung cho mọi project và mọi ngôn ngữ (cấu trúc, naming, comment, tài liệu, xử lý lỗi, bí mật, chọn thư viện). Phần theo ngôn ngữ nằm trong lang/; công cụ, đường dẫn của project nằm ở tài liệu stack của project.
---
# Quy ước coding (dùng chung)

Skill này chỉ ghi nguyên tắc không phụ thuộc ngôn ngữ hay project. Điều gì máy kiểm tra được (format, lint, import order, kiểu) thì giao cho công cụ ở gate trong `project.md`, không viết lại bằng lời ở đây.

**Cách dùng:** đọc file này, rồi đọc `lang/<ngôn ngữ>.md` nếu có (hiện có `python`). Công cụ cụ thể, đường dẫn, lựa chọn thư viện đã chốt: xem mục "Skill của project" trong `project.md`. Project dùng ngôn ngữ chưa có phụ lục thì thêm `lang/<tên>.md` rồi ghi vào `tools/generic.manifest`.

## Nguyên tắc nền

- Tối ưu cho người đọc: code được đọc nhiều hơn viết, nên dễ đọc đứng trước dễ viết.
- Nhất quán trong project quan trọng hơn sở thích cá nhân. Gặp chỗ hai cách đều ổn thì chọn một cách rồi cấu hình công cụ, không tranh luận lại.
- Đơn giản trước: không thêm tính năng hay tổng quát hoá mà hệ thống chưa cần (over-engineering là lỗi khi review).
- Quy tắc mới phải đáng giá. Việc máy làm được (format, lint, kiểu, import) thì giao máy ở gate; luật bằng lời chỉ dành cho điều cần phán đoán.

## Cấu trúc

- Mỗi đầu việc một module/package riêng; trong đó chia file theo logic, không gộp tất cả vào một file.
- Tách I/O (mạng, DB, file, LLM) khỏi logic thuần để logic test được mà không cần dịch vụ thật.
- Ranh giới module và chiều phụ thuộc ghi ở tài liệu của project; không import ngược chiều, không vòng.
- Một hàm làm một việc; tách nhỏ khi logic phức tạp (khoảng 40–50 dòng là dấu hiệu cần xem lại).
- Dữ liệu trao đổi giữa module có kiểu rõ ràng và được kiểm tra lúc chạy ở biên hệ thống, không truyền cấu trúc lỏng (dict/map không schema).

## Naming

- Tên mô tả hành vi hoặc ý nghĩa; tránh viết tắt tối nghĩa (`strip_quoted_reply`, không `proc`).
- Theo quy ước đặt tên của ngôn ngữ (xem `lang/`). Cùng một khái niệm dùng một tên trong toàn project.

## Comment và tài liệu

- Comment giải thích **tại sao**, không giải thích **cái gì**; không lặp lại tên hàm.
- Việc chưa xong ghi `TODO:`/`FIXME:` kèm ngữ cảnh ngắn. Reviewer coi TODO còn sót khi nộp là lỗi.
- API công khai (module, class, hàm) có docstring/tài liệu theo chuẩn của ngôn ngữ: tóm tắt một dòng, rồi tham số, giá trị trả về, lỗi có thể ném.
- Spec không liệt kê test cụ thể (agent `tester` lo) nhưng phải có mục Interface (chữ ký công khai) và mô tả đủ hành vi quan trọng, gồm lỗi và trường hợp biên, vì `tester` viết test từ spec và `reviewer` đối chiếu lại.

## Thay đổi và review

- Mỗi thay đổi một việc, đủ nhỏ để review kỹ (hướng dẫn tham khảo: khoảng 100 dòng hợp lý, trên 1000 dòng quá lớn; đây là gợi ý, không phải ngưỡng cứng). Refactor tách khỏi feature và bugfix; dọn nhỏ kiểu đổi tên biến cục bộ thì được đi cùng.
- Test nằm cùng thay đổi với code. Test phải fail khi code hỏng, assertion đơn giản.
- Mô tả thay đổi: tiêu đề một câu; phần thân nói đổi gì và vì sao.
- Mọi thay đổi đều qua review độc lập. Reviewer xét thiết kế, chức năng (biên, đua luồng), độ phức tạp thừa, test, naming, comment. Duyệt theo "code health": thay đổi làm xấu code thì không duyệt dù nhỏ.
- Ý kiến theo sở thích đánh dấu `Nit:` và không chặn merge. Ý kiến ngoài phạm vi thì mở việc riêng, không để "sau".

## Lỗi và an toàn

- Không nuốt lỗi âm thầm; mỗi lỗi chỉ xử lý một lần (không vừa log vừa ném lại); bắt đúng loại lỗi, thêm ngữ cảnh khi ném lại. Lỗi do dữ liệu ngoài là trường hợp bình thường, không phải ngoại lệ hiếm.
- Không commit bí mật (khoá, token, mật khẩu, cookie); cấu hình nhạy cảm nằm ngoài repo. Danh sách đường dẫn cấm commit ở `project.md`.
- Không ghi dữ liệu nhạy cảm của người dùng vào log.
- Phụ thuộc dịch vụ ngoài: spec ghi rõ dùng fake qua interface mỏng hay cần integration thật.

## Chọn thư viện cho bài toán cụ thể

- Quyết định mở theo từng bài toán; không có danh sách "luôn dùng X cho Y" ngoài những gì project đã chốt.
- Ưu tiên phương án đo được là hiệu quả nhất cho đúng bài toán (code ngắn hơn, ít bề mặt lỗi, ít I/O, dễ test), dựa trên bằng chứng (tài liệu chính thức, benchmark), không dựa thói quen.
- Cân nhắc: cộng đồng lớn và dùng trong production, hiệu năng, giấy phép/chi phí, hợp với stack hiện tại.
- Không suy diễn một quyết định thành rule chung: lựa chọn tốt cho bài toán này có thể không tốt cho bài toán trông giống nó.
- Quyết định cụ thể kèm lý do so sánh ghi trong `*_spec.md` (mục "Công cụ & công nghệ").

## Nguồn

Chọn lọc từ tài liệu công khai, chỉ giữ điều đã đọc trong nguồn:
- Google Engineering Practices (code review: looking-for, small-cls, speed): https://google.github.io/eng-practices/
- Software Engineering at Google, chương 8 (style guides) và 9 (code review): https://abseil.io/resources/swe-book
- Microsoft Code-With Engineering Playbook (code reviews): https://microsoft.github.io/code-with-engineering-playbook/code-reviews/
- Meta, code review time: https://engineering.fb.com/2022/11/16/culture/meta-code-review-time-improving/
- Amazon, automating safe hands-off deployments: https://builder.aws.com/content/3ErTKQOTKc5NIw031UePBPxTQ6I/automating-safe-hands-off-deployments
- Uber Go Style Guide: https://github.com/uber-go/guide/blob/master/style.md
- PEP 8, 257, 484 (peps.python.org). Chưa kiểm chứng: Netflix, Airbnb Python/Ruby, Amazon/Microsoft guide theo ngôn ngữ.

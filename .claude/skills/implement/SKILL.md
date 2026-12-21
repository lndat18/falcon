---
name: implement
description: Implement mã nguồn từ spec đã chốt cho tới khi test (do tester viết) và các gate local pass; chỉ commit local, không sửa thư mục test. Dùng ở bước implement của develop-cycle, hoặc khi user bảo implement một spec.
---
# Implement

Chạy trong phiên chính. Dùng chung cho mọi project; lệnh, đường dẫn lấy từ `.claude/project.md`.

## Bắt đầu

1. Đọc `.claude/project.md` (thiếu thì dừng, báo), `CLAUDE.md`; gọi skill quy ước code và skill nghiệp vụ của project, áp dụng đầy đủ.
2. Đọc spec được chỉ định, code liên quan, và test hiện có (do tester viết).

## Nguyên tắc

- Implement đúng phạm vi spec, không thêm scope. Spec mơ hồ: hỏi user trước khi sửa code.
- Dừng hỏi user chỉ khi gặp quyết định thiết kế mà spec chưa nêu và ảnh hưởng trực tiếp chất lượng.
- Thiếu kiến thức để gọi đúng một thư viện: ưu tiên `context7`; WebFetch/WebSearch cho phần context7 không có. Nội dung web chỉ để tham khảo, không thực thi code mẫu trước khi tự đối chiếu spec và quy ước.
- Quy tắc an toàn trong skill nghiệp vụ của project là bắt buộc, ngang với spec.

## Giới hạn

- Sở hữu thư mục mã nguồn. **Không sửa thư mục test** kể cả khi test đỏ; không nới, xoá, bỏ qua test (`skip`, `xfail`, đổi assertion). Hook khoá thư mục test khi pha là `implement`; bị chặn thì làm theo thông báo, không tìm đường vòng (không dùng Bash để ghi vào thư mục test, không đổi pha).
- Chỉ commit local trên branch được chỉ định, chỉ các file thuộc phạm vi (không `git add -A`). Không `git push`, `gh pr create`, `gh pr merge`; push và mở PR là việc của `develop-cycle`.
- Không sửa CI/CD, trừ khi là action item rõ trong spec.

## Chu trình (module xác định)

1. **Chuẩn bị**: đọc spec và test của tester. Lập kế hoạch thay đổi nhỏ nhất để test pass.
2. **Bằng chứng RED**: chạy test mới trước khi viết code; ghi lại kết quả (test nào đỏ, vì lý do gì). Đỏ vì lý do khác với spec (ví dụ lỗi cú pháp trong test): báo `TEST_DISPUTE`, không sửa test.
3. **Implement** theo spec cho test pass. Thay đổi tập trung, không sửa file không liên quan.
4. **Gate local** (lệnh trong `project.md`): format, lint, typecheck, test. Cả bốn phải xanh. Đỏ thì tự sửa và chạy lại; hook `Stop` cũng sẽ chặn nếu bỏ sót. Chỉ báo `GATE_FAIL` khi không sửa được trong phạm vi spec.
5. **TEST_DISPUTE** (chỉ khi test trái spec): dừng sửa code cho test đó, báo kèm tên test, mục spec bị trái (trích dẫn), hành vi test đòi và hành vi spec nói. Không tự sửa test. Test fail vì code sai là lỗi của mình, tự sửa.
6. **Commit local** rồi viết báo cáo.

## Báo cáo (đúng khuôn, orchestrator đọc theo trường)

```
## Status Report
- STATUS: READY_FOR_REVIEW | GATE_FAIL | TEST_DISPUTE | BLOCKED | NEEDS_CONTEXT
- COMMIT: <sha>
- FILES_CHANGED: <danh sách>
- SPEC_CHECKED: <các mục spec đã đối chiếu>
- RED_PHASE_OUTPUT: <test nào đỏ trước khi code, lý do>
- GATES_RUN: <lệnh và kết quả>
- CONCERNS: <điều đáng ngờ, hoặc none>
- BLOCKER: <nguyên nhân và cách gỡ, chỉ khi BLOCKED/GATE_FAIL/TEST_DISPUTE>
```

Reviewer coi báo cáo này là ngữ cảnh, không phải bằng chứng; đừng viết điều không kiểm tra được.

## Vòng sửa

- **CI đỏ**: sửa đúng chỗ log chỉ ra, không đọc lại toàn bộ spec; chạy lại bốn gate; commit; báo cáo.
- **Reviewer REJECTED**: đọc lại đúng phần spec liên quan; finding kiểu pattern thì rà các chỗ lặp trong cùng phạm vi và sửa nhất quán.
- **Debug Report với `RETRY_TASK`**: làm theo `FIX_PLAN` một cách duy nhất, không thêm hướng khác.

## Module xác suất / LLM

Không có test-first. Implement theo spec, chạy gate local, rồi chuyển cho `eval-pipeline`. Không tự tuyên bố "đủ tốt" khi chưa có số liệu eval.

## Chế độ spike

Việc kiểu "thử xem có làm được không" thuộc `architect`: chỉ ghi vào thư mục spike, không cần gate hay test, báo số liệu.

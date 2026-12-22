---
name: develop-cycle
description: Chạy vòng lặp test-first → implement → CI → review cho một spec cụ thể (phiên chính làm implement; tester và reviewer là subagent độc lập)
argument-hint: <đường dẫn spec.md> <tên branch>
arguments: [spec, branch]
disable-model-invocation: true
---
# Develop cycle (orchestrator)

Chạy trong phiên chính. Dùng chung cho mọi project; lệnh, đường dẫn, ngưỡng lấy từ `.claude/project.md`.

- Tham số: `$spec` = đường dẫn spec, `$branch` = tên branch (đường dẫn có khoảng trắng: bọc ngoặc kép).
- User đã tự tạo branch và commit spec trước khi gọi; không tạo branch, không commit spec.
- Phân vai: **phiên chính** làm `implement` (và architect khi cần); **`tester`** và **`reviewer`** là subagent độc lập (không thấy hội thoại, không thấy lý do của nhau); **`debugger`** là subagent mới mỗi lần gọi.

## Preflight

- Thiếu `$spec`/`$branch`: dừng, yêu cầu gọi lại `/develop-cycle <spec-path> <branch>`.
- Đọc `.claude/project.md` và `CLAUDE.md`. Thiếu `project.md` hoặc mục bắt buộc: dừng, báo.
- Điều kiện, thiếu một thì dừng và báo blocker:
  - spec tồn tại, đã commit, `Trạng thái:` là `Validated` hoặc `Approved`. `Draft`/`Revisit`: dừng, gợi ý `architect`.
  - spec có mục Interface (module xác định) và ghi loại module.
  - branch đã tồn tại và đang checkout; worktree không có thay đổi ngoài phạm vi (không tự đổi branch, không cất hay bỏ thay đổi của user).
  - Hook sẵn sàng: `python3 .claude/hooks/set-phase.py idle` chạy được. Nền tảng CI đăng nhập được (vd. `gh auth status`).
- Ledger: spec, branch, loại module, PR (ban đầu none), `tests_sha`, SHA mới nhất, `fix_rounds`, `debug_rounds`, `dispute_count`, feedback tích lũy, ghi chú học được (Implementation Notes).
  - `fix_rounds` = số comment bắt đầu bằng `[ci-feedback]` + số comment `[design-feedback] REVISE` trên PR: `gh pr view <PR> --json comments --jq '[.comments[].body | select(startswith("[ci-feedback]") or startswith("[design-feedback] REVISE"))] | length'`. Không dùng `--comments`. Chưa có PR: 0. Tính lại sau mỗi lượt; số trong hội thoại lớn hơn thì lấy số lớn hơn. `debug_rounds` và `dispute_count` chỉ giữ trong ledger.
- Mọi lượt subagent chạy tuần tự, foreground (subagent chạy nền có thể kẹt vì xin quyền).

## Quy tắc điều phối

- **Đọc báo cáo theo trường.** Chỉ trường có tên trong khuôn mới được tính (`STATUS`, `VERDICT`, `NEXT_ACTION`...), không suy từ văn xuôi. Thiếu khối hoặc trường mơ hồ: gửi lại đúng một lần, chỉ xin khối đó; vẫn thiếu thì dừng, báo user. Không đoán.
- **Phân quyền sở hữu**: mã nguồn thuộc implement (phiên chính), test thuộc `tester`. Test đỏ ở CI mặc định chuyển về implement (test viết từ spec); chỉ phản bác qua `TEST_DISPUTE`.
- **Pha cho hook** (bắt buộc, vì hook đọc pha này): trước tester → `python3 .claude/hooks/set-phase.py test`; trước implement → `... implement` (khoá thư mục test, bật Stop gate); trước CI/review → `... idle`. Kết thúc, kể cả khi dừng giữa chừng: `... idle`.
- **Bậc thang thử lại** cho mỗi vòng đỏ (CI đỏ hoặc review REJECTED), theo `fix_rounds` sau khi cộng vòng này:
  1. `fix_rounds` 1-2: sửa thường (implement, kèm feedback).
  2. `fix_rounds` 3, hoặc báo cáo `BLOCKED`: gọi `debugger` (agent mới), `debug_rounds` +1. `RETRY_TASK` → implement theo đúng `FIX_PLAN`; `BLOCK_TASK` → dừng, báo user; `STOP_FOR_HUMAN` → dừng, báo user.
  3. Sau `debug_rounds` = giới hạn trong `project.md` (mặc định 2) mà vẫn đỏ: dừng. Task được ghi `Blocked: <ROOT_CAUSE>` trong báo cáo cuối; không lặp tiếp.
  - Debugger không có `debug_rounds` còn lại: không gọi thêm.
- `dispute_count` (tranh chấp test/spec) đạt giới hạn (mặc định 2): dừng, spec yếu, gợi ý `architect`.
- Dừng ngay khi: subagent `BLOCKED`/thiếu quyền, `GATE_FAIL`, không xác minh được trạng thái. Không phỏng đoán, không bỏ gate.
- Quyền: lệnh git/CI do `project.md` quy định người chạy (mục "Người push và mở PR"). Merge LUÔN do user: không `merge`, không `--admin`, không force-push.
- Mỗi lần gọi subagent truyền: spec, branch, và chỉ phần feedback liên quan. Không truyền suy luận của phiên chính.

## Vòng lặp (module xác định)

### 1. Test-first
`set-phase test`. Gọi `tester`: chỉ spec (không đọc code mới). Đọc `Tester Report`: `TESTS_READY` → lưu `tests_sha`, sang bước 2. `BLOCKED` (spec thiếu Interface/mơ hồ) → dừng, gợi ý `architect`.

### 2. Implement
`set-phase implement`. Làm theo skill `implement` với spec, `tests_sha`, feedback tích lũy. Đọc `Status Report` của chính mình:
- `READY_FOR_REVIEW` → bước 2b.
- `GATE_FAIL`/`BLOCKED`/`NEEDS_CONTEXT`: dừng, báo user (NEEDS_CONTEXT: hỏi user một lần rồi tiếp tục).
- `TEST_DISPUTE`: `dispute_count` +1 (đạt giới hạn thì dừng). `set-phase test`, gọi `tester` phân xử rồi `set-phase implement`:
  - `TEST_WRONG` → cập nhật `tests_sha`, quay lại bước 2.
  - `TEST_RIGHT` → quay lại bước 2, kèm mục spec.
  - `SPEC_AMBIGUOUS` → dừng, báo user cân nhắc `architect`.

### 2b. Kiểm tra cơ học
`set-phase idle`, rồi `git diff <tests_sha> HEAD --stat -- <thư mục test>` phải rỗng. Có thay đổi: dừng, báo user (test bị sửa trong lúc implement; hook chỉ phủ Edit/Write, Bash có thể lọt). Đây là chốt chặn không dựa vào việc agent tự giác.

### 2c. Cập nhật tiến độ
Nếu `project.md` có mục "Cập nhật tiến độ": sửa đúng nơi nó chỉ, theo đúng cách nó tả, rồi commit trên branch trước khi push. Làm ở mọi loại module, để thay đổi này đi cùng PR và chỉ có hiệu lực khi user merge. Sau vòng sửa mà phạm vi feature đổi thì cập nhật lại.

### 3. CI
- Nếu `project.md` giao orchestrator: push branch, mở PR nếu chưa có (không force-push, không đẩy nhánh chính), rồi chờ job quyết định (vd. `gh pr checks <PR> --watch`). Người push là user: dừng, báo user push rồi gọi lại.
- Job đỏ: post comment `[ci-feedback] CHECKS_FAIL` kèm phần log liên quan (không dán toàn bộ), `fix_rounds` +1, áp dụng bậc thang thử lại, rồi quay lại bước 2. Job đỏ nào cũng phải được kiểm tra, tìm nguyên nhân gốc và báo user (job, nguyên nhân, cách sửa), kể cả job phụ như `progress` hay `docker`.
- Job không khởi chạy hoặc treo: dừng, báo.

### 4. Review
Gọi `reviewer` với spec, branch, PR, SHA đã qua CI. Không đưa báo cáo của implement trừ khi reviewer hỏi. Đọc `Review Verdict`:
- `REJECTED`: `fix_rounds` +1 (comment `[design-feedback] REVISE` do reviewer post), áp dụng bậc thang thử lại. Phân luồng theo `REMEDIATION`:
  - finding mã nguồn → implement (bước 2);
  - chỉ `test-coverage` → `set-phase test`, `tester` bổ sung (lưu `tests_sha` mới), rồi bước 2 để chạy gate;
  - cả hai → tester trước, implement sau.
  - Mọi lần lặp đều qua CI trước review kế tiếp.
- `APPROVED`: kết thúc vòng lặp, không gọi thêm subagent.
- `BLOCKED`: dừng, nêu nguyên nhân và trạng thái PR/branch.

## Module xác suất / LLM

Bỏ bước 1 và 2b (vẫn làm 2c). Sau implement, chạy skill `eval-pipeline`: không regression trên gold set là điều kiện vào bước 3. Eval đỏ: chuyển số liệu cho implement (tính vào `fix_rounds`, cùng bậc thang thử lại). Số liệu eval phải có trong mô tả PR cho reviewer.

## Trường hợp đặc biệt

- Refactor không đổi hành vi: bỏ bước 1; test hiện có là lưới an toàn; 2b dùng SHA test hiện tại làm mốc, vẫn bắt buộc.
- Fix bug nhỏ: bước 1 chỉ thêm một test tái hiện lỗi (đỏ), bước 2 sửa cho xanh.
- Eval, review hoặc vận hành cho thấy spec sai: không vá code cho đủ; đặt spec về `Revisit` và gợi ý user gọi `architect`.
- Bài học dùng lại (ví dụ cách chạy test, bẫy môi trường) ghi vào Implementation Notes trong ledger và truyền cho vòng sau.

## Kết quả cuối

Luôn `set-phase idle` trước khi báo. Báo ngắn: spec, branch, PR, SHA cuối, `fix_rounds`, `debug_rounds`, `dispute_count`, trạng thái CI, kết luận reviewer.
- `APPROVED`: PR chờ merge thủ công; nêu `nit` để user tự quyết; nhắc `gh pr merge <PR> --squash --delete-branch` do user chạy.
- Dừng vì giới hạn/`BLOCKED`/`STOP_FOR_HUMAN`/`SPEC_AMBIGUOUS`: liệt kê feedback còn lại `file | dòng | loại | mô tả` và `Blocked: <ROOT_CAUSE>` nếu có.

---
name: setup-project
description: Khảo sát một project mới rồi tự điền phần còn thiếu của .claude (project.md, CLAUDE.md, skill nghiệp vụ, skill stack, quyền Bash) để các agent và hook làm việc được ngay. Chỉ hỏi user những gì không suy ra được từ repo.
argument-hint: [tên project, tuỳ chọn]
disable-model-invocation: true
---
# Setup project (làm cho `.claude/` hoàn chỉnh)

Dùng sau khi đã copy lớp chung vào project mới (`.claude/project.md` còn là bản mẫu, chứa `<...>`). Chạy lại được nhiều lần: mỗi lần chỉ điền chỗ còn thiếu hoặc còn là đoán.

## Nguyên tắc

- Khảo sát chỉ-đọc trước, hỏi user sau. Chỉ hỏi điều repo không trả lời được. Không bao giờ hỏi điều đọc được trong repo.
- Mọi giá trị điền phải kèm bằng chứng (file nào, lệnh nào). Không có bằng chứng thì ghi `(chưa xác minh)` hoặc hỏi, không bịa.
- Không bịa quy tắc an toàn và danh sách đường dẫn không-commit: các mục này lấy từ repo hoặc từ user.
- Không đọc nội dung `.env`, khoá, token; chỉ ghi nhận file đó tồn tại. Không in nội dung dữ liệu nhạy cảm.
- Không sửa mã nguồn và test; không commit; không push. Gate đang đỏ thì báo nguyên trạng, không "sửa cho xanh".
- Không ghi đè file đã có (`CLAUDE.md`, skill, `project.md` đã điền): chỉ thêm phần thiếu, hoặc đề xuất diff và hỏi.
- Không thêm quyền rộng. Chỉ đề xuất quyền cho đúng các lệnh gate; không bao giờ tự cho phép push, xoá, hay lệnh có tiền/ngoại vi.

## Bước 1. Khảo sát (không ghi gì)

Ghi lại từng mục kèm nguồn:

| Cần biết | Tìm ở đâu |
| --- | --- |
| Ngôn ngữ, trình quản lý gói | file manifest và lockfile ở gốc (`pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `pom.xml`...) |
| Lệnh format, lint, typecheck, test | script trong manifest, file cấu hình công cụ, `Makefile`, và **CI** (`.github/workflows/*`, `.gitlab-ci.yml`): CI là nguồn đúng nhất vì gate local phải khớp CI |
| Nền tảng CI, tên job quyết định | file workflow; `git remote -v` |
| Thư mục mã nguồn, test | cấu trúc 2 cấp; cấu hình test |
| Mục tiêu, miền nghiệp vụ | `README`, `CLAUDE.md`, `AGENTS.md`, `docs/`, spec có sẵn |
| Ranh giới package, chiều phụ thuộc | README trong package, import thực tế (đọc mẫu, không đọc hết) |
| Thứ không được commit | `.gitignore`, sự tồn tại của `.env*`, thư mục dữ liệu, file cấu hình chứa khoá |
| Lệnh chạy nhanh được (cho Stop gate) | chọn lệnh không cần dịch vụ ngoài và chạy dưới ~1 phút |
| Skill/quy ước đã có | `.claude/skills/`, `.claude/rules/`, `CLAUDE.md` |

Chạy thử từng lệnh gate đã tìm (chỉ lệnh đọc/kiểm tra, vd. check, lint, test nhanh) và ghi kết quả: xanh, đỏ (nguyên nhân có sẵn), hoặc chạy không được. Lệnh nào có tác dụng phụ (migrate, deploy, gọi dịch vụ ngoài) thì không chạy.

## Bước 2. Soạn nháp và hiển thị cho user

Gộp thành một bảng ngắn: mục, giá trị đề xuất, bằng chứng, độ chắc (cao/vừa/đoán). Mục "đoán" là mục sẽ phải hỏi.

## Bước 3. Hỏi những gì còn thiếu (một lượt, tối đa 4 câu)

Chỉ hỏi khi repo không trả lời được:
1. Hành động nào của project là **khó hoàn tác hoặc có hậu quả ngoài** (tiền, xoá dữ liệu, gửi ra ngoài, deploy)? Quy tắc an toàn bắt buộc là gì?
2. Dữ liệu nhạy cảm nào không được ghi log hay gửi cho dịch vụ khác?
3. Module nào là **xác định** (test-first được) và module nào là **xác suất/LLM** (đo bằng gold set)? Có gold set chưa?
4. Mục tiêu hiện tại và điều chưa quyết định (nếu README không nói).

Câu trả lời mơ hồ thì ghi `(chưa xác minh)`, không suy diễn thêm.

## Bước 4. Ghi (theo thứ tự)

1. **`.claude/project.md`**: điền hết, xoá mọi `<...>`. Gate phải khớp CI. Mục "Stop gate": chỉ lệnh nhanh, độc lập dịch vụ ngoài. "Đường dẫn không bao giờ commit": từ `.gitignore`, file `.env*`, thư mục dữ liệu, cộng điều user nêu. Loại module: từ câu trả lời 3. Giữ nguyên mục "Giới hạn" mặc định nếu user không đổi.
2. **`CLAUDE.md`** (nếu chưa có): ngắn (dưới ~200 dòng): mục tiêu, kiến trúc một khối, nguyên tắc bắt buộc (từ câu trả lời 1-2), môi trường và cách chạy, câu hỏi còn mở. Đã có thì chỉ đề xuất mục thiếu.
3. **Skill nghiệp vụ** `.claude/skills/<tên>-domain/SKILL.md`: miền nghiệp vụ, thuật ngữ, ranh giới package, **danh sách quy tắc an toàn đánh số** (reviewer kiểm theo danh sách này), các loại module. Frontmatter có `name` và `description`; `description` không chứa `: `.
4. **Skill stack** `.claude/skills/<tên>-stack/SKILL.md`: đường dẫn, bảng công cụ đã chốt, ví dụ docstring/ranh giới theo project. Nguyên tắc chung nằm ở `coding-convention`, không chép lại.
5. **Phụ lục ngôn ngữ**: nếu `coding-convention/lang/<ngôn ngữ>.md` chưa có, đề xuất tạo bản ngắn (naming, kiểu, xử lý lỗi, tài liệu theo chuẩn chính thức của ngôn ngữ, có nguồn) và hỏi trước khi tạo.
6. **Khai báo trong `project.md`**: tên hai skill ở mục "Skill của project".
7. **Quyền Bash** trong `.claude/settings.json`: liệt kê chính xác các lệnh gate cần cho phép (dạng `Bash(<lệnh> *)`), nói rõ sẽ thêm gì, **chờ user đồng ý** rồi mới ghi.
8. **`.gitignore`** của gốc: thêm đường dẫn không-commit còn thiếu (đã có `.claude/state/` trong `.claude/.gitignore`).

## Bước 5. Tự kiểm

- `project.md`: không còn `<` hay `...`; các mục bắt buộc đủ (Skill của project, Đường dẫn, Gate local, Stop gate, Đường dẫn không bao giờ commit).
- Frontmatter mọi file `.md` mới parse được (không có `: ` trong `description`).
- `python3 .claude/hooks/set-phase.py idle` chạy được; chạy từng lệnh trong "Stop gate" một lần và ghi kết quả.
- Skill mới không nhắc file hay quy tắc của project khác.
- Nhắc user mở phiên mới để hook nạp, rồi gõ `/hooks` kiểm tra.

## Báo cáo cuối (ngắn)

- Đã điền gì, bằng chứng từ đâu.
- Còn `(chưa xác minh)` ở đâu và cần user quyết gì.
- Gate nào đang đỏ sẵn (không phải do setup) và hệ quả với Stop gate.
- Bước tiếp: chọn một việc nhỏ, chạy `architect` rồi `/develop-cycle`; xem luồng kẹt ở đâu rồi chỉnh `project.md`.

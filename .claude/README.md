# .claude: cách tổ chức

Hai lớp. Lớp dùng chung mang sang project khác bằng cách sao chép (hoặc đặt ở `~/.claude/`); lớp riêng chỉ có ở từng project. Cầu nối là `project.md`.

## Vai trò

| Vai | Chạy ở đâu | Vì sao |
| --- | --- | --- |
| architect, implement, develop-cycle (orchestrator) | **Phiên chính** (skill) | Cần trao đổi nhiều lượt với user; không mất ngữ cảnh qua chuyển giao |
| `tester` | Subagent | Độc lập: chỉ thấy spec, chỉ sửa được thư mục test (hook) |
| `reviewer` | Subagent, chỉ-đọc | Độc lập: chưa thấy quá trình viết code, tự đọc diff |
| `debugger` | Subagent, chỉ-đọc, mới mỗi lần gọi | Tìm nguyên nhân gốc khi sửa thường không đủ |

## Các lớp

- **Dùng chung** = đúng các file liệt kê trong `tools/generic.manifest` (agents, skills architect/implement/develop-cycle/eval-pipeline/coding-convention/setup-project, hooks, `tools/`, `project.template.md`, README này).
- **Riêng project** = mọi file còn lại: `project.md`, skill nghiệp vụ, skill quy ước riêng, `settings.json` (quyền và hook của project), `CLAUDE.md` ngoài `.claude/`.

## Hook (`hooks/`, đăng ký trong `settings.json`)

Python chuẩn, không cần `jq`. Mọi thông tin riêng của project đọc từ `project.md`.

| Hook | Khi nào | Làm gì |
| --- | --- | --- |
| `guard-paths.py lock-tests` | PreToolUse Edit/Write | Pha `implement`: cấm sửa thư mục test. Fail closed |
| `guard-paths.py tests-only` | PreToolUse, gắn trong frontmatter `tester` | Tester chỉ sửa được thư mục test. Fail closed |
| `block-secret-commit.py` | PreToolUse `git add`/`git commit` | Chặn file "không bao giờ commit" và khoá/token rõ ràng trong diff |
| `format-after-edit.py` | PostToolUse | Tự format file `.py` vừa sửa (lệnh `auto-format` trong `project.md`) |
| `stop-gate.py` | Stop | Pha `implement` mà gate local đỏ thì không cho dừng (tối đa 3 lần) |
| `set-phase.py` | orchestrator gọi | Ghi pha `idle`/`test`/`implement` vào `.claude/state/phase` (gitignore) |

Giới hạn thật: hook Edit/Write không phủ ghi file qua Bash (`sed -i`, chuyển hướng). Đó là lan can chống nhầm và chống "sửa test cho xanh", không phải rào trước một agent cố tình vượt. Lớp bù: `git diff <tests_sha>` ở develop-cycle (bước 2b) và mục "test integrity" của reviewer.

## Quy tắc giữ lớp dùng chung sạch

- Chỉ nói "gate theo `project.md`", không viết lệnh cụ thể của một công cụ.
- Không nhắc tên package, domain, đường dẫn riêng. Cần thì trỏ tới `project.md` hoặc skill nghiệp vụ.
- Không dùng `skills:` trong frontmatter của agent dùng chung (skill đó phải tồn tại ở mọi project). Tên skill của project nằm trong `project.md`, agent tự gọi.
- Báo cáo của agent đúng khuôn có tên trường (`STATUS`, `VERDICT`, `NEXT_ACTION`...): orchestrator chỉ đọc theo trường.

## Mang sang project khác

```
.claude/tools/share.sh  # tạo thư mục .claude-share ở gốc project (chạy lại bao nhiêu lần cũng được)
cp -r .claude-share/.claude <project-đích>/        # project đích chưa có .claude
.claude/tools/share.sh --into <project-đích>      # project đích đã có .claude: gộp, không ghi đè file riêng
.claude/tools/share.sh check                      # lớp chung còn sạch không
```

`.claude-share/.claude` đã có sẵn hook, quyền `set-phase`, `project.md` (từ mẫu) và `.gitignore` cho `state/`. Sau khi copy, mở Claude Code trong project đích và gõ **`/setup-project`**. Nó khảo sát repo (manifest, CI, cấu trúc, README), chạy thử các lệnh gate, rồi tự điền `project.md`, `CLAUDE.md` (nếu chưa có), skill nghiệp vụ, skill stack và đề xuất quyền Bash. Chỉ hỏi những gì repo không trả lời được: quy tắc an toàn, dữ liệu nhạy cảm, loại module. Mở phiên mới sau đó để hook nạp.

Khi sửa lớp chung: thêm file mới vào `tools/generic.manifest` và chạy `check`. Chạy lại `share.sh --into` để cập nhật project đích (file chung ở đích bị ghi đè; file riêng không bị đụng).

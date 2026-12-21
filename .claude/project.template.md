# Hợp đồng project (bản mẫu)

Sao chép file này thành `.claude/project.md` ở project mới rồi điền. Agent và skill dùng chung (`architect`, `developer`, `tester`, `reviewer`, `develop-cycle`, `eval-pipeline`) đọc file này đầu tiên; thiếu file hoặc thiếu mục bắt buộc thì dừng và báo, không tự đoán.

## Nhận diện

- Tên project: <...>
- Tài liệu gốc cần đọc: `CLAUDE.md` (mục tiêu, quy tắc bắt buộc)

## Skill của project (agent gọi bằng tool Skill trước khi làm)

- Quy ước code: `<tên skill>`        <!-- bắt buộc -->
- Nghiệp vụ và quy tắc an toàn: `<tên skill>`   <!-- bắt buộc; chứa danh sách quy tắc reviewer phải kiểm -->

## Đường dẫn

- Mã nguồn: `<src/...>`
- Test: `<tests/>`
- Spec: <quy ước vị trí, ví dụ `<package>/<tên>_spec.md` cạnh package>
- Thư mục spike (ngoài git): `<...>`
- Gold set (ngoài git nếu chứa dữ liệu thật): `<...>`

## Gate local (developer chạy, phải xanh trước khi bàn giao; khớp với CI)

- format: `<lệnh>`
- lint: `<lệnh>`
- typecheck: `<lệnh>`
- test nhanh (theo file): `<lệnh> <file>`
- test đầy đủ: `<lệnh>`
- auto-format (hook, theo file): `<lệnh với {file}>`   <!-- tuỳ chọn; thiếu thì hook bỏ qua -->

## Stop gate

Hook `Stop` chạy các lệnh này khi pha là `implement` và có thay đổi chưa commit; đỏ thì không cho dừng (tối đa 3 lần chặn). Chỉ lệnh nhanh, không cần dịch vụ ngoài. Mỗi lệnh một dòng, trong backtick.

- `<lệnh>`

## Cập nhật tiến độ

- Nơi ghi: <mục tiến độ trong tài liệu gốc>
- Khi nào và cách ghi: <...>   <!-- tuỳ chọn; thiếu thì bỏ qua bước cập nhật tiến độ -->

## CI

- Nền tảng: <github | khác>
- Tên job quyết định: `<checks>`
- Người push và mở PR: <orchestrator | user>
- Merge: user tự làm (không đổi)

## Loại module và cách kiểm chứng

| Loại | Ví dụ ở project này | Kiểm chứng |
| --- | --- | --- |
| Xác định | <...> | test viết từ spec (`tester`, test-first) |
| Xác suất / LLM | <...> | eval trên gold set (`eval-pipeline`) |

## Giới hạn

- Vòng sửa thường (CI đỏ hoặc review REJECTED) trước khi gọi `debugger`: 2
- Vòng `debugger` tối đa: 2 (sau đó dừng và báo user)
- Tranh chấp test/spec tối đa: 2
- Spike tối đa mỗi spec: 3; mỗi spike tối đa <N> mẫu dữ liệu thật, không in nội dung nhạy cảm ra log

## Đường dẫn không bao giờ commit

- <danh sách glob>

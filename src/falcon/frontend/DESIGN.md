# Chuẩn thiết kế giao diện falcon

Web nội bộ cho nhân viên Baylink đọc email theo lô cả ngày. Hướng: sidebar gọn + thẻ bo tròn, nền kem nhạt, một màu nhấn teal (tham khảo phong cách dashboard vận chuyển hiện đại, không chép thương hiệu/hình minh họa); chi tiết lô vẫn là hai khung kiểu Missive, thao tác nhanh kiểu Linear. CSS nằm trong `templates/base.html`.

## Bố cục khung

`.app` = sidebar trái + `main`. Sidebar (`<nav aria-label="Main">`): logo, Shipments, Search (mở bảng lệnh), Shortcuts (mở bảng phím tắt), cuối là trạng thái sync. Rộng 220px ở trang danh sách; **icon-only 64px** ở trang chi tiết (class `collapsed`, để dành chiều ngang cho hai khung) và ở màn <900px (chữ vẫn có cho trình đọc màn hình). Chỉ liệt kê mục có thật. Trang danh sách: tiêu đề, hàng 4 thẻ KPI, ô lọc + mật độ, bảng trong thẻ trắng. Trang chi tiết: topbar thẻ + hai thẻ (danh sách mail, nội dung) trên nền xám.

Topbar trang chi tiết lô có hai hàng. Hàng 1 là lô: quay lại, mã lô, số email, việc với hộp thư (đã đọc, nền tối), cụm duyệt nhãn và cụm tab chức năng (`Email`, `Pickup`); chức năng mới của lô (Booking, AWB...) thêm thành tab ở đây, nội dung thay chỗ khung đọc. Hàng 2 là công cụ cho email: ô tìm và lọc nhóm. Mỗi topbar chỉ một nút chính (nền accent) cho hành động, còn lại là nút phụ.

Thẻ KPI (chỉ ở trang Shipments) là số thật đếm từ database cho tuần này, kèm số của cả tuần trước (`week_stats`): lô mới, lô hoạt động, email, email chưa có mã. Không có phần trăm tăng giảm, biểu đồ hay số suy đoán: tuần này chưa hết. Hai trang danh sách gom theo tuần (`weekly.py`), tuần cũ thu gọn; xem `weekly_spec.md`.

## Token (`:root` trong `templates/base.html`, dùng `light-dark()` nên tự theo chế độ sáng/tối của hệ điều hành)

| Token | Dùng cho |
| --- | --- |
| `--bg`, `--card`, `--line` | nền trang (xám kem), nền thẻ/bảng/sidebar, đường kẻ |
| `--text`, `--muted` | chữ chính, chữ phụ (≥ 5:1 trên bg/card) |
| `--accent` | màu nhấn duy nhất, xanh teal (`#0f766e` / `#5eead4`): link, nút chính, mục đang chọn, chưa đọc, focus |
| `--on-accent` | chữ/biểu tượng trên nền accent |
| `--select` | nền dòng/mục đang chọn |
| `--mail-gray`, `--mail-blue` | nền khối thông tin / vùng thư |
| `--kpi-1..4`, `--kpi-label` | nền thẻ KPI (pha màu rất nhạt) và chữ phụ trên đó |
| `--c-<nhóm>-bg/-fg` | chip nhóm: shipper, agency, airline, warehouse, trucker, internal, unknown (conflict dùng sắc unknown) |
| `--unread` | **chỉ** cho lỗi/cảnh báo/khẩn (tên cũ, không dùng cho "chưa đọc") |
| `--shadow` | bóng thẻ rất nhẹ (chỉ chế độ sáng; tối dùng viền) |
| `--row-py`, `--row-px`, `--fs-table`, `--mail-py` | mật độ (xem dưới) |

Chip nhóm luôn kèm chữ tên nhóm; chữ/nền đạt ≥ 5.6:1 (sáng) và ≥ 7.9:1 (tối).

## Cỡ chữ, khoảng cách, bán kính

- Chữ nền `14px/1.5` (system-ui, không tải font ngoài). h1 `1.6rem`; tiêu đề topbar `1.2rem`; số KPI `2rem`; tiêu đề cột `.72rem` in hoa, giãn chữ; giờ/nhãn phụ `.8rem`; chip `.7rem`.
- Khoảng cách theo bội `.25rem`: khe `.4–1rem`, lề nội dung `2rem`.
- Bán kính: thẻ/khung `16px` (`--r-card`), nút/ô nhập/khối `10px` (`--r-ctl`), chip/tab/badge/nhóm mật độ `999px`.

## Quy tắc

- Một màu nhấn teal; các sắc nhạt khác chỉ cho thẻ KPI và chip nhóm. Đỏ chỉ cho lỗi/khẩn (đồng bộ lỗi, nhóm `unknown`/`conflict`).
- Không dùng màu một mình để báo trạng thái: kèm chữ, chấm ●, đậm hoặc số (vd. chưa đọc = chấm + chữ đậm + badge số).
- Bảng: số căn phải, chữ căn trái; nội dung dài cắt 1–2 dòng và có `title` đầy đủ; header `sticky`; luôn hiện tổng số dòng (và số dòng sau lọc).
- Email dài ngắt tại `@` và `.` (`<wbr>`), không ngắt giữa chữ trừ khi bắt buộc.
- Tương phản chữ ≥ 4.5:1 ở cả sáng và tối; chữ phụ dùng `--muted`, không nhạt hơn.
- Focus bàn phím: `:focus-visible` viền 2px `--accent` cho link, nút, hàng danh sách. Icon là SVG inline stroke, `aria-hidden`; không emoji mới.
- `prefers-reduced-motion: reduce` tắt mọi transition/animation.

## Mật độ (3 mức)

`html[data-density]` = `compact` | `normal` (mặc định) | `roomy`; lưu `localStorage["falcon.density"]`, áp dụng bằng script trong `<head>` (block `head_extra`) trước khi vẽ. Điều khiển ở trang danh sách lô. Ảnh hưởng padding/cỡ chữ của bảng lô và padding dòng của danh sách email (`a.row`) trên trang chi tiết (trang chi tiết cần chạy cùng đoạn script `head_extra` để đọc giá trị đã lưu).

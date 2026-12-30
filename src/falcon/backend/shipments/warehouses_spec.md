# Spec: bảng kho gần sân bay đi

Trạng thái: Draft

## 1. Mục tiêu, phạm vi

Lưu các kho mà trucker giao hàng tới, để bước book trucker lấy địa chỉ giao. Module xác định.

**Không làm:** nhận ra email ONHAND; chọn hay sửa kho trên web.

## 2. Dữ liệu

Nguồn là `config/warehouses.toml` (ngoài git, mẫu: `config/warehouses.example.toml`); user sửa file rồi chạy
`falcon warehouses import`, bảng `warehouses` (migration 016) được thay toàn bộ. `falcon warehouses list` in bảng.

| Trường | Nghĩa | Bắt buộc |
| --- | --- | --- |
| `airport` | mã sân bay, 3 chữ hoa | có |
| `name` | tên kho | có |
| `emails` | nhân viên hỗ trợ kho, để liên lạc | |
| `street`, `city`, `state`, `zip_code` | địa chỉ giao | có |
| `phone` | điện thoại kho | |
| `onhand_subject` | chữ trong subject của email ONHAND (giấy kho xác nhận hàng đã đến); rỗng là chưa biết | |

(`airport`, `name`) không trùng; một sân bay được có nhiều kho. Một mục sai thì không nạp gì.

## 3. Chọn kho cho shipment (quy tắc user chốt)

1. Lấy email nhóm `agency` (nhãn người duyệt, rồi code, rồi AI `high`), cũ nhất trước.
2. Đọc **thân HTML thô** (gồm thư cũ trích dẫn, vì làm sạch sẽ bỏ mất bảng): tìm ô "Airport of Departure", lấy mã sân
   bay ở ô kế bên. Email đầu tiên có bảng thì dùng; email đầu không có thì xét email agency kế tiếp.
3. Tra mã trong bảng kho. Không đoán: nhiều mã khác nhau thì user chọn; không có bảng hoặc chưa có kho thì báo.

CLI: `falcon pickup destination CODE` (`backend/shipments/destination.py`, không gọi model). Web: mục "Giao tới" trong khung Pickup, sau địa chỉ lấy hàng, tính lúc hiện (không lưu), có cả khi chưa trích xuất pickup.

Đo ngày 2026-12-29 trên 379 shipment: 148 có email agency; email agency đầu tiên có bảng ở 108, một email agency bất kỳ
có ở 126.

# Giá trucker của một lô hàng

Trạng thái: Draft

## 1. Mục tiêu

Xem giá đã hỏi từ nhiều web cạnh nhau trên trang shipment. Module xác định.

Tự hỏi giá: `agent/quoting/quoting_spec.md`. Không làm: book, lịch sử nhiều lần hỏi.

## 2. Dữ liệu

File JSON là một danh sách `SiteQuotes` (`quotes.py`). `falcon quotes import FILE` (`-`: đọc stdin)
ghi vào bảng `shipment_quotes`; mỗi (shipment, web) giữ bản mới nhất. Nạp lại thì thay.

## 3. Web

Mục "Báo giá" trong khung Pickup: gộp giá mọi web, rẻ trước; 10 dòng đầu hiện sẵn, còn lại nằm
trong "Xem thêm". Kèm giờ hỏi, giá trị đã điền và ghi chú của từng web. Không đọc được thì báo,
không làm hỏng phần pickup.

## 4. Gợi ý trucker

Đã có: bảng Báo giá vẫn hiện mọi hãng, hãng trong danh sách có chữ "gợi ý" cạnh tên (khớp cả cụm
từ, không kể hoa thường). Chưa có: tự chọn một mức giá. Chỉ gợi ý trucker có trong `config/truckers.toml` (user sửa file này). Giá của hãng
ngoài danh sách không được gợi ý, kể cả khi rẻ hơn. Áp cho cả gợi ý bằng code lẫn AI: code lọc
theo danh sách trước, AI chỉ chọn trong phần đã lọc. Không hãng nào trong danh sách có giá thì báo
user, không gợi ý hãng khác.

## 5. Ảnh trang kết quả

`DATA_DIR/quote_shots/<mã>/<web>-<n>.png` (`<web>`: tên web viết thường, chỉ chữ số và chữ cái).
Mục "Báo giá" có "Xem màn hình <web>" để đối chiếu; bấm ảnh mở cỡ đầy đủ. Ảnh có thông tin tài
khoản nên chỉ nằm trên máy, không commit.

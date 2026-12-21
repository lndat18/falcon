# Backend: mỗi đầu việc một thư mục

| # | Đầu việc | Thư mục | Trạng thái |
| --- | --- | --- | --- |
| 1 | Lấy email theo mã shipment trong subject, ghi vào DB | `ingestion/` | Đã có |
| 2 | Web hiển thị shipment và email | `../frontend/` | Đã có |
| 3 | AI agent: trích xuất thông tin lô hàng, check giá, book | `../agent/` | Đang xây |

Phần dùng chung:

- `config.py`: đọc `.env`.
- `storage/`: kết nối PostgreSQL, migration, file đính kèm trên đĩa.
- `shipments/`: truy vấn đọc shipment/email; `parties.py` (gán nhóm cho từng email theo From/To/Cc, bảng tra `config/parties.toml`) và `threads.py` (ghép chuỗi reply) dùng chung cho frontend và agent.

## Chiều phụ thuộc

```
ingestion ──ghi──> storage <──đọc── shipments <── frontend
                                        ^
                                      agent
```

- Các đầu việc trao đổi dữ liệu qua database, không gọi thẳng vào ruột của nhau.
- `frontend` đọc qua `shipments`; thứ duy nhất nó ghi là dấu đã đọc, cũng qua `shipments`.
- Bảng mới thì thêm file `storage/migrations/NNN_*.sql`; không sửa migration đã chạy.

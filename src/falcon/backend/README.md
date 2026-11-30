# Backend: mỗi đầu việc một thư mục

| # | Đầu việc | Thư mục | Trạng thái |
| --- | --- | --- | --- |
| 1 | Lấy email theo mã shipment trong subject, ghi vào DB | `ingestion/` | Đã có |
| 2 | Web hiển thị shipment và email | `../frontend/` | Đã có |
| 3 | Gọi API LLM tổng hợp thông tin lô hàng | `extraction/` | Chưa làm |
| 4 | Lưu kết quả tổng hợp để dùng lại | `shipment_info/` | Chưa làm |
| 5 | AI agent check giá | `agent/` | Chưa làm |

Phần dùng chung:

- `config.py`: đọc `.env`.
- `storage/`: kết nối PostgreSQL, migration, file đính kèm trên đĩa.
- `shipments/`: truy vấn đọc shipment/email.

## Chiều phụ thuộc

```
ingestion ──ghi──> storage <──đọc── shipments <── frontend
                                        ^
                                   extraction ──> shipment_info <── agent
```

- Các đầu việc trao đổi dữ liệu qua database, không gọi thẳng vào ruột của nhau.
- `frontend` chỉ đọc, và đọc qua `shipments`.
- Bảng mới thì thêm file `storage/migrations/NNN_*.sql`; không sửa migration đã chạy.

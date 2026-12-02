-- Thời điểm người dùng mở email trên web; NULL = chưa đọc.
ALTER TABLE emails ADD COLUMN read_at timestamptz;

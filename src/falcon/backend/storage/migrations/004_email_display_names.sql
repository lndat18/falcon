-- Tên hiển thị của người gửi/nhận; mảng tên cùng thứ tự với mảng địa chỉ.
ALTER TABLE emails
    ADD COLUMN from_name text NOT NULL DEFAULT '',
    ADD COLUMN to_names text[] NOT NULL DEFAULT '{}',
    ADD COLUMN cc_names text[] NOT NULL DEFAULT '{}';

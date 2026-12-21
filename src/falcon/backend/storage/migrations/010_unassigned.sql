-- Mail chưa có mã shipment (unassigned_spec.md mục 5).
-- Khóa chuỗi reply, cùng quy tắc `_raw_key` của shipments/threads.py; dùng để tự gắn mail rời
-- vào shipment khi cùng chuỗi với mail đã có mã. Tự cập nhật khi backfill header thread.
ALTER TABLE emails ADD COLUMN thread_key text GENERATED ALWAYS AS (
    coalesce(reference_ids[1], nullif(in_reply_to, ''), message_id)
) STORED;
CREATE INDEX emails_thread_key_idx ON emails (thread_key);

-- false = con trỏ cũ chỉ quét mail có `AE-` trong subject nên không được dùng để resume;
-- lượt sync kế tiếp quét lại folder (bỏ qua UID đã có) rồi đặt true.
ALTER TABLE sync_state ADD COLUMN all_mail boolean NOT NULL DEFAULT false;

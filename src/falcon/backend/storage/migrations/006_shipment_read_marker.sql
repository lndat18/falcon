-- Dấu "đã đọc" của web: email mới nhất đã hiển thị khi mở shipment.
ALTER TABLE shipments ADD COLUMN last_read_email_id bigint NOT NULL DEFAULT 0;

-- Mail đã lưu trước khi có tính năng này coi như đã đọc.
UPDATE shipments s SET last_read_email_id = coalesce(
    (SELECT max(se.email_id) FROM shipment_emails se WHERE se.shipment_id = s.id), 0);

CREATE INDEX IF NOT EXISTS email_sources_email_id_idx ON email_sources (email_id);

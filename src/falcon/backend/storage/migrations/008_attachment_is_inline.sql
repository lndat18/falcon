-- Ảnh nhúng đã hiện trong thân mail (HTML có `cid:<content_id>`).
-- Tính sẵn lúc ghi để danh sách shipment không phải quét lại body_html mỗi lần mở trang
-- (trước đây mất ~26s với ~50k ảnh nhúng).
ALTER TABLE attachments ADD COLUMN is_inline boolean NOT NULL DEFAULT false;

-- Danh sách loại ảnh phải khớp INLINE_IMAGE_TYPES trong shipments/models.py.
CREATE FUNCTION attachment_is_inline(html text, cid text, ctype text) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
    SELECT cid <> ''
       AND lower(ctype) IN ('image/png', 'image/jpeg', 'image/gif', 'image/bmp', 'image/webp')
       -- Khớp nguyên cả Content-ID (không khớp tiền tố); thoát mọi ký tự không phải chữ/số.
       AND html ~ ('cid:' || regexp_replace(cid, '([^[:alnum:]])', '\\\1', 'g')
                   || '(?![^"''\s<>)])')
$$;

CREATE FUNCTION attachments_set_is_inline() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.is_inline := attachment_is_inline(
        (SELECT e.body_html FROM emails e WHERE e.id = NEW.email_id),
        NEW.content_id, NEW.content_type);
    RETURN NEW;
END
$$;

CREATE TRIGGER attachments_set_is_inline
    BEFORE INSERT OR UPDATE OF content_id, content_type ON attachments
    FOR EACH ROW EXECUTE FUNCTION attachments_set_is_inline();

-- body_html có thể được bổ sung sau khi attachment đã lưu (sync --full).
CREATE FUNCTION emails_refresh_inline() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE attachments a
       SET is_inline = attachment_is_inline(NEW.body_html, a.content_id, a.content_type)
     WHERE a.email_id = NEW.id AND a.content_id <> '';
    RETURN NULL;
END
$$;

CREATE TRIGGER emails_refresh_inline
    AFTER UPDATE OF body_html ON emails
    FOR EACH ROW WHEN (OLD.body_html IS DISTINCT FROM NEW.body_html)
    EXECUTE FUNCTION emails_refresh_inline();

-- Điền cho dữ liệu đã có.
UPDATE attachments a
   SET is_inline = attachment_is_inline(e.body_html, a.content_id, a.content_type)
  FROM emails e
 WHERE e.id = a.email_id AND a.content_id <> '';

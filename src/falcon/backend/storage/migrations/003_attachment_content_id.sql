-- Content-ID của ảnh nhúng: HTML mail trỏ tới ảnh bằng `cid:<content_id>`.
ALTER TABLE attachments ADD COLUMN content_id text NOT NULL DEFAULT '';

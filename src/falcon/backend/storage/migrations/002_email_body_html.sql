-- HTML gốc của thân thư, để web hiển thị đúng màu và định dạng.
ALTER TABLE emails ADD COLUMN body_html text NOT NULL DEFAULT '';

-- Header ghép thread. NULL = chưa đọc header (email sync trước migration này, chờ backfill);
-- '' / '{}' = đã đọc nhưng thư không có header đó.
ALTER TABLE emails ADD COLUMN in_reply_to text;
ALTER TABLE emails ADD COLUMN reference_ids text[];

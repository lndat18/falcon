-- Kết quả lượt sync gần nhất (một dòng duy nhất) để web biết worker còn chạy hay không.
CREATE TABLE sync_status (
    id int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    last_attempt_at timestamptz NOT NULL,
    last_success_at timestamptz,
    last_error text NOT NULL DEFAULT ''
);

-- Yêu cầu hỏi giá bấm từ web (quoting_spec.md). Xong thì xóa; lỗi thì giữ để web hiện.
CREATE TABLE quote_requests (
    shipment_id  BIGINT PRIMARY KEY REFERENCES shipments (id) ON DELETE CASCADE,
    status       TEXT NOT NULL CHECK (status IN ('pending', 'running', 'failed')),
    request      JSONB NOT NULL,           -- QuoteRequest: giá trị sẽ điền vào form
    error        TEXT NOT NULL DEFAULT '',
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at   TIMESTAMPTZ
);

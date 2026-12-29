-- Yêu cầu trích xuất pickup từ web, service `extract` xử lý (pickup_extraction_spec.md mục 6.1).
CREATE TABLE pickup_requests (
    shipment_id  BIGINT PRIMARY KEY REFERENCES shipments (id) ON DELETE CASCADE,
    status       TEXT NOT NULL CHECK (status IN ('pending', 'running', 'failed')),
    error        TEXT NOT NULL DEFAULT '',
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at   TIMESTAMPTZ
);

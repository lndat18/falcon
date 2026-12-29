-- Thông tin pickup model trích xuất, mỗi shipment một bản (pickup_extraction_spec.md mục 5.1).
CREATE TABLE pickup_extractions (
    shipment_id bigint PRIMARY KEY REFERENCES shipments (id) ON DELETE CASCADE,
    info jsonb NOT NULL,
    model text NOT NULL,
    prompt_version text NOT NULL,
    guide_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Giá trucker đã hỏi cho một lô hàng, mỗi web một bản mới nhất (quotes_spec.md).
CREATE TABLE shipment_quotes (
    shipment_id BIGINT NOT NULL REFERENCES shipments (id) ON DELETE CASCADE,
    site        TEXT NOT NULL,
    quoted_at   TIMESTAMPTZ NOT NULL,
    ship_date   DATE NOT NULL,
    inputs      TEXT NOT NULL,            -- giá trị đã điền vào form
    note        TEXT NOT NULL DEFAULT '', -- điều web này tính khác các web còn lại
    options     JSONB NOT NULL,
    PRIMARY KEY (shipment_id, site)
);

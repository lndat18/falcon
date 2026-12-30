-- Kho gần sân bay đi, nơi trucker giao hàng (warehouses_spec.md). Nạp từ config/warehouses.toml.
CREATE TABLE warehouses (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    airport        TEXT NOT NULL CHECK (airport ~ '^[A-Z]{3}$'),
    name           TEXT NOT NULL,
    emails         TEXT[] NOT NULL DEFAULT '{}',
    street         TEXT NOT NULL,
    city           TEXT NOT NULL,
    state          TEXT NOT NULL,
    zip_code       TEXT NOT NULL,
    phone          TEXT NOT NULL DEFAULT '',
    onhand_subject TEXT NOT NULL DEFAULT '',  -- rỗng: chưa biết
    UNIQUE (airport, name)
);

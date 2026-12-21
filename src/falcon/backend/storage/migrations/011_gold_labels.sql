-- Nhãn nhóm đúng của từng email do người duyệt (classification_eval_spec.md mục 3).
CREATE TABLE email_gold_labels (
    email_id bigint PRIMARY KEY REFERENCES emails (id) ON DELETE CASCADE,
    party text NOT NULL
        CHECK (party IN ('shipper', 'agency', 'airline', 'warehouse', 'trucker', 'internal')),
    labeled_at timestamptz NOT NULL DEFAULT now()
);

-- Shipment giữ riêng để đo model chưa từng thấy; không có dòng = thuộc tập dev.
CREATE TABLE gold_shipments (
    shipment_id bigint PRIMARY KEY REFERENCES shipments (id),
    holdout boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now()
);

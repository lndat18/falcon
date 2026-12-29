-- Trường rút từ khối chữ ký (cleaning_spec.md mục 5). `key` là hash của địa chỉ gửi và khối.
CREATE TABLE email_signatures (
    key text PRIMARY KEY,
    name text,
    company text,
    address text,
    phone text,
    model text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

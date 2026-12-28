-- Nhóm do LLM gán cho email code bỏ trống (ai_groups_spec.md mục 5).
-- `party` là nhóm khi classified, là gợi ý (có thể NULL) khi uncertain, NULL khi error.
CREATE TABLE email_ai_groups (
    email_id bigint PRIMARY KEY REFERENCES emails (id) ON DELETE CASCADE,
    status text NOT NULL CHECK (status IN ('classified', 'uncertain', 'error')),
    party text
        CHECK (party IN ('shipper', 'agency', 'airline', 'warehouse', 'trucker', 'internal')),
    confidence text CHECK (confidence IN ('high', 'medium', 'low')),
    reason text,
    evidence text,
    rules text[] NOT NULL DEFAULT '{}',
    model text NOT NULL,
    prompt_version text NOT NULL,
    rubric_version text,
    attempts integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    -- IS NOT NULL ở confidence: `NULL IN (...)` ra NULL và CHECK coi NULL là đạt.
    CHECK (
        status <> 'classified'
        OR (party IS NOT NULL AND confidence IS NOT NULL AND confidence IN ('high', 'medium'))
    )
);

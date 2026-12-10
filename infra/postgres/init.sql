-- AI Ecosystem Radar - PostgreSQL Schema (L0 -> L4)

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- 1. Monitored Source Registry & Conditional Request State (L0)
CREATE TABLE IF NOT EXISTS sources (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    vendor          TEXT NOT NULL,
    category        TEXT NOT NULL CHECK (category IN ('llm_vendor', 'oss_framework', 'ai_product')),
    tier            INT NOT NULL DEFAULT 2,
    source_type     TEXT NOT NULL,
    url             TEXT NOT NULL,
    etag            TEXT,
    last_modified   TEXT,
    last_status     INT,
    last_fetched_at TIMESTAMPTZ,
    consecutive_failures INT NOT NULL DEFAULT 0,
    headless_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Raw & Normalized Snapshots (L0)
CREATE TABLE IF NOT EXISTS snapshots (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id       TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    content_hash    TEXT NOT NULL,
    simhash         BIGINT NOT NULL,
    raw_bytes_len   INT NOT NULL,
    normalized_md   TEXT NOT NULL,
    structured_json JSONB,                      -- PricingTable JSON or Release metadata
    fetch_mode      TEXT NOT NULL DEFAULT 'http', -- 'http' | 'headless'
    http_status     INT NOT NULL,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_snapshots_source_time ON snapshots(source_id, fetched_at DESC);

-- 3. Deterministic Diff Chunks & L1 Denoise Telemetry (L1)
CREATE TABLE IF NOT EXISTS diff_chunks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id       TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    prev_snapshot_id UUID REFERENCES snapshots(id),
    curr_snapshot_id UUID NOT NULL REFERENCES snapshots(id),
    chunk_type      TEXT NOT NULL CHECK (chunk_type IN ('markdown_block', 'pricing_cell', 'github_release', 'github_pr')),
    section_path    TEXT NOT NULL,
    change_op       TEXT NOT NULL CHECK (change_op IN ('ADDED', 'REMOVED', 'MODIFIED')),
    before_text     TEXT NOT NULL DEFAULT '',
    after_text      TEXT NOT NULL DEFAULT '',
    before_lines    INT4RANGE,
    after_lines     INT4RANGE,
    structured_diff JSONB,                      -- e.g. {"model": "deepseek-chat", "field": "input_price", "old": 0.27, "new": 0.14, "delta_pct": -48.1}
    simhash_dist    INT NOT NULL DEFAULT 64,
    l1_decision     TEXT NOT NULL CHECK (l1_decision IN ('PASSED', 'FILTERED_SIMHASH', 'FILTERED_TYPO', 'FILTERED_BOILERPLATE', 'FILTERED_WHITESPACE')),
    l1_reason       TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_diff_chunks_source_decision ON diff_chunks(source_id, l1_decision, created_at DESC);

-- 4. Canonical Attributed Events (L2 + Tri-Perspective & Workflow)
CREATE TABLE IF NOT EXISTS events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id    TEXT NOT NULL DEFAULT 'default',
    cluster_key     TEXT NOT NULL,
    title           TEXT NOT NULL,
    vendor          TEXT NOT NULL,
    category        TEXT NOT NULL,
    severity        TEXT NOT NULL CHECK (severity IN ('P0', 'P1', 'P2', 'Noise')),
    change_type     TEXT NOT NULL,              -- pricing | deprecation | breaking_change | release | product_feature | noise
    entities        TEXT[] NOT NULL DEFAULT '{}',
    summary         TEXT NOT NULL,
    rd_impact       JSONB NOT NULL,             -- {risk_level, breaking, affected_components, migration_steps, action_window}
    pm_impact       JSONB NOT NULL,             -- {cost_impact, competitive_signal, product_opportunities, recommended_action}
    ops_impact      JSONB NOT NULL DEFAULT '{}', -- {summary, customer_impact, pricing_packaging_hint, comms_draft_angle, urgency}
    temporal_context JSONB NOT NULL DEFAULT '{}', -- Historical trend & previous snapshot delta
    provenance      JSONB NOT NULL DEFAULT '[]',  -- Array of {chunk_id, source_id, url, section, before_excerpt, after_excerpt}
    llm_cost_usd    NUMERIC(10, 6) NOT NULL DEFAULT 0,
    triage_model    TEXT,
    attribution_model TEXT,
    status          TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'IN_PROGRESS', 'ACKNOWLEDGED', 'RESOLVED', 'DISMISSED')),
    assignee        TEXT NOT NULL DEFAULT '',
    assignee_role   TEXT NOT NULL DEFAULT '',
    action_deadline TEXT NOT NULL DEFAULT '',
    resolution_note TEXT NOT NULL DEFAULT '',
    first_seen_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_events_severity_time ON events(workspace_id, severity, first_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_cluster_key ON events(cluster_key);

-- 4b. Persistent Temporal Memory Timeline Points
CREATE TABLE IF NOT EXISTS timeline_points (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id    TEXT NOT NULL DEFAULT 'default',
    vendor          TEXT NOT NULL,
    entity          TEXT NOT NULL,
    event_id        TEXT DEFAULT '',
    event_date      TEXT NOT NULL,
    label           TEXT NOT NULL,
    metric_type     TEXT NOT NULL DEFAULT 'general',
    metric_value    TEXT DEFAULT '',
    origin          TEXT NOT NULL DEFAULT 'live',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_timeline_vendor_entity ON timeline_points(workspace_id, vendor, entity, event_date);

-- 4c. Role-Based Subscription Channels (R&D / PM / Ops)
CREATE TABLE IF NOT EXISTS role_channels (
    id              TEXT PRIMARY KEY,
    workspace_id    TEXT NOT NULL DEFAULT 'default',
    role            TEXT NOT NULL CHECK (role IN ('rd', 'pm', 'ops')),
    name            TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    watched_vendors JSONB NOT NULL DEFAULT '[]',
    watched_entities JSONB NOT NULL DEFAULT '[]',
    change_types    JSONB NOT NULL DEFAULT '[]',
    min_severity    TEXT NOT NULL DEFAULT 'P1' CHECK (min_severity IN ('P0', 'P1', 'P2')),
    webhook_url     TEXT NOT NULL DEFAULT '',
    digest_time     TEXT NOT NULL DEFAULT '09:30',
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4d. Event Collaboration Activities & Audit Stream
CREATE TABLE IF NOT EXISTS event_activities (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id        UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    actor_name      TEXT NOT NULL DEFAULT 'workbench-user',
    actor_role      TEXT NOT NULL DEFAULT 'pm',
    action_type     TEXT NOT NULL DEFAULT 'comment',
    content         TEXT NOT NULL DEFAULT '',
    meta            JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_activities_event ON event_activities(event_id, created_at DESC);

-- 4e. Structured Model Pricing Catalog (Tier-1 Truth)
CREATE TABLE IF NOT EXISTS model_catalog (
    model_id        TEXT PRIMARY KEY,
    vendor          TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    tier_class      TEXT NOT NULL DEFAULT 'flagship',
    input_per_mtok  NUMERIC(12, 6) NOT NULL DEFAULT 0,
    output_per_mtok NUMERIC(12, 6) NOT NULL DEFAULT 0,
    cache_read_per_mtok NUMERIC(12, 6),
    context_window  INT NOT NULL DEFAULT 128000,
    currency        TEXT NOT NULL DEFAULT 'USD',
    status          TEXT NOT NULL DEFAULT 'active',
    deprecation_date TEXT NOT NULL DEFAULT '',
    source_id       TEXT NOT NULL DEFAULT 'seed',
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. Cross-Source Event <-> DiffChunk Join Table (L2)
CREATE TABLE IF NOT EXISTS event_chunks (
    event_id        UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    chunk_id        UUID NOT NULL REFERENCES diff_chunks(id) ON DELETE CASCADE,
    source_id       TEXT NOT NULL REFERENCES sources(id),
    PRIMARY KEY (event_id, chunk_id)
);

-- 6. Tiered Alert Deliveries (L3)
CREATE TABLE IF NOT EXISTS deliveries (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id        UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    channel         TEXT NOT NULL CHECK (channel IN ('feishu', 'email', 'daily_digest', 'archive')),
    status          TEXT NOT NULL CHECK (status IN ('PENDING', 'SENT', 'FAILED')),
    response_body   TEXT,
    sent_at         TIMESTAMPTZ
);

-- 7. User Feedback Flywheel (L3 -> L4)
CREATE TABLE IF NOT EXISTS feedback (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id        UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    vote            TEXT NOT NULL CHECK (vote IN ('up', 'down')),
    reason_tag      TEXT,                       -- accurate | noise_formatting | severity_too_high | duplicate | attribution_wrong
    comment         TEXT DEFAULT '',
    reviewer        TEXT DEFAULT 'anonymous',
    exported_to_eval BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_feedback_event ON feedback(event_id, created_at DESC);

-- 8. Offline Golden Evaluation Runs (L4)
CREATE TABLE IF NOT EXISTS eval_runs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_tag             TEXT NOT NULL,
    dataset_size        INT NOT NULL,
    l1_denoise_rate     NUMERIC(6, 4) NOT NULL,
    precision_score     NUMERIC(6, 4) NOT NULL,
    recall_score        NUMERIC(6, 4) NOT NULL,
    f1_score            NUMERIC(6, 4) NOT NULL,
    severity_accuracy   NUMERIC(6, 4) NOT NULL,
    cluster_dedup_rate  NUMERIC(6, 4) NOT NULL,
    avg_cost_per_signal NUMERIC(10, 6) NOT NULL,
    details_json        JSONB NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

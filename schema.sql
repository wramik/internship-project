CREATE TABLE IF NOT EXISTS companies (
    id SERIAL PRIMARY KEY,
    company_name TEXT NOT NULL UNIQUE,
    language TEXT,
    country TEXT,
    postcode TEXT,
    city TEXT,
    street TEXT,
    house_no TEXT,
    web TEXT,

    status INTEGER,
    impressum_url TEXT,
    legal_name TEXT,
    postal_address TEXT,
    handelsregister TEXT,
    vat_number TEXT,
    phone TEXT,
    email TEXT,
    responsible_person TEXT,
    raw_json JSONB,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- Task 6: shareable video links
ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS link_token TEXT UNIQUE;

ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS video_opened INTEGER NOT NULL DEFAULT 0;

-- Task 7: resumable per-company pipeline state and run summaries.
CREATE TABLE IF NOT EXISTS pipeline_state (
    id          SERIAL PRIMARY KEY,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    stage       TEXT NOT NULL CHECK (stage IN ('enrich', 'record', 'link')),
    status      TEXT NOT NULL CHECK (status IN
                ('pending', 'running', 'done', 'skipped', 'failed')),
    started_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    error       TEXT,
    detail      JSONB,
    UNIQUE (company_id, stage)
);

CREATE INDEX IF NOT EXISTS idx_pipeline_state_status
    ON pipeline_state(status);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id          SERIAL PRIMARY KEY,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    status      TEXT CHECK (status IN ('running', 'completed', 'aborted')),
    total       INTEGER,
    summary     JSONB
);

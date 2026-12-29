CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS app_user (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    username text UNIQUE NOT NULL,
    password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('user','maintainer','admin')),
    active boolean NOT NULL DEFAULT true
);
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS recovery_digest text;
CREATE TABLE IF NOT EXISTS login_session (
    token_hash text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES app_user ON DELETE CASCADE,
    expires_at timestamptz NOT NULL DEFAULT now() + interval '12 hours'
);
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'app_user'::regclass AND conname = 'app_user_role_check'
          AND pg_get_constraintdef(oid) NOT LIKE '%maintainer%'
    ) THEN
        ALTER TABLE app_user DROP CONSTRAINT app_user_role_check;
        ALTER TABLE app_user ADD CONSTRAINT app_user_role_check CHECK (role IN ('user','maintainer','admin'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS kb_source (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_type text NOT NULL,
    origin_uri text,
    content_hash text UNIQUE,
    filename text,
    original_bytes bytea,
    parse_status text NOT NULL DEFAULT 'pending',
    parse_error text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS kb_document (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES kb_source ON DELETE CASCADE,
    external_doc_id text UNIQUE,
    title text NOT NULL,
    authority_level text,
    category text,
    standard_no text,
    version_label text,
    replaces_id uuid REFERENCES kb_document ON DELETE SET NULL,
    scope_text text,
    effective_date date,
    publish_date date,
    status text NOT NULL DEFAULT '页面未明示',
    source_format text NOT NULL,
    file_uri text,
    extra jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS kb_chunk (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES kb_document ON DELETE CASCADE,
    external_entry_id text UNIQUE,
    clause_no text,
    heading_path text,
    content text NOT NULL,
    page_no integer,
    anchor text,
    position text NOT NULL,
    seq integer NOT NULL,
    keywords tsvector NOT NULL,
    embedding vector(512) NOT NULL
);
CREATE INDEX IF NOT EXISTS kb_document_source_idx ON kb_document(source_id);
CREATE INDEX IF NOT EXISTS kb_chunk_document_idx ON kb_chunk(document_id);
CREATE INDEX IF NOT EXISTS kb_chunk_keywords_idx ON kb_chunk USING gin(keywords);
ALTER TABLE kb_chunk ADD COLUMN IF NOT EXISTS review_reason text;
ALTER TABLE kb_chunk ADD COLUMN IF NOT EXISTS reviewed_at timestamptz;
ALTER TABLE kb_chunk ADD COLUMN IF NOT EXISTS reviewed_by text;
ALTER TABLE kb_document ADD COLUMN IF NOT EXISTS withdrawn_date date;
UPDATE kb_chunk SET review_reason='表格单元格无法可靠分离，需对照原表核对。'
WHERE review_reason IS NULL AND reviewed_at IS NULL
  AND content ~* '(?:[≥≤]|[<>]=)[[:space:]]*[0-9]+(?:\.[0-9]+)?(?:\.[0-9]+\.[0-9]+|GB[[:space:]]*[0-9])';

CREATE TABLE IF NOT EXISTS chat_session (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chat_message (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES chat_session ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('user', 'assistant')),
    content text NOT NULL,
    citations jsonb NOT NULL DEFAULT '[]'
);
ALTER TABLE chat_session ADD COLUMN IF NOT EXISTS user_id uuid REFERENCES app_user;


ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS category text NOT NULL DEFAULT '未分类';
ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS description text NOT NULL DEFAULT '';
ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS publication text NOT NULL DEFAULT 'published' CHECK (publication IN ('draft','published','disabled'));
ALTER TABLE kb_source ALTER COLUMN publication SET DEFAULT 'draft';
ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS archived_at timestamptz;
ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS collection_key text;
ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS collection_name text;
ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS collection_revision integer;
ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS collection_batch_id text;
CREATE INDEX IF NOT EXISTS kb_collection_latest_idx ON kb_source(collection_key, created_at DESC)
    WHERE collection_key IS NOT NULL;

ALTER TABLE kb_source ADD COLUMN IF NOT EXISTS replaces_id uuid REFERENCES kb_source ON DELETE RESTRICT;
CREATE UNIQUE INDEX IF NOT EXISTS kb_source_single_replacement ON kb_source(replaces_id) WHERE replaces_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    username text NOT NULL,
    action text NOT NULL,
    target text NOT NULL,
    status_code integer NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_log_time_idx ON audit_log(created_at DESC);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS upload_request_id text;
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS upload_detail text;
CREATE INDEX IF NOT EXISTS audit_log_upload_idx ON audit_log(id DESC) WHERE upload_request_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS qa_model_prompt (
    id integer PRIMARY KEY CHECK (id = 1),
    content text NOT NULL,
    version integer NOT NULL
);

ALTER TABLE chat_session ADD COLUMN IF NOT EXISTS updated_at timestamptz;
UPDATE chat_session SET updated_at=created_at WHERE updated_at IS NULL;
ALTER TABLE chat_session ALTER COLUMN updated_at SET DEFAULT now();
ALTER TABLE chat_session ADD COLUMN IF NOT EXISTS context_state jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE chat_message ADD COLUMN IF NOT EXISTS fallback_eligible boolean NOT NULL DEFAULT false;
ALTER TABLE chat_message ADD COLUMN IF NOT EXISTS web_fallback jsonb;

CREATE TABLE IF NOT EXISTS kb_gap_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    normalized_key text UNIQUE NOT NULL,
    sample_question text NOT NULL,
    standard_no text,
    product_topic text,
    hit_count integer NOT NULL DEFAULT 1 CHECK (hit_count >= 1),
    web_fallback_used boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'ignored')),
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS kb_gap_log_status_hits_idx
    ON kb_gap_log(status, hit_count DESC, last_seen_at DESC);

-- Retain the known malformed keyword-only sample for audit, outside the open backlog.
UPDATE kb_gap_log SET status='ignored'
WHERE status='open' AND standard_no IS NULL AND product_topic IS NULL
  AND trim(regexp_replace(sample_question, '[[:space:]]+', ' ', 'g'))='脱氢乙酸 保质期 过期';

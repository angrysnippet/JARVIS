-- Personal Jarvis memory schema (Part 3.3 of the spec)

-- Facts: discrete pieces of knowledge about Aditya or his work
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    category TEXT NOT NULL,  -- 'preference', 'fact', 'framework', 'contact', 'project'
    confidence REAL DEFAULT 1.0,
    source TEXT NOT NULL,    -- 'user_taught', 'extracted', 'imported'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_referenced TIMESTAMP,
    reference_count INTEGER DEFAULT 0,
    embedding_id TEXT,       -- vector store key (Phase 2)
    superseded_by INTEGER,   -- FK to facts.id (if updated)
    archived INTEGER DEFAULT 0,  -- 1 = moved to cold storage by consolidation
    metadata JSON
);

CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category);
CREATE INDEX IF NOT EXISTS idx_facts_embedding ON facts(embedding_id);

-- Projects: ongoing work threads
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL,    -- 'active', 'paused', 'archived'
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_active_at TIMESTAMP,
    description TEXT,
    related_playbooks JSON,
    metadata JSON
);

-- Conversations: full session logs
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT UNIQUE NOT NULL,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    ended_at TIMESTAMP,
    mode TEXT NOT NULL,      -- 'pure', 'personal'
    summary TEXT,
    turn_count INTEGER DEFAULT 0,
    raw_transcript JSON,
    extracted_facts JSON,
    related_project_id INTEGER REFERENCES projects(id)
);

-- Corrections: when Aditya says "no, do it this way"
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT REFERENCES conversations(session_id),
    original_action TEXT NOT NULL,
    correction TEXT NOT NULL,
    applied_to TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status TEXT DEFAULT 'pending'  -- 'pending', 'applied', 'rejected'
);

-- Playbook execution history (for refinement)
CREATE TABLE IF NOT EXISTS playbook_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playbook_name TEXT NOT NULL,
    session_id TEXT REFERENCES conversations(session_id),
    started_at TIMESTAMP,
    ended_at TIMESTAMP,
    success BOOLEAN,
    inputs JSON,
    outputs JSON,
    error TEXT,
    duration_seconds REAL
);

-- Memory conflicts: a new fact is semantically close to an existing one but
-- not a duplicate (possible contradiction). Flagged for the user, never
-- auto-overwritten (Part 5.3).
CREATE TABLE IF NOT EXISTS memory_conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    new_content TEXT NOT NULL,
    new_category TEXT,
    existing_fact_id INTEGER REFERENCES facts(id),
    similarity REAL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status TEXT DEFAULT 'pending'  -- 'pending', 'resolved', 'dismissed'
);

-- Audit log for all tool executions (also mirrored to data/audit.log)
CREATE TABLE IF NOT EXISTS tool_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT REFERENCES conversations(session_id),
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    tool_name TEXT NOT NULL,
    arguments JSON,
    result_summary TEXT,
    success BOOLEAN,
    duration_ms INTEGER
);

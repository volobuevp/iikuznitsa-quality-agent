"""SQLite schema for the runtime store (conversations, tickets, FAQ, usage).

The regulations index is read-only and rebuilt atomically; this database is
the opposite — it accumulates demo state and must survive restarts. FTS over
the FAQ is external content over ``faq`` with triggers, same pattern as the
regulations index.
"""

from __future__ import annotations

SCHEMA_VERSION = 4

DDL = """
PRAGMA user_version = 4;

CREATE TABLE conversations (
    id          TEXT PRIMARY KEY,
    started_at  TEXT NOT NULL,
    user_label  TEXT NOT NULL DEFAULT 'demo',
    status      TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'expert')),
    content         TEXT NOT NULL,
    meta_json       TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX messages_by_conversation ON messages(conversation_id, id);

CREATE TABLE tickets (
    id              TEXT PRIMARY KEY,
    number          TEXT NOT NULL UNIQUE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    question        TEXT NOT NULL,
    reason          TEXT NOT NULL DEFAULT '',
    department      TEXT NOT NULL DEFAULT '',
    reason_code     TEXT NOT NULL DEFAULT '' CHECK (reason_code IN (
                        '', 'missing_regulation', 'conflicting_regulation',
                        'training_need', 'retrieval_error')),
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'closed')),
    created_at      TEXT NOT NULL,
    answered_at     TEXT
);

CREATE TABLE mailbox (
    id              TEXT PRIMARY KEY,
    ticket_id       TEXT REFERENCES tickets(id),
    direction       TEXT NOT NULL CHECK (direction IN ('out', 'in')),
    from_addr       TEXT NOT NULL,
    to_addr         TEXT NOT NULL,
    cc_addr         TEXT NOT NULL DEFAULT '',
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    delivery_status TEXT NOT NULL DEFAULT 'simulated'
                    CHECK (delivery_status IN ('simulated', 'sent', 'failed')),
    created_at      TEXT NOT NULL
);

CREATE TABLE faq (
    id            TEXT PRIMARY KEY,
    question      TEXT NOT NULL,
    question_norm TEXT NOT NULL,
    answer        TEXT NOT NULL,
    document_id   TEXT NOT NULL DEFAULT '',
    section       TEXT NOT NULL DEFAULT '',
    page          INTEGER,
    source        TEXT NOT NULL DEFAULT 'expert',
    namespace     TEXT NOT NULL DEFAULT 'global',
    relation      TEXT NOT NULL DEFAULT 'supplement' CHECK (relation IN ('supplement', 'conflict')),
    author        TEXT NOT NULL DEFAULT 'quality',
    ticket_id     TEXT REFERENCES tickets(id),
    usage_count   INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_used_at  TEXT
);

CREATE UNIQUE INDEX faq_question_ns ON faq(question_norm, namespace);
CREATE INDEX faq_by_namespace ON faq(namespace);

CREATE VIRTUAL TABLE faq_fts USING fts5(
    question_norm,
    answer,
    content = 'faq',
    content_rowid = 'rowid',
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TRIGGER faq_ai AFTER INSERT ON faq BEGIN
    INSERT INTO faq_fts(rowid, question_norm, answer)
    VALUES (new.rowid, new.question_norm, new.answer);
END;

CREATE TRIGGER faq_ad AFTER DELETE ON faq BEGIN
    INSERT INTO faq_fts(faq_fts, rowid, question_norm, answer)
    VALUES ('delete', old.rowid, old.question_norm, old.answer);
END;

CREATE TRIGGER faq_au AFTER UPDATE ON faq BEGIN
    INSERT INTO faq_fts(faq_fts, rowid, question_norm, answer)
    VALUES ('delete', old.rowid, old.question_norm, old.answer);
    INSERT INTO faq_fts(rowid, question_norm, answer)
    VALUES (new.rowid, new.question_norm, new.answer);
END;

CREATE TABLE usage_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id   TEXT,
    kind              TEXT NOT NULL CHECK (kind IN ('llm', 'faq')),
    model             TEXT NOT NULL DEFAULT '',
    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms        INTEGER,
    cost_rub          REAL,
    created_at        TEXT NOT NULL
);
"""

# Incremental migrations: version -> SQL that upgrades that version to +1.
MIGRATIONS: dict[int, str] = {
    1: """
    ALTER TABLE faq ADD COLUMN relation TEXT NOT NULL DEFAULT 'supplement'
        CHECK (relation IN ('supplement', 'conflict'));
    ALTER TABLE faq ADD COLUMN author TEXT NOT NULL DEFAULT 'quality';
    """,
    2: """
    ALTER TABLE tickets ADD COLUMN department TEXT NOT NULL DEFAULT '';
    ALTER TABLE tickets ADD COLUMN reason_code TEXT NOT NULL DEFAULT ''
        CHECK (reason_code IN ('', 'missing_regulation', 'conflicting_regulation',
                               'training_need', 'retrieval_error'));
    """,
    3: """
    ALTER TABLE faq ADD COLUMN namespace TEXT NOT NULL DEFAULT 'global';
    DROP INDEX IF EXISTS faq_question_norm;
    CREATE UNIQUE INDEX faq_question_ns ON faq(question_norm, namespace);
    CREATE INDEX faq_by_namespace ON faq(namespace);
    """,
}

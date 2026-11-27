"""SQLite schema for the regulations index.

The FTS5 table is *external content* over ``chunks``: full text lives only in
``chunks``, and triggers keep the index in sync, so the database stays a
single source of truth and can be rebuilt atomically at any time.
"""

from __future__ import annotations

SCHEMA_VERSION = 2

DDL = """
PRAGMA user_version = 2;

CREATE TABLE index_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE documents (
    document_id   TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    directorate   TEXT NOT NULL DEFAULT '',
    stage         TEXT NOT NULL DEFAULT '',
    source_path   TEXT NOT NULL DEFAULT '',
    source_sha256 TEXT NOT NULL,
    chunk_count   INTEGER NOT NULL,
    imported_at   TEXT NOT NULL
);

CREATE TABLE chunks (
    id             TEXT PRIMARY KEY,
    document_id    TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    section        TEXT NOT NULL DEFAULT '',
    section_title  TEXT NOT NULL DEFAULT '',
    section_title_norm TEXT NOT NULL DEFAULT '',
    text           TEXT NOT NULL,
    text_norm      TEXT NOT NULL,
    page_start     INTEGER NOT NULL,
    page_end       INTEGER NOT NULL,
    ordinal        INTEGER NOT NULL,
    source_sha256  TEXT NOT NULL,
    conflict_group TEXT
);

CREATE INDEX chunks_by_document ON chunks(document_id, ordinal);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text_norm,
    section_title_norm,
    content = 'chunks',
    content_rowid = 'rowid',
    tokenize = 'unicode61 remove_diacritics 2',
    prefix = '2 3 4'
);

CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text_norm, section_title_norm)
    VALUES (new.rowid, new.text_norm, new.section_title_norm);
END;

CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text_norm, section_title_norm)
    VALUES ('delete', old.rowid, old.text_norm, old.section_title_norm);
END;

CREATE TRIGGER chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text_norm, section_title_norm)
    VALUES ('delete', old.rowid, old.text_norm, old.section_title_norm);
    INSERT INTO chunks_fts(rowid, text_norm, section_title_norm)
    VALUES (new.rowid, new.text_norm, new.section_title_norm);
END;
"""

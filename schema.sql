CREATE TABLE insights (
    id          TEXT PRIMARY KEY,
    content     TEXT NOT NULL,
    category    TEXT DEFAULT 'general',
    importance  INTEGER DEFAULT 3,
    tags        TEXT DEFAULT '[]',
    entities    TEXT DEFAULT '[]',
    source      TEXT DEFAULT 'user',
    access_count INTEGER DEFAULT 0,
    stored_at   TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    deleted_at  TEXT
, last_accessed_at TEXT, embedding BLOB, effective_importance REAL DEFAULT 0.5);
CREATE TABLE edges (
    source_id   TEXT NOT NULL,
    target_id   TEXT NOT NULL,
    edge_type   TEXT NOT NULL CHECK(edge_type IN ('temporal','semantic','causal','entity','supersedes')),
    weight      REAL DEFAULT 1.0,
    metadata    TEXT DEFAULT '{}',
    created_at  TEXT NOT NULL,
    PRIMARY KEY (source_id, target_id, edge_type),
    FOREIGN KEY (source_id) REFERENCES insights(id) ON DELETE CASCADE,
    FOREIGN KEY (target_id) REFERENCES insights(id) ON DELETE CASCADE
);
CREATE INDEX idx_insights_category ON insights(category);
CREATE INDEX idx_insights_deleted ON insights(deleted_at);
CREATE INDEX idx_insights_active_created ON insights(deleted_at, created_at DESC) WHERE deleted_at IS NULL;
CREATE INDEX idx_insights_active_source_created ON insights(source, created_at) WHERE deleted_at IS NULL;
CREATE INDEX idx_insights_active_ranked ON insights(deleted_at, importance DESC, created_at DESC) WHERE deleted_at IS NULL;
CREATE INDEX idx_edges_type ON edges(edge_type);
CREATE INDEX idx_edges_source_type ON edges(source_id, edge_type);
CREATE INDEX idx_edges_target_type ON edges(target_id, edge_type);
CREATE TABLE oplog (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    operation   TEXT NOT NULL,
    insight_id  TEXT,
    detail      TEXT DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_oplog_created ON oplog(created_at);
CREATE TRIGGER set_insight_stored_at
		AFTER INSERT ON insights
		WHEN NEW.stored_at IS NULL OR NEW.stored_at = ''
		BEGIN
			UPDATE insights
			SET stored_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
			WHERE id = NEW.id;
		END;
CREATE INDEX idx_insights_stored ON insights(stored_at);
CREATE INDEX idx_insights_effective_imp ON insights(effective_importance);
CREATE INDEX idx_prune_candidates ON insights(deleted_at, importance, access_count, effective_importance);
CREATE INDEX idx_prune_age_candidates ON insights(deleted_at, importance, access_count, stored_at, effective_importance);
CREATE INDEX idx_edges_source_cover ON edges(source_id, target_id, edge_type, weight);
CREATE INDEX idx_edges_target_cover ON edges(target_id, source_id, edge_type, weight);
CREATE INDEX idx_edges_supersedes ON edges(target_id, source_id) WHERE edge_type = 'supersedes';

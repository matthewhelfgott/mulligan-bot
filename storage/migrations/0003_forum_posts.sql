-- Sets can share a thread, so thread_id is no longer UNIQUE. SQLite can only drop that by
-- rebuilding the table. A draft's thread_id is the forum post chosen for it.
CREATE TABLE sets_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'posting', 'paused', 'voting', 'closing', 'closed', 'dead')),
    deck_name TEXT NOT NULL,
    opponent TEXT NOT NULL,
    deck_text TEXT NOT NULL,             -- as pasted
    board_text TEXT NOT NULL DEFAULT '', -- ins and outs or a postboard list, as pasted
    channel_id INTEGER NOT NULL,         -- a text channel or a forum
    thread_name TEXT,                    -- NULL: the default name
    pre_total INTEGER NOT NULL DEFAULT 8,
    pre_six INTEGER NOT NULL DEFAULT 0,
    pre_five INTEGER NOT NULL DEFAULT 0,
    post_total INTEGER NOT NULL DEFAULT 0,
    post_six INTEGER NOT NULL DEFAULT 0,
    post_five INTEGER NOT NULL DEFAULT 0,
    turns TEXT NOT NULL DEFAULT 'split',
    vote_hours INTEGER NOT NULL DEFAULT 72,
    thread_id INTEGER,
    ends_at INTEGER,
    closed_at INTEGER,                   -- when voting ended. No votes after it
    tag_id INTEGER                       -- for a new post in a forum that requires a tag
);
INSERT INTO sets_new SELECT
    id, guild_id, owner_id, created_at, status, deck_name, opponent, deck_text, board_text,
    channel_id, thread_name, pre_total, pre_six, pre_five, post_total, post_six, post_five,
    turns, vote_hours, thread_id, ends_at, closed_at, NULL FROM sets;
-- Numbers of deleted drafts must not be used again: old buttons still carry them.
DELETE FROM sqlite_sequence WHERE name = 'sets_new';
INSERT INTO sqlite_sequence (name, seq) SELECT 'sets_new', seq FROM sqlite_sequence
    WHERE name = 'sets';
DROP TABLE sets;
ALTER TABLE sets_new RENAME TO sets;
CREATE INDEX sets_by_status ON sets (status, ends_at);
CREATE INDEX sets_by_thread ON sets (thread_id);

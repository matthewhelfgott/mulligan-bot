-- One set: a deck, a matchup and its thread. It starts as a draft, behind the setup panel.
CREATE TABLE sets (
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
    channel_id INTEGER NOT NULL,
    thread_name TEXT,                    -- NULL: the default name
    pre_total INTEGER NOT NULL DEFAULT 8,
    pre_six INTEGER NOT NULL DEFAULT 0,
    pre_five INTEGER NOT NULL DEFAULT 0,
    post_total INTEGER NOT NULL DEFAULT 0,
    post_six INTEGER NOT NULL DEFAULT 0,
    post_five INTEGER NOT NULL DEFAULT 0,
    turns TEXT NOT NULL DEFAULT 'split',
    vote_hours INTEGER NOT NULL DEFAULT 72,
    thread_id INTEGER UNIQUE,
    ends_at INTEGER,
    closed_at INTEGER                    -- when voting ended. No votes after it
);
CREATE INDEX sets_by_status ON sets (status, ends_at);

CREATE TABLE batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id INTEGER NOT NULL REFERENCES sets (id) ON DELETE CASCADE,
    board TEXT NOT NULL,
    seed INTEGER NOT NULL,
    asked_by INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE hands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id INTEGER NOT NULL REFERENCES sets (id) ON DELETE CASCADE,
    batch_id INTEGER NOT NULL REFERENCES batches (id) ON DELETE CASCADE,
    board TEXT NOT NULL,
    number INTEGER NOT NULL,
    size INTEGER NOT NULL,
    on_play INTEGER NOT NULL,
    cards TEXT NOT NULL, -- JSON list of seven names
    UNIQUE (set_id, board, number)
);

-- Everything the bot will post in the thread, in order. Written before anything is sent.
CREATE TABLE posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id INTEGER NOT NULL REFERENCES sets (id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    hand_id INTEGER REFERENCES hands (id) ON DELETE CASCADE,
    message_id INTEGER -- NULL until sent
);
CREATE INDEX posts_by_set ON posts (set_id);

CREATE TABLE votes (
    hand_id INTEGER NOT NULL REFERENCES hands (id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,   -- the voter's name in the server when they voted
    keep INTEGER NOT NULL,
    voted_at INTEGER NOT NULL,
    PRIMARY KEY (hand_id, user_id)
) WITHOUT ROWID;

-- Whether a card is a land, from Scryfall. NULL: Scryfall doesn't know the name.
CREATE TABLE cards (
    key TEXT PRIMARY KEY,
    land INTEGER,
    checked_at INTEGER NOT NULL
) WITHOUT ROWID;

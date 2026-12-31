-- Messages of deleted sets, still to be removed from Discord. Nothing else is kept about them.
CREATE TABLE removals (
    message_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL
);
CREATE INDEX removals_by_thread ON removals (thread_id);

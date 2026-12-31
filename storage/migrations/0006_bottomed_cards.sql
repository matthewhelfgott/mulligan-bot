-- The cards a Keep vote puts on the bottom: a JSON list of names. Empty for a Mulligan, for a
-- 7-card hand, and for votes from before the bot asked.
ALTER TABLE votes ADD COLUMN bottom TEXT NOT NULL DEFAULT '[]';

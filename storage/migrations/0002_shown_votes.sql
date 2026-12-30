-- Whether a hand shows who voted what, for everyone in the thread.
ALTER TABLE hands ADD COLUMN shown INTEGER NOT NULL DEFAULT 0;

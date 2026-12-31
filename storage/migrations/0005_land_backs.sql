-- Whether a spell can be played as a land instead, with its back face. NULL: not asked yet.
ALTER TABLE cards ADD COLUMN land_back INTEGER;

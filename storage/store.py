"""Reading and writing sets, hands, votes and card types."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, fields

from engine.deal import Board, Hand, HandCounts, Turns
from engine.tally import Votes
from storage.db import transaction

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MulliganSet:
    id: int
    guild_id: int
    owner_id: int
    created_at: int
    status: str
    deck_name: str
    opponent: str
    deck_text: str
    board_text: str
    channel_id: int
    thread_name: str | None
    pre_total: int
    pre_six: int
    pre_five: int
    post_total: int
    post_six: int
    post_five: int
    turns: str
    vote_hours: int
    thread_id: int | None
    ends_at: int | None
    closed_at: int | None
    tag_id: int | None

    @property
    def pre(self) -> HandCounts:
        return HandCounts(self.pre_total, self.pre_six, self.pre_five)

    @property
    def post(self) -> HandCounts:
        return HandCounts(self.post_total, self.post_six, self.post_five)

    @property
    def turn_choice(self) -> Turns:
        return Turns(self.turns)


_EDITABLE = {f.name for f in fields(MulliganSet)} - {"id", "guild_id", "owner_id", "created_at"}


@dataclass(frozen=True)
class UsedSet:
    set: MulliganSet
    used_at: int  # when its newest hands were dealt
    starter: str | None  # the name of who started it, if they voted in it


@dataclass(frozen=True)
class Post:
    id: int
    kind: str  # intro, pre_list, post_list, hand, closing, summary, pre_results, post_results
    # or bottomed_1, bottomed_2 and so on
    hand_id: int | None
    hand: Hand | None


@dataclass(frozen=True)
class HandVotes:
    id: int
    hand: Hand
    votes: Votes
    message_id: int | None


@dataclass(frozen=True)
class Ballot:
    hand_id: int
    user_id: int
    name: str
    keep: bool
    voted_at: int
    bottom: tuple[str, ...] = ()  # the cards to bottom, sorted by name


class Store:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        # Whether deleted text may still be in the database's files, such as after a crash.
        self._uncleared = True

    @contextmanager
    def _deleting(self) -> Iterator[sqlite3.Connection]:
        """A transaction that also clears what it deleted from the database's files. Otherwise it
        can still be read there: in SQLite's log, and in bits left behind when rows were moved."""
        before = self.conn.total_changes
        with transaction(self.conn) as conn:
            yield conn
        self._uncleared |= self.conn.total_changes != before
        if not self._uncleared:
            return
        try:
            self.conn.execute("VACUUM")
            busy = self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        except sqlite3.Error as exc:  # the rows are deleted all the same
            busy = exc
        self._uncleared = bool(busy)
        if busy:  # such as during a backup. Old sets are deleted hourly, which tries again
            log.warning("Deleted data is still in the database's files for now: %r", busy)

    # ------------------------------------------------------------------ sets

    def new_draft(
        self,
        *,
        guild_id: int,
        owner_id: int,
        channel_id: int,
        thread_id: int | None = None,
        deck_name: str,
        opponent: str,
        deck_text: str,
        now: int,
    ) -> int:
        with transaction(self.conn):
            row = self.conn.execute(
                "INSERT INTO sets (guild_id, owner_id, channel_id, thread_id, deck_name, opponent, "
                "deck_text, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, owner_id, channel_id, thread_id, deck_name, opponent, deck_text, now),
            )
        return row.lastrowid

    def get(self, set_id: int) -> MulliganSet | None:
        row = self.conn.execute("SELECT * FROM sets WHERE id = ?", (set_id,)).fetchone()
        return MulliganSet(**dict(row)) if row else None

    def update(self, set_id: int, **values: object) -> None:
        if not values.keys() <= _EDITABLE:
            raise ValueError(f"Not columns to edit: {values.keys() - _EDITABLE}")
        names = ", ".join(f"{name} = ?" for name in values)
        with transaction(self.conn):
            self.conn.execute(f"UPDATE sets SET {names} WHERE id = ?", (*values.values(), set_id))

    def edit_draft(self, set_id: int, **values: object) -> bool:
        """Change a set only while it is still a draft."""
        if not values.keys() <= _EDITABLE:
            raise ValueError(f"Not columns to edit: {values.keys() - _EDITABLE}")
        names = ", ".join(f"{name} = ?" for name in values)
        with transaction(self.conn):
            done = self.conn.execute(
                f"UPDATE sets SET {names} WHERE id = ? AND status = 'draft'",
                (*values.values(), set_id),
            )
        return done.rowcount == 1

    def change_status(self, set_id: int, old: str, new: str) -> bool:
        """False if the set was no longer in the old status, so a second press does nothing."""
        with transaction(self.conn):
            done = self.conn.execute(
                "UPDATE sets SET status = ? WHERE id = ? AND status = ?", (new, set_id, old)
            )
        return done.rowcount == 1

    def delete_draft(self, set_id: int) -> bool:
        with self._deleting():
            done = self.conn.execute(
                "DELETE FROM sets WHERE id = ? AND status = 'draft'", (set_id,)
            )
        return done.rowcount == 1

    def delete_old_drafts(self, before: int) -> int:
        with self._deleting():
            done = self.conn.execute(
                "DELETE FROM sets WHERE status = 'draft' AND created_at < ?", (before,)
            )
        return done.rowcount

    def delete_set(self, set_id: int) -> bool:
        """Delete a set and all that belongs to it, and plan the removal of its messages. False if
        it is gone already, or is being posted."""
        with self._deleting() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO removals (message_id, guild_id, thread_id) "
                "SELECT p.message_id, s.guild_id, s.thread_id FROM posts p "
                "JOIN sets s ON s.id = p.set_id WHERE s.id = ? AND p.message_id IS NOT NULL "
                "AND s.status IN ('paused', 'voting', 'closed')",
                (set_id,),
            )
            done = conn.execute(
                "DELETE FROM sets WHERE id = ? AND status IN ('paused', 'voting', 'closed')",
                (set_id,),
            )
        return done.rowcount == 1

    def forget_set(self, set_id: int) -> None:
        """Delete a set whose thread is gone."""
        with self._deleting():
            self.conn.execute("DELETE FROM sets WHERE id = ?", (set_id,))

    def forget_thread(self, thread_id: int) -> int:
        """Delete the sets of a thread that is gone. A draft can still go elsewhere."""
        with self._deleting():
            done = self.conn.execute(
                "DELETE FROM sets WHERE thread_id = ? AND status != 'draft'", (thread_id,)
            )
        return done.rowcount

    def forget_channel(self, channel_id: int) -> int:
        """Delete the sets of a channel or forum that is gone, and its threads with it."""
        with self._deleting():
            done = self.conn.execute(
                "DELETE FROM sets WHERE channel_id = ? AND status != 'draft'", (channel_id,)
            )
        return done.rowcount

    def forget_guild(self, guild_id: int) -> int:
        """Delete everything from one server."""
        with self._deleting() as conn:
            conn.execute("DELETE FROM removals WHERE guild_id = ?", (guild_id,))
            done = conn.execute("DELETE FROM sets WHERE guild_id = ?", (guild_id,))
        return done.rowcount

    def delete_old_sets(self, before: int) -> int:
        """Delete sets whose voting ended before then. One that never got that far counts from when
        its newest hands were dealt, also if it is still trying to post. `dead`: older
        versions kept sets whose thread was gone."""
        with self._deleting():
            done = self.conn.execute(
                "DELETE FROM sets WHERE status = 'dead' OR (status NOT IN ('draft', 'voting') "
                "AND COALESCE(closed_at, (SELECT MAX(b.created_at) FROM batches b "
                "WHERE b.set_id = sets.id)) < ?)",
                (before,),
            )
        return done.rowcount

    def with_status(self, status: str) -> list[int]:
        rows = self.conn.execute("SELECT id FROM sets WHERE status = ? ORDER BY id", (status,))
        return [row["id"] for row in rows]

    def thread_is_known(self, thread_id: int) -> bool:
        row = self.conn.execute("SELECT 1 FROM sets WHERE thread_id = ?", (thread_id,))
        return row.fetchone() is not None

    def thread_names(self, channel_id: int) -> set[str]:
        """The names given to threads in a channel or forum, also if they are still to be made."""
        rows = self.conn.execute(
            "SELECT thread_name FROM sets WHERE channel_id = ? AND status != 'draft' "
            "AND thread_name IS NOT NULL",
            (channel_id,),
        )
        return {row["thread_name"] for row in rows}

    def in_thread(self, thread_id: int) -> list[MulliganSet]:
        """The sets posted in a thread, newest first."""
        rows = self.conn.execute(
            "SELECT * FROM sets WHERE thread_id = ? AND status != 'draft' ORDER BY id DESC",
            (thread_id,),
        )
        return [MulliganSet(**dict(row)) for row in rows]

    def used_sets(self, guild_id: int, since: int, set_id: int | None = None) -> list[UsedSet]:
        """A server's sets with hands dealt since then, the newest hands first. Or only one."""
        rows = self.conn.execute(
            "SELECT s.*, MAX(b.created_at) AS used_at, (SELECT v.name FROM votes v JOIN hands h "
            "ON h.id = v.hand_id WHERE h.set_id = s.id AND v.user_id = s.owner_id "
            "ORDER BY v.voted_at DESC LIMIT 1) AS starter "
            "FROM sets s JOIN batches b ON b.set_id = s.id "
            "WHERE s.guild_id = ? AND s.id = COALESCE(?, s.id) "
            "AND s.status NOT IN ('draft', 'dead') "
            "GROUP BY s.id HAVING used_at >= ? ORDER BY used_at DESC, s.id DESC",
            (guild_id, set_id, since),
        )
        found = []
        for row in map(dict, rows):
            used_at, starter = row.pop("used_at"), row.pop("starter")
            found.append(UsedSet(MulliganSet(**row), used_at, starter))
        return found

    def messages_in(self, thread_id: int) -> set[int]:
        """Every saved message in a thread, whichever set it belongs to, or belonged to if it is
        still to be removed."""
        rows = self.conn.execute(
            "SELECT p.message_id FROM posts p JOIN sets s ON s.id = p.set_id "
            "WHERE s.thread_id = ? AND p.message_id IS NOT NULL "
            "UNION SELECT message_id FROM removals WHERE thread_id = ?",
            (thread_id, thread_id),
        )
        return {row["message_id"] for row in rows}

    def hand_counts(self, set_id: int) -> dict[Board, HandCounts]:
        """How many hands there are of each board, over every batch."""
        rows = self.conn.execute(
            "SELECT board, COUNT(*) AS total, SUM(size = 6) AS six, SUM(size = 5) AS five "
            "FROM hands WHERE set_id = ? GROUP BY board ORDER BY board DESC",
            (set_id,),
        )
        return {Board(r["board"]): HandCounts(r["total"], r["six"], r["five"]) for r in rows}

    # ----------------------------------------------------------------- posts

    def start(
        self,
        set_id: int,
        batches: Sequence[tuple[Board, int, Sequence[Hand]]],
        *,
        asked_by: int,
        now: int,
        ends_at: int,
    ) -> bool:
        """Turn a draft into a set to post, with everything planned. False if it isn't a draft."""
        with transaction(self.conn) as conn:
            done = conn.execute(
                "UPDATE sets SET status = 'posting', ends_at = ? WHERE id = ? AND status = 'draft'",
                (ends_at, set_id),
            )
            if done.rowcount != 1:
                return False
            self._plan(set_id, "intro")
            for board, seed, hands in batches:
                if not hands:
                    continue
                self._add_batch(set_id, board, seed, hands, asked_by, now, with_list=True)
            self._plan(set_id, "closing")
        return True

    def add_hands(
        self,
        set_id: int,
        board: Board,
        seed: int,
        hands: Sequence[Hand],
        *,
        already: int,
        asked_by: int,
        now: int,
    ) -> bool:
        """Plan more hands and open the set again. False if it isn't open or closed, or if it no
        longer has `already` hands, because someone else added some first."""
        with transaction(self.conn) as conn:
            counts = self.hand_counts(set_id)
            if sum(c.total for c in counts.values()) != already:
                return False
            done = conn.execute(
                "UPDATE sets SET status = 'posting', closed_at = NULL "
                "WHERE id = ? AND status IN ('voting', 'closed')",
                (set_id,),
            )
            if done.rowcount != 1:
                return False
            new_board = board not in counts
            self._add_batch(set_id, board, seed, hands, asked_by, now, with_list=new_board)
            self._plan(set_id, "closing")
        return True

    def _add_batch(
        self,
        set_id: int,
        board: Board,
        seed: int,
        hands: Sequence[Hand],
        asked_by: int,
        now: int,
        *,
        with_list: bool,
    ) -> None:
        batch = self.conn.execute(
            "INSERT INTO batches (set_id, board, seed, asked_by, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (set_id, board.value, seed, asked_by, now),
        ).lastrowid
        if with_list:
            self._plan(set_id, f"{board.value}_list")
        for hand in hands:
            hand_id = self.conn.execute(
                "INSERT INTO hands (set_id, batch_id, board, number, size, on_play, cards) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    set_id,
                    batch,
                    board.value,
                    hand.number,
                    hand.size,
                    hand.on_play,
                    json.dumps(hand.cards),
                ),
            ).lastrowid
            self._plan(set_id, "hand", hand_id)

    def end_voting(self, set_id: int, now: int, bottomed_pages: int = 0) -> bool:
        """Stop the votes and plan the summary, with this many messages about bottomed cards.
        False if the set isn't being voted on."""
        with transaction(self.conn) as conn:
            done = conn.execute(
                "UPDATE sets SET status = 'closing', closed_at = ? "
                "WHERE id = ? AND status = 'voting'",
                (now, set_id),
            )
            if done.rowcount != 1:
                return False
            self._plan(set_id, "summary")
            boards = conn.execute(
                "SELECT DISTINCT board FROM hands WHERE set_id = ? ORDER BY board DESC", (set_id,)
            ).fetchall()
            for row in boards:
                self._plan(set_id, f"{row['board']}_results")
            for page in range(1, bottomed_pages + 1):
                self._plan(set_id, f"bottomed_{page}")
        return True

    def next_end(self) -> int | None:
        return self.conn.execute(
            "SELECT MIN(ends_at) FROM sets WHERE status = 'voting'"
        ).fetchone()[0]

    def ended(self, now: int) -> list[int]:
        rows = self.conn.execute(
            "SELECT id FROM sets WHERE status = 'voting' AND ends_at <= ? ORDER BY ends_at", (now,)
        )
        return [row["id"] for row in rows]

    def _plan(self, set_id: int, kind: str, hand_id: int | None = None) -> None:
        self.conn.execute(
            "INSERT INTO posts (set_id, kind, hand_id) VALUES (?, ?, ?)", (set_id, kind, hand_id)
        )

    def unsent(self, set_id: int) -> list[Post]:
        rows = self.conn.execute(
            "SELECT p.id AS post_id, p.kind, p.hand_id, h.* FROM posts p "
            "LEFT JOIN hands h ON h.id = p.hand_id "
            "WHERE p.set_id = ? AND p.message_id IS NULL ORDER BY p.id",
            (set_id,),
        )
        return [
            Post(r["post_id"], r["kind"], r["hand_id"], _hand(r) if r["hand_id"] else None)
            for r in rows
        ]

    def last_message(self, set_id: int, kind: str | None = None) -> int | None:
        """The newest message sent for a set, of one kind or any."""
        return self.conn.execute(
            "SELECT MAX(message_id) FROM posts WHERE set_id = ? AND (? IS NULL OR kind = ?)",
            (set_id, kind, kind),
        ).fetchone()[0]

    def sent(self, post_id: int, message_id: int) -> None:
        with transaction(self.conn):
            self.conn.execute("UPDATE posts SET message_id = ? WHERE id = ?", (message_id, post_id))

    # -------------------------------------------------------------- removals

    def guilds_to_clear(self) -> list[int]:
        rows = self.conn.execute("SELECT DISTINCT guild_id FROM removals")
        return [row["guild_id"] for row in rows]

    def threads_to_clear(self) -> list[int]:
        rows = self.conn.execute("SELECT DISTINCT thread_id FROM removals ORDER BY thread_id")
        return [row["thread_id"] for row in rows]

    def messages_to_remove(self, thread_id: int) -> list[int]:
        rows = self.conn.execute(
            "SELECT message_id FROM removals WHERE thread_id = ? ORDER BY message_id", (thread_id,)
        )
        return [row["message_id"] for row in rows]

    def removed(self, message_id: int) -> None:
        with transaction(self.conn):
            self.conn.execute("DELETE FROM removals WHERE message_id = ?", (message_id,))

    # ----------------------------------------------------------------- votes

    def set_of_hand(self, hand_id: int) -> MulliganSet | None:
        row = self.conn.execute(
            "SELECT s.* FROM sets s JOIN hands h ON h.set_id = s.id WHERE h.id = ?", (hand_id,)
        ).fetchone()
        return MulliganSet(**dict(row)) if row else None

    def hand(self, hand_id: int) -> Hand | None:
        row = self.conn.execute("SELECT * FROM hands WHERE id = ?", (hand_id,)).fetchone()
        return _hand(row) if row else None

    def ballot(self, hand_id: int, user_id: int) -> Ballot | None:
        """This person's vote on a hand."""
        row = self.conn.execute(
            "SELECT * FROM votes WHERE hand_id = ? AND user_id = ?", (hand_id, user_id)
        ).fetchone()
        return _ballot(row) if row else None

    def vote(
        self,
        hand_id: int,
        user_id: int,
        name: str,
        keep: bool,
        now: int,
        bottom: Iterable[str] = (),
    ) -> Ballot | None:
        """Save a vote. Returns this person's vote before it, or None if it is their first."""
        with transaction(self.conn):
            before = self.ballot(hand_id, user_id)
            self.conn.execute(
                "INSERT INTO votes (hand_id, user_id, name, keep, voted_at, bottom) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT DO UPDATE SET name = excluded.name, keep = excluded.keep, "
                "voted_at = excluded.voted_at, bottom = excluded.bottom",
                (hand_id, user_id, name, keep, now, json.dumps(sorted(bottom))),
            )
        return before

    def show_votes(self, hand_id: int, shown: bool) -> None:
        with transaction(self.conn):
            self.conn.execute("UPDATE hands SET shown = ? WHERE id = ?", (shown, hand_id))

    def votes_shown(self, hand_id: int) -> bool:
        row = self.conn.execute("SELECT shown FROM hands WHERE id = ?", (hand_id,)).fetchone()
        return bool(row and row["shown"])  # the set may just have been deleted

    def results(self, set_id: int) -> list[HandVotes]:
        rows = self.conn.execute(
            "SELECT h.*, p.message_id, "
            "COALESCE(SUM(v.keep = 1), 0) AS keeps, COALESCE(SUM(v.keep = 0), 0) AS mulls "
            "FROM hands h LEFT JOIN votes v ON v.hand_id = h.id "
            "LEFT JOIN posts p ON p.hand_id = h.id "
            "WHERE h.set_id = ? GROUP BY h.id ORDER BY h.board DESC, h.number",
            (set_id,),
        )
        return [
            HandVotes(r["id"], _hand(r), Votes(r["keeps"], r["mulls"]), r["message_id"])
            for r in rows
        ]

    def ballots(self, set_id: int) -> list[Ballot]:
        rows = self.conn.execute(
            "SELECT v.* FROM votes v JOIN hands h ON h.id = v.hand_id WHERE h.set_id = ?",
            (set_id,),
        )
        return [_ballot(r) for r in rows]

    # ----------------------------------------------------------------- cards

    def lands(self, keys: Iterable[str]) -> dict[str, bool | None]:
        """What is known about these cards. None: Scryfall doesn't know the name."""
        return {key: row["land"] for key, row in self.card_rows(keys).items()}

    def card_rows(self, keys: Iterable[str]) -> dict[str, dict]:
        """By key: `land` and `land_back` (each True, False or None), `image` (a link,
        empty if there is none, or None) and `checked_at`."""
        wanted = list(dict.fromkeys(keys))
        found = {}
        for i in range(0, len(wanted), 500):
            part = wanted[i : i + 500]
            marks = ", ".join("?" * len(part))
            for row in self.conn.execute(f"SELECT * FROM cards WHERE key IN ({marks})", part):
                land, back = (None if row[c] is None else bool(row[c]) for c in _FACES)
                found[row["key"]] = {
                    "land": land,
                    "land_back": back,
                    "image": row["image"],
                    "checked_at": row["checked_at"],
                }
        return found

    def save_cards(self, cards: dict[str, tuple[bool, bool, str] | None], now: int) -> None:
        """Whether each card is a land, whether its back is one, and a link to its picture. None:
        not found, which takes nothing away that was known."""
        with transaction(self.conn):
            self.conn.executemany(
                "INSERT INTO cards (key, land, land_back, image, checked_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT DO UPDATE SET land = COALESCE(excluded.land, land), "
                "land_back = COALESCE(excluded.land_back, land_back), "
                "image = COALESCE(NULLIF(excluded.image, ''), image, ''), "
                "checked_at = excluded.checked_at",
                [(key, *(faces or (None, None, "")), now) for key, faces in cards.items()],
            )


_FACES = ("land", "land_back")


def _ballot(row: sqlite3.Row) -> Ballot:
    return Ballot(
        row["hand_id"],
        row["user_id"],
        row["name"],
        bool(row["keep"]),
        row["voted_at"],
        tuple(json.loads(row["bottom"])),
    )


def _hand(row: sqlite3.Row) -> Hand:
    return Hand(
        Board(row["board"]),
        row["number"],
        row["size"],
        bool(row["on_play"]),
        tuple(json.loads(row["cards"])),
    )

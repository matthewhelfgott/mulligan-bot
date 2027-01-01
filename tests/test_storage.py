import pytest

from storage import db
from storage.store import Ballot, Store


def test_an_older_database_is_upgraded_with_its_data(tmp_path):
    old = tmp_path / "migrations"
    old.mkdir()
    first = db.MIGRATIONS_DIR / "0001_initial.sql"
    (old / first.name).write_text(first.read_text(encoding="utf-8"), encoding="utf-8")
    conn = db.connect(tmp_path / "t.db")
    assert db.migrate(conn, old) == 1
    conn.execute(
        "INSERT INTO sets (guild_id, owner_id, created_at, deck_name, opponent, deck_text, "
        "channel_id) VALUES (1, 1, 1, 'A', 'B', '', 1)"
    )
    conn.execute("INSERT INTO batches VALUES (1, 1, 'pre', 1, 1, 1)")
    conn.execute("INSERT INTO hands VALUES (1, 1, 1, 'pre', 1, 7, 1, '[]')")
    conn.execute("INSERT INTO posts VALUES (1, 1, 'hand', 1, 77)")
    conn.execute("INSERT INTO votes VALUES (1, 5, 'Ann', 1, 1)")
    conn.execute("UPDATE sets SET thread_id = 9, status = 'voting'")
    conn.execute(
        "INSERT INTO sets (guild_id, owner_id, created_at, deck_name, opponent, deck_text, "
        "channel_id) VALUES (1, 1, 1, 'Deleted draft', 'B', '', 1)"
    )
    conn.execute("DELETE FROM sets WHERE id = 2")
    assert db.migrate(conn) == 7
    store = Store(conn)
    assert [s.deck_name for s in store.in_thread(9)] == ["A"] and store.messages_in(9) == {77}
    assert store.ballots(1) == [Ballot(1, 5, "Ann", True, 1, ())]
    new = store.new_draft(
        guild_id=1,
        owner_id=1,
        channel_id=1,
        thread_id=9,
        deck_name="C",
        opponent="D",
        deck_text="",
        now=1,
    )
    assert new == 3  # old buttons still carry the deleted draft's number
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.execute("DELETE FROM sets WHERE id = 1")  # the links between tables still work
    assert conn.execute("SELECT COUNT(*) FROM votes").fetchone()[0] == 0


def test_shown_votes_start_hidden():
    conn = db.connect(":memory:")
    db.migrate(conn)
    conn.execute(
        "INSERT INTO sets (guild_id, owner_id, created_at, deck_name, opponent, deck_text, "
        "channel_id) VALUES (1, 1, 1, 'A', 'B', '', 1)"
    )
    conn.execute("INSERT INTO batches VALUES (1, 1, 'pre', 1, 1, 1)")
    conn.execute(
        "INSERT INTO hands (id, set_id, batch_id, board, number, size, on_play, cards) "
        "VALUES (1, 1, 1, 'pre', 1, 7, 1, '[]')"
    )
    store = Store(conn)
    store.vote(1, 5, "Ann", True, 1)
    assert store.votes_shown(1) is False and store.results(1)[0].votes.keep == 1


def test_an_upgrade_that_would_break_links_is_undone(tmp_path):
    conn = db.connect(":memory:")
    db.migrate(conn)
    before = db.current_version(conn)
    (tmp_path / "0099_bad.sql").write_text(
        "INSERT INTO votes VALUES (77, 1, 'Ann', 1, 1, '[]');", encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="refer to nothing"):
        db.migrate(conn, tmp_path)
    assert db.current_version(conn) == before
    assert conn.execute("SELECT COUNT(*) FROM votes").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1

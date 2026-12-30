from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from storage import backup, db
from storage.backup import KEEP, back_up

NOW = datetime(2026, 12, 30, 5)


def test_a_backup_has_everything_while_the_bot_is_running(tmp_path):
    live = db.connect(tmp_path / "live.db")
    db.migrate(live)
    live.execute(
        "INSERT INTO sets (guild_id, owner_id, created_at, deck_name, opponent, deck_text, "
        "channel_id) VALUES (1, 1, 1, 'A', 'B', '', 1)"
    )
    saved = back_up(tmp_path / "live.db", tmp_path / "backups", NOW)
    live.close()
    assert [p.name for p in (tmp_path / "backups").iterdir()] == ["mulligan-20261230-050000.db"]
    copy = db.connect(saved)
    assert copy.execute("SELECT deck_name FROM sets").fetchone()[0] == "A"
    assert db.current_version(copy) == 3
    copy.close()


def test_only_the_newest_backups_stay(tmp_path):
    db.connect(tmp_path / "live.db").close()
    folder = tmp_path / "backups"
    for day in range(KEEP + 3):
        newest = back_up(tmp_path / "live.db", folder, NOW + timedelta(days=day))
    names = sorted(p.name for p in folder.iterdir())
    assert len(names) == KEEP and names[-1] == newest.name
    assert names[0] == "mulligan-20270102-050000.db"


def test_a_missing_database_is_an_error_and_not_an_empty_backup(tmp_path):
    with pytest.raises(FileNotFoundError):
        back_up(tmp_path / "none.db", tmp_path / "backups", NOW)
    assert not (tmp_path / "backups").exists()


def test_failed_backups_do_not_pile_up(tmp_path):
    db.connect(tmp_path / "live.db").close()
    folder = tmp_path / "backups"
    folder.mkdir()
    for name in ("mulligan-1.partial", "mulligan-1.partial-journal", "other.partial"):
        (folder / name).write_text("half")
    saved = back_up(tmp_path / "live.db", folder, NOW)
    assert {p.name for p in folder.iterdir()} == {saved.name, "other.partial"}


def test_a_full_disk_is_left_alone(tmp_path, monkeypatch):
    db.connect(tmp_path / "live.db").close()
    folder = tmp_path / "backups"
    kept = back_up(tmp_path / "live.db", folder, NOW)
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda _: SimpleNamespace(free=1000))
    with pytest.raises(RuntimeError, match="Too little space"):
        back_up(tmp_path / "live.db", folder, NOW + timedelta(days=1))
    assert list(folder.iterdir()) == [kept]

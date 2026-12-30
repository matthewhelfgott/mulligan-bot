"""Copy the database while the bot runs: python -m storage.backup FOLDER"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

from bot.config import Config

KEEP = 14
SPARE_BYTES = 50_000_000  # left free, because other programs can share the disk


def back_up(db_path: Path, folder: Path, now: datetime) -> Path:
    """A checked copy named by time. Only the newest `KEEP` stay."""
    if not db_path.is_file():
        raise FileNotFoundError(f"No database at {db_path}")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"mulligan-{now:%Y%m%d-%H%M%S}.db"
    for unfinished in folder.glob("mulligan-*.partial*"):  # with what SQLite puts beside it
        unfinished.unlink()
    if shutil.disk_usage(folder).free < db_path.stat().st_size + SPARE_BYTES:
        raise RuntimeError(f"Too little space for a backup in {folder}")
    partial = target.with_suffix(".partial")
    with closing(sqlite3.connect(db_path)) as source, closing(sqlite3.connect(partial)) as copy:
        source.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")  # one file, with nothing beside it
        if (found := copy.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
            raise RuntimeError(f"The copy is damaged: {found}")
    partial.replace(target)
    for old in sorted(folder.glob("mulligan-*.db"))[:-KEEP]:
        old.unlink()
    return target


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m storage.backup FOLDER")
    print("Saved", back_up(Config.load().db_path, Path(sys.argv[1]), datetime.now()))

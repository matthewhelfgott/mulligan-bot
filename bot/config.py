"""Settings, from the environment or a `.env` file."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False)
    dev_guild_id: int | None = None
    db_path: Path = Path("data/mulligan.db")

    @classmethod
    def load(cls, env_file: Path = Path(".env")) -> Config:
        values = read_env(env_file) | {k: v for k, v in os.environ.items() if v}
        token = values.get("DISCORD_TOKEN", "")
        if not token:
            raise ValueError(f"DISCORD_TOKEN is empty. Set it in {env_file.absolute()}")
        guild = values.get("DEV_GUILD_ID", "")
        if guild and not guild.isdecimal():
            raise ValueError("DEV_GUILD_ID must be a server's ID, a long number, or empty")
        return cls(token, int(guild) if guild else None, Path(values.get("DB_PATH") or cls.db_path))


def read_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, equals, value = line.strip().partition("=")
        if equals and not key.startswith("#"):
            values[key.strip()] = value.strip().strip("\"'")
    return values

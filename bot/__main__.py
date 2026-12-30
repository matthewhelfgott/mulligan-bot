"""Run the bot: python -m bot"""

from __future__ import annotations

import logging
import sys

import discord

from bot.client import MulliganBot
from bot.config import Config
from storage import db

EXIT_CONFIG = 78  # a problem only a person can fix, so the service shouldn't restart


def main() -> None:
    discord.utils.setup_logging(level=logging.INFO)
    try:
        config = Config.load()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        sys.exit(EXIT_CONFIG)
    conn = db.connect(config.db_path)
    db.migrate(conn)
    try:
        MulliganBot(config, conn).run(config.token, log_handler=None)
    except discord.LoginFailure:
        print("Discord refused the token. Check DISCORD_TOKEN in .env", file=sys.stderr)
        sys.exit(EXIT_CONFIG)


if __name__ == "__main__":
    main()

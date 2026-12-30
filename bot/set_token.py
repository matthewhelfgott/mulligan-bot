"""Save the bot's token without showing it: python -m bot.set_token"""

from __future__ import annotations

import re
import sys
from getpass import getpass
from pathlib import Path

_TOKEN = re.compile(r"[\w-]{20,}\.[\w-]{5,}\.[\w-]{20,}")


def save_token(env_file: Path, token: str) -> None:
    """Replace the token and keep every other line. Written in place, so a link stays a link."""
    lines = env_file.read_text(encoding="utf-8-sig").splitlines()
    kept = [line for line in lines if not re.match(r"\s*DISCORD_TOKEN\s*=", line)]
    env_file.write_text("\n".join([f"DISCORD_TOKEN={token}", *kept]) + "\n", encoding="utf-8")


def main() -> None:
    env_file = Path(".env")
    if not env_file.is_file():
        sys.exit(f"No {env_file.absolute()}: copy .env.example to it first.")
    token = getpass("Paste the bot's token and press Enter (nothing is shown): ").strip()
    if not _TOKEN.fullmatch(token):
        sys.exit("That doesn't look like a bot token, so nothing was changed. Try again.")
    save_token(env_file, token)
    print("Saved.")


if __name__ == "__main__":
    main()

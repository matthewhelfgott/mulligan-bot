# mulligan-bot

A Discord bot that deals opening hands from a decklist and lets your team vote Keep or Mulligan.
Tap a card's name on a hand to see the card. See [`DESIGN.md`](DESIGN.md) for how it works and why. It sets up a thread of hands,
takes votes, posts a summary, and can add more hands to the same thread.

## Run it

1. In the [Discord Developer Portal](https://discord.com/developers/applications), create an
   application.
2. Under Installation, use the scopes `bot` and `applications.commands` with these permissions: View
   Channels, Send Messages, Create Public Threads, Send Messages in Threads, Embed Links, Read
   Message History, Manage Threads. Save, then open the install link and choose your test server.
   Manage Threads is only for deleting a set's thread when nothing else is in it, and for working in
   locked threads. The bot works without it, but then leaves the empty thread behind.
3. Under Bot, copy the token. Copy `.env.example` to `.env` and put the token in it. Never share or
   commit that file.
4. For testing, set `DEV_GUILD_ID` in `.env` so the commands only appear on that server, and at once.
   To get the ID, turn on Developer Mode in Discord's Advanced settings, then right-click the server
   and choose Copy Server ID. If you clear it later, that server shows each command twice until the
   bot is removed and added again, which also deletes that server's sets.
5. Install and start it with Python 3.11. On Windows:

   ```
   py -3.11 -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   .venv\Scripts\python -m bot
   ```

   On Linux, use `python3.11` for the first line and `.venv/bin/python` for the others. Then use
   `/mulligan new` in a channel.

The bot keeps each vote with the voter's Discord ID and name, so that **Who voted what** can show it.
`/mulligan delete` in a thread deletes a set and its messages. Sets are also deleted when their thread
is deleted, when the bot is removed from the server, and 45 days after voting ends. Backups keep them
a little longer: the newest 14 nightly copies, and up to 30 days off-site if you turn that on, plus
any time that your cloud storage keeps deleted files in its trash.

Card names are sent to [Scryfall](https://scryfall.com) to find out which are lands and to get links to
their pictures, which Discord loads from there. Nothing else
leaves the bot except what it posts on Discord, and off-site backups if you turn them on.

## On a Raspberry Pi (optional)

To keep the bot running all the time, `deploy/` sets it up as a service on any Linux machine with
systemd. It has been run on a Raspberry Pi 2. It needs Python 3.11 with `venv`, and a folder for the
token, votes and backups, best on an encrypted volume. In the project folder there:

```
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
sh deploy/install.sh DATA_FOLDER
```

Put `.env` in `DATA_FOLDER` first, with `DB_PATH` set to `DATA_FOLDER/data/mulligan.db`. To enter the
token without showing it, run `.venv/bin/python -m bot.set_token` afterwards. The installer starts
nothing. A token must run in one place only, so stop any other copy, move its
database, and then:

```
sudo systemctl enable --now mulligan-bot mulligan-bot-backup.timer
journalctl -u mulligan-bot -e
```

Votes end by the clock. If the machine has no clock of its own, like most Raspberry Pis, and uses
systemd-timesyncd, also run `sudo systemctl enable systemd-time-wait-sync`. The bot then waits for the
right time after a restart.

The database is backed up every night to `DATA_FOLDER/backups`, and the newest 14 copies are kept.
`deploy/offsite.sh` also copies them to cloud storage through rclone.

To go back to a backup, stop the bot and move `mulligan.db`, `mulligan.db-wal` and `mulligan.db-shm` together
into another folder, in case they are still needed. Then copy the backup to `mulligan.db` and start
the bot.

## Privacy and terms

The [privacy policy](PRIVACY.md) and [terms of service](TERMS.md) cover the hosted bot only. If you run
your own copy, you are responsible for its data and need your own.

## Tests

In the same environment, on Windows:

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check .
.venv\Scripts\python -m pytest
```

## Made with Claude

This project was started by Matthew Helfgott and built with
[Claude Code](https://claude.com/claude-code), Anthropic's AI coding tool. Most of the original code,
tests and documentation were written by Claude.

The bot itself doesn't use AI: hands are dealt by ordinary random shuffles.

## Contributing

Contributions are welcome, including ones made with AI. If you used AI, please say so in your pull
request, ideally with the tool and model.

## Card pictures

mulligan-bot is unofficial Fan Content permitted under the
[Fan Content Policy](https://company.wizards.com/en/legal/fancontentpolicy). Not approved/endorsed by
Wizards. Portions of the materials used are property of Wizards of the Coast. ©Wizards of the Coast LLC.

The pictures come from [Scryfall](https://scryfall.com), which is not connected to this bot either.

## Licence

AGPL-3.0-or-later. Copyright (C) 2026 Matthew Helfgott.

#!/bin/sh
# Set up the bot and its nightly backup as services on Linux. Run from the project:
#   sh deploy/install.sh DATA_FOLDER
# DATA_FOLDER holds .env, the database and the backups, best on an encrypted volume. Safe to
# repeat. It starts nothing: a token must run in one place only, so start the bot yourself.
set -eu
umask 022  # the service files must be readable, whatever the shell's own setting is

DIR=$(cd "$(dirname "$0")/.." && pwd)
DATA=${1:-}
RUN_AS=$(id -un)

[ -n "$DATA" ] && [ -d "$DATA" ] || { echo "Usage: sh deploy/install.sh DATA_FOLDER" >&2; exit 1; }
[ "$RUN_AS" != root ] || { echo "Run this as the bot's user. It uses sudo itself." >&2; exit 1; }
[ -x "$DIR/.venv/bin/python" ] || { echo "Make $DIR/.venv first: see README.md" >&2; exit 1; }
[ -f "$DATA/.env" ] || { echo "No $DATA/.env: copy .env.example there" >&2; exit 1; }
DATA=$(cd "$DATA" && pwd)
# The service can only write in DATA. Never print .env: it holds the token.
grep -q "^DB_PATH=$DATA/" "$DATA/.env" || {
    echo "Set DB_PATH in $DATA/.env to $DATA/data/mulligan.db" >&2
    exit 1
}
chmod 700 "$DATA"
chmod 600 "$DATA/.env"
ln -sfn "$DATA/.env" "$DIR/.env"

for unit in mulligan-bot.service mulligan-bot-backup.service mulligan-bot-backup.timer; do
    sed -e "s|@DIR@|$DIR|g" -e "s|@USER@|$RUN_AS|g" -e "s|@DATA@|$DATA|g" "$DIR/deploy/$unit" |
        sudo tee "/etc/systemd/system/$unit" >/dev/null
done
sudo systemctl daemon-reload
echo "Installed, not started. When no other copy is running:"
echo "  sudo systemctl enable --now mulligan-bot mulligan-bot-backup.timer"
echo "Logs: journalctl -u mulligan-bot -e"

#!/bin/sh
# Also copy each nightly backup to an rclone remote, best an encrypted one. After install.sh:
#   RCLONE_CONFIG=/path/to/rclone.conf sh deploy/offsite.sh REMOTE:FOLDER
# Copies there older than 30 days are deleted. If a copy fails, the backup service shows as failed.
set -eu
umask 022  # the service files must be readable, whatever the shell's own setting is

TARGET=${1:-}
UNIT=/etc/systemd/system/mulligan-bot-backup.service
case "$TARGET" in
    *:?*) ;;
    *) echo "Usage: RCLONE_CONFIG=FILE sh deploy/offsite.sh REMOTE:FOLDER" >&2; exit 1 ;;
esac
[ -f "${RCLONE_CONFIG:-}" ] || { echo "Set RCLONE_CONFIG to rclone's settings file" >&2; exit 1; }
[ -f "$UNIT" ] || { echo "Run deploy/install.sh first" >&2; exit 1; }
RCLONE=$(command -v rclone) || { echo "rclone is not installed" >&2; exit 1; }
DATA=$(sed -n 's/^ReadWritePaths=//p' "$UNIT")
rclone mkdir "$TARGET"

sudo mkdir -p "$UNIT.d"
# rclone renews its sign-in and saves that in its settings file, so it must be able to write there.
sudo tee "$UNIT.d/offsite.conf" >/dev/null <<CONF
[Service]
Environment=RCLONE_CONFIG=$RCLONE_CONFIG
ReadWritePaths=$(dirname "$RCLONE_CONFIG")
TimeoutStartSec=15min
ExecStartPost=$RCLONE copy --include mulligan-*.db $DATA/backups $TARGET
ExecStartPost=$RCLONE delete --min-age 30d --include mulligan-*.db $TARGET
CONF
sudo systemctl daemon-reload
echo "On. Try it: sudo systemctl start mulligan-bot-backup"

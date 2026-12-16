#!/bin/sh
# Nightly encrypted backup of GAPA's data (database, settings, diary) with restic, stored in Google Drive via rclone.
#
# Runs every night from gapa-backup.timer. By hand:  sudo systemctl start gapa-backup
#   (or, to watch it in the terminal:                 sudo sh /opt/gapa/app/deploy/backup.sh)
# update.sh also runs it, as `backup.sh pre-update`, just before installing new code.
# The optional argument is the snapshot's tag (default: nightly).
#
# restic encrypts everything on the server before it leaves, so Google only ever sees random-looking files.
# rclone uses Google's `drive.file` scope: it can only see the files it created, never the rest of the Drive.
# Secrets live in /etc/gapa-backup (root only): restic_password and rclone.conf. See deploy/DEPLOY.md, step 14.
set -eu

DATA=/var/lib/gapa
SNAP=/var/lib/gapa-backup/snapshot # a consistent copy of the data, made just before the upload, deleted after
# restic with the repository, password and rclone settings filled in (deploy/gapa-restic)
restic() { sh "$(dirname "$0")/gapa-restic" "$@"; }

TAG=${1:-nightly}

if [ "$(id -u)" != 0 ]; then
    echo "Run me as root: sudo sh /opt/gapa/app/deploy/backup.sh" >&2
    exit 1
fi

# One backup at a time (the nightly one and a pre-update one could meet): wait up to 30 minutes for the other
exec 9>/run/gapa-backup.lock
if ! flock -w 1800 9; then
    echo "Another backup has been running for 30 minutes: giving up." >&2
    exit 1
fi

# 1. A consistent copy. SQLite's .backup is safe while the app is writing; a plain cp might catch it half-way.
#    It runs as gapa, so root never opens the live database (and never leaves root-owned files next to it).
rm -rf "$SNAP"
# The parent is root's, but gapa must be able to pass through it (711: enter, not list) to write the copy
mkdir -p "$(dirname "$SNAP")"
chmod 711 "$(dirname "$SNAP")"
install -d -o gapa -g gapa -m 700 "$SNAP"
trap 'rm -rf "$SNAP"' EXIT
runuser -u gapa -- sqlite3 "$DATA/gapa.db" ".backup '$SNAP/gapa.db'"
check=$(sqlite3 -readonly "$SNAP/gapa.db" "PRAGMA integrity_check;")
if [ "$check" != ok ]; then
    echo "The database copy failed its integrity check: $check" >&2
    exit 1
fi
[ -f "$DATA/settings.json" ] && cp -p "$DATA/settings.json" "$SNAP/"
[ -d "$DATA/diary" ] && cp -Rp "$DATA/diary" "$SNAP/"

# 2. Upload it as a new snapshot (only the changed parts are sent)
restic backup --host gapa --tag "$TAG" "$SNAP"

# 3. Keep 7 daily, 4 weekly and 6 monthly snapshots (nightly and pre-update together: the last one of each day
#    counts), and delete the rest
restic forget --host gapa --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune

# 4. Check the repository's structure is intact (fast: reads only the index, not every file)
restic check

echo "Backup done: $(restic snapshots --latest 1 --compact | grep -E '^[0-9a-f]{8} ' | tail -1)"

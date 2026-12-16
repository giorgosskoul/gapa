#!/bin/sh
# Update GAPA on the server to the latest commit of its branch (main), and restart it only if something changed.
#
# Runs every hour from gapa-update.timer. To run it by hand:   sudo systemctl start gapa-update
#   (or, to watch it in the terminal:                           sudo sh /opt/gapa/app/deploy/update.sh)
# Add --force to reinstall and restart even when there is no new commit.
#
# It needs root: it installs the systemd units and the `gapa` command, and restarts the services.
# Git and uv run as the `gapa` user, who owns the code. Before any new code arrives it makes a backup (if backups
# are set up) and pauses the every-minute tick, so half-installed code never runs and never touches the data.
# If installing the libraries fails, the code is put back to the commit that was running, nothing is restarted,
# and that commit is skipped until a newer one arrives. After the restart it checks the database structure.
set -eu

APP=/opt/gapa/app
STATE=/var/lib/gapa-update # remembers a commit whose install failed, so it isn't retried every hour
FORCE=no
[ "${1:-}" = --force ] && FORCE=yes

if [ "$(id -u)" != 0 ]; then
    echo "Run me as root: sudo sh $APP/deploy/update.sh" >&2
    exit 1
fi

# Run a command as the gapa user, with its own home (where its GitHub deploy key and uv's cache live)
as_gapa() {
    runuser -u gapa -- env HOME=/opt/gapa "$@"
}

as_gapa git -C "$APP" fetch --quiet origin
old=$(as_gapa git -C "$APP" rev-parse HEAD)
new=$(as_gapa git -C "$APP" rev-parse '@{upstream}')
short() { as_gapa git -C "$APP" log --oneline -1 "$1"; }

if [ "$old" = "$new" ] && [ "$FORCE" = no ]; then
    echo "Already up to date: $(short "$old")"
    exit 0
fi
if [ "$new" = "$(cat "$STATE/failed-commit" 2>/dev/null)" ] && [ "$FORCE" = no ]; then
    echo "Skipping $(short "$new"): installing it failed before. Waiting for a newer commit."
    exit 0
fi

echo "Updating from $(short "$old")"
echo "           to $(short "$new")"

# Pause the every-minute tick until the new code is fully installed (restarted at the end, whatever happens)
systemctl stop gapa-tick.timer
trap 'systemctl start gapa-tick.timer' EXIT

# A backup of the data just before new code (which may upgrade the database) arrives. No backup, no update.
if [ -s /etc/gapa-backup/restic_password ]; then
    echo "Backing up the data before updating..."
    if ! sh "$APP/deploy/backup.sh" pre-update; then
        echo "The pre-update backup failed: NOT updating. Fix the backup first (journalctl -u gapa-update)." >&2
        exit 1
    fi
else
    echo "Backups are not set up (DEPLOY.md step 14): updating without a backup."
fi

as_gapa git -C "$APP" pull --ff-only --quiet

if ! as_gapa sh -c "cd $APP && /usr/local/bin/uv sync --locked --no-dev"; then
    echo "uv sync failed: going back to $(short "$old") and NOT restarting." >&2
    as_gapa git -C "$APP" reset --hard --quiet "$old"
    as_gapa sh -c "cd $APP && /usr/local/bin/uv sync --locked --no-dev" || true
    mkdir -p -m 700 "$STATE"
    echo "$new" >"$STATE/failed-commit"
    exit 1
fi
rm -f "$STATE/failed-commit"

install -m 755 "$APP/deploy/gapa" "$APP/deploy/gapa-restic" /usr/local/bin/
install -m 644 "$APP"/deploy/systemd/*.service "$APP"/deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl restart gapa
sleep 5
if ! systemctl is-active --quiet gapa; then
    echo "GAPA did not start after the update. Look at: journalctl -u gapa -n 50" >&2
    exit 1
fi
# Upgrade the database if the new code has migrations, and check its structure matches the code
if ! runuser -u gapa -- /usr/local/bin/gapa db-check; then
    echo "The database doesn't match the new code. The pre-update backup has the data as it was." >&2
    exit 1
fi
echo "GAPA is running: $(short HEAD)"

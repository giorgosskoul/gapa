# GAPA: notes for Claude

GAPA is a personal assistant web app: FastAPI + SQLite + plain HTML/JS pages (no build step), plus an
every-minute `gapa tick` for background jobs. It runs on a Linux VPS reached only over Tailscale
(`http://gapa:8765`), with the user's Mac and Android phone on the same Tailscale network. The phone gets ntfy
notifications. The Mac no longer runs GAPA: its `data/` folder is an old snapshot, and its only job is
`com.gapa.push`, which sends Claude Code usage to the server. The repo is **public**: no provider names, IPs or
personal details in commits.

Read before working:
- `HOW_IT_WORKS.md`: architecture, every module, the database and migrations ("Changing the database").
- `deploy/DEPLOY.md`: the server setup (systemd, update.sh, backups).
- `README.md`: what each page does, for the user.

## Layout

- `src/gapa/app.py`: all HTTP routes. Each feature has its own module (`gym.py`, `expenses.py`, `papers.py`, ...).
- `src/gapa/static/*.html`: one self-contained page per tab (its own `<style>` and `<script>`). Shared:
  `shell.js` (sidebar) and `gapa.css` (theme variables such as `--accent`, `--surface-2`, `--muted`).
- `src/gapa/db.py`: the database connection, the frozen `SCHEMA` and `MIGRATIONS`.
- `tests/`: pytest. `conftest.py` gives every test an empty database, a clock frozen on Wed 2026-12-16 19:00 Athens time
  (`set_now()` moves it) and no network. `test_ui.py` drives the system Chrome (`channel="chrome"`).
- `scripts/seed_demo.py` builds `demo-data/` (the screenshots come from it).

## Rules

- **Database:** never edit `db.SCHEMA` (version 1, frozen; `tests/test_db.py` fails if it changes). Append a function to
  `db.MIGRATIONS`. Keep changes additive and leave existing tables and rows alone unless the user asks otherwise. A
  merged migration is never edited: the server has already run it. Each migration raises the version by one (it is
  stored in `PRAGMA user_version`). Tests must not hard-code the current version.
- Money is stored in whole cents. Dates are ISO strings in Athens local time. Use `clock.today()` / `clock.now()`,
  never `date.today()`, so tests can freeze time.
- Gym sessions are never overwritten: each save adds a new row.
- Code style: docstrings with `:param:` / `:return:` on every function, ruff with line length 130.

## Before committing

```sh
uv run ruff check . && uv run ruff format --check .
uv run pytest -q
```

CI (`.github/workflows/ci.yml`) runs the same checks plus a secrets audit.

## Workflow

Work on a branch, open a PR into `main`, and merge only when the user asks. The server updates from `main`.

## The server

- Code lives in `/opt/gapa/app` and is owned by the `gapa` user. The data (database, settings, diary) is in
  **`/var/lib/gapa`**, set by `GAPA_DATA_DIR`. Settings are in `/etc/gapa/gapa.env`, secrets one file each in
  `/etc/gapa`.
- Run CLI commands on the server through the wrapper **`gapa <command>`** (`/usr/local/bin/gapa`). It loads
  the env and the data folder, then switches to the `gapa` user. Calling `/opt/gapa/app/.venv/bin/gapa` directly
  skips that and makes a stray empty database in `/opt/gapa/app/data`.
- The web app listens **only on the Tailscale IP, port 8765**, never on localhost. Check it with
  `curl -s http://$(tailscale ip -4):8765/...`.
- Update: `sudo sh /opt/gapa/app/deploy/update.sh` (also runs every hour from `gapa-update.timer`). It backs up,
  pulls `main`, installs, restarts and runs `gapa db-check`. A change to `update.sh` itself only takes effect on the
  next run.
- If the new code is on disk (`sudo -u gapa git -C /opt/gapa/app log -1`) but the app still serves old pages, run
  `sudo systemctl restart gapa`. If the server is right but the browser isn't, the browser is showing a cached page:
  test with `?v=2` added to the address.
- Check the database: `gapa db-check`. Logs: `journalctl -u gapa`,
  `journalctl -u gapa-update`.

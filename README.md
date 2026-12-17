# GAPA — your personal assistant, on your own private server

[![CI](https://github.com/giorgosskoul/gapa/actions/workflows/ci.yml/badge.svg)](https://github.com/giorgosskoul/gapa/actions/workflows/ci.yml)

GAPA is a small, private website that runs on your own little server and is reachable only from your own
devices: your laptop and your phone. Open it in the browser and it brings everyday things together in one
place: your calendar, your gym log, your spending, a weekly look back at how you're doing, and a gentle way to
keep up with AI. Like a good assistant, it also does things on its own: it reminds you before appointments,
warns you about bus strikes in Athens, and has your weekly AI reading ready at the weekend.

Your data stays on a server you rent and control, which nobody on the public internet can reach. The only things
that leave it are short, cheap questions to Claude (Anthropic's AI) for the news, paper and strike jobs, which come
to roughly **€0.10–0.30 a month**, and an encrypted nightly backup.

## How it's set up

```
   📱 Phone (Android)            💻 Mac
   browser + ntfy app            browser + Claude Code
          │                            │  usage numbers every 5 min
          └──────── Tailscale ─────────┘
              (private network, only my devices)
                         │
              🖥️  GAPA server (small Linux VPS, Ubuntu)
              web app · every-minute jobs · SQLite database
                 │              │                 │
     hourly: new code    nightly: encrypted     notifications
     from GitHub main    backup → Google Drive  → phone (ntfy)
```

- **The server** is a small rented Linux machine that is always on, so GAPA works from the phone while the laptop is
  closed. The web app, the every-minute background jobs and the database all live there. It's the only live copy
  of the data.
- **Private network, not the internet.** The server, the Mac and the phone are joined by
  [Tailscale](https://tailscale.com). The app listens only on the server's Tailscale address. From the public internet
  the firewall lets through only SSH, with key login only and no passwords. Any device on the Tailscale network opens
  **http://gapa:8765**. To everyone else the page doesn't exist.
- **The phone** gets notifications through the [ntfy](https://ntfy.sh) app: appointment reminders, the weekly
  digest and check-in, bus strikes, API-key and credit warnings, and an alert if an update or a backup fails.
- **The Mac** is used for development and for browsing GAPA like the phone. It no longer runs GAPA itself. One small
  background job remains: every 5 minutes it sends the Claude Code usage numbers to the server (with a token kept
  in the Keychain), so the Usage page includes them.
- **Updates deploy themselves.** `main` only accepts pull requests that pass the checks below. Every hour the server
  looks for a new commit on `main`. If there is one, it backs up the data, installs it and restarts, then checks
  that the database structure matches the code. If installing fails, it puts the old version back and alerts the
  phone.
- **Nightly backup.** Between 03:30 and 04:00 the data is encrypted on the server ([restic](https://restic.net)) and
  copied to Google Drive. The Drive access can only see the files it created itself. It keeps 7 daily, 4 weekly and
  6 monthly copies and checks them every time.

The full server setup, step by step: [deploy/DEPLOY.md](deploy/DEPLOY.md).

![The Home page, with demo data](docs/screenshots/home.png)

<p>
  <img src="docs/screenshots/gym.png" alt="Gym page" width="49%">
  <img src="docs/screenshots/expenses.png" alt="Expenses page" width="49%">
</p>

## What's inside

| Page | What it's for |
|---|---|
| 🏠 **Home** | Today at a glance: appointments, gym progress, this month's spending (with a quick way to add today's expenses), the latest AI digest, last week's check-in and your AI usage. |
| 📅 **Calendar** | A normal calendar with reminders 1 day, 1 hour and 10 minutes before each appointment. |
| 📝 **Check-in** | Once a week, rate your week (stress, happiness, energy…), log a few numbers and, if you like, write a diary entry. |
| 🏋️ **Gym** | Log kg and reps per set, per gym and machine, with your last result next to each exercise. Progress is an estimated 1-rep max, so extra reps count too; a table shows which muscle groups got stronger over the last 1–4 weeks, how often (and at what time of day) you go, and how each bulk or cut went next to your body weight. Made for the phone. |
| 💶 **Expenses** | A month or week calendar of your spending by category, with budgets, charts, a comparison with the previous period and CSV export. The week view makes adding expenses quick. |
| 📰 **AI digest** | A short, beginner-friendly summary of the week's AI news, with a glossary of new words. |
| 📚 **AI papers** | Five much-discussed AI research papers a week, each explained in plain words. Finish one, take a short quiz, and the questions you got wrong come back a week later. |
| 📊 **Usage** | What your AI use cost, per day, week or month, in € or $. |

It has a dark "Midnight Neon" look and a light "Daylight" one, and works on a phone screen too.

## What it does on its own

- **Reminders** before appointments, on the phone. If a run was missed, you get one combined reminder instead of a pile.
- **Bus strikes:** on Sunday to Thursday evenings it checks whether Athens buses are affected tomorrow and tells you either way.
- **Weekend reading:** the AI digest and the week's papers are ready on Saturday at 10:00 (on a Mac: when you first open the laptop at the weekend).
- **Weekly check-in:** opens itself at the weekend; skip it or snooze it to Monday if you like.
- **Housekeeping:** warns you before the AI key expires or the prepaid credit runs low.

## Privacy

- Everything lives in one data folder on the server, which only GAPA's own user can read. It is never committed to git.
- The Claude API key, the ntfy topic and the push token are files on the server that only GAPA's user and root can
  read. The backup password and Google Drive token are readable by root only.
- Nothing is on the public internet. The site is only reachable from devices signed in to your Tailscale network.
- Backups are encrypted before they leave the server, so Google only ever stores unreadable data.

## Getting started

**On a server** (recommended: it works from the phone at any time): follow [deploy/DEPLOY.md](deploy/DEPLOY.md).

**On a Mac only** (the original setup; works while the laptop is awake). You need a Mac,
[uv](https://docs.astral.sh/uv/) and a Claude API key.

```bash
uv sync                 # install
uv run gapa set-key     # store the API key in the Keychain
uv run gapa install     # start GAPA now and every time you log in
```

Then open **http://127.0.0.1:8765**. `uv run gapa --help` lists the other commands
(`credit`, `topup`, `digest`, `papers`, `bus`, `uninstall`, …).

Want to look around without touching your own data? Build the demo data and point GAPA at it:

```bash
uv run python scripts/seed_demo.py
GAPA_DATA_DIR=demo-data GAPA_OFFLINE=1 uv run uvicorn gapa.app:app --port 8799
```

`GAPA_OFFLINE=1` switches off every paid AI call and outside download, so a preview never costs anything.

## For developers

```bash
uv run pytest           # all tests, including browser tests in Google Chrome (~15 s)
uv run ruff format .    # format the code
uv run ruff check .     # lint, including security rules
```

The tests start from an empty database, never call Claude and never touch `data/`. The browser
tests drive the real pages in Chrome; they are skipped on a computer without Chrome.

**On GitHub**, every push and every pull request into `main` runs three checks:

| Check | What it does |
|---|---|
| Format & lint | `ruff format --check` and `ruff check` (style, bugs, security rules) |
| Tests | the full test suite, browser tests included |
| Secrets & dependency audit | `gitleaks` scans the whole history for leaked keys; `pip-audit` checks the dependencies for known vulnerabilities |

The checks also run on `main` every Monday, to catch vulnerabilities published since the last
push, and Dependabot opens a weekly pull request when a dependency or GitHub Action has an update.

**Changing the database:** the structure is versioned. Never edit `db.SCHEMA`; append a migration to
`db.MIGRATIONS` instead, and every database (the server's included) upgrades itself on the next start. See
"Changing the database" in [HOW_IT_WORKS.md](HOW_IT_WORKS.md).

**More:** [HOW_IT_WORKS.md](HOW_IT_WORKS.md) explains the whole app, first simply and then in
technical depth: the architecture, every background job, how papers are picked, what each part costs,
and the security model.

### Project layout

```
src/gapa/          the app: one Python module per feature, plus app.py (web server) and tasks.py (background jobs)
src/gapa/static/   the pages (plain HTML, CSS and JavaScript, no build step)
tests/             pytest suite; test_ui.py drives the pages in Chrome
scripts/           seed_demo.py builds the demo data
launchd/           templates for the macOS background services
deploy/            Linux server: systemd units, helper scripts and DEPLOY.md
docs/screenshots/  pictures for this README (demo data)
data/              your personal data (git-ignored)
```

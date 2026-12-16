# GAPA — your personal assistant, on your own Mac

[![CI](https://github.com/giorgosskoul/gapa/actions/workflows/ci.yml/badge.svg)](https://github.com/giorgosskoul/gapa/actions/workflows/ci.yml)

GAPA is a small, private website that runs only on your laptop. Open it in the browser and it
brings everyday things together in one place: your calendar, your gym log, your spending, a
weekly look back at how you're doing, and a gentle way to keep up with AI. Like a good assistant,
it also does things on its own: it reminds you before appointments, warns you about bus strikes
in Athens, and has your weekly AI reading ready at the weekend.

Your data stays on your computer. The only things that leave it are short, cheap questions to
Claude (Anthropic's AI) for the news, paper and strike jobs, which come to roughly **€0.10–0.30 a
month**.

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
| 🏋️ **Gym** | Log kg and reps per set, per gym and machine, with your last result next to each exercise and a table showing which muscle groups got stronger over the last 1–4 weeks. Made for the phone. |
| 💶 **Expenses** | A month or week calendar of your spending by category, with budgets, charts, a comparison with the previous period and CSV export. The week view makes adding expenses quick. |
| 📰 **AI digest** | A short, beginner-friendly summary of the week's AI news, with a glossary of new words. |
| 📚 **AI papers** | Five much-discussed AI research papers a week, each explained in plain words. Finish one, take a short quiz, and the questions you got wrong come back a week later. |
| 📊 **Usage** | What your AI use cost, per day, week or month, in € or $. |

It has a dark "Midnight Neon" look and a light "Daylight" one, and works on a phone screen too.

## What it does on its own

- **Reminders** before appointments. If the laptop was asleep, you get one combined reminder instead of a pile.
- **Bus strikes:** on Sunday to Thursday evenings it checks whether Athens buses are affected tomorrow and tells you either way.
- **Weekend reading:** the AI digest and the week's papers are prepared when you first open the laptop at the weekend (on a server: Saturday at 10:00).
- **Weekly check-in:** opens itself at the weekend; skip it or snooze it to Monday if you like.
- **Housekeeping:** warns you before the AI key expires or the prepaid credit runs low.

## Privacy

- Everything lives in one `data/` folder on your Mac, which is never committed to git.
- The Claude API key is kept in the macOS Keychain, not in any file.
- Nothing is hosted online. The site is only reachable from your own computer.

## Getting started

You need a Mac, [uv](https://docs.astral.sh/uv/) and a Claude API key.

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

### Running it on a server

GAPA can also run on a small Linux server reachable only through [Tailscale](https://tailscale.com), so it works
from your phone while the laptop is closed. There, a systemd timer replaces launchd, the secrets are files only
the app can read, and notifications go to your phone through [ntfy](https://ntfy.sh). The Mac keeps sending its
Claude Code usage to the server. Every hour the server checks `main` and deploys any new commit, which only CI-passing
pull requests can reach, and every night it makes an encrypted backup (restic) to Google Drive. Step by step: [deploy/DEPLOY.md](deploy/DEPLOY.md).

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

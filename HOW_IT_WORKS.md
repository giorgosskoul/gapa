# How GAPA works

GAPA is a personal assistant that runs entirely on a Mac. It combines a calendar, a weekly
well-being check-in with a diary, two small AI jobs (a bus-strike watcher and a weekly AI news
digest), and a dashboard of AI usage and cost.

- [Part 1 – The simple version](#part-1--the-simple-version)
- [Part 2 – In depth](#part-2--in-depth)

---

## Part 1 – The simple version

### What it is

GAPA is a small website that only exists on your own laptop. You open it in the browser at
`http://127.0.0.1:8765`. Nothing is hosted online, and your data never leaves the computer
except for the short questions GAPA sends to Claude (the AI) for its two news jobs.

It has eight pages, reachable from the sidebar:

| Page | What you do there |
|---|---|
| **Home** | Today's and tomorrow's appointments, the latest bus check, this week's AI usage, the latest AI digest, gym progress, this month's expenses (with a quick way to add today's) and last week's check-in at a glance. |
| **Calendar** | Add, move and edit appointments, like in any calendar app. |
| **Check-in** | Once a week, rate your week (stress, happiness, energy, social life, how unusual it was), log a few numbers and activities, and optionally write a diary entry. |
| **Usage** | See how much AI you used and what it cost, per day, week or month, in € or $. |
| **AI digest** | Read a short, beginner-friendly summary of the week's AI news, with a glossary of new words. |
| **AI papers** | Five much-discussed AI research papers a week, each explained simply. When you've read one, ask for a quiz; wrong answers come back a week later. |
| **Gym** | Log your sets per gym and machine: kg (and optionally reps) per set, saved with the date, with your last result next to it, and a table showing whether each muscle group got stronger over the last 1–4 weeks. Made for the phone. |
| **Expenses** | A month or week calendar of what you spent, by category, with totals, budgets, charts, a comparison with the previous month or week and CSV export. The week view has an add row under every day. |

The look is called *Midnight Neon*: a dark background with light-orange and purple accents. A switch at the bottom of the sidebar changes to a white "Daylight" version, and the browser remembers your choice.

### What happens on its own

GAPA has a small "heartbeat" that runs **every minute while the laptop is awake**. Each minute it
asks itself: *is there anything I should do right now?*

- **Appointment reminders.** By default you get a notification 1 day, 1 hour and 10 minutes
  before each appointment. If the laptop was asleep and you missed some, you get one combined
  reminder when it wakes up, not a pile of them.
- **Bus strike check.** On Sunday to Thursday evenings from 21:00 (Athens time), it checks
  whether Athens city buses will be affected by a strike or work stoppage the next day, then tells
  you either way. The notification also shows how much that check cost (usually a fraction of a
  cent). If the laptop was off that evening, it checks the next morning instead.
- **Weekly check-in.** On Saturday and Sunday, when you open the laptop, it opens the check-in
  page for you. You can answer, skip the week, or ask to be reminded on Monday.
- **AI news digest.** On Friday to Sunday, the first time you open the laptop, it writes the
  week's AI digest, sends a notification with its cost, and opens the page.
- **AI papers.** On Saturday or Sunday, the first time you open the laptop, it picks the week's
  five papers and sends them to be summarized. The summaries arrive within about an hour, and a
  notification tells you they're ready.
- **Housekeeping.** It keeps the usage numbers up to date, fetches the daily dollar–euro rate,
  warns you a week before the API key expires, and warns you when the prepaid AI credit is
  running low.

### Where your things are stored

Everything lives in one folder, `data/`, inside the project:

- one database file with the calendar, check-ins, diary, digests, papers and quizzes, gym log,
  expenses and usage history;
- your diary entries, also saved as plain text files (one per week) that you can open anywhere;
- a small settings file.

The `data/` folder is excluded from git, so personal data is never committed by accident.
The AI service key is **not** in any file. It is stored in the macOS Keychain, the same secure
place macOS keeps your passwords.

### What it costs

The AI jobs use the cheapest Claude model and do most of their reading from free sources. The
weekly paper summaries are sent as a batch, which halves their price, so they cost about a cent a
week, and each quiz about a tenth of a cent. Together everything costs roughly **€0.10–0.30 per
month**. The gym and expenses pages make no AI calls. The Usage page shows the exact amounts,
and it also shows your Claude Code coding sessions. Those are covered by a subscription, so their
cost is shown as "what this would have cost" and is not actually charged.

---

## Part 2 – In depth

### Architecture at a glance

```
                ┌──────────────────────────── macOS launchd ─────────────────────────────┐
                │                                                                         │
   login ──▶  com.gapa.server  (RunAtLoad, KeepAlive)      com.gapa.tick  (every 60 s)    │
                │      │                                          │                       │
                └──────┼──────────────────────────────────────────┼───────────────────────┘
                       ▼                                          ▼
              FastAPI + uvicorn                            gapa tick (CLI)
              127.0.0.1:8765                     reminders · key expiry · usage import
              static HTML pages                  · bus check · check-in prompt · digest
                       │                                          │
                       └──────────────┬───────────────────────────┘
                                      ▼
                         data/gapa.db (SQLite)   data/diary/*.md   data/settings.json
                                      │
                    ┌─────────────────┼───────────────────────────┐
                    ▼                 ▼                           ▼
           Claude API (Haiku)   Google News / RSS feeds    ~/.claude/projects/*.jsonl
           via llm.ask()        (free, no key)             (Claude Code usage, read-only)
```

- **Language and tooling:** Python 3.12, managed with `uv` (`pyproject.toml`, `uv.lock`).
  The package lives in `src/gapa/`, and the `gapa` command is its entry point.
- **Web layer:** FastAPI serves five static pages from `src/gapa/static/` (`/` Today, `/calendar`, `/checkin`,
  `/usage`, `/digest`) and a small JSON API under `/api/...`. The pages are plain HTML, CSS and JavaScript, with no build step.
  FullCalendar is bundled locally, so the calendar works offline.
- **UI shell:** `gapa.css` holds the design tokens (CSS variables) for the dark *Midnight* theme and
  the light *Daylight* theme. `shell.js` is loaded in every page's `<head>`. It applies the saved
  theme before the first paint (no flash), then draws the sidebar: navigation, API key and credit
  status, and the theme switch. Switching only flips `data-theme` on `<html>`, stores it in
  `localStorage`, and fires a `gapa:theme` event so the usage chart redraws with the right colours.
  Fonts are Space Grotesk (text) and JetBrains Mono (numbers).
- **Background work:** there are no long-running schedulers or threads. launchd starts
  `gapa tick` every 60 seconds, and each tick runs a list of independent tasks, each wrapped in its
  own error handler so one failure can't block the others.
- **Storage:** a single SQLite file, with a version number (`PRAGMA user_version`). See "Changing the
  database" below.

### Changing the database

`db.SCHEMA` is **frozen**: it's version 1, the structure every existing database already has
(a copy lives in `tests/fixtures/schema_v1.sql`). Editing it would only change *new* databases. The
server's database already exists, so it would never see the change, and the app would fail there with
"no such column". To change the structure, **append a migration** to `db.MIGRATIONS`:

```python
def _v2_checkin_mood(conn: sqlite3.Connection) -> None:
    """Weekly check-in: add a 1-5 mood score."""
    conn.execute("ALTER TABLE weekly_checkin ADD COLUMN mood INTEGER")


MIGRATIONS: list[Migration] = [_v2_checkin_mood]
```

The first time a process opens a database, it runs every migration that database hasn't had yet, in
order, inside one transaction (all or nothing), and records the new version. Rules:

- **Append only.** Never edit or remove a migration that has been merged: the server has already run it.
- **Prefer additive changes**: new tables, and new columns that are nullable or have a `DEFAULT`. Older
  code keeps working with them, so rolling the code back is safe.
- **Never drop data in the same change that stops using it.** Stop using it first. Remove it in a later
  migration, if ever.

`tests/test_db.py` enforces this in CI. It fails if `SCHEMA` no longer matches the frozen copy, and it
checks that an old database (with rows in every table) upgrades to exactly the structure a new database
gets, without losing a row. `gapa db-check` compares a real database with what the code expects. On the
server, `deploy/update.sh` makes a backup before installing new code and runs `gapa db-check` after the
restart.

### Modules

| Module | Responsibility |
|---|---|
| `cli.py` | The `gapa` command: `serve`, `tick`, `install`/`uninstall`, `set-key`, `key-status`, `test-api`, `credit`, `topup`, `bus`, `digest`, `notify-test`. |
| `app.py` | FastAPI routes for the pages and the JSON API. |
| `agents.py` | Writes the two launchd plists to `~/Library/LaunchAgents` and loads or unloads them. |
| `tasks.py` | Everything the minute tick does, plus the "run once per period" and "PC just opened" helpers. |
| `db.py` | SQLite connection, schema, and a tiny key/value table for state. |
| `clock.py` | Every date and time decision uses `Europe/Athens`, independent of the Mac's timezone. |
| `notify.py` | macOS notifications via `terminal-notifier` (clickable; falls back to AppleScript). |
| `keystore.py` | Reads and writes the API key in the macOS Keychain (`keyring`). |
| `settings.py` | Non-secret settings in `data/settings.json`. |
| `appointments.py` | Appointment CRUD and the reminder algorithm. |
| `checkin.py` | Check-in and diary storage, CSV export, and the "should I ask now?" rules. |
| `llm.py` | The only place GAPA calls Claude: records usage, computes cost, tracks credit. |
| `pricing.py` | Price table per model and the cost formula. |
| `fx.py` | Daily USD→EUR rate (ECB data via frankfurter) and per-day conversion. |
| `ccusage.py` | Incremental importer for Claude Code session logs. |
| `usage.py` | Aggregation behind the Usage page. |
| `today.py` | Data for the Today page (`/api/today`). |
| `bus.py` | The bus-strike job. |
| `digest.py` | The AI news digest job. |
| `papers.py` | The weekly papers job (finding, scoring, batch summaries), quizzes, marking and reviews. |
| `gym.py` | Gyms, exercises, dated sessions and sets, and the gym page's numbers. |
| `expenses.py` | Expenses in cents, editable categories with budgets, the monthly dashboard and CSV. |

### The minute tick

Each run of `gapa tick`:

1. **Detects "PC just opened".** It stores the time of the last tick. A gap of more than
   10 minutes means the Mac was asleep, off or logged out, so this tick counts as "just opened".
   launchd runs a missed interval job right after wake, so this fires within about a minute of
   opening the lid.
2. Runs each task in turn:
   - `send_appointment_reminders`
   - `check_key_expiry`: once per day, from 7 days before the stored expiry date.
   - `refresh_usage_data`: Claude Code import every 5 minutes, and the FX rate once a day.
   - `check_bus_strikes`
   - `prompt_weekly_checkin`: only on "just opened" ticks, at most every 3 hours.
   - `make_weekly_digest`: only on "just opened" ticks, retried at most every 3 hours.
   - `make_weekly_papers`: Saturday or Sunday, on "just opened" ticks, if this week has no papers yet.
   - `collect_papers`: every 5 minutes while a summary batch runs; notifies when it is done.

**Idempotency.** The `task_runs(task, period)` table has a primary key on both columns.
`run_once(task, period)` does an `INSERT OR IGNORE` and returns whether the row was new, which
makes "once per day", "once per target date" and similar rules atomic and safe across
restarts.

### Appointments and reminders

- Times are stored as local, offset-free ISO strings. All-day events store a date and an
  exclusive end date, matching FullCalendar's convention. The dialog shows the end as inclusive.
- Each appointment has `remind_minutes` (for example `[1440, 60, 10]`) and `notified` (offsets
  already sent).
- On each tick, for appointments that haven't started yet, every offset whose moment has passed
  and hasn't been sent is "due". If several are due at once, for example after the Mac slept,
  **one** notification is sent, worded from the real time left ("In 9 min"), and all due
  offsets are marked as sent.
- Changing an appointment's time, all-day flag or reminder list clears `notified`, so the
  reminders fire again for the new time.
- All-day events count as starting at 09:00, so a "1 day before" reminder arrives at 09:00 the
  previous day.

### Weekly check-in and diary

- Each check-in is keyed by ISO week (`YYYY-Www`). A check-in made Friday to Sunday is about
  the current week; Monday to Thursday, about the previous week.
- Prompt rules: ask on Saturday and Sunday. "Remind me Monday" stores a snooze flag that silences
  the rest of the weekend and allows one Monday prompt. "Skip" stores a skip flag for that week.
- Scores are validated to 1–10 on the server (Pydantic). Follow-up answers are cleared when
  the yes/no question they belong to is answered "no".
- Diary entries go into the `diary` table **and** are appended to `data/diary/<week>.md`, so
  the text survives even without the app.
- `GET /api/checkins.csv` exports every check-in for analysis (pandas, a spreadsheet, and so on).

### Calling Claude: `llm.ask()`

Every model call goes through `llm.ask(job, **kwargs)`:

1. It reads the API key from the Keychain and calls `messages.create` with the official
   `anthropic` SDK. The default model is Claude Haiku 5.5.
2. It records the call in `api_usage`: input, output, cache-read and cache-write tokens, web
   searches (`usage.server_tool_use.web_search_requests`), and cost.
3. It computes cost with `pricing.cost_usd()`:
   `input×in + output×out + cache_read×read + 5-min cache writes×1.25×in + 1-hour cache writes×2×in`
   per million tokens, plus the per-search fee.
4. It checks the credit. Spend is converted to € using each day's exchange rate and subtracted
   from the credit recorded with `gapa topup`. Below the warning threshold, one notification is
   sent per top-up level.
5. It returns a `CallUsage` whose `.line()` produces the usage text used in notifications
   (`"5.0k tokens · 1 search · €0.0005"`).

Both jobs use **structured outputs** (`output_config.format` with a JSON schema), so the answer
is always valid JSON in a known shape, and **low effort**, since these are easy reading
tasks.

### Bus strike job (`bus.py`)

1. **When:** `due_target(now)` returns tomorrow on Sunday to Thursday from 21:00, or today on
   Monday to Friday before 09:00 as a catch-up. `run_once("bus", target_date)` guarantees each
   date is checked once.
2. **Free reading:** four Google News RSS searches in Greek (strike or work stoppage plus
   buses, OSY, OASA, last 7 days) give about 40 de-duplicated headlines. The operator's own
   website blocks automated access, so it isn't used.
3. **Step 1, no tools:** Haiku receives the numbered headlines and the target date written in
   Greek (for example "Πέμπτη 17 Δεκεμβρίου") and returns
   `{status: strike | work_stoppage | none | unclear, hours, summary, evidence}`.
   The rules: only buses and trolleybuses count, only the target date counts, and no guessing.
   Headlines are numbered instead of including their very long URLs, which cuts input tokens by
   about 70%. The chosen number is mapped back to its link in code.
4. **Step 2, only if unclear:** the same question with the web search tool (`max_uses: 2`).
5. The result is stored in `bus_checks`, and the notification shows the verdict, hours, summary
   and usage. Clicking it opens the source article.

Typical cost is about €0.0005–0.001 per check, or about €0.02 when the search step runs.

### AI news digest (`digest.py`)

1. **Sources:** RSS and Atom feeds from AI labs and tech publications, plus Google News
   searches (for companies without a feed). Items from the last 7 days, at most 12 per source,
   de-duplicated by normalized title. That's about 110 headlines with short descriptions.
2. **One Haiku call** with a JSON schema returns a one-sentence summary of the week, 5–7
   stories (what happened, why it matters, source numbers), and a glossary
   (term, kind, plain-language explanation). It may use web search at most twice for context.
3. **Growing glossary:** terms explained in earlier digests are passed in as "already
   explained", so each week only adds new words. The page's **All terms** tab merges every week's
   glossary into a searchable dictionary.
4. **When:** Friday to Sunday on a "just opened" tick, if this week has no digest or only one
   made before Friday (for example a manual mid-week run). Failures are retried after 3 hours.
5. The model can be changed with `"digest_model"` in `data/settings.json`.

Typical cost is about €0.002–0.02 per week.

### AI papers (`papers.py`)

1. **Candidates:** every paper on Hugging Face Daily Papers in the last 30 days (one request per
   day), with its community upvotes and the organization that submitted it. Papers shown in an
   earlier week are skipped.
2. **Score:** `2·log2(1 + upvotes)`, plus 4 if a big lab wrote it (matched against the Hugging Face
   organization and Semantic Scholar author affiliations), plus 3 if a lab blog (OpenAI, Google
   DeepMind, Google Research, Apple ML) mentions the paper's name in the last 30 days, plus
   `1.5·log2(1 + citations)`. The 60 best get Semantic Scholar data (citations, affiliations) and
   are scored again; the top 5 are picked. The page shows the reasons ("122 upvotes", "Apple", ...).
   Anthropic, Meta and Microsoft Research have no blog feed that can be read automatically; their
   papers still count as big-lab papers through the author data.
3. **Text:** the abstract plus the introduction from arXiv's HTML version (some papers have none;
   then the abstract alone).
4. **Summaries:** one Message Batch with a request per paper (TL;DR, 3–5 key points, why it
   matters, glossary; JSON schema). Batches cost half price and usually finish within an hour.
   The batch id is kept in the `kv` table; the tick (and the page, when open) collects the results,
   records usage at half price, and retries any failed request directly.
5. **Reading flow:** each paper goes unread → read → quizzed. "I've read it → Quiz me" generates a
   quiz once and stores it (4–5 multiple-choice questions and one free-text question). The page
   gets the questions without answers; multiple choice is marked on the server and Haiku marks the
   free-text answer (0–2 points). Wrong answers become review questions due a week later; a right
   answer closes them, a wrong one moves them another week.
6. The model can be changed with `"papers_model"` in `data/settings.json`.

### Gym tracker (`gym.py`)

Tables: `gyms`, `gym_exercises` (per gym, since machines differ; one of seven muscle groups),
`gym_sessions` (one row per "Save session", never overwritten) and `gym_sets` (kg, optional reps).
The page keeps unsaved values on the phone (`localStorage`), so a reload mid-workout loses nothing.
"Last time" is the heaviest set of the latest session and its change from the session before.
Weekly sets and "not trained in 2 weeks" are counted across all gyms. Removing an exercise hides it
but keeps its history.

**Strength score** (`gym.e1rm()`, `gym.score()`): progress is measured as an **estimated 1-rep max**
(e1RM), so reps count as well as weight (80 kg × 8 scores higher than 85 kg × 5). Per set: Brzycki,
`kg × 36 / (37 − reps)`, up to 10 reps; Epley, `kg × (1 + reps / 30)`, for 11–12 (the two agree at 10);
more than 12 reps count as 12, since every formula gets unreliable there (Reynolds et al. 2006; LeSuer
et al. 1997). A session's score is its best set. Sets saved without reps fall back to the top weight
(drawn as hollow dots); bodyweight exercises (0 kg) get no score. Strength varies about 4–5% from day
to day (Grgic et al. 2020), so changes within ±5% (`NOISE_PCT`) are shown as "steady"/faded. The
per-exercise chart shows the scores and an EWMA trend line (α = 0.3). Scores are computed when a page
loads, from the stored sets: nothing new is stored.

**Progress** (`gym.progress()`, `/api/gym/progress`): for every exercise, the current score
(latest session) is compared with the score as it stood 1, 2, 3 and 4 weeks ago; a muscle
group's change is the average over its exercises, shown with how many of them went up. The Home page
shows the 4-week change for every gym together.

**Visits** (`gym.visits()`, `/api/gym/visits`): a visit is a day with at least one saved session (all
gyms). This week's count, the average over the complete weeks since the first visit, and the part of the
day: morning 07–12, midday 12–20, night from 20:00 (and before 07:00), taken from the day's **last** save
(`gym_sessions.created_at`). A session saved on another day than its date was entered later, so its
time says nothing: such days count as "time unknown".

**Phase results** (`gym.phase_summary()`, `/api/gym/phases`): for each phase, every exercise with at
least two sessions in it is compared start vs end, using the median score of its first and last three
sessions (fewer if it has under six), so one odd day doesn't decide. Body weight comes from the weekly
check-ins of the weeks overlapping the phase; strength per kg of body weight is the fair measure for a cut.

**Phase** (`gym_phases`, `/api/gym/phase`): a small Cut / Bulk / Maintain switch at the top of the
page, the same for every gym. Each change adds a row with the day it started, so the history stays
(hover the switch to see it). Changing it twice in one day keeps only the last choice.

### Expenses (`expenses.py`)

Amounts are whole cents (integers), so totals never drift from rounding. Categories live in their
own table (seeded with Super Market, Entertainment, Transport, Delivery and Other Expenses) with
emoji, colour and an optional monthly budget; a category can be deleted only when it has no
expenses. The dashboard's comparison with last month uses the same number of days, so a
half-finished month is compared fairly; the week view (Monday–Sunday) works the same way against
the previous week, with monthly budgets pro-rated to a week. CSV export is per month or everything (`/api/expenses.csv`).

### Usage dashboard

Two sources are combined into one row shape (time, source, group, session, model, tokens, cost):

- **GAPA's own calls** from `api_usage`. This is real spend, paid from API credit.
- **Claude Code sessions,** imported from `~/.claude/projects/**/*.jsonl`. Each log line with
  `message.usage` is an assistant message. Because a message is logged once per content block,
  rows are keyed by message id and the last occurrence wins, which removes duplicates. Files are
  re-read only when their size or modification time changes. Session titles and project names
  come from the same logs. Cost here is *equivalent API cost*; a subscription covers it.

`usage.summary(kind, anchor, currency, source)` groups the rows into day (24 hourly buckets),
week (7 days) or month (daily buckets), and returns the totals, the chart buckets stacked by model,
per-model token breakdowns, per-job and per-project totals, and per-session totals. Euro values
use the exchange rate of the day each cost happened, falling back to the latest earlier rate.

### Security and privacy

- **The API key** is only in the macOS Keychain. `set-key` reads it with hidden input. It is
  never written to disk, logs or the repository.
- **The server** listens on `127.0.0.1` only, so it isn't reachable from other devices on the
  network. There is no login because it's single-user and local.
- **Personal data** (`data/`) is excluded from git.
- **Outgoing traffic** goes only to the Claude API (headlines, paper texts and your quiz answers;
  never calendar, check-in, diary, gym or expense data), public news feeds, Hugging Face, arXiv,
  Semantic Scholar, and the exchange-rate service.

### Operating it

```bash
uv run gapa install        # (re)install and start the background agents
uv run gapa uninstall      # stop and remove them
uv run gapa set-key        # store or replace the API key and its expiry date
uv run gapa key-status     # key present? days until expiry
uv run gapa topup 10       # record €10 of new API credit
uv run gapa credit         # estimated remaining credit
uv run gapa bus [--date YYYY-MM-DD] [--quiet]   # run the bus check now
uv run gapa digest [--quiet]                    # (re)generate this week's digest
uv run gapa papers [--wait]                     # pick this week's papers and send the summary batch
uv run gapa notify-test    # check notifications work
uv run gapa db-check       # upgrade the database if needed and check its structure
```

Logs are written to `data/logs/server.log` and `data/logs/tick.log`.

### Demo data

`uv run python scripts/seed_demo.py` builds a database with eight weeks of synthetic gym sessions
(a push / pull / legs split with gradual progress, a declining biceps and legs skipped lately, saved at
varied times of day, a cut then a bulk, and weekly check-ins with body weight) and
about ten weeks of expenses in `demo-data/` (git-ignored, fixed random seed, refuses the real
`data/` folder). Run the app on it with
`GAPA_DATA_DIR=demo-data uv run uvicorn gapa.app:app --port 8799`. Your real data is not touched.

### Known limits

- The bus check relies on news coverage. A small stoppage announced very late may not be in the
  headlines by 21:00.
- API credit is an estimate: the API doesn't let a key read the account balance.
- Semantic Scholar's free API is rate limited; when it refuses, papers are scored without citations.
- "Just opened" means at least 10 minutes without a tick, so very short naps don't count.
- Prices for older models in `pricing.py` partly assume the usual cache-read ratio. Edit the
  table when prices change.

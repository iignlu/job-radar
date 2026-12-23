# job-radar

A job-alert bot for graduate and junior software and data roles in Saudi
Arabia. It reads employers' own hiring boards and your LinkedIn job-alert
emails, filters them, and pushes each match to Telegram with the reason it
matched and an apply link. It can also send you a private copy of the few that
fit your own profile (see [Picks](#picks)).

Runs on the GitHub Actions free tier. **Standard library only** — no `pip
install`, anywhere, ever.

---

## Sources

| Source | What it is | Status | Quota |
|:--|:--|:--|:--|
| **LinkedIn alerts** | LinkedIn job-alert emails read from your own mailbox over IMAP | on when `IMAP_USER` and `IMAP_PASSWORD` are set | free |
| **ATS boards** | Employers' own hiring systems: Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable | on | free, unmetered |
| **JSearch** | The [JSearch API](https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch) over Google for Jobs | **off** (`ENABLE_JSEARCH = False`) | ~200 requests/month, free plan |

Sources are additive and independently optional. JSearch is off because it
supplied about 1% of postings while its quota capped how often the bot could
run. Most matches come from the LinkedIn alerts: in a check on 22 December 2026
they supplied 59 of the 61 postings that passed the filters.

### Why we don't scrape LinkedIn

LinkedIn has no public jobs API. The endpoints its own web app calls are
private, unversioned, and actively defended: hitting them from a script is a
reliable way to get your account restricted or permanently banned, and the
markup changes often enough that a scraper is broken more weeks than it works.

The legitimate route to the same postings is a **LinkedIn job alert**: mail you
asked LinkedIn to send you. It arrives in your inbox by design, and reading your
own mail breaks nothing.

### Why ATS boards

An aggregator's apply link increasingly leads to a signup wall or a paid plan,
so a posting can match perfectly and still be unapplicable. An ATS board is the
employer's own hiring system, so every link from it *is* the company's
application form. The endpoints are public, unauthenticated and free, and roles
usually appear on a company's own board before an aggregator indexes them.

The watchlist is `config.ATS_BOARDS`, and only boards confirmed by
`tools/probe_ats.py` belong in it — a guessed slug returns the same empty
result as a company with no openings, which is a source that silently finds
nothing forever. To confirm a new company, add it to `config.ATS_COMPANIES` and
run the **probe-ats** workflow (or `python tools/probe_ats.py <slug>` locally).

---

## Setup

### 1. Telegram bot

1. Message [@BotFather](https://t.me/BotFather) and send `/newbot`.
2. Pick a name and a username. BotFather replies with a token that looks like
   `123456789:AAH...`. That is `TELEGRAM_TOKEN`.
3. **Send your new bot any message** — say "hi". This matters: Telegram will
   not reveal a chat id until the chat exists, so skipping this is the single
   most common setup failure.
4. You do **not** have to look up your chat id. If `TELEGRAM_CHAT_ID` is unset,
   the bot derives it from `getUpdates` itself on every run.

   To pin it explicitly (more robust — `getUpdates` only retains ~24h of
   history), run:

   ```bash
   python -m jobradar --resolve-chat-id
   ```

   or open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and
   read `result[0].message.chat.id`.

5. *(Optional)* **Sending to a shared group or channel.** Add the bot to it,
   check that it can post there, and set `TELEGRAM_CHAT_ID` to that chat:

   ```bash
   python -m jobradar --check-chat @yourgroup
   ```

   Then set `TELEGRAM_ADMIN_CHAT_ID` to your own private chat id. Health notes,
   failure alerts and your [picks](#picks) go there instead of to everyone.
   Without it, health notes and failure alerts go to the group and there are no
   picks.

### 2. RapidAPI key *(only if you turn JSearch on)*

Skip this with the shipped config. To use JSearch, subscribe to the **Basic
(free)** plan of the [JSearch API](https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch),
save the `X-RapidAPI-Key` value as `RAPIDAPI_KEY`, set
`ENABLE_JSEARCH = True`, and read [Quota](#quota) first.

### 3. LinkedIn alerts over IMAP *(optional, but most matches come from here)*

1. On LinkedIn, save a job search and turn its **alert** on. Tune it there —
   role, location, experience level — because the bot trusts that tuning (see
   [Pre-filtered sources](#pre-filtered-sources)).
2. Give the bot read access to the mailbox those alerts land in:
   - `IMAP_USER` — the mailbox address
   - `IMAP_PASSWORD` — on Gmail this must be an **App Password**
     (Google Account → Security → 2-Step Verification → App passwords),
     **never** your account password
3. Non-Gmail mailboxes: set `config.IMAP_HOST`.

Leave either variable unset and the source stays off.

Alert-mail HTML changes without notice, so before relying on it, look at what
the parser actually sees:

```bash
python -m jobradar --dump-linkedin
```

It prints alert subjects and, when parsing fails, raw email markup. The Actions
logs of a public repo are public, so the command refuses to run there: use your
own computer.

### 4. Local config

```bash
cp .env.example .env
# then fill in the values you want
```

`.env` is gitignored. Never commit it.

### 5. Try it without sending anything

No credentials needed — fixture postings, no network, no quota:

```bash
python -m jobradar --demo --dry-run --show-rejected
```

Check your credentials are actually good:

```bash
python -m jobradar --doctor
```

It also checks `RAPIDAPI_KEY`. With JSearch off, ignore a `FAIL` on that line.

Then a real dry run against the live sources:

```bash
python -m jobradar --dry-run --show-rejected
```

### 6. Ship it

Push to GitHub, then add the secrets. A public repo works, because credentials
stay in Actions secrets, but two things are then visible to anyone: the run
logs, and `seen.json`, which holds the cached chat id.

| Secret | Needed for |
|:--|:--|
| `TELEGRAM_TOKEN` | everything (required) |
| `TELEGRAM_CHAT_ID` | where matches go; recommended, see step 1 |
| `TELEGRAM_ADMIN_CHAT_ID` | your private chat: picks, health notes, failure alerts |
| `IMAP_USER`, `IMAP_PASSWORD` | LinkedIn alerts, see step 3 |
| `RAPIDAPI_KEY` | JSearch only, which is off |

In the browser: **Settings → Secrets and variables → Actions → New repository
secret**, then **Actions → job-alerts → Run workflow**. Or with the `gh` CLI:

```bash
gh secret set TELEGRAM_TOKEN     # repeat for each secret you need
gh workflow run job-alerts
```

Scheduled runs only fire from the repository's **default branch** — if you
push this to a side branch, either merge it to the default branch or change
the default in Settings, or the cron will never trigger.

---

## Quota

Nothing in the shipped config is metered. This applies only if you turn JSearch
on: its free plan allows roughly **200 requests/month**, and one request is one
query on one run.

| queries | runs/day | working days | requests/month | free tier? |
|--------:|---------:|-------------:|---------------:|:-----------|
| 2       | 5        | 22           | **220**        | no: the current schedule is over the limit |
| 2       | 4        | 22           | 176            | yes, tight |
| 2       | 3        | 22           | 132            | yes |
| 3       | 3        | 22           | 198            | yes, no headroom |

So enabling JSearch means removing at least one slot from the cron as well.

---

## Schedule

`.github/workflows/jobs.yml` runs at `17 2,4,6,8,10 * * 0-4` UTC, Sunday to
Thursday (the Saudi working week):

| UTC   | Riyadh (UTC+3) |
|------:|---------------:|
| 02:17 | 05:17 |
| 04:17 | 07:17 |
| 06:17 | 09:17 |
| 08:17 | 11:17 |
| 10:17 | 13:17 |

**Those are requested times, not delivery times.** GitHub's free scheduler drops
and delays runs. From 7 October to 22 December 2026, 89 of 275 slots ran,
usually one or two a day and often hours late; 11 of the 89 started after 21:00
or overnight in Riyadh. Adding slots does not help: going from three to five
moved the runs that actually land from 1.5 to 1.6 a day. A dropped slot delays
matches rather than losing them, because nothing is marked seen until it is
sent.

A run normally takes about a minute. The bot is stopped after 11 minutes, which
leaves time to save its state and report the failure before the whole job is
cancelled at 15. The mailbox read gives up after 60 seconds of silence and is
tried twice.

The workflow also takes manual runs (**Actions → job-alerts → Run workflow**):

| Input | What it does |
|:--|:--|
| `limit` | raise or lower the message cap for this run |
| `explain` | judge every posting on offer and group the verdicts; sends nothing |
| `say` | post one message to the chat instead of running |
| `check_chat` | check that the bot can post to a chat or channel |
| `probe_ats` | look for live hiring boards across the watchlist |
| `date_posted`, `probe_jsearch` | JSearch only |

---

## CLI

```
python -m jobradar [options]

--dry-run                     print matches instead of sending; do not write state
--show-rejected               log every rejected posting and the layer that dropped it
--date-posted {all,today,3days,week,month}
                              override config.DATE_POSTED (JSearch only)
--limit N                     max messages this run (default 40)
--verbose                     debug logging
--demo                        use built-in fixture postings; no key, no network
--doctor                      check credentials and connectivity, then exit
--dump-linkedin               print the structure of your LinkedIn alert emails and exit
                              (refused on GitHub Actions)
--resolve-chat-id             print your Telegram chat id and exit
--explain                     show why each posting is or is not a match; sends nothing
--say TEXT                    send one message to TELEGRAM_CHAT_ID and exit
--check-chat CHAT_ID          verify the bot can post to a chat or channel, then exit
--probe-jsearch               test JSearch parameters and exit (~5 requests)
```

---

## How filtering works

Seven layers, cheapest first, in `jobradar/filters.py`. The order is the point:
a string check over a title costs almost nothing, a regex sweep over a
4000-character description costs more, so the layers that reject the most for
the least run first.

1. **Title exclusions** — `senior`, `lead`, `principal`, `manager`, … This is
   the layer that actually removes senior roles. A description will mention
   "senior stakeholders"; a title does not lie about its own level. Short terms
   such as `cto`, `sr` and `head` live in `EXCLUDE_TITLE_WORDS` and match whole
   words only, because `cto` is also inside "contractor".
2. **Freshness** — drops postings older than `MAX_AGE_DAYS` (14). Costs one
   date parse, so it runs before any description scanning. Postings with no
   date at all are kept: an unknown date is not evidence of staleness.
3. **Working arrangement** — on-site and full-time. Remote and hybrid are
   dropped by flag or by title only, never by description, since a description
   saying "this role is not remote" would otherwise reject itself. The
   full-time check applies only when the source states a type, because most ATS
   boards omit it. `INTERN` and `TRAINEE` are deliberately allowed — تمهير and
   graduate programmes are routinely tagged that way.
4. **Body exclusions** — literal `5+ years` … `10+ years`, `at least 5 years`.
5. **Role and level** — the role term must be in the **title**
   (`software engineer`, `data analyst`, `power bi`, `مطور`, …). Descriptions
   are unreliable: on an employer's board every posting repeats the same
   graduate-scheme boilerplate, which let through Customer Care Advisor and
   Fraud Investigator. Level terms (`graduate`, `junior`, `تمهير`, …) are
   enrichment only — they can explain a match but never cause it. The first
   four hits become the "why it matched" line in your Telegram message.
6. **Parsed experience** — a regex sweep for `N+ years`, `N-M years`, `N yrs`,
   `N سنوات`. Takes the **first** number of a range and the **minimum** across
   the description. Descriptions are full of unrelated numbers ("3 year
   contract"), and a false rejection costs an opportunity while a false
   acceptance costs three seconds.
7. **Geography** — only when `CITIES` is non-empty; remote roles pass anyway if
   `ALLOW_REMOTE`.

Everything is tunable in `jobradar/config.py`. That is the only file you should
need to edit to change what you get alerted about.

### Pre-filtered sources

Sources named in `config.PRE_FILTERED_SOURCES` skip layer 5 only. A LinkedIn
alert is the result of a saved search you already tuned, and the alert mail
carries no description for the keyword layers to read anyway.

Skipping is deliberately narrow: seniority, freshness and working arrangement
still apply, because those express what *you* will accept and no upstream
search knows them. Dedup and the per-run cap also still apply, so a
pre-filtered source cannot spam you.

### Picks

A shared group and the person running the bot want different things. The group
stays broad; **picks** are an extra copy of the few jobs that fit one profile,
sent only to `TELEGRAM_ADMIN_CHAT_ID` and headed "⭐ Fits your profile". Nothing
is removed from the group.

A job becomes a pick when it was delivered to the group, its title contains a
term from `PICK_TITLE`, and it contains none from `PICK_SKIP`. Both lists match
whole words and live in `config.py`; edit them to fit your own profile.
`--explain` lists what would be picked right now.

There are no picks when `SEND_PICKS = False`, or when the admin chat is missing
or the same as `TELEGRAM_CHAT_ID`. A pick that fails to send is logged and not
retried, since the job itself is already in the group.

---

## Message format

Each alert carries the title, company, location, why it matched, and an apply
link. When a posting offers the employer's own careers page or ATS,
`PREFER_DIRECT_APPLY` leads with that instead of the aggregator link, since
aggregator links increasingly sit behind a signup or a paid plan. Up to
`MAX_ALTERNATE_APPLY_LINKS` (3) other routes are listed underneath, so a gated
primary link is never a dead end.

Every message ends with a footer set by `config.SIGNATURE`:

```
— Abdullah Alshehri's Job Radar
```

Change the string to reword it, or set it to `""` to switch it off. It is
HTML-escaped on the way out, so `&`, `<` and apostrophes are safe to type
literally.

---

## Behaviours worth knowing

**First run doesn't alert.** When `seen.json` is missing, every posting in the
window looks new — sending them individually means fifty notifications and a
muted bot. Instead the bot marks them all seen, sends one summary, and stops.
Real alerts start on the second run.

**Overflow is deferred, not dropped.** At most `MAX_MESSAGES_PER_RUN` (40) go
out per run, newest first, paced by `notify.SEND_PAUSE_SECONDS` (3.2s, about
18.75/minute) to stay under Telegram's ~20-per-minute limit to one chat. The
cap and the pause have to change together. The rest are deliberately *not* marked seen, so they
come back through the pipeline next run and arrive then. You get a short
"N more deferred" note so you know they are queued.

**State lives in git.** `seen.json` is committed back by the workflow after
each run, capped at `MAX_SEEN_KEYS` (4000) so it stays cheap to commit. No
database, and the commit history doubles as a log of what the bot noticed and
when.

**Silence is checked, not trusted.** The bot's normal output on a quiet day is
nothing at all — which is also what a total outage looks like. `watchdog.yml`
runs on its own separate schedule and asks the one question `jobs.yml` cannot
ask about itself: when did the bot last do anything? `seen.json`'s timestamp
answers it, twice a day. Both workflows depend on GitHub's scheduler, though, and
the watchdog can itself run hours late, so a run that ends a silence longer than
`WATCHDOG_MAX_SILENCE_HOURS` (20, not counting Friday and Saturday) reports it
too.

A run that fails, times out, is cancelled or cannot save its state reports to
the admin chat. After `HEARTBEAT_AFTER_SILENT_RUNS` (8) runs in a row with
nothing to send, the bot says so and lists what each source returned.

**An empty source and a broken one are different results.** No recent alert mail
is normal, and the run stays green. A refused login, a mailbox that cannot be
read twice in a row, or alert mail with no jobs in it fails the run and tells
the admin what to fix. The other sources are still delivered.

**An interrupted run does not start over.** Each message is recorded as soon as
Telegram accepts it, and the state is committed even when the run was stopped,
so the next run continues from there. Delivery is at least once: Telegram has no
way to recognise a repeat, so a run killed in the instant between sending and
recording repeats that one message. Recording first would risk losing a job
instead.

---

## Layout

```
jobradar/
  __init__.py
  __main__.py        python -m jobradar
  cli.py             orchestration: fetch -> dedup -> filter -> deliver
  config.py          every tunable, with comments
  filters.py         the seven layers + the years parser
  http.py            urllib JSON client, retries 429/5xx only
  liveness.py        how long the bot has been quiet, weekends excluded
  log.py             logging setup
  notify.py          Telegram formatting and delivery
  state.py           SeenStore — seen.json
  sources/
    __init__.py
    base.py          Job dataclass + Source ABC
    jsearch.py       JSearch (RapidAPI), off by default
    ats.py           employer ATS boards, six providers
    linkedin_email.py  LinkedIn job alerts over IMAP
    demo.py          fixture source for --demo, and a worked extension example
tests/
  test_filters.py    filters, picks, message format
  test_state.py      seen.json, delivery, heartbeat
  test_reliability.py  source failures, interrupted runs, workflow steps
  test_jsearch.py    JSearch client
tools/
  probe_ats.py       find which ATS provider a company uses
  probe_workday.py   measure which companies are reachable on Workday
  watchdog.py        dead-man's switch: when did the bot last run?
.github/workflows/
  jobs.yml           the scheduled alert run
  probe-ats.yml      manual ATS discovery run
  watchdog.yml       liveness check, on its own schedule
  tests.yml          every tests/test_*.py on push and PR
```

Each test file is a plain script with no test runner: `python tests/test_state.py`.

## Adding a source

`build_sources()` in `cli.py` is the extension point. Everything downstream
consumes `Job`, so a new source is purely additive: subclass `Source`,
normalise into `Job`, append it to the list. `sources/demo.py` is written as a
worked example.

Adding an employer usually needs no code at all — probe the company with
`tools/probe_ats.py` and add the confirmed `(name, provider, slug)` row to
`config.ATS_BOARDS`.

## License

MIT — see [LICENSE](LICENSE).

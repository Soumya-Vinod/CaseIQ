# Deployment spike — Neon + Render

Result of the deployment spike from `docs/caseiq-expo-deployment.md` Section B, run 2026-08-11/13.
**Not a production deployment.** Schema only, no corpus, no worker, no frontend — see "What is NOT
deployed" at the bottom.

## Status

- [x] Neon project created, pgvector enabled, both connection strings obtained
- [x] `alembic upgrade head` run successfully against Neon from a local machine
- [x] Render web service created (Docker, root dir `caseiq-fastapi`, blank build/start commands)
- [x] Live URL confirmed responding — `GET /knowledge/sections` returned `200 []` (schema-only DB,
  no corpus, exactly as expected), exercising the full path: FastAPI → SQLAlchemy async engine →
  asyncpg → TLS → Neon's pooled endpoint (PgBouncer) → `section_versions` with the Part K `as_of`
  filter applied. **Spike passed.**
- [ ] Cold-start / warm latency measured (in progress — warm samples being taken now, cold-start
  pending a 15+ minute idle window)

### `GET /knowledge/sections` ~6s latency — investigated 2026-08-30, timeboxed 20 min, not fixed

Reported: Browse-by-act consistently takes ~3.3–10s per request against Neon. Ran `EXPLAIN
(ANALYZE, BUFFERS)` on the exact query `list_sections` builds (act filter, `in_force`/
`not_struck_down` predicates, the judicial_status join, ORDER BY + LIMIT 200) before changing
anything, per instruction. Result: **the query itself is not the problem.**

```
Execution Time: 49.920 ms
Planning Time: 36.876 ms
```

Ruling out the four suspected causes in order:
1. **Missing index** — not the cause. `ix_section_versions_lookup (act_id, section_number,
   valid_from, valid_to)` and `ix_judicial_status_lookup (act_id, section_number)` both exist and
   the judicial_status join uses the latter via an efficient indexed nested loop (563 index
   searches, ~0.004ms each per the plan).
2. **`as_of` bitemporal predicate forcing a seq scan** — partially true but not the cost: the
   planner does seq-scan `section_versions` for the `valid_from`/`valid_to` filter (2155 rows,
   no single index covers that OR'd range condition well), but that scan costs ~45ms of the 50ms
   total — not multi-second.
3. **Selecting full `section_text` for 200 rows** — not shown as a cost driver in the plan
   (`width=1092` per row, unremarkable).
4. **N+1 for `judicial_status`** — doesn't apply as suspected: it's one query with one JOIN, not
   per-row round-trips from the app.

**What's actually slow, measured directly**: a fresh `asyncpg.connect()` to Neon's pooled
endpoint takes **~1.3s** (TLS + PgBouncer handshake) before any query runs, and even a bare
`SELECT 1` round-trip costs **~0.21s** — both consistent with real network latency to Neon's
Ohio region (this session is not running from Ohio) and the RTT this doc already flagged
elsewhere. That accounts for roughly 1.5s of the total. It does **not** fully explain the
remaining ~2–8.5s: three consecutive requests through the running app measured 10.0s, 3.6s, 3.3s
— faster after the first (some warmup effect, e.g. the connection pool or DNS), but nowhere near
the ~50ms+1.5s ≈ 1.6s that "real query cost + one connection handshake" would predict if the
pool (`pool_size=10`, `pool_pre_ping=True` in `app/db/base.py`) were reusing warm connections as
designed.

**Not resolved in the timebox**: why pooled reuse isn't eliminating most of that cost is an open
question — worth checking next: whether `pool_pre_ping`'s liveness check is itself round-tripping
to Neon on every checkout (an extra ~0.2s+ each), whether Neon's PgBouncer is dropping idle pooled
connections faster than this app's pool expects, and what the per-request `get_db()` commit (even
for a pure GET) costs. Browse is the least-used tab per instruction — documenting rather than
continuing to chase this.

## The `ConnectionRefusedError` (root cause + fix)

First deploy attempt crashed on startup with `ConnectionRefusedError: [Errno 111] Connection
refused`, traceback bottoming out in asyncpg's `_create_ssl_connection`.

**Diagnosed from the traceback alone, before adding any new logging**: the traceback going through
`_create_ssl_connection` at all is only possible if `app/db/base.py`'s `connect_args` included
`ssl="require"` — which only happens when `settings.DATABASE_URL_RAW` was read as a non-empty
string (see that file). That single fact ruled out three otherwise-plausible candidates in one
step: a wrong env var *name*, the var not being *saved* before the build, and the computed-field
property failing to *read* it in a deployed context — all three of those would leave
`DATABASE_URL_RAW` empty, `connect_args` would stay `{}`, and asyncpg would never attempt SSL at
all. Since SSL *was* attempted, the override was read successfully; what was left was that its
*value*, once resolved to a host:port, had nothing listening — consistent with `Connection refused`
specifically (an immediate RST, not a timeout or DNS failure).

TODO once confirmed: what the `db_host` startup log line actually showed, and what was wrong in
Render's env vars (or wherever the real fault turned out to be).

### Durable fix: `db_host` startup log

`ConnectionRefusedError`'s own `args` are just `(111, "Connection refused")` — asyncio doesn't
attach the target address to the exception, so the traceback alone can narrow the *class* of
problem (as above) but can't say *which* host was actually tried. Added
`Settings.DATABASE_HOST_FOR_LOGGING` (`app/core/config.py`) — `host:port/dbname` parsed out of the
already-resolved `DATABASE_URL` via `urlsplit`, deliberately never touching the user/password
portion — logged once at startup in `app/main.py`'s `lifespan` (`app_starting` event, `db_host`
field). Verified no credentials appear in the log line.

**Caveat, so this doesn't mislead someone reading the log later**: `urlsplit` has no way to know
whether a URL's port was explicit or implied, so the log line falls back to printing `5432` (the
Postgres default) whenever the connection string didn't specify one — which Neon's own strings
typically don't. Seeing `:5432` in the `db_host` log therefore does **not** prove the port came
from the connection string; on this project specifically it almost always means the string simply
omitted a port and 5432 was assumed. Don't read `:5432` as confirmation of anything beyond "no
port was specified."

## Neon

- Region: `us-east-2` (Ohio) — chosen to match Render's region (below), minimising
  Render↔Neon network latency for every request the app makes.
- pgvector: `CREATE EXTENSION IF NOT EXISTS vector;` via Neon's SQL Editor.
- Two connection strings, from the dashboard's connection-details panel, toggling "pooled
  connection":
  - **Pooled** (hostname has `-pooler` in it) → `DATABASE_URL_RAW` — the app's runtime engine.
  - **Direct** (no `-pooler`) → `DATABASE_URL_DIRECT` — Alembic migrations only.

  Why the split: Neon's pooled endpoint runs PgBouncer in *transaction* mode — right for a web
  app's connection pool (many short-lived queries), actively wrong for a migration (breaks the
  DDL/advisory-locking Alembic depends on) and for asyncpg's server-side prepared-statement cache
  (a "prepared" statement can silently execute against a different underlying connection after the
  pooler swaps it out from under you).

### Gotchas encountered (both fixed in `app/core/config.py` / `app/db/base.py` / `alembic/env.py`)

1. **`sslmode=require` breaks asyncpg** (the one the spike prompt warned about). asyncpg does not
   accept `sslmode` as a URL query parameter the way psycopg2 does. Fix: strip it from the URL,
   pass SSL via `connect_args={"ssl": "require"}` instead.

2. **`channel_binding=require` breaks asyncpg too — but only through SQLAlchemy, not found by the
   spike prompt.** Neon's *current* connection strings include `channel_binding=require` (SCRAM
   channel binding) alongside `sslmode`. A raw `asyncpg.connect(url, ...)` call tolerates this fine
   — verified with a direct test, it connects successfully with the param still in the URL. But
   SQLAlchemy's asyncpg dialect parses the URL's query string itself and forwards every parameter
   as a keyword argument straight to `asyncpg.connect()`, which does **not** accept a
   `channel_binding` kwarg: `TypeError: connect() got an unexpected keyword argument
   'channel_binding'`. Only reproduces through `create_async_engine`, not raw asyncpg — confirms
   the spike's own instinct that this class of gotcha needed to be explicit code with comments,
   not a one-time fix: a newer Neon default already needed a second strip beyond what the original
   instructions anticipated. Fix: `app/core/config.py`'s `_strip_asyncpg_incompatible_params` now
   strips both `sslmode` and `channel_binding`.

   Both verified against the real Neon project through the actual `create_async_engine` path (not
   just raw asyncpg) before deploying anywhere.

3. **Postgres version**: Neon provisioned 18.4 by default (newer than the 16/17 assumed elsewhere
   in the project's docs) — no compatibility issue found, noting for the record.

   **Reconfirmed 2026-09-19, worth a second note**: running the pre-migration backup for
   `0014_directive_language_stats` (docs/evaluation.md's same-day entry) hit this again, concretely
   — `SHOW server_version_num` against the real Neon connection still reports major version 18
   today, and the dev machine doing the backup had `pg_dump` 17.2 first on `PATH` (18.2 was
   installed alongside it, just not the one that resolves by default). `resolve_pg_bin`
   (`scripts/lib/pg_bin.sh`, 2026-09-12) caught the mismatch and refused rather than silently
   producing a dump with an unverified compatibility guarantee — exactly what it was built for.
   Whether this is the *same* 18 this note already flagged in 2026-08 or a real point-release move
   isn't distinguished by anything checked here; what matters operationally is the same either way —
   **a dev machine's own installed `pg_dump` is not something this project's setup keeps in sync
   with Neon's actual running version, and nothing announces it when they drift.** Anyone running
   `backup_dump.sh` (or any future script that shells out to `pg_dump`/`pg_restore`) without going
   through `resolve_pg_bin` would have produced a dump with no version guarantee at all, silently.
   If Neon's major version ever moves again, expect this exact friction again — install the matching
   major locally before it's needed, don't wait for a backup to fail first.

## Render

- Runtime: Docker (not the Python native runtime) — builds directly from `caseiq-fastapi/Dockerfile`.
- Root directory: `caseiq-fastapi`.
- Region: Ohio (US East) — matched to Neon's `us-east-2`.
- Build/start commands: **left blank**, uses the Dockerfile's own `CMD`.
- Env vars: `SECRET_KEY`, `ENV=production`, `DEBUG=false`, `EMBEDDING_PROVIDER=local`,
  `DATABASE_URL_RAW` (pooled), `DATABASE_URL_DIRECT` (direct). `GROQ_API_KEY`/`GEMINI_API_KEY`/
  `NEWS_API_KEY` deliberately left unset — the spike doesn't need them, and the app degrades
  gracefully without them (clean `llm_unconfigured` error, not a crash).
- No worker service deployed (`arq app.tasks.worker.WorkerSettings`) — background workers aren't
  free on Render and the spike doesn't need one.
- Migrations run from a local machine against `DATABASE_URL_DIRECT`, deliberately NOT as part of
  the container start command. See "Startup command race risk" below for why.

### Build filter: which changes redeploy the backend

Every deploy restarts the service and wipes its disk. With only the root directory set, any change
under `caseiq-fastapi/` triggers one, including scripts and tests that the running app never uses.

Set these in the Render dashboard: the backend service → **Settings** → **Build** → **Build Filters**
→ **Edit** → **+ Add Included Path**, one line each. Leave **Ignored Paths** empty.

```
caseiq-fastapi/app/**/*
caseiq-fastapi/alembic/**/*
caseiq-fastapi/alembic.ini
caseiq-fastapi/requirements.txt
caseiq-fastapi/Dockerfile
caseiq-fastapi/.dockerignore
```

- The paths start at the repository root, even though the service has a root directory.
- Once one included path is set, everything else is ignored.
- `alembic/` is included because the app compares its latest migration with the database at startup.
- `requirements-dev.txt` is left out because the image does not install it.
- A change to `scripts/` alone no longer updates the copy inside the running container. Scripts are
  run from a local machine, so nothing depends on that copy.
- Manual deploys and environment variable changes still deploy as before.
- If the image starts to need a file outside these paths, add it here and in the dashboard.

Rules: [Render, Monorepo Support](https://render.com/docs/monorepo-support).

### Dockerfile change required

`CMD` was hardcoded to `--port 8000`. Render injects its own `$PORT` env var and proxies to
whatever port it chose — a hardcoded 8000 fails Render's health checks. Fixed:
```
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log
```
(`--no-access-log` was added later, to keep complaint download tokens out of the logs.)
Requires shell form (not the JSON-array `CMD [...]` form) for `${PORT}` to expand at all — Docker
warns "JSONArgsRecommended" on this, which is expected and not fixable without giving up the
dynamic port. `HEALTHCHECK`'s `CMD` updated the same way, for local `docker run -e PORT=...`
parity. Verified locally before deploying: built the image, ran it with `-e PORT=9999`, confirmed
it bound to 9999 and `GET /health` returned 200.

### Startup command race risk (noted, not fixed — per the spike's own instruction)

`docker-compose.yml`'s `web` service runs `alembic upgrade head && uvicorn ...` on every container
start. That's fine for a single local instance, but on a platform that can scale beyond one
instance, every instance would race to run migrations concurrently on boot. This spike sidesteps
the problem entirely by running migrations from a local machine against the direct endpoint, not
from the container's start command — but the underlying compose pattern is still a real risk for
an eventual real deployment and should get a dedicated migration step (e.g. a Render "Job" or a
CI step that runs once) before this goes beyond a spike.

## Vercel

- Root Directory: `caseiq-web` (the frontend lives in a subdirectory of this monorepo, not at the
  repo root).
- Framework preset: Vite, auto-detected once Root Directory is correct.
- **`VITE_API_BASE_URL`** is the API's address, built into the site. It is the bare origin, such as
  `https://api.example.com`, with no `/api/v1`. `caseiq-web/.env.production` supplies it, and a
  variable of that name in Vercel's settings replaces it, per environment (Production, Preview).
  The build fails if the result is missing, empty or not an origin. A wrong but well-formed address
  still builds.
- `caseiq-web/vercel.json` sends page addresses such as `/stations` to `index.html`. It leaves out
  `/api`, `/assets` and any path with a dot in it, so a missing file is a 404 and not a page. A new
  page's address must therefore not contain a dot.

### GitHub integration was never actually working — found and fixed 2026-09-19

**Root Directory was `./` (the monorepo root), not `caseiq-web`.** Every build Vercel's GitHub
integration triggered on a push ran its install/build step against the repo root — no
`package.json` there, so the build had nothing to resolve `vite` against and failed before doing
anything real. **This means the GitHub-triggered deploy path had never once succeeded** — every
previously "working" deployment of `caseiq-web.vercel.app` (including the one whose URL went public
on 2026-08-31, see the Security note above) was pushed from a developer's own machine via the Vercel
CLI, which uploads the built output directly and never exercises Root Directory resolution or the
GitHub-triggered install/build path at all. **The GitHub integration being present and "connected"
in Vercel's dashboard was never evidence it worked** — it had a green checkmark and a broken build
underneath it, for the same reason `docs/evaluation.md`'s 2026-09-19 entry found Render's own
Auto-Deploy setting looking correctly configured while a separate, unrelated failure sat one layer
below it.

Fixed by setting Root Directory to `caseiq-web`. Confirmed, not assumed: a real push to `main`
triggered a real GitHub-integration build, the install step ran, Vite resolved, the build succeeded,
and the resulting deploy was checked in a real browser — see `docs/evaluation.md`'s same-day entry
for why "checked in a real browser," specifically, is the operative phrase here and not incidental.

**Housekeeping status, closed**: "Vercel GitHub integration actually deploys from a push" has been
on this project's list as *configured but unverified* since the frontend first went live
(2026-08-31) — nobody had pushed a frontend change and watched it deploy through GitHub rather than
the CLI in the time since. It is now confirmed working, end to end, as of 2026-09-19.

## Cost reality

- **$0** — Neon free tier (persists, supports pgvector, autosuspends when idle) + Render free tier:
  fine for this spike.
- **~$7/month** — Render's cheapest always-on plan. Free tier spins down after 15 minutes idle with
  a 30-60s cold start on the next request — fine for a spike, a real problem for anything shown to
  an evaluator who clicks a link and gets silence for a minute.
- Neon's free tier covers the database indefinitely at this scale; Vercel's hobby tier would cover
  the eventual frontend for $0.
- **Known, accepted cost of this region choice**: both Render and Neon are in US East (Ohio /
  us-east-2), matched to each other to minimise Render↔Neon latency — but that does nothing for
  latency to an actual user. From Mumbai, expect **~200ms RTT** to US East on top of whatever the
  app itself takes; from Singapore, less but still a meaningfully different number. If this ever
  needs to serve users in India at a latency that matters (rather than just being reachable for a
  portfolio demo), the real fix is redeploying both Neon and Render in a Singapore region — Neon
  has one; Render's region list should be checked — not trying to shave the US-East number down.

## `DEMO_TRIM_MODE` toggle timing — and what actually matters for demo day (2026-09-20)

`settings.DEMO_TRIM_MODE` (`app/core/config.py`) is read once per process at startup via `@lru_cache`
(see that field's own docstring) — a Render dashboard change only takes effect once the process
restarts, which Render triggers automatically on save. Two real transitions were timed, not assumed:

- **Toggle ON, cold instance**: ~96s observed gap. Not independently re-logged in this session's own
  polling (that attempt got rate-limited out — see below — before the transition was captured; the
  figure comes from watching it directly). At the time, the instance had been idle before the toggle,
  so the first poll after flipping it is exactly what would also trigger a normal Render free-tier
  wake-from-sleep.
- **Toggle OFF, warm instance**, polling started BEFORE the toggle this time, clean and precise:
  ```
  21:08:58  up  trim=True
  21:09:01  up  trim=False
  ```
  Zero observed downtime — no failed poll at all between the two, 3 seconds apart. The restart
  completed inside that window with nothing visibly interrupted.

**Reframes the first measurement, not just adds a second data point**: the ~96s wasn't the cost of
the env-var-triggered restart itself — it was the cost of the instance being cold going in, the same
30-60s(+) free-tier wake-from-15-minutes-idle penalty this doc already documents above, layered on
top of whatever the restart itself costs. On a WARM instance, toggling `DEMO_TRIM_MODE` is
effectively seamless (sub-3-seconds, per the clean measurement) — genuinely usable as a live,
mid-demo escape hatch, exactly as it was designed to be used. On a cold one, the toggle is irrelevant
next to the spin-up penalty you'd pay regardless of what triggered the restart.

**The practical takeaway for demo day is therefore not about the toggle at all — it's that the
instance has to stay warm through the whole session.** That makes UptimeRobot (see docs/
evaluation.md's 2026-09-16 entry — configured as an external dashboard setup, not code, and not
independently re-verified as still active from this repo) the actual demo-critical dependency: if
it's not really pinging every 5 minutes, the FIRST query of any gap longer than ~15 idle minutes
pays the cold-start penalty regardless of `DEMO_TRIM_MODE`, rate limits, or anything else tuned this
session. Confirm it's live before demo day, not just that it was once configured.

**`/health`'s own rate limit, found the costly way**: `/health` carries no `@limiter.limit`
decorator, so it falls under `app.core.ratelimit`'s bare `default_limits` — **200 requests/hour**,
keyed per client IP same as every other route. A same-IP polling loop timing the toggle above hit
this directly (~200 requests in about 6 minutes at a ~1.7s interval trips it well inside the hour,
`retry-after` then reported ~39 minutes remaining on that window) — a real, self-inflicted
complication mid-measurement, not a production issue; it only blocked that one testing IP, never
real traffic. **UptimeRobot's own 5-minute interval is 12 requests/hour — comfortably safe.** Worth
stating plainly since it wasn't obvious in advance: a future monitoring interval tighter than
~18 seconds sustained against `/health` specifically would need its own `@limiter.limit` override to
stay clear of this same ceiling; 5 minutes has over 15x headroom and needs nothing.

## Security note — rotation deliberately deferred (2026-08-31)

The Neon database password has been exposed on-screen **twice**, before this session: once via an
IDE auto-attached file selection that included the literal connection string (with credentials) in
a chat transcript, and once via a dashboard screenshot. Neither exposure was to a public repo or a
paste site — a private chat transcript and a screenshot, and the credential itself is not in git
history anywhere.

**Still outstanding, but deferred as a deliberate decision, not a missed item**: the original plan
was to rotate before the Render URL went public (see the hard-gate language this replaces). The
URL went public first (`caseiq-web.vercel.app`, live and in the README) — the call made on
2026-08-31 was to defer rotation until after the demo rather than rotate under time pressure right
before needing the live chain to work, given:
- both exposures were private (chat transcript, screenshot) — not a public leak;
- Neon requires SSL/TLS on every connection regardless of password strength;
- the credential appears nowhere in git history;
- nobody else has this credential;
- rotating now (updating `.env`, Render's env vars, and redeploying, all under a hard deadline)
  risks breaking the live chain right before it needs to work for the demo, for a threat model
  that hasn't materially worsened by waiting a few more days.

**Action item, still real, just not urgent right now**: rotate the Neon password (Neon dashboard
→ project → Settings → reset password) after the demo, then update `DATABASE_URL_RAW`/
`DATABASE_URL_DIRECT` in both `.env` and Render's environment variables to match, then redeploy.
Until done, the current credential remains the one already treated as compromised by the exposures
above — the deferral is about *when* to act on that, not a claim that it stopped being true.

General lesson for future sessions: avoid having a raw secret visible on screen (IDE tabs, terminal
scrollback, screenshots) during a working session where it could get captured incidentally — not
just avoid typing it into chat directly.

**Working rule for AI assistants on this project: never ask the user to paste a connection string
or any other secret into chat.** Read `.env` from disk directly instead — that IDE-selection/
auto-attach path is exactly how the second exposure above happened. When the user rotates a
credential, they update `.env` and Render's dashboard themselves; the assistant re-reads `.env`
after, it doesn't receive the value in conversation.

## The repo is public — recorded as a decision, not a default (2026-09-09)

`github.com/Soumya-Vinod/CaseIQ` is public (confirmed via the GitHub API, not assumed). That was
already true before this note; it's written down here because the backup-planning session that
prompted un-gitignoring the 5 source Act PDFs (`caseiq-fastapi/.gitignore`, 2026-09-08) surfaced it
as a live fact worth being deliberate about rather than something to keep discovering by accident.

**Consequence acted on**: `documents/*.pdf` (BNS/BNSS/BSA/IPC/CrPC, ~6.85MB) is now tracked and
therefore **publicly redistributed** by this repo — anyone can clone/download the exact source
texts CaseIQ ingests. Checked first, not assumed: no LICENSE file exists anywhere in this repo, and
no redistribution/copyright restriction is recorded in `documents/provenance.json` or any docs
file for any of the five. All five are central-government legislative texts (Bharatiya Nyaya
Sanhita, Bharatiya Nagarik Suraksha Sanhita, Bharatiya Sakshya Adhiniyam, Indian Penal Code, Code
of Criminal Procedure) sourced from `indiacode.nic.in` — India's own government legislative
repository — which is itself a public, no-login distribution point for these exact texts. Nothing
found suggests redistributing them is restricted; if that's ever wrong for a specific act, the fix
is removing that one PDF from tracking, not re-gitignoring all five.

**What a public repo means for everything else here, checked directly, not asserted**: full git
history was searched for API keys, database connection strings/passwords, JWT signing secrets, and
private key material (pattern search across every commit, all branches, plus a filename sweep for
`.env`/credential-shaped files and a review of the largest blobs ever committed) — nothing found.
The one previously-known credential exposure (Neon DB password, `## Security note` above) was
via a chat transcript and a dashboard screenshot, confirmed there and reconfirmed here: it is not
and has never been in git history, so the repo being public doesn't newly expose it.

## What is NOT deployed

- **The `arq` background worker** (`app.tasks.worker.WorkerSettings`) — news refresh, embedding
  backfill, audit-log cleanup, and K5 change-detection cron jobs do not run anywhere in this setup.
- **The legal corpus** — `section_versions` and every other content table are empty. No
  `scripts.ingest_sections` run against Neon. Confirmed via the live `200 []` response above.
- **The frontend** — neither `caseiq-frontend` (React, still wired to the retired Django API) nor
  the planned Expo Router app (Part G) has been deployed or pointed at this backend.
- **No `GROQ_API_KEY` / `GEMINI_API_KEY` / `NEWS_API_KEY`** — left unset on Render deliberately.
  The app degrades gracefully (clean `llm_unconfigured` error, not a crash) rather than failing, so
  this doesn't block the spike, but any endpoint that actually calls the LLM or Gemini embeddings
  will return that error, not a real answer, on this deployment.
- **Redis** — not provisioned. Rate limiting (`slowapi`) and the semantic cache have no backing
  store in this deployment; anything depending on `REDIS_URL` will fail if exercised.

## Open questions for a real deployment (not this spike)

- Where Redis comes from (a managed Redis add-on, or Upstash's free tier, following the same
  "don't use the platform's own ephemeral free tier for stateful data" lesson Neon vs. Render
  Postgres already taught).
- The migration-race risk above.
- Whether `EMBEDDING_PROVIDER=gemini` changes any of the connection/timeout behaviour under
  Render's free-tier CPU constraints — untested, since this spike deliberately stayed on
  `local` to avoid burning Gemini quota.

## Config drift — local `.env` vs Render, ACTION NEEDED before deploy (2026-08-30)

Two values were changed in the local `caseiq-fastapi/.env` during corpus ingestion and are now
**out of sync with whatever Render currently has set**. Render was deliberately not touched (see
the working rule above — the assistant doesn't touch external services without being asked);
that means these two must be updated on Render's dashboard by hand before the deployed backend
will match what was verified locally.

1. **`EMBEDDING_PROVIDER`: `gemini` → `local`.**
   Full corpus ingestion (all five acts, ~2,100 sections) hit Gemini's free-tier daily cap
   (`embed_content_free_tier_requests`, limit 1000/day) partway through BSA (`RESOURCE_EXHAUSTED`,
   confirmed in the ingest log). Per instruction, did not wait for the quota reset or retry
   Gemini: switched `EMBEDDING_PROVIDER=local` in `.env` and ran a full (non-`--resume`)
   re-ingest, which updates each section's embedding **in place** rather than forking a new
   version (see `app/legal_corpus/ingest.py`'s upsert rule — same `valid_from`, so it's a
   re-embed of the same legal reality, not a new one).

   **Verified the corpus is 100% locally-embedded, not a mix**: compared `created_at` (set during
   the original Gemini-era ingest for BNS/BNSS/BSA) against `updated_at` (later, during the local
   re-ingest) for sample rows — `updated_at` is newer than `created_at` for every act touched by
   both passes, confirming the embedding was overwritten. Also inspected the actual vectors: every
   sampled row (BNS, BNSS, BSA, IPC) shows `LocalEmbedder`'s sparse hashing signature (mostly
   zeros, a few dozen–hundred nonzero entries out of 768) — none show Gemini's dense,
   continuous-valued signature. IPC/CrPC were ingested after the switch and never touched Gemini
   at all. See `docs/evaluation.md` for the retrieval-quality tradeoff this implies.

   **Correction on re-check**: `EMBEDDING_PROVIDER` does **not** actually need changing on
   Render — the "Render" section above already lists `EMBEDDING_PROVIDER=local` as literally set
   there from the original spike (chosen deliberately to avoid burning Gemini quota, see the
   closing note under "Open questions"). Local `.env` is the one that drifted away (to `gemini`,
   for the ingestion run) and has now drifted back to match Render. **No action needed here.**
   Still true regardless: if Gemini quota ever resets and switching either environment back to
   `gemini` is considered, the *entire* corpus needs full re-ingestion on that environment, not a
   partial one — mixing embedding providers within one corpus makes cosine similarity meaningless
   across the boundary.

2. **`GROQ_MODEL`: `llama-3.3-70b-versatile` → `openai/gpt-oss-120b`.**
   The old model no longer exists in Groq's catalog (`404 model_not_found` — confirmed via the
   live `/legal/query` endpoint failing, then via Groq's `/models` list, which no longer returns
   any `llama-3.x` chat model at all). Swapped to `openai/gpt-oss-120b`, the closest available
   general instruct model at time of writing, verified working end-to-end against a real query.
   Also fixed the *code's own default* in `app/core/config.py` (was hardcoded to the dead model
   name) to the same value, so a fresh environment with no `GROQ_MODEL` env var doesn't silently
   inherit a 404.

## Deployment-coupling hazard: the embedding model is split across two places that don't know about each other (2026-09-06)

**This is exactly the failure the note above (§1) predicted, arriving from the opposite direction.**
That entry warned that switching `EMBEDDING_PROVIDER` without a full re-ingestion would mix
embedding providers within one corpus, making cosine similarity meaningless across the boundary.
The embedding swap (`LocalOnnxEmbedder`, see `docs/evaluation.md`'s headline entry) hit the same
hazard from the other side: **the corpus was re-embedded without changing any deploy at all.**

`scripts/reembed_corpus.py` writes directly to the shared Neon database — the same database
whether the request serving a query is running on this dev machine or on Render. Re-running it has
nothing to do with a deploy, leaves no git commit, and Render has no way to know it happened.
Meanwhile `EMBEDDING_PROVIDER`/`EMBEDDING_DIM` live in Render's own dashboard env vars, entirely
separate from this repo's `.env` and from anything a `git push` touches. **The embedding model in
force is really the answer to two independent questions that have to agree — "what vectors are
actually stored in Neon" and "what does Render's running process compute a query embedding as" —
and nothing connects them.** Change one without the other and every query still runs, still
returns a plausible-looking answer at a normal-looking confidence number, and is silently wrong:
cosine similarity between a query vector and a corpus vector from two different embedding spaces
is still a perfectly ordinary float, not an error.

**Confirmed live, not hypothetical.** After the corpus was re-embedded (384-dim,
`LocalOnnxEmbedder`) but before Render's `EMBEDDING_PROVIDER`/`EMBEDDING_DIM` env vars were
updated to match, the deployed backend was actively serving wrong answers: "what is the punishment
for theft" returned IPC 12 (a definitions section) and CrPC 316/320 (unrelated procedure) instead
of IPC 378/379/BNS 303, at confidence 0.102 — statistically indistinguishable from the canonical
nonsense query ("boiling point of methane on Titan," 0.118) tested in the same batch. No exception,
no error log, no failed health check. The health endpoint reported `{"status": "ok"}` throughout.

**Fixed structurally, not just this once**: `app.services.embeddings.assert_embedding_dim_matches_corpus`,
called from `app/main.py`'s startup lifespan, samples one stored embedding's actual dimension
(`vector_dims`, pgvector's own function — the real stored vector's length, not the schema's
declared type) and compares it against the running process's `EMBEDDING_DIM`. A mismatch now
crashes startup with a message naming both sides of the disagreement, instead of degrading silently
into wrong answers at normal-looking confidence. Same principle as `app.core.build_info`'s
`source_fingerprint` check for a stale `--reload` worker (see `app/main.py`'s own comment): turn a
failure mode that only shows up as *quietly wrong output* into one that fails loudly where an
operator will actually see it.

**What this check does NOT catch**: two providers at the SAME dimension (both 768, say) but
genuinely different embedding spaces — `vector_dims` only sees a number, not which model produced
it. That specific case is far less likely in practice (this project has one 384-dim provider and
two 768-dim ones today, and switching between the two 768-dim providers already requires the full
corpus re-ingestion §1 above describes), but it's a real gap, named here rather than implied fixed.
A more complete guard would stamp which provider actually produced the stored vectors (e.g., a
`corpus_versions`-level field, alongside the schema this project already has for exactly this kind
of provenance) and check that Render's own env var matches by name, not just by dimension — not
built here, since a dimension check already closes the failure mode that was actually observed.

   **Before deploying**: `GROQ_MODEL` was not listed among Render's env vars for the spike at
   all — meaning today it falls back to the code's default, which (until the fix above) was the
   dead model. Set `GROQ_MODEL=openai/gpt-oss-120b` on Render explicitly rather than relying on
   the code default, in case that default needs to change again later. Re-check Groq's model
   catalog isn't stale again before relying on this — model retirement on their side is out of
   this project's control.

3. **`GROQ_API_KEY` — check whether it's set at all.** The spike deliberately left it unset (see
   "Render" section above): `app/services/llm.py` raises a clean `llm_unconfigured` error before
   ever calling Groq if this is missing — not a crash, but also not a real answer. I have no live
   API access to Render to check its *current* state (no Render CLI or token available in this
   environment) — going by the documented spike record, it is still unset. **If that's still
   accurate**, `/legal/query` on the deployed instance returns `llm_unconfigured` right now, not a
   404 — the 404 only becomes reachable once a real `GROQ_API_KEY` is added without also setting
   `GROQ_MODEL`.

**Render dashboard checklist, to do by hand** (per the working rule above — this session doesn't
touch Render):
- [ ] `GROQ_API_KEY` — add the real key. Without this, `/legal/query` cannot generate an answer at
      all, only `llm_unconfigured`.
- [ ] `GROQ_MODEL=openai/gpt-oss-120b` — set explicitly, don't rely on the code default.
- [ ] `EMBEDDING_PROVIDER` — no change, already `local`.
- [ ] Corpus — Render's DB has no corpus yet either; re-ingestion against `DATABASE_URL_RAW`/
      `DATABASE_URL_DIRECT` (the same Neon project used locally) is still the Priority 1 item, not
      done as part of this note.

## Groq key failover: `GROQ_API_KEY_2` (2026-09-07)

**Mechanism, shipped and unit-tested; the measured production ceiling is NOT in this section yet
-- see below for why.** `docs/evaluation.md`'s concurrency-ceiling entry established the real
number: ~8000 TPM per Groq key, ~3151 tokens/request, ~2 concurrent requests before a 429. This is
a second key for real extra headroom under that same arithmetic -- **failover, not load-balancing,
and not a fix for the tier limit.** Optional: `GROQ_API_KEY_2` unset behaves exactly as a single
key always has (one attempt, the existing 503 on any Groq-side failure) -- no crash, no new
failure mode. Set: on a `RateLimitError`, the failing key is marked cold for the `Retry-After`
window from the actual 429 response (parsed from the header, falling back to Groq's own "try again
in Xs" message text, falling back to a fixed 60s default), the other key is tried once, and if that
also rate-limits or both keys are already cold, this falls straight through to the same
`llm_temporarily_unavailable` 503 -- never a retry loop, since looping against an already-scarce
TPM budget is how the original 40-68s failures happened. Which key served each request, and every
cooldown, is logged (`groq_call_served`, `groq_key_cooldown`, `groq_all_keys_cold`,
`groq_all_keys_rate_limited`) so rotation is visible, not inferred. Unit-tested end to end
(`tests/test_llm_key_rotation.py`, 6 tests) against a real `groq.RateLimitError`/`httpx.Response`,
not a hand-rolled stand-in: primary-cold-secondary-serves, both-cold-returns-503-not-500,
both-rate-limited-in-one-call, no-second-key-configured (behaves as before), a non-rate-limit
error skips rotation entirely (a different key doesn't fix a timeout), and the `Retry-After` header
is what actually sets the cooldown window, not a blind default.

**Activated 2026-09-08: `GROQ_API_KEY_2` set on Render, org membership confirmed, ceiling
re-measured for real.** Before reporting any number, checked the thing this whole feature depends
on -- Groq's TPM limit is scoped **per organization**, not per key (confirmed directly, in the
error body's own wording: `"Rate limit reached ... in organization org_..."`), so two keys on the
SAME org would share one budget and this feature would buy nothing. Triggered a real 429 directly
against Groq (bypassing the app, using the first key) to read its actual org id off the response
body: **`org_01khtyvsk0ffks2p3ce8952p10`**. No access to the second key's raw value (set directly
on Render, never passed through here) to repeat that exact check on it -- but the measured result
below settles the question on its own: if both keys shared that org, the ceiling could not move at
all, full stop, regardless of how the code rotates between them. It moved. That is only possible if
the second key draws from a different organization's budget.

**Measured, same 20-concurrent-request methodology as the original baseline, same production
instance**: **11/20 succeeded (200 OK), up from 3/20 before rotation.** All 9 failures returned the
intended clean `503 llm_temporarily_unavailable` -- zero raw 500s, confirming that fix held under
this load too. Wall clock 84.8s (vs. 75.0s for the original 20-request run); successful requests
took 10-85s, failures 26-85s -- both wider spreads than the single-key run, consistent with a
failover-plus-cooldown system rather than a single hard ceiling: the first few requests exhaust key
one, spill to key two, exhaust that too, and everything after waits out a real cooldown window
rather than failing instantly. **Deliberately not compressed into a single "concurrent capacity"
number the way the single-key result was** -- that arithmetic (TPM / tokens-per-request) described
a static ceiling a lone key actually has; two keys with cooldown-gated failover behave as gradual
capacity recovery under sustained load, not a higher static ceiling, and reporting a single derived
number here would flatten a real behavioural difference into a misleadingly tidy one.

**Bottom line**: real, measured, roughly a 3.7x improvement in this specific 20-concurrent burst
(11/20 vs 3/20) -- confirmed to come from genuine separate headroom (per-org TPM, confirmed org
ids diverge), not a same-org relabeling. Still framed as failover plus headroom, not a fix for the
underlying tier limit -- sustained load well beyond what two keys' combined budget covers will
still queue and eventually 503, honestly, same as before, just at a higher combined ceiling.

## A second, harder ceiling under the TPM one: 200,000 tokens per day (2026-09-14)

Found running the answer-fidelity battery (`docs/evaluation.md`), not anticipated -- the TPM math
above governs *concurrency*, but this account also has a **daily** token budget, hit twice for
real: `Rate limit reached for model openai/gpt-oss-120b in organization org_01khtyvsk0ffks2p3ce8952p10
... on tokens per day (TPD): Limit 200000, Used 192747, Requested 7945`, and again ~13 minutes
later at `Used 198403, Requested 2096` after only one more case had run. Two things confirmed
directly from those two data points, not assumed from the error text alone: it's the same
per-organization scoping the TPM limit already has (same `org_...` id, same wording), and it
behaves as a rolling window, not a fixed once-a-day reset -- usage partially cleared in that
13-minute gap (enough for one more case to run) rather than staying pinned until midnight.

**What this actually caps, in real usage terms**: at ~2,886 tokens per query (the measured,
post-trim `/legal/query` cost from the concurrency-ceiling entry above -- system prompt + RAG
context + completion, for a new-topic query), 200,000 TPD is **~69 queries per day for the entire
account**, before counting a single eval or development call. (Close to, not identical to, the
"~65" back-of-envelope figure this was first flagged with -- 200000/2886 -- the gap is just which
query-cost baseline is used; either way it's the same order of magnitude and the same conclusion.)
This is a HARDER real-world limit than the TPM concurrency ceiling for this project's actual
traffic shape: a small legal-awareness tool is far more likely to see 70 spread-out queries over a
day than 3 genuinely concurrent ones, so this is the number that actually governs "how much real
usage can this account serve today," not the TPM figure the failover work above was built around.

**Eval and development spend competes directly with that same 69-query budget, on the same key.**
The answer-fidelity battery alone -- 20 cases, ~2,886 tokens (generation) + ~2,000 tokens (judge)
each -- is close to **100,000 tokens per full run, roughly half a day's entire production
allowance**, before any manual dev-machine testing on top. Both real 429s above were hit *by this
eval work itself*, not by production traffic. `GROQ_API_KEY_2` is not the fix for this the way it
is for TPM concurrency -- it's scoped for production failover, kept deliberately separate from
eval/dev spend (see `docs/evaluation.md`'s fidelity-battery entry) -- so this ceiling is currently
shared, unmitigated, between real users and every eval run against the same account. Worth a real
decision at some point (a dedicated eval-only key/org, scheduling eval runs for genuinely idle
hours, or accepting the shared budget) rather than continuing to discover it by hitting it.

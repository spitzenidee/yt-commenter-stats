# yt-commenter-stats

If you ever wanted to know how "old" a YouTube account (or: was) when it issued
a certain comment under a certain video - here we go:

Deterministic YouTube video **commenter account stats**. Give it a video URL;
it walks the comment section, enriches every comment with an **exact
timestamp** (YouTube Data API v3) and every commenter with **"who" metadata**
(channel creation date, country, counts — keyless InnerTube + about page),
stores everything in sqlite, and renders a **static website** you open
straight from the filesystem. All slicing & statistics run **in your browser**
(ECharts) — no backend.

![yt-commenter-stats screenshot](yt-commenter-stats_screenshot.png)

## Disclaimer

This repository has been completely established, maintained and developed via local AI (Swift-1.5-Qwen-3.8-27B, llama.cpp, KanbanBoard-based "ralph-loop", as illustrated in https://github.com/spitzenidee/genai_stack_for_24gb_vram).

Not a single line of code has been written or reviewed by hand. I'm not sure yet if this is something to be proud of, or to be embarrased about. The ralph-loop in the sibling repo iterates over distinct agent personas (refiner, implementer-researcher, reviewer) and includes a vulnerability-scanning step (Trivy, semgrep, slop-squatting detection, etc).

So, I tried to be thorough and rigoros from the start, and to steer clear of ad-hoc vibe-coding right away. It was, so far, quite successful (for my personal needs), but the UI exhibited in this repo here shows that my local AI does lack functionality to "see" what it implements as user-facing interfaces. This one of the next improvements of my genai-stack, as soon as I've figured out how to steer around the current RAM pressure I already have...

Having disclaimed this now: From here on only AI-generated content and code follows. Feel free to check, critisize or be inspired.

## Requirements

- Python 3.12+ (venv-based development and deployment).
- A **YouTube Data API v3 key** (required from the start — it is the only way
  to get exact date+time comment timestamps). Create one in the
  [Google Cloud Console](https://console.cloud.google.com): enable
  *YouTube Data API v3*, then *Credentials → Create credentials → API key*
  (restrict it to YouTube Data API v3). Free within the default
  10,000 quota units/day; a full run uses roughly 10–260 units, plus 1 unit
  for the input video's publish date (`videos.list`, input video only).

## Setup (venv)

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
echo 'YOUTUBE_API_KEY=AIza…' > .env     # gitignored
```

## One-liner example call, results land in `/tmp/ytcs_ra/`
```bash
.venv/bin/yt-commenter-stats "https://www.youtube.com/watch?v=dQw4w9WgXcQ" -o /tmp/ytcs_ra/  --delay 2 --sort top --jitter -v
```

## Usage

```bash
# Mode A — harvest (default): video URL + output dir
.venv/bin/yt-commenter-stats <video_url> -o out/
  [--max-comments N]          # cap comments harvested (0 = all, default 0)
  [--max-commenters N]        # cap commenters enriched (default 500)
  [--delay SECONDS]           # politeness delay between fetches (default 1.0)
  [--concurrency N]           # parallel channel fetches (default 2)
  [--replies | --no-replies]  # include replies (default: no-replies)
  [--sort top|newest]         # comment order
  [--cross-video y|n]         # also fetch cross-video history inline (default n)
  [--api-key KEY]             # REQUIRED; also read from YOUTUBE_API_KEY env / .env
  [--jitter]                  # optional random jitter on the delay
  [--single-file]             # render one self-contained index.html (all CSS/JS inlined)
  [-v]                        # debug logging

# Mode B — cross-video add-on (separate later run against an existing output dir)
.venv/bin/yt-commenter-stats --cross-video-only -o out/
  [--cross-video-limit N]     # commenters to fetch (default: top 50 by comment
                              # count on the input video; 0 = all not yet done)
  [--api-key KEY]             # REQUIRED
  [--delay SECONDS]           # politeness delay (default 1.0)

# Mode C — enrichment add-on (fill in the commenters a previous run left
# unenriched because the --max-commenters cap was reached)
.venv/bin/yt-commenter-stats --enrich-only -o out/
  [--max-commenters N]        # how many of the remaining to enrich this run
                              # (default 500; repeat the run to fill the rest)
  [--delay SECONDS]           # politeness delay (default 1.0)
  [--concurrency N]           # parallel channel fetches (default 2)
  [--api-key KEY]             # REQUIRED

# Mode D — publish the rendered site to Netlify / GitHub Pages (no video URL,
# no YouTube key needed — it makes no YouTube API calls)
.venv/bin/yt-commenter-stats --publish -o out/ --target netlify|github|both
  [--single-file]             # publish the single-file build (rebuilt from comments.db)
                              # (default: publish the multi-file site)
```

**`--single-file`** (any mode that renders the site) produces **one
self-contained `index.html`** with `style.css`, `vendor/echarts.min.js`,
`data.js` and `app.js` inlined — zero external requests. It renders
identically to the multi-file site and is the artifact to share over
chat/email or open on devices that block `file://` (mobile browsers). Inlined
JS is escaped (`</` → `<\/`) so user comment text cannot break out of a
`<script>` block. The multi-file build stays the default.

### Publishing (Mode D)

`--publish` deploys the rendered site to **both** hosts (or one) with one
command. It stages only the publishable site files — `comments.db` and
`run-config.json` are **never** uploaded — and uses a **deterministic name**
(`ytcs-<video_id>`, lowercased, `_`→`-`), so re-publishing the same result
updates the *same* URL on each host (no duplicate sites/repos).

- **Netlify** — pure REST over httpx (no CLI): looks the site up by name,
  creates it if absent, and deploys the staged files as a ZIP. Result URL:
  `https://ytcs-….netlify.app`.
- **GitHub Pages** — REST API (owner resolved from the token, public repo
  created if absent, Pages enabled) + a git-CLI push to `main`. Result URL:
  `https://<owner>.github.io/ytcs-…/` (first activation takes ~1 min).
- **`--target both`** runs the two **independently**: one failure does not
  block the other, both URLs (and any failures) are printed, and the exit
  code is non-zero if any target failed.

**Credentials** (add to `.env`, gitignored — never paste them into chat or
the board):

```bash
NETLIFY_AUTH_TOKEN=nfp_…   # app.netlify.com → User settings → Applications
                            #   → Personal access tokens (site read/write)
GITHUB_TOKEN=ghp_…         # github.com → Settings → Developer settings →
                            #   Personal access tokens → Tokens (classic) →
                            #   check `repo` (fine-grained tokens are NOT
                            #   supported by the Pages API)
```

Both are resolved like the YouTube key (env var, else `.env` in the CWD) and
are **never** logged or persisted (redacted in `run-config.json`).

**Enrichment cap:** channel "who" enrichment (InnerTube browse + about page,
2+ fetches per commenter) is capped at `--max-commenters` (default 500),
prioritized by comment count on the input video. Commenters beyond the cap
are stored with only their channel id — in the site they are marked with a
**"not enriched"** badge (and a header note) instead of a bare `UC…` id. To
fill them in later, run Mode C (optionally with a higher `--max-commenters`);
each run enriches up to the cap of the *remaining* commenters, so a large
remainder can be filled in over several runs.

The app **fails fast** with a clear error if the key is unset/empty — before
any scraping.

### Output directory

| File | Content |
| --- | --- |
| `index.html`, `app.js`, `style.css`, `vendor/` | the static site — open `index.html` in a browser (works from `file://`, no server). With `--single-file`: just `index.html` (all CSS/JS inlined, zero external requests). Layout: on desktop (≥1100px) a persistent left sidebar holds the commenter search + list (always visible, never overlaid) and the content area — KPIs → charts (2-column grid of chart cards) → tables — uses all remaining width on a single full-width scroll surface (no nested scrollbars); on mobile/tablet (<1100px) the commenter panel is a bottom sheet; both table cards are collapsible from their headers (commenters expanded, comments-details collapsed by default; the state is persisted in the URL hash) |
| `data.js` | `window.YTCS_DATA = …` — all data embedded (no `fetch`, no key material; absent in single-file mode — inlined into `index.html`) |
| `comments.db` | sqlite: `video`, `commenter`, `comment`, `run` tables |
| `run-config.json` | every run's full CLI config + timestamps (**API key + publish tokens redacted**) |

Each harvest run writes the DB fresh (a result artifact, not an accumulator);
a cross-video run appends to it and never re-fetches what is already present;
an enrichment run (Mode C) only fills in the commenters left unenriched by
the cap and never re-fetches what is already present.

## Docker

```bash
docker build -t yt-commenter-stats .
docker run --rm -v "$PWD/out:/out" -e YOUTUBE_API_KEY=… yt-commenter-stats <video_url> -o /out
# cross-video add-on:
docker run --rm -v "$PWD/out:/out" -e YOUTUBE_API_KEY=… yt-commenter-stats --cross-video-only -o /out
# enrichment add-on (fill in unenriched commenters):
docker run --rm -v "$PWD/out:/out" -e YOUTUBE_API_KEY=… yt-commenter-stats --enrich-only -o /out
```

The container runs as the non-root user `ytcs` (uid/gid **1000**). For a
bind-mounted output dir, make it writable by uid 1000 first — on a typical
host your user *is* uid 1000, so a fresh `out/` you create is already fine;
only fix a dir that was written by an older root-based image:

```bash
chown 1000:1000 out/   # only if `out/` is not already owned by your (uid 1000) user
```

A named volume needs no such step — `docker run --rm -v outdata:/out …` is
owned by `ytcs` automatically.

## How it works (two APIs)

| Data | API | What we get |
| --- | --- | --- |
| Comment enumeration (incl. replies) | InnerTube `/next` (keyless) | comment id, author channel id, name, text, relative time, likes, nesting |
| **Exact comment date+time** | **Data API v3 `comments.list?id=…` (key)** | **`snippet.publishedAt` — exact ISO 8601** (≤50 ids/call — runtime-validated ceiling, 1 unit/call) |
| Per-commenter "who" | InnerTube `/browse` + channel about page (keyless) | creation date, country, name, sub/view/video counts, description, links |
| Input video publish date (for the "at video release" age basis) | InnerTube `playerMicroformatRenderer.publishDate` (keyless, best-effort) → Data API v3 `videos.list?part=snippet` (key, guaranteed exact ISO 8601, 1 unit) | `publishedAt` — the input video's publish date (input video only) |
| Cross-video comment history (opt-in) | Data API v3 `commentThreads.list?allThreadsRelatedToChannelId=…` (key) | threads of the channel's own videos, filtered to comments **posted by** the channel (best effort, page-capped — see Notes) |

Politeness is a first-class constraint: configurable delay (+ optional
jitter), low concurrency, caps on enriched commenters and cross-video
commenters. No endpoint clobbering.

## Key security

The key is read only from `--api-key` / `YOUTUBE_API_KEY` / `.env` and is
**never** written to git, logs, sqlite, `run-config.json` (stored as
`"<redacted>"`), `data.js`, or any site artifact. The publish tokens
(`NETLIFY_AUTH_TOKEN`, `GITHUB_TOKEN`) follow the same rule: env / `.env` only,
redacted in `run-config.json`, never logged (the git remote URL embeds the
GitHub token; it is stripped from any git error output). `.gitignore` covers
`.env`, `.env.*`, `out/`, `*.db`, `.venv/`, `__pycache__/`, `dist/`,
`*.egg-info/`.

## Tests

```bash
.venv/bin/pytest
```

The frontend smoke test drives the rendered site's `app.js` under Node with
stubbed DOM/ECharts (no browser). Point it at any rendered output dir:

```bash
node tests/frontend_smoke.js out/            # full interaction suite
node tests/frontend_smoke.js out/ decode     # URL-hash view-state restore (1.2)
node tests/frontend_smoke.js out/ fileproto  # file:// guard: throwing history.replaceState (C6)
```

## Notes

- "Deterministic" = given the same fetched snapshot, the sqlite + site output
  is deterministic (stable ordering, account age computed from stable
  timestamps — the capture timestamp for the "at analysis" basis and the
  input video's publish date for the "at video release" basis). A live
  scraper cannot be byte-reproducible across days.
- InnerTube is an undocumented API (enumeration + "who"); the exact-timestamp
  requirement is protected because it comes from the official, documented
  Data API v3.
- Comment enumeration is personal-analysis scraping (ToS grey zone);
  timestamps + cross-video use the official Data API.
- **Time zone:** the site's date-range filter, time series, and 3-hour bins
  use the *viewer's browser local time zone* (comment timestamps are UTC
  ISO 8601, so day boundaries and bins shift with the viewer's offset).
  Account age is computed from fixed timestamps, not the viewer's clock —
  as of the capture timestamp under the "at analysis" basis (default), as
  of the input video's publish date under the "at video release" basis, and
  as of each comment's own timestamp under the "at comment time" basis.
- **Triple account age basis:** the site shows commenter account age under
  three switchable bases (segmented control in the "Account age" filter
  group):
  - *at analysis* (default) — age as of the capture timestamp, the existing
    behavior.
  - *at video release* — age as of the input video's publish date,
    **signed** (negative = the account was created *after* the video was
    published — the one-glance bot signal, surfaced as a "Created after
    release: N (x%)" KPI and a horizontal diverging age chart). The publish
    date is captured best-effort from InnerTube, with a guaranteed Data API
    v3 `videos.list` fallback (1 quota unit, input video only).
  - *at comment time* — **per-comment** age (comment timestamp − account
    creation date, unsigned). The same account carries a different age on
    each of its comments, and each comment uses its own timestamp — never
    the input video's publish date — so the basis is immune to the
    release-basis cross-video mis-reference and removes false young signals
    from late comments. The age KPIs (min/max/mean/median + share
    thresholds), the 11-bin histogram (with its ghost baseline over all
    comments), the bin cross-filter, and the year-based min/max + presets
    all follow the basis; the "Created after release" KPI and the ±7d/±30d
    presets stay release-basis-specific, and the Sub-1y detail toggle stays
    analysis-basis-only.
- **Age-skew visualizations:** the KPI row shows share-threshold headline
  numbers per active basis (share of the selection's known-age commenters
  under 7d / 30d / 90d / 1y and over 10y). The age histogram has a
  *Sub-1y detail* toggle (analysis basis only) switching the 11 uniform
  1-year bins to a 7-bin week/month view (`<7d, 7–14d, 2–4wk, 1–2mo, 2–3mo,
  3–6mo, 6–12mo`) so a "few days or weeks" skew is visible; fine bins are
  clickable and cross-filter like the coarse ones. Both age charts draw the
  unfiltered "all scraped accounts" distribution as a ghost baseline series
  behind the filtered bars, so the stable reference stays visible while
  investigating (tooltips show selection + baseline counts).
- **Age-skew scorecard (one-glance answer):** a composite card at the top of
  the chart section that is deliberately basis-*independent* — it always
  shows both headline numbers, "created after release %" (release basis,
  per account) and "share <30d / <90d at comment time" (comment-time basis,
  per comment), plus a heuristic label. The label is a **documented
  heuristic, not a bot verdict** (it only describes the direction/strength
  of a young skew, and is computed from the filtered selection):
  *strong young skew* = share <30d ≥ 25% OR (created-after-release ≥ 10%
  AND share <90d ≥ 50%); *young skew* = share <90d ≥ 50% OR share <30d ≥
  10% OR created-after-release ≥ 5%; *mild young skew* = share <90d ≥ 25%
  OR share <30d ≥ 5%; fewer than 10 known-age comments = *insufficient
  data*; otherwise *no strong skew*.
- **Time × age heatmap:** x = time bucket (the time chart's granularity),
  y = the 11 1-year age bins, color = comment count — on the *comment-time*
  basis (per-comment age; the same account can occupy several rows). A
  burst of young accounts lights up the young rows in a narrow time window
  (the classic bot pattern). Display-only (like the top-commenter chart):
  it respects every active filter, but is not itself a filter source.
- **Age trend line:** median + p25 of the per-comment (comment-time) ages
  per time bucket — a dip in the early buckets that recovers later is an
  early burst of young accounts; a persistently low line is continuous
  young commenting. Display-only, same granularity as the time chart.
- **General UX bundle (C5):**
  - *Active-filter chips:* a row under the filter bar shows one chip per
    active filter (commenter selection, video, time range, min likes,
    replies, age basis, age bin, age min/max, 3h bin, weekday); each chip's
    × clears just that filter — Reset stays all-or-nothing.
  - *URL-hash view state:* the current view state (basis, presets, date
    range, granularity, thresholds, selections, bins) is encoded in the URL
    hash (`history.replaceState`, no history-stack pollution), so a view can
    be shared as a link and re-opens after a refresh. Only non-default
    dimensions are encoded.
  - *CSV export:* both tables have an in-browser "Export CSV" button — the
    filtered rows (all of the selection, not just the current page, in the
    table's current sort order) download as `ytcs-commenters.csv` /
    `ytcs-comments.csv` with proper quoting/escaping. No backend involved.
  - *Commenters-table pagination:* the commenters table is paginated
    (50/page, like the comments table) — it used to render the whole
    selection, the first thing to lag at 5k+ commenters.
  - *Top-commenter cross-filter:* clicking a bar in the top-commenter chart
    filters to that commenter (re-click clears) — completing the
    cross-filter set (time, 3h, weekday, age, top).
  - *Empty state:* a zero-row selection shows a "No comments match the
    current filters" card with a "Clear filters" CTA instead of empty charts
    and "—" KPIs.
  - *Publish date in the header:* the input video's publish date is shown
    next to the capture timestamp — the release basis depends on it (the
    toggle is disabled with a tooltip when unavailable), so the date itself
    is visible.
  - *Expandable comment text:* comment text is ellipsized by default; a
    click on the cell toggles the full text in place.
- **Init robustness (C6):** the site opens robustly on `file://` (and any
  other environment where `history.replaceState` throws a `SecurityError`,
  e.g. Chrome ≥45 / Safari on `file://` pages):
  - `updateHash()` wraps `history.replaceState` in try/catch — the URL-hash
    view state is best-effort and can never abort `refresh()` or the init
    chain.
  - `bindChartEvents()` runs *before* the first `refresh()`, so chart click
    handlers (including the top-commenter click-to-filter) are active even
    if a later init step fails.
  - The whole init chain is wrapped in try/catch: on a failure a visible
    error banner (top of page, `#init-error`) is shown instead of a silent
    blank page.
- **Persistent commenter sidebar (C8):** the commenter search + list — the
  most-used control (cross-filter source, chips, hash state) — lives in a
  persistent left sidebar on desktop (≥1100px): a fixed full-height column
  (~300px), always visible and never overlaid or underlaid, with the page
  content offset to use all remaining width (no breakpoint collapse). On
  mobile/tablet (<1100px) it falls back to a bottom sheet (the conventional
  phone pattern). The filter bar's commenter control (toggle button) remains
  the mobile/tablet entry point; on desktop it is hidden (the sidebar holds
  the panel). All panel behaviors are unchanged: search filter, checkbox
  selection, selection label, active-filter chips, URL-hash state, and the
  top-commenter click-to-filter sync.
- **Cross-video limitation (validated 12.10.2026):** the `channelId` filter
  of `commentThreads.list` is documented in the discovery schema but returns
  HTTP 404 at runtime (not implemented server-side), and
  `allThreadsRelatedToChannelId` returns only the threads of the channel's
  *own* videos. The app therefore uses the latter (works with a plain API
  key) and keeps only comments **posted by** the channel — i.e. cross-video
  history is best-effort: complete for channels whose self-comment threads
  fit under the page cap (`--cross-video-max-pages`, default 20), empty for
  channels that never comment on their own videos. Failed fetches are not
  marked done, so a later run can retry them.

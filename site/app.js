/* YT Commenter Stats — all statistics computed in-browser from
 * window.YTCS_DATA on every filter change. No backend.
 *
 * Performance: every stat pass is O(n) over the filtered rows; ECharts runs
 * with animation disabled. Comfortable for ≤ ~50k comments.
 */
"use strict";

const DATA = window.YTCS_DATA;
if (!DATA) {
  document.body.innerHTML =
    "<h1 style='padding:2rem'>Missing data.js — open the folder produced by yt-commenter-stats.</h1>";
  throw new Error("window.YTCS_DATA not found");
}

/* ---------------- lookups ---------------- */
const commenterById = new Map(DATA.commenters.map((c) => [c.id, c]));
const videoById = new Map(DATA.videos.map((v) => [v.id, v]));
const capturedAt = DATA.captured_at ? new Date(DATA.captured_at) : new Date();

/* Account age in days as of the capture timestamp (deterministic). */
const ageDaysById = new Map();
for (const c of DATA.commenters) {
  if (!c.created_at) continue;
  const created = new Date(c.created_at + "T00:00:00Z");
  if (isNaN(created)) continue;
  ageDaysById.set(c.id, Math.max(0, Math.round((capturedAt - created) / 86400000)));
}

/* "At video release" basis: SIGNED age in days, NO clamp (contrast the
 * clamp above): age_at_release = round((publishedAt − createdAt) / 86400000).
 * 0 = created on release day; negative = account created AFTER the release
 * (the bot signal). Unavailable when the video has no resolvable
 * published_at (the release toggle is then disabled).
 *
 * SCOPE (5.1): the release basis is meaningful only for commenters who
 * actually commented on the INPUT video. A commenter who only commented on a
 * cross-video (published years apart from the input video) has no meaningful
 * "age at the input video's release" — counting them produces a false
 * "created after release" bot signal. So the map is built over the
 * input-video commenters only (inputVideoCommenterIds below), which scopes
 * the KPI, chart, filter, table, scorecard and ghost baseline together. */
const releasePublishedAt =
  DATA.input_video && DATA.input_video.published_at
    ? new Date(DATA.input_video.published_at)
    : null;
const releaseAgeAvailable = !!(releasePublishedAt && !isNaN(releasePublishedAt));
/* Commenters with ≥1 comment on the INPUT video — the population the
 * release basis is scoped to (5.1). */
const inputVideoId = DATA.input_video ? DATA.input_video.id : null;
const inputVideoCommenterIds = new Set();
if (inputVideoId) {
  for (const c of DATA.comments) {
    if (c.video === inputVideoId) inputVideoCommenterIds.add(c.commenter);
  }
}
const releaseAgeById = new Map();
if (releaseAgeAvailable) {
  for (const c of DATA.commenters) {
    if (!inputVideoCommenterIds.has(c.id)) continue; // 5.1: input-video commenters only
    if (!c.created_at) continue;
    const created = new Date(c.created_at + "T00:00:00Z");
    if (isNaN(created)) continue;
    releaseAgeById.set(c.id, Math.round((releasePublishedAt - created) / 86400000));
  }
}

/* "At comment time" basis: PER-COMMENT age in days (unsigned — created_at is
 * day-precision at 00:00:00Z and a comment can never predate its account's
 * creation date): age_at_comment = round((comment.ts − createdAt) / 86400000).
 * Unlike the two per-account bases above, the same account carries a
 * DIFFERENT age on each of its comments (per-comment fidelity), and each
 * comment uses its own timestamp — never the input video's publish date
 * (cross-video correctness). Null when the comment has no ts or the
 * commenter has no created_at. */
const createdMsById = new Map();
for (const c of DATA.commenters) {
  if (!c.created_at) continue;
  const created = new Date(c.created_at + "T00:00:00Z");
  if (isNaN(created)) continue;
  createdMsById.set(c.id, created.getTime());
}
const commentAgeOf = new Map(); // comment object → age in days (or null)
for (const c of DATA.comments) {
  const created = createdMsById.get(c.commenter);
  if (created == null || !c.ts) {
    commentAgeOf.set(c, null);
    continue;
  }
  const t = new Date(c.ts);
  commentAgeOf.set(c, isNaN(t) ? null : Math.round((t - created) / 86400000));
}

/* Account-age bins: 11 uniform 1-year bins ("<1y" .. "10y+"). 365.25 d/y is
 * used everywhere (bins, MIN/MAX filter, presets) so all age arithmetic
 * agrees. (Pre-existing bug fixed: bins 5–10 were 2 years wide while labeled
 * 1 year — the edges now match the labels.) */
const AGE_DAYS_PER_YEAR = 365.25;
const AGE_LABELS = ["<1y", "1–2y", "2–3y", "3–4y", "4–5y", "5–6y", "6–7y", "7–8y", "8–9y", "9–10y", "10y+"];
const AGE_EDGES = AGE_LABELS.map((_, i) => i * AGE_DAYS_PER_YEAR).concat(Infinity);
function ageBinOf(ageDays) {
  for (let i = 0; i < AGE_LABELS.length; i++) {
    if (ageDays >= AGE_EDGES[i] && ageDays < AGE_EDGES[i + 1]) return i;
  }
  return AGE_LABELS.length - 1;
}

/* Release-basis bins: symmetric 13-bin set — negative bins are the exact
 * mirrors of the positive ones (same width, same label). Day-level
 * granularity in the first week on BOTH sides: that is where the bot signal
 * lives (accounts created shortly before/after release to game ranking).
 * Bin 6 (0 d) = created on release day. Signed values must never fall into
 * ageBinOf (they would mis-bin into "10y+"). */
const REL_LABELS = ["≤−1y", "−6–12mo", "−3–6mo", "−1–3mo", "−1–4wk", "−1–7d", "0d", "+1–7d", "+1–4wk", "+1–3mo", "+3–6mo", "+6–12mo", "≥+1y"];
const REL_TITLES = [
  "created >1y after release", "6–12mo after release", "3–6mo after release",
  "1–3mo after release", "1–4wk after release", "1–7d after release",
  "created on release day", "1–7d before release", "1–4wk before release",
  "1–3mo before release", "3–6mo before release", "6–12mo before release",
  "created >1y before release",
];
function releaseBinOf(ageDays) {
  if (ageDays <= -365) return 0;
  if (ageDays <= -181) return 1;
  if (ageDays <= -91) return 2;
  if (ageDays <= -31) return 3;
  if (ageDays <= -8) return 4;
  if (ageDays <= -1) return 5;
  if (ageDays === 0) return 6;
  if (ageDays <= 7) return 7;
  if (ageDays <= 30) return 8;
  if (ageDays <= 90) return 9;
  if (ageDays <= 180) return 10;
  if (ageDays <= 364) return 11;
  return 12;
}

/* Sub-1y fine young-age bins (analysis basis only): week/month granularity
 * inside the coarse "<1y" bin, so a "few days or weeks" skew is visible.
 * Edges in days: 7d, 14d, 28d (4wk), 56d (2mo), 91d (3mo), 182d (6mo),
 * 365.25d (1y). Ages ≥ 1y have no fine bin (fineAgeBinOf → -1). */
const FINE_LABELS = ["<7d", "7–14d", "2–4wk", "1–2mo", "2–3mo", "3–6mo", "6–12mo"];
const FINE_EDGES = [0, 7, 14, 28, 56, 91, 182, AGE_DAYS_PER_YEAR];
function fineAgeBinOf(ageDays) {
  for (let i = 0; i < FINE_LABELS.length; i++) {
    if (ageDays >= FINE_EDGES[i] && ageDays < FINE_EDGES[i + 1]) return i;
  }
  return -1; // ≥1y: outside the sub-1y view
}

/* Ghost baseline: the UNFILTERED ("all scraped accounts") age distribution,
 * computed once at load. Drawn as a ghost series behind the filtered bars
 * so the stable reference is always visible while investigating. */
const baselineAgeCounts = new Array(AGE_LABELS.length).fill(0);
const baselineFineCounts = new Array(FINE_LABELS.length).fill(0);
for (const a of ageDaysById.values()) {
  baselineAgeCounts[ageBinOf(a)] += 1;
  const f = fineAgeBinOf(a);
  if (f >= 0) baselineFineCounts[f] += 1;
}
const baselineRelCounts = new Array(REL_LABELS.length).fill(0);
if (releaseAgeAvailable) {
  for (const a of releaseAgeById.values()) baselineRelCounts[releaseBinOf(a)] += 1;
}
/* Comment-time ghost baseline: the UNFILTERED per-comment age distribution
 * (all comments, not all accounts — the same account contributes once per
 * comment). */
const baselineCommentAgeCounts = new Array(AGE_LABELS.length).fill(0);
for (const a of commentAgeOf.values()) {
  if (a == null) continue;
  baselineCommentAgeCounts[ageBinOf(a)] += 1;
}

/* ---------------- state ---------------- */
const state = {
  commenters: new Set(), // empty = all
  video: "all", // 'all' | 'input' | 'cross' | <videoId>
  from: null, // 'YYYY-MM-DD'
  to: null,
  gran: "day", // day | week | month | year
  minLikes: 0,
  repliesOnly: false,
  ageBin: null, // selected bin in the account-age chart (0..10 analysis / 0..12 release)
  ageFine: false, // sub-1y week/month view of the age chart (analysis basis only)
  ageFineBin: null, // selected bin in the sub-1y fine view (0..6, analysis basis)
  ageBasis: "analysis", // 'analysis' | 'release' | 'comment' — drives chart, KPIs, min/max + presets
  hourBin: null, // 0..7 — selected 3-hour bin
  weekday: null, // 0..6 — Mon..Sun
  ageMinY: null, // analysis-basis age MIN (years, decimals allowed)
  ageMaxY: null, // analysis-basis age MAX (years, decimals allowed)
  ageMinD: null, // release-basis age MIN (signed days, negatives allowed)
  ageMaxD: null, // release-basis age MAX (signed days, negatives allowed)
  page: 1,
  cPage: 1, // commenters-table page (the comments table uses `page`)
  cSortKey: "comments",
  cSortDir: -1,
  sortKey: "ts",
  sortDir: -1,
  // Collapsible table cards (C7): the commenters table is the primary
  // visible result (expanded by default); the comments-details table starts
  // collapsed. Persisted in the URL hash like the other view state (1.2).
  tblCommentersCollapsed: false,
  tblCommentsCollapsed: true,
};
const PAGE_SIZE = 50;

/* Badge for commenters whose channel 'who' metadata was not fetched
 * (enrichment cap reached). Shown wherever a bare channel id would
 * otherwise be displayed, so the gap is visible instead of looking like a
 * data bug. */
const UNENRICHED_BADGE =
  `<span class="badge unenriched" title="Channel metadata not fetched (enrichment cap). Re-run with a higher --max-commenters, or run --enrich-only to fill in.">not enriched</span>`;

/* Interaction state: time-chart category keys (for click/zoom mapping), a
 * re-entry flag for the slider-window re-application, and the shared refresh
 * timer (debounce). Discrete actions refresh immediately (delay 0); the
 * continuous slider drag is debounced so graphs update only after the user
 * pauses. */
let timeKeys = [];
let zoomReapplying = false;
let refreshTimer = null;
function scheduleRefresh(delayMs) {
  if (refreshTimer) {
    clearTimeout(refreshTimer);
    refreshTimer = null;
  }
  if (delayMs <= 0) {
    refresh(); // discrete action: immediate, no coalescing needed
  } else {
    refreshTimer = setTimeout(() => {
      refreshTimer = null;
      refresh();
    }, delayMs);
  }
}
function syncDateInputs() {
  $("#f-from").value = state.from || "";
  $("#f-to").value = state.to || "";
}

/* URL-hash view state (1.2): the current view state (basis, presets, date
 * range, …) is encoded in the URL hash, so a view can be shared or re-opened
 * after a refresh. Only non-default dimensions are encoded; the hash is
 * updated via history.replaceState (no history-stack pollution). In
 * environments without location/history (the Node smoke-test stub) the
 * feature is a no-op. */
const hashSupported =
  typeof location !== "undefined" &&
  typeof history !== "undefined" &&
  typeof history.replaceState === "function";
function updateHash() {
  if (!hashSupported) return;
  const p = new URLSearchParams();
  if (state.ageBasis !== "analysis") p.set("basis", state.ageBasis);
  if (state.ageFine) p.set("fine", "1");
  if (state.from) p.set("from", state.from);
  if (state.to) p.set("to", state.to);
  if (state.gran !== "day") p.set("gran", state.gran);
  if (state.minLikes > 0) p.set("likes", String(state.minLikes));
  if (state.repliesOnly) p.set("rep", "1");
  if (state.commenters.size) p.set("c", [...state.commenters].join(","));
  if (state.video !== "all") p.set("vid", state.video);
  if (state.ageBin != null) p.set("abin", String(state.ageBin));
  if (state.ageFineBin != null) p.set("fbin", String(state.ageFineBin));
  if (state.ageBasis === "release") {
    if (state.ageMinD != null) p.set("amin", String(state.ageMinD));
    if (state.ageMaxD != null) p.set("amax", String(state.ageMaxD));
  } else {
    if (state.ageMinY != null) p.set("amin", String(state.ageMinY));
    if (state.ageMaxY != null) p.set("amax", String(state.ageMaxY));
  }
  if (state.hourBin != null) p.set("hbin", String(state.hourBin));
  if (state.weekday != null) p.set("wd", String(state.weekday));
  // Collapsible table cards (C7): only non-default states are encoded
  // (defaults: commenters expanded, comments collapsed).
  if (state.tblCommentersCollapsed) p.set("tc", "1");
  if (!state.tblCommentsCollapsed) p.set("td", "1");
  const qs = p.toString();
  // file:// guard: on file:// pages Chrome (≥45) and Safari throw a
  // SecurityError from history.replaceState. Hash state is best-effort —
  // it must never abort refresh() or the init chain.
  try {
    history.replaceState(null, "", qs ? "#" + qs : location.pathname + location.search);
  } catch (err) {
    // Swallow: the view is fully rendered; the hash simply doesn't update.
  }
}

/* Restore the view state from the URL hash on load (1.2). Called after the
 * filter controls are built, before the first refresh — it syncs every
 * control to the restored state and schedules no refresh of its own. */
function restoreStateFromHash() {
  if (!hashSupported || location.hash.length < 2) return;
  const p = new URLSearchParams(location.hash.slice(1));
  const basis = p.get("basis");
  if (basis === "analysis" || basis === "comment" || (basis === "release" && releaseAgeAvailable)) {
    state.ageBasis = basis;
  }
  if (p.get("fine") === "1" && state.ageBasis === "analysis") state.ageFine = true;
  if (p.has("from")) state.from = p.get("from");
  if (p.has("to")) state.to = p.get("to");
  const gran = p.get("gran");
  if (gran === "day" || gran === "week" || gran === "month" || gran === "year") state.gran = gran;
  const likes = parseInt(p.get("likes"), 10);
  if (!isNaN(likes) && likes > 0) state.minLikes = likes;
  if (p.get("rep") === "1") state.repliesOnly = true;
  if (p.has("c")) state.commenters = new Set(p.get("c").split(",").filter(Boolean));
  const vid = p.get("vid");
  if (vid && vid !== "all") state.video = vid;
  const abin = parseInt(p.get("abin"), 10);
  if (!isNaN(abin) && abin >= 0) state.ageBin = abin;
  const fbin = parseInt(p.get("fbin"), 10);
  if (!isNaN(fbin) && fbin >= 0) state.ageFineBin = fbin;
  const amin = parseFloat(p.get("amin"));
  const amax = parseFloat(p.get("amax"));
  if (state.ageBasis === "release") {
    if (!isNaN(amin)) state.ageMinD = amin;
    if (!isNaN(amax)) state.ageMaxD = amax;
  } else {
    if (!isNaN(amin)) state.ageMinY = amin;
    if (!isNaN(amax)) state.ageMaxY = amax;
  }
  const hbin = parseInt(p.get("hbin"), 10);
  if (!isNaN(hbin) && hbin >= 0 && hbin < 8) state.hourBin = hbin;
  const wd = parseInt(p.get("wd"), 10);
  if (!isNaN(wd) && wd >= 0 && wd < 7) state.weekday = wd;
  // Collapsible table cards (C7): tc=1 → commenters collapsed, td=1 →
  // comments-details expanded (both non-default).
  if (p.get("tc") === "1") state.tblCommentersCollapsed = true;
  if (p.get("td") === "1") state.tblCommentsCollapsed = false;
  // Sync every control to the restored state (the init sequence renders once
  // at the end — no refresh scheduled here).
  $("#f-video").value = state.video;
  syncDateInputs();
  $("#f-gran").value = state.gran;
  $("#f-likes").value = state.minLikes > 0 ? String(state.minLikes) : "";
  $("#f-replies").checked = state.repliesOnly;
  syncAgeInputs();
  document.querySelectorAll("#ms-list input").forEach((cb) => (cb.checked = state.commenters.has(cb.value)));
  updateMsLabel();
  updateAgeBasisButtons();
  updateAgeChartTitle();
  updateAgeFineToggle();
  syncTableCollapse();
}

/* ---------------- helpers ---------------- */
function $(sel) {
  return document.querySelector(sel);
}
function fmtInt(n) {
  return n == null ? "—" : n.toLocaleString("en-US");
}
function fmtAge(days) {
  if (days == null) return "—";
  const sign = days < 0 ? "−" : ""; // signed (release basis): minus sign
  const abs = Math.abs(days);
  const y = Math.floor(abs / 365.25);
  const d = Math.round(abs % 365.25);
  return sign + (y > 0 ? `${y}y ${d}d` : `${d}d`);
}
function localDateStr(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${dd}`;
}
function median(values) {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}
function mean(values) {
  if (!values.length) return null;
  return values.reduce((a, b) => a + b, 0) / values.length;
}
function quantile(values, q) {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  const pos = (s.length - 1) * q;
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  return s[lo] + (s[hi] - s[lo]) * (pos - lo);
}

/* ---------------- filtering (O(n)) ---------------- */
/*
 * Single place where all filter dimensions combine (AND).
 * `exclude` names one dimension to skip — used to render the "source" chart
 * of an active selection at full distribution (see refresh()).
 */
function applyFilters(exclude) {
  const {
    commenters, video, from, to, minLikes, repliesOnly,
    ageBin, ageFineBin, ageBasis, hourBin, weekday, ageMinY, ageMaxY, ageMinD, ageMaxD,
  } = state;
  const hasCommenterSel = commenters.size > 0;
  return DATA.comments.filter((c) => {
    if (hasCommenterSel && !commenters.has(c.commenter)) return false;
    if (video !== "all") {
      const v = videoById.get(c.video);
      const isInput = v ? v.is_input : false;
      if (video === "input" && !isInput) return false;
      if (video === "cross" && isInput) return false;
      if (video !== "input" && video !== "cross" && c.video !== video) return false;
    }
    if (exclude !== "time" && (from || to)) {
      if (!c.ts) return false;
      const d = localDateStr(new Date(c.ts));
      if (from && d < from) return false;
      if (to && d > to) return false;
    }
    if (minLikes > 0 && (c.likes ?? 0) < minLikes) return false;
    if (repliesOnly && !c.is_reply) return false;
    if (exclude !== "ageBin" && ageBin != null) {
      if (ageBasis === "release") {
        const a = releaseAgeById.get(c.commenter);
        if (a == null) return false; // unknown age: excluded when a bin is set
        if (releaseBinOf(a) !== ageBin) return false;
      } else if (ageBasis === "comment") {
        const a = commentAgeOf.get(c);
        if (a == null) return false; // unknown age: excluded when a bin is set
        if (ageBinOf(a) !== ageBin) return false;
      } else {
        const a = ageDaysById.get(c.commenter);
        if (a == null) return false;
        if (a < ageBin * AGE_DAYS_PER_YEAR || a >= (ageBin + 1) * AGE_DAYS_PER_YEAR) return false;
      }
    }
    if (exclude !== "ageFineBin" && ageFineBin != null) {
      // Sub-1y fine view is analysis-basis only (setAgeBasis clears it).
      const a = ageDaysById.get(c.commenter);
      if (a == null) return false;
      if (fineAgeBinOf(a) !== ageFineBin) return false;
    }
    if (ageBasis === "release") {
      if (ageMinD != null || ageMaxD != null) {
        const a = releaseAgeById.get(c.commenter);
        if (a == null) return false; // unknown age: excluded when a bound is set
        if (ageMinD != null && a < ageMinD) return false;
        if (ageMaxD != null && a > ageMaxD) return false;
      }
    } else if (ageBasis === "comment") {
      if (ageMinY != null || ageMaxY != null) {
        const a = commentAgeOf.get(c);
        if (a == null) return false; // unknown age: excluded when a bound is set
        if (ageMinY != null && a < ageMinY * AGE_DAYS_PER_YEAR) return false;
        if (ageMaxY != null && a > ageMaxY * AGE_DAYS_PER_YEAR) return false;
      }
    } else if (ageMinY != null || ageMaxY != null) {
      const a = ageDaysById.get(c.commenter);
      if (a == null) return false; // unknown age: excluded when a bound is set
      if (ageMinY != null && a < ageMinY * AGE_DAYS_PER_YEAR) return false;
      if (ageMaxY != null && a > ageMaxY * AGE_DAYS_PER_YEAR) return false;
    }
    if (exclude !== "hourBin" && hourBin != null) {
      if (!c.ts) return false;
      const d = new Date(c.ts);
      if (isNaN(d)) return false;
      if (Math.floor(d.getHours() / 3) !== hourBin) return false;
    }
    if (exclude !== "weekday" && weekday != null) {
      if (!c.ts) return false;
      const d = new Date(c.ts);
      if (isNaN(d)) return false;
      if ((d.getDay() + 6) % 7 !== weekday) return false;
    }
    return true;
  });
}

/* ---------------- KPIs ---------------- */
function renderKPIs(rows) {
  const cids = new Set();
  const vids = new Set();
  for (const c of rows) {
    cids.add(c.commenter);
    vids.add(c.video);
  }
  const isRelease = state.ageBasis === "release";
  const isComment = state.ageBasis === "comment";
  let ages;
  if (isComment) {
    // Per-comment basis: each comment carries its own age (the same account
    // has a different age on each of its comments).
    ages = rows.map((c) => commentAgeOf.get(c)).filter((a) => a != null);
  } else {
    const ageMap = isRelease ? releaseAgeById : ageDaysById;
    ages = [...cids].map((id) => ageMap.get(id)).filter((a) => a != null);
  }
  const basisSub = isRelease
    ? "account age (at release)"
    : isComment
      ? "account age (at comment time)"
      : "account age (at analysis)";
  const kpis = [
    { label: "Commenters", value: fmtInt(cids.size) },
    { label: "Comments", value: fmtInt(rows.length) },
    { label: "Videos", value: fmtInt(vids.size) },
    { label: "Age min", value: fmtAge(ages.length ? Math.min(...ages) : null), sub: basisSub },
    { label: "Age max", value: fmtAge(ages.length ? Math.max(...ages) : null), sub: basisSub },
    { label: "Age mean", value: fmtAge(mean(ages)), sub: basisSub },
    { label: "Age median", value: fmtAge(median(ages)), sub: basisSub },
    {
      label: "Avg comments / commenter",
      value: cids.size ? (rows.length / cids.size).toFixed(2) : "—",
    },
  ];
  if (isRelease) {
    // Headline bot signal: accounts created AFTER the video was released.
    const after = ages.filter((a) => a < 0).length;
    kpis.splice(7, 0, {
      label: "Created after release",
      value: ages.length ? `${fmtInt(after)} (${((100 * after) / ages.length).toFixed(1)}%)` : "—",
      sub: "bot signal",
    });
  }
  // Share-threshold KPIs (2.1): headline skew numbers per active basis —
  // share of the selection's known-age commenters in each bucket. On the
  // release basis the age is signed, so post-release (negative) accounts
  // count into every "<X" bucket (they are the youngest).
  const shares = [
    { label: "Share &lt;7d", test: (a) => a < 7 },
    { label: "Share &lt;30d", test: (a) => a < 30 },
    { label: "Share &lt;90d", test: (a) => a < 90 },
    { label: "Share &lt;1y", test: (a) => a < AGE_DAYS_PER_YEAR },
    { label: "Share &gt;10y", test: (a) => a > 10 * AGE_DAYS_PER_YEAR },
  ].map((s) => ({
    label: s.label,
    value: ages.length ? `${((100 * ages.filter(s.test).length) / ages.length).toFixed(1)}%` : "—",
    sub: basisSub,
  }));
  kpis.splice(kpis.length - 1, 0, ...shares); // before "Avg comments / commenter"
  $("#kpis").innerHTML = kpis
    .map(
      (k) =>
        `<div class="kpi"><div class="kpi-label">${k.label}</div>` +
        `<div class="kpi-value">${k.value}</div>` +
        (k.sub ? `<div class="kpi-sub">${k.sub}</div>` : "") +
        `</div>`
    )
    .join("");
}

/* ---------------- charts ---------------- */
const charts = {};
function makeChart(id) {
  if (!charts[id]) {
    charts[id] = echarts.init(document.getElementById(id), null, { renderer: "canvas" });
  }
  return charts[id];
}
function baseOption() {
  return {
    animation: false,
    backgroundColor: "transparent",
    textStyle: { color: "#9aa3b2", fontSize: 11 },
    grid: { left: 46, right: 16, top: 24, bottom: 42 },
    tooltip: { trigger: "axis" },
  };
}

function bucketKey(d, gran) {
  const y = d.getFullYear();
  if (gran === "year") return String(y);
  if (gran === "month") return `${y}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  if (gran === "week") {
    // ISO week: Monday of the week.
    const mon = new Date(d);
    const day = (d.getDay() + 6) % 7;
    mon.setDate(d.getDate() - day);
    return localDateStr(mon);
  }
  return localDateStr(d); // day
}

/* Date span [from, to] (local 'YYYY-MM-DD') covered by a bucket key. */
function bucketSpan(key, gran) {
  if (gran === "year") return [`${key}-01-01`, `${key}-12-31`];
  if (gran === "month") {
    const [y, m] = key.split("-").map(Number);
    const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
    return [`${key}-01`, `${key}-${String(last).padStart(2, "0")}`];
  }
  if (gran === "week") {
    const mon = new Date(key + "T00:00:00");
    const sun = new Date(mon);
    sun.setDate(mon.getDate() + 6);
    return [localDateStr(mon), localDateStr(sun)];
  }
  return [key, key]; // day
}

function renderTimeChart(rows) {
  const counts = new Map();
  for (const c of rows) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    const k = bucketKey(d, state.gran);
    counts.set(k, (counts.get(k) || 0) + 1);
  }
  const keys = [...counts.keys()].sort();
  timeKeys = keys;
  // Buckets inside the active from/to range (set by a bar click, the slider,
  // or the date inputs) stay full-color; the rest are dimmed.
  const hasRange = state.from != null || state.to != null;
  const inRange = keys.map((k) => {
    const [s, e] = bucketSpan(k, state.gran);
    return (!state.from || e >= state.from) && (!state.to || s <= state.to);
  });
  const opt = baseOption();
  opt.xAxis = { type: "category", data: keys, axisLabel: { color: "#9aa3b2" } };
  opt.yAxis = { type: "value", name: "comments" };
  // No "inside" dataZoom: mouse-wheel zoom is intentionally disabled.
  opt.dataZoom = keys.length > 40 ? [{ type: "slider", height: 18, bottom: 8 }] : [];
  opt.series = [{
    type: "bar",
    data: keys.map((k, i) => ({
      value: counts.get(k),
      itemStyle: { color: "#4f8cff", opacity: hasRange && !inRange[i] ? 0.35 : 1 },
    })),
  }];
  const chart = makeChart("chart-time");
  // Re-apply the slider window so it stays put across re-renders. The flag
  // suppresses the dataZoom event fired by the re-application itself.
  zoomReapplying = true;
  chart.setOption(opt, true);
  if (keys.length > 40 && hasRange) {
    const n = keys.length;
    let i0 = 0;
    for (let i = 0; i < n; i++) {
      if (bucketSpan(keys[i], state.gran)[1] >= state.from) { i0 = i; break; }
    }
    let i1 = n - 1;
    for (let i = n - 1; i >= 0; i--) {
      if (bucketSpan(keys[i], state.gran)[0] <= state.to) { i1 = i; break; }
    }
    chart.dispatchAction({
      type: "dataZoom",
      start: Math.max(0, Math.min(100, (i0 / (n - 1)) * 100)),
      end: Math.max(0, Math.min(100, (i1 / (n - 1)) * 100)),
    });
  }
  zoomReapplying = false;
}

function render3hChart(rows) {
  const bins = new Array(8).fill(0);
  for (const c of rows) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    bins[Math.min(7, Math.floor(d.getHours() / 3))] += 1;
  }
  const labels = ["00–03", "03–06", "06–09", "09–12", "12–15", "15–18", "18–21", "21–24"];
  const opt = baseOption();
  opt.xAxis = { type: "category", data: labels };
  opt.yAxis = { type: "value", name: "comments" };
  opt.series = [{
    type: "bar",
    data: bins.map((v, i) => ({
      value: v,
      itemStyle: { color: "#34d399", opacity: state.hourBin != null && i !== state.hourBin ? 0.35 : 1 },
    })),
  }];
  makeChart("chart-3h").setOption(opt, true);
}

function renderWeekdayChart(rows) {
  const names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const counts = new Array(7).fill(0);
  for (const c of rows) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    counts[(d.getDay() + 6) % 7] += 1;
  }
  const opt = baseOption();
  opt.xAxis = { type: "category", data: names };
  opt.yAxis = { type: "value", name: "comments" };
  opt.series = [{
    type: "bar",
    data: counts.map((v, i) => ({
      value: v,
      itemStyle: { color: "#f59e0b", opacity: state.weekday != null && i !== state.weekday ? 0.35 : 1 },
    })),
  }];
  makeChart("chart-weekday").setOption(opt, true);
}

/* Shared tooltip for the two-series age charts: selection + ghost baseline.
 * `unit` is the counted thing ("commenters" for the per-account bases,
 * "comments" for the per-comment basis). */
function ageTooltip(labels, titles, unit) {
  const u = unit || "commenters";
  return {
    trigger: "axis",
    formatter: (ps) => {
      const i = ps[0].dataIndex;
      const sel = ps.find((p) => p.seriesName === "selection") || ps[0];
      const base = ps.find((p) => p.seriesName === "baseline");
      const head = titles ? `${labels[i]} — ${titles[i]}` : labels[i];
      let s = `${head}<br/>selection: ${Math.abs(sel.value).toLocaleString("en-US")} ${u}`;
      if (base) s += `<br/>all scraped: ${Math.abs(base.value).toLocaleString("en-US")} ${u}`;
      return s;
    },
  };
}

/* Analysis basis: 11 uniform 1-year bins, or the 7-bin sub-1y fine view
 * (state.ageFine). Two series: the unfiltered "all scraped" ghost baseline
 * (behind) + the filtered selection (on top, barGap -100% = centered over
 * the ghost). Clicks drive state.ageBin / state.ageFineBin. */
function renderAgeChart(rows) {
  if (state.ageBasis === "release") {
    renderReleaseAgeChart(rows);
    return;
  }
  if (state.ageBasis === "comment") {
    renderCommentAgeChart(rows);
    return;
  }
  const cids = new Set(rows.map((c) => c.commenter));
  const ages = [...cids].map((id) => ageDaysById.get(id)).filter((a) => a != null);
  const fine = state.ageFine;
  const labels = fine ? FINE_LABELS : AGE_LABELS;
  const baseline = fine ? baselineFineCounts : baselineAgeCounts;
  const counts = new Array(labels.length).fill(0);
  for (const a of ages) {
    const b = fine ? fineAgeBinOf(a) : ageBinOf(a);
    if (b >= 0) counts[b] += 1;
  }
  const selIdx = fine ? state.ageFineBin : state.ageBin;
  const opt = baseOption();
  opt.xAxis = { type: "category", data: labels };
  opt.yAxis = { type: "value", name: "commenters" };
  opt.tooltip = ageTooltip(labels, null);
  opt.series = [
    {
      name: "baseline",
      type: "bar",
      data: baseline,
      barWidth: "80%",
      itemStyle: { color: "#9aa3b2", opacity: 0.22 },
    },
    {
      name: "selection",
      type: "bar",
      barGap: "-100%",
      barWidth: "46%",
      data: counts.map((v, i) => ({
        value: v,
        itemStyle: { color: "#a78bfa", opacity: selIdx != null && i !== selIdx ? 0.35 : 1 },
      })),
    },
  ];
  makeChart("chart-age").setOption(opt, true);
}

/* Release basis: horizontal DIVERGING bar chart centered on 0 (most
 * negative left, most positive right). Every bin — negative, zero, positive
 * — is clickable and drives the same state.ageBin cross-filter. Negative
 * bins (created after release) in a warning hue, zero neutral, positive the
 * existing purple. */
function renderReleaseAgeChart(rows) {
  const cids = new Set(rows.map((c) => c.commenter));
  const counts = new Array(REL_LABELS.length).fill(0);
  for (const id of cids) {
    const a = releaseAgeById.get(id);
    if (a == null) continue;
    counts[releaseBinOf(a)] += 1;
  }
  const opt = baseOption();
  opt.grid = { left: 74, right: 24, top: 24, bottom: 42 };
  opt.tooltip = ageTooltip(REL_LABELS, REL_TITLES);
  opt.xAxis = { type: "value", name: "commenters", minInterval: 1 };
  opt.yAxis = {
    type: "category",
    data: REL_LABELS,
    inverse: true, // most negative on top, most positive on bottom
    axisLabel: { color: "#9aa3b2" },
  };
  // Two series: the unfiltered "all scraped" ghost baseline (behind) + the
  // filtered selection (on top, barGap -100% = centered over the ghost).
  // Diverging: negative bins (created AFTER release) extend LEFT of the 0
  // axis, the 0d + positive bins extend right — most negative left, most
  // positive right.
  opt.series = [
    {
      name: "baseline",
      type: "bar",
      data: baselineRelCounts.map((v, i) => (i < 6 ? -v : v)),
      barWidth: "60%",
      itemStyle: { color: "#9aa3b2", opacity: 0.22 },
    },
    {
      name: "selection",
      type: "bar",
      barGap: "-100%",
      barWidth: "38%",
      data: counts.map((v, i) => ({
        value: i < 6 ? -v : v,
        itemStyle: {
          color: i < 6 ? "#f87171" : i === 6 ? "#9aa3b2" : "#a78bfa",
          opacity: state.ageBin != null && i !== state.ageBin ? 0.35 : 1,
        },
      })),
    },
  ];
  makeChart("chart-age").setOption(opt, true);
}

/* Comment-time basis: 11 uniform 1-year bins over PER-COMMENT ages (each
 * comment carries its own age — the same account occupies several bins).
 * Same shape as the analysis chart; the ghost baseline is the unfiltered
 * per-comment distribution (all comments, not all accounts). Clicks drive
 * state.ageBin like the other two bases. */
function renderCommentAgeChart(rows) {
  const counts = new Array(AGE_LABELS.length).fill(0);
  for (const c of rows) {
    const a = commentAgeOf.get(c);
    if (a == null) continue;
    counts[ageBinOf(a)] += 1;
  }
  const selIdx = state.ageBin;
  const opt = baseOption();
  opt.xAxis = { type: "category", data: AGE_LABELS };
  opt.yAxis = { type: "value", name: "comments" };
  opt.tooltip = ageTooltip(AGE_LABELS, null, "comments");
  opt.series = [
    {
      name: "baseline",
      type: "bar",
      data: baselineCommentAgeCounts,
      barWidth: "80%",
      itemStyle: { color: "#9aa3b2", opacity: 0.22 },
    },
    {
      name: "selection",
      type: "bar",
      barGap: "-100%",
      barWidth: "46%",
      data: counts.map((v, i) => ({
        value: v,
        itemStyle: { color: "#a78bfa", opacity: selIdx != null && i !== selIdx ? 0.35 : 1 },
      })),
    },
  ];
  makeChart("chart-age").setOption(opt, true);
}

/* Display-order commenter ids of the top chart — the click handler (5.3)
 * maps a clicked bar back to its commenter id. */
let topIds = [];
function renderTopChart(rows) {
  const counts = new Map();
  for (const c of rows) counts.set(c.commenter, (counts.get(c.commenter) || 0) + 1);
  const top = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 15).reverse();
  topIds = top.map(([id]) => id);
  const names = top.map(([id]) => {
    const c = commenterById.get(id);
    return c && c.name ? c.name : id.slice(0, 10);
  });
  const opt = baseOption();
  opt.grid = { left: 110, right: 24, top: 12, bottom: 24 };
  opt.xAxis = { type: "value", name: "comments" };
  opt.yAxis = { type: "category", data: names, axisLabel: { width: 100, overflow: "truncate" } };
  opt.tooltip = { trigger: "axis" };
  opt.series = [{ type: "bar", data: top.map(([, n]) => n), itemStyle: { color: "#4f8cff" } }];
  makeChart("chart-top").setOption(opt, true);
}

/* ---------------- age-skew scorecard (2.8) ---------------- */
/*
 * Composite one-glance answer to "is this video's commenter age skewed?"
 *
 * Deliberately basis-INDEPENDENT: it always shows BOTH headline numbers —
 * "created after release %" (release basis, per account) and "share <30d /
 * <90d at comment time" (comment-time basis, per comment) — so the answer
 * does not depend on which basis toggle is active. All inputs are computed
 * from the currently filtered rows (cross-filter aware).
 *
 * The label is a documented HEURISTIC, not a bot verdict (thresholds below
 * + the card tooltip + the README): it only describes the direction and
 * strength of a young skew. A single young account commenting for years
 * also raises the <30d share — read the label together with the heatmap,
 * which shows WHERE in time the young accounts commented.
 */
const SKEW_THRESHOLDS = {
  minComments: 10, // below this: "insufficient data"
  strong: { s30: 0.25, after: 0.10, s90: 0.50 },
  young: { s30: 0.10, s90: 0.50, after: 0.05 },
  mild: { s30: 0.05, s90: 0.25 },
};
function skewLabel(n, s30, s90, after) {
  // n: # comments with a known comment-time age; s30/s90: shares (0..1);
  // after: created-after-release share (0..1) or null (no publish date).
  if (n < SKEW_THRESHOLDS.minComments) return { key: "na", text: "insufficient data" };
  const t = SKEW_THRESHOLDS;
  if (s30 >= t.strong.s30 || (after != null && after >= t.strong.after && s90 >= t.strong.s90))
    return { key: "strong", text: "strong young skew" };
  if (s90 >= t.young.s90 || s30 >= t.young.s30 || (after != null && after >= t.young.after))
    return { key: "young", text: "young skew" };
  if (s90 >= t.mild.s90 || s30 >= t.mild.s30) return { key: "mild", text: "mild young skew" };
  return { key: "ok", text: "no strong skew" };
}
function renderScorecard(rows) {
  const el = $("#scorecard");
  if (!el) return;
  // Comment-time basis (per comment): the faithful "was the account young
  // when it commented" signal; works in cross-video mode.
  const ages = rows.map((c) => commentAgeOf.get(c)).filter((a) => a != null);
  const n = ages.length;
  const s30 = n ? ages.filter((a) => a < 30).length / n : null;
  const s90 = n ? ages.filter((a) => a < 90).length / n : null;
  // Release basis (per account): accounts created after the input video's
  // publish date (null when the publish date is unknown).
  let after = null;
  if (releaseAgeAvailable) {
    const cids = new Set(rows.map((c) => c.commenter));
    const relAges = [...cids].map((id) => releaseAgeById.get(id)).filter((a) => a != null);
    if (relAges.length) after = relAges.filter((a) => a < 0).length / relAges.length;
  }
  const label = skewLabel(n, s30 ?? 0, s90 ?? 0, after);
  const pct = (x) => (x == null ? "—" : (100 * x).toFixed(1) + "%");
  el.innerHTML = `
    <div class="score-item">
      <div class="score-label">Created after release</div>
      <div class="score-value">${pct(after)}</div>
      <div class="score-sub">at video release · per account</div>
    </div>
    <div class="score-item">
      <div class="score-label">Share &lt;30d at comment time</div>
      <div class="score-value">${pct(s30)}</div>
      <div class="score-sub">per comment</div>
    </div>
    <div class="score-item">
      <div class="score-label">Share &lt;90d at comment time</div>
      <div class="score-value">${pct(s90)}</div>
      <div class="score-sub">per comment</div>
    </div>
    <div class="score-item">
      <div class="score-label">Read</div>
      <div class="score-value"><span class="skew-badge skew-${label.key}">${label.text}</span></div>
      <div class="score-sub">heuristic — not a verdict</div>
    </div>`;
}

/* Time × age heatmap (2.4): x = time bucket (the time chart's granularity),
 * y = the 11 1-year age bins, color = comment count — on the COMMENT-TIME
 * basis (per-comment age; the same account can occupy several rows). A
 * burst of young accounts lights up the young rows in a narrow time window
 * (the classic bot pattern). Display-only (like the top-commenter chart):
 * it respects every active filter, but is not itself a filter source. */
function renderHeatmap(rows) {
  const counts = new Map(); // bucket key → Array(11)
  for (const c of rows) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    const a = commentAgeOf.get(c);
    if (a == null) continue;
    const k = bucketKey(d, state.gran);
    let arr = counts.get(k);
    if (!arr) {
      arr = new Array(AGE_LABELS.length).fill(0);
      counts.set(k, arr);
    }
    arr[ageBinOf(a)] += 1;
  }
  const keys = [...counts.keys()].sort();
  const data = [];
  let max = 0;
  keys.forEach((k, xi) => {
    const arr = counts.get(k);
    for (let yi = 0; yi < AGE_LABELS.length; yi++) {
      data.push([xi, yi, arr[yi]]);
      if (arr[yi] > max) max = arr[yi];
    }
  });
  const opt = baseOption();
  opt.grid = { left: 46, right: 16, top: 24, bottom: 64 };
  opt.xAxis = { type: "category", data: keys, splitArea: { show: true }, axisLabel: { color: "#9aa3b2" } };
  opt.yAxis = { type: "category", data: AGE_LABELS, splitArea: { show: true }, axisLabel: { color: "#9aa3b2" } };
  opt.tooltip = {
    trigger: "item",
    formatter: (p) =>
      `${keys[p.data[0]]} · ${AGE_LABELS[p.data[1]]}<br/>${p.data[2].toLocaleString("en-US")} comments`,
  };
  opt.visualMap = {
    min: 0,
    max: max || 1,
    calculable: true,
    orient: "horizontal",
    left: "center",
    bottom: 0,
    textStyle: { color: "#9aa3b2" },
  };
  opt.series = [{ type: "heatmap", data }];
  makeChart("chart-heatmap").setOption(opt, true);
}

/* Age trend line (2.5): median + p25 of the per-comment (comment-time)
 * ages per time bucket. A dip in the early buckets that recovers later =
 * an early burst of young accounts; a persistently low line = continuous
 * young commenting. Display-only, same granularity as the time chart. */
function renderAgeTrend(rows) {
  const byBucket = new Map(); // bucket key → [comment-time ages in days]
  for (const c of rows) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    const a = commentAgeOf.get(c);
    if (a == null) continue;
    const k = bucketKey(d, state.gran);
    let arr = byBucket.get(k);
    if (!arr) {
      arr = [];
      byBucket.set(k, arr);
    }
    arr.push(a);
  }
  const keys = [...byBucket.keys()].sort();
  const opt = baseOption();
  opt.xAxis = { type: "category", data: keys, axisLabel: { color: "#9aa3b2" } };
  opt.yAxis = { type: "value", name: "age (days)" };
  opt.tooltip = { trigger: "axis" };
  opt.series = [
    {
      name: "median",
      type: "line",
      data: keys.map((k) => median(byBucket.get(k))),
      itemStyle: { color: "#4f8cff" },
      lineStyle: { width: 2 },
      symbol: "circle",
      symbolSize: 4,
    },
    {
      name: "p25",
      type: "line",
      data: keys.map((k) => quantile(byBucket.get(k), 0.25)),
      itemStyle: { color: "#f59e0b" },
      lineStyle: { width: 1.5, type: "dashed" },
      symbol: "circle",
      symbolSize: 3,
    },
  ];
  makeChart("chart-trend").setOption(opt, true);
}

/* ---------------- tables ---------------- */
function commenterAggregates(rows) {
  const agg = new Map();
  for (const c of rows) {
    let a = agg.get(c.commenter);
    if (!a) {
      a = { id: c.commenter, comments: 0, cross: 0 };
      agg.set(c.commenter, a);
    }
    a.comments += 1;
    if (c.source === "cross-video") a.cross += 1;
  }
  const out = [];
  for (const [id, a] of agg) {
    const c = commenterById.get(id) || {};
    out.push({
      id,
      name: c.name || id,
      country: c.country || "",
      created_at: c.created_at || "",
      age_days: ageDaysById.get(id) ?? null,
      age_at_release: releaseAgeById.get(id) ?? null, // signed days, no clamp
      comments: a.comments,
      cross_video_count: a.cross,
      subs: c.subs ?? null,
      // `enriched === false` = channel 'who' metadata not fetched (enrichment
      // cap). `undefined` (legacy data.js without the field) = treated as
      // enriched, so old payloads keep the old look.
      enriched: c.enriched !== false,
    });
  }
  return out;
}

/* Last sorted commenters aggregate — the CSV export (1.3) reads this, so
 * the export always matches what the table shows (same sort, all rows). */
let lastCommentersData = [];

/* Commenters-table pagination (1.4): the table used to render ALL rows in
 * the selection via innerHTML on every filter change — the first thing to
 * lag at 5k+ commenters. Now paginated like the comments table (50/page). */
function renderCommentersTable(rows) {
  let data = commenterAggregates(rows);
  const { cSortKey: k, cSortDir: dir } = state;
  data.sort((a, b) => {
    let va = a[k], vb = b[k];
    if (va == null) va = -Infinity;
    if (vb == null) vb = -Infinity;
    if (typeof va === "string") return dir * va.localeCompare(vb);
    return dir * (va - vb);
  });
  lastCommentersData = data;
  const pages = Math.max(1, Math.ceil(data.length / PAGE_SIZE));
  const p = Math.min(state.cPage, pages);
  const slice = data.slice((p - 1) * PAGE_SIZE, p * PAGE_SIZE);
  const tbody = $("#commenters-table tbody");
  tbody.innerHTML = slice
    .map(
      (c) =>
        `<tr>
      <td>${escapeHtml(c.name)}${c.enriched ? "" : UNENRICHED_BADGE}</td>
      <td>${escapeHtml(c.country)}</td>
      <td>${c.created_at || "—"}</td>
      <td class="num">${c.age_days != null ? c.age_days.toLocaleString("en-US") : "—"}</td>
      <td class="num">${c.age_at_release != null ? c.age_at_release.toLocaleString("en-US") : "—"}</td>
      <td class="num">${c.comments.toLocaleString("en-US")}</td>
      <td class="num">${c.cross_video_count.toLocaleString("en-US")}</td>
      <td class="num">${fmtInt(c.subs)}</td>
    </tr>`
    )
    .join("");
  $("#commenters-count").textContent = `(${data.length} in selection)`;
  renderCommentersPagination(p, pages, data.length);
  updateSortArrows("commenters-table");
}

function renderCommentersPagination(page, pages, total) {
  const el = $("#commenters-pagination");
  const start = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const end = Math.min(total, page * PAGE_SIZE);
  el.innerHTML = `
    <button id="cpg-prev" ${page <= 1 ? "disabled" : ""}>‹</button>
    <span class="page-info">${start.toLocaleString("en-US")}–${end.toLocaleString("en-US")} of ${total.toLocaleString("en-US")} · page ${page}/${pages}</span>
    <button id="cpg-next" ${page >= pages ? "disabled" : ""}>›</button>`;
  $("#cpg-prev").onclick = () => {
    state.cPage = Math.max(1, page - 1);
    renderCommentersTable(applyFilters());
  };
  $("#cpg-next").onclick = () => {
    state.cPage = Math.min(pages, page + 1);
    renderCommentersTable(applyFilters());
  };
}

/* Last sorted comments rows — the CSV export (1.3) reads this. */
let lastCommentsData = [];

function renderCommentsTable(rows) {
  const { sortKey: k, sortDir: dir, page } = state;
  const sorted = [...rows].sort((a, b) => {
    let va, vb;
    switch (k) {
      case "author":
        va = (commenterById.get(a.commenter) || {}).name || "";
        vb = (commenterById.get(b.commenter) || {}).name || "";
        break;
      case "video":
        va = a.video_title || "";
        vb = b.video_title || "";
        break;
      default:
        va = a[k] ?? -Infinity;
        vb = b[k] ?? -Infinity;
    }
    if (typeof va === "string") return dir * va.localeCompare(vb);
    return dir * (va - vb);
  });
  lastCommentsData = sorted;
  const pages = Math.max(1, Math.ceil(sorted.length / PAGE_SIZE));
  const p = Math.min(page, pages);
  const slice = sorted.slice((p - 1) * PAGE_SIZE, p * PAGE_SIZE);
  const tbody = $("#comments-table tbody");
  tbody.innerHTML = slice
    .map((c) => {
      const cm = commenterById.get(c.commenter) || {};
      const v = videoById.get(c.video) || {};
      const badges =
        (c.is_reply ? `<span class="badge reply">reply</span>` : "") +
        (c.source === "cross-video" ? `<span class="badge cross">cross-video</span>` : "") +
        (cm.enriched === false ? UNENRICHED_BADGE : "");
      return `<tr>
      <td style="white-space:nowrap">${c.ts ? c.ts.replace("T", " ").replace("Z", "") : "—"}</td>
      <td>${escapeHtml(cm.name || c.commenter)}${badges}</td>
      <td>${escapeHtml(v.title || c.video_title || c.video)}</td>
      <td class="num">${c.len.toLocaleString("en-US")}</td>
      <td class="num">${fmtInt(c.likes)}</td>
      <td><div class="text-cell" title="${escapeHtml(c.text)}">${escapeHtml(c.text)}</div></td>
    </tr>`;
    })
    .join("");
  $("#comments-count").textContent = `(${sorted.length.toLocaleString("en-US")} in selection)`;
  renderPagination(p, pages, sorted.length);
  updateSortArrows("comments-table");
}

function renderPagination(page, pages, total) {
  const el = $("#comments-pagination");
  const start = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const end = Math.min(total, page * PAGE_SIZE);
  el.innerHTML = `
    <button id="pg-prev" ${page <= 1 ? "disabled" : ""}>‹</button>
    <span class="page-info">${start.toLocaleString("en-US")}–${end.toLocaleString("en-US")} of ${total.toLocaleString("en-US")} · page ${page}/${pages}</span>
    <button id="pg-next" ${page >= pages ? "disabled" : ""}>›</button>`;
  $("#pg-prev").onclick = () => {
    state.page = Math.max(1, page - 1);
    renderCommentsTable(applyFilters());
  };
  $("#pg-next").onclick = () => {
    state.page = Math.min(pages, page + 1);
    renderCommentsTable(applyFilters());
  };
}

function updateSortArrows(tableId) {
  const key = tableId === "commenters-table" ? state.cSortKey : state.sortKey;
  const dir = tableId === "commenters-table" ? state.cSortDir : state.sortDir;
  for (const th of document.querySelectorAll(`#${tableId} thead th`)) {
    const arrow = th.dataset.sort === key ? (dir > 0 ? " ↑" : " ↓") : "";
    th.innerHTML = th.textContent.replace(/ [↑↓]$/, "") + (arrow ? ` <span class="arrow">${arrow.trim()}</span>` : "");
  }
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

/* ---------------- header / footer ---------------- */
function renderHeader() {
  const v = DATA.input_video;
  const title = v.title || v.id;
  $("#video-title").innerHTML = v.url
    ? `<a href="${escapeHtml(v.url)}" target="_blank" rel="noopener">${escapeHtml(title)}</a>`
    : escapeHtml(title);
  const urlEl = $("#video-url");
  urlEl.textContent = v.url || "";
  urlEl.style.display = v.url ? "" : "none";
  const nC = DATA.commenters.length;
  const nV = DATA.videos.length;
  const nU = DATA.commenters.filter((c) => c.enriched === false).length;
  // Publish date in the header (1.7): the release basis depends on it (the
  // toggle is disabled with only a tooltip when unavailable) — show it.
  const pub = v.published_at ? new Date(v.published_at) : null;
  $("#capture-meta").textContent =
    `captured ${DATA.captured_at ? DATA.captured_at.replace("T", " ").replace("Z", " UTC") : "—"}` +
    (pub && !isNaN(pub) ? ` · published ${localDateStr(pub)}` : "");
  $("#totals").innerHTML =
    `<b>${fmtInt(DATA.comments.length)}</b> comments · <b>${fmtInt(nC)}</b> commenters` +
    (nU ? ` <span class="unenriched-note" title="These commenters were not enriched with channel metadata (enrichment cap). Re-run with a higher --max-commenters, or run --enrich-only to fill them in.">(${fmtInt(nU)} not enriched)</span>` : "") +
    ` · <b>${fmtInt(nV)}</b> videos`;
  $("#footer-meta").textContent = `yt-commenter-stats · input: ${v.title || v.id}`;
}

/* ---------------- filter UI ---------------- */
function buildVideoFilter() {
  const sel = $("#f-video");
  for (const v of DATA.videos) {
    if (v.is_input) continue;
    const opt = document.createElement("option");
    opt.value = v.id;
    opt.textContent = v.title ? v.title.slice(0, 60) : v.id;
    sel.appendChild(opt);
  }
}

function buildCommenterList() {
  const list = $("#ms-list");
  const sorted = [...DATA.commenters].sort((a, b) => (a.name || "").localeCompare(b.name || ""));
  list.innerHTML = sorted
    .map(
      (c) =>
        `<label class="ms-item${c.enriched === false ? " ms-unenriched" : ""}" data-id="${c.id}">
      <input type="checkbox" value="${c.id}">
      <span>${escapeHtml(c.name || c.id)}${c.enriched === false ? " <span class='ms-dot' title='not enriched'></span>" : ""}</span>
      <span class="ms-country">${escapeHtml(c.country)}</span>
    </label>`
    )
    .join("");
  list.querySelectorAll("input").forEach((cb) => {
    cb.addEventListener("change", () => {
      if (cb.checked) state.commenters.add(cb.value);
      else state.commenters.delete(cb.value);
      state.page = 1; state.cPage = 1;
      updateMsLabel();
      scheduleRefresh(0);
    });
  });
  $("#ms-search").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    list.querySelectorAll(".ms-item").forEach((item) => {
      const name = item.querySelector("span").textContent.toLowerCase();
      item.style.display = name.includes(q) ? "" : "none";
    });
  });
  $("#ms-all").addEventListener("click", () => {
    list.querySelectorAll("input").forEach((cb) => {
      if (cb.checked === false) {
        cb.checked = true;
        state.commenters.add(cb.value);
      }
    });
    state.page = 1; state.cPage = 1;
    updateMsLabel();
    scheduleRefresh(0);
  });
  $("#ms-none").addEventListener("click", () => {
    state.commenters.clear();
    list.querySelectorAll("input").forEach((cb) => (cb.checked = false));
    state.page = 1; state.cPage = 1;
    updateMsLabel();
    scheduleRefresh(0);
  });
}

function updateMsLabel() {
  const n = state.commenters.size;
  const text = n === 0 ? "All" : `${n} selected`;
  // The label lives in the sidebar head (desktop) and the filter-bar toggle
  // button (mobile/tablet) — keep both in sync (C8).
  $("#ms-label").textContent = text;
  $("#ms-toggle-label").textContent = text;
}

/* Active-filter chips (1.1): a compact row under the filter bar showing
 * every active filter, each with a × that clears just that filter (Reset
 * stays all-or-nothing). Rendered on every refresh; the × buttons are bound
 * once via delegation (the row is re-rendered as innerHTML). */
const HOUR_BIN_LABELS = ["00–03", "03–06", "06–09", "09–12", "12–15", "15–18", "18–21", "21–24"];
const WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
function renderActiveFilters() {
  const el = $("#active-filters");
  const chips = [];
  if (state.commenters.size) {
    const n = state.commenters.size;
    chips.push(["commenters", `${n} commenter${n === 1 ? "" : "s"}`]);
  }
  if (state.video !== "all") {
    const label =
      state.video === "input" ? "video: input only"
      : state.video === "cross" ? "video: cross-video only"
      : `video: ${escapeHtml((videoById.get(state.video) || {}).title || state.video)}`;
    chips.push(["video", label]);
  }
  if (state.from || state.to) chips.push(["time", `time: ${state.from || "…"} → ${state.to || "…"}`]);
  if (state.minLikes > 0) chips.push(["likes", `min likes: ${state.minLikes}`]);
  if (state.repliesOnly) chips.push(["replies", "replies only"]);
  if (state.ageBasis === "release") chips.push(["basis", "age basis: at video release"]);
  else if (state.ageBasis === "comment") chips.push(["basis", "age basis: at comment time"]);
  if (state.ageBin != null) {
    const labels = state.ageBasis === "release" ? REL_LABELS : AGE_LABELS;
    chips.push(["agebin", `age bin: ${labels[state.ageBin] ?? state.ageBin}`]);
  }
  if (state.ageFineBin != null) chips.push(["finebin", `sub-1y bin: ${FINE_LABELS[state.ageFineBin] ?? state.ageFineBin}`]);
  if (state.ageBasis === "release") {
    if (state.ageMinD != null) chips.push(["amin", `age ≥ ${state.ageMinD}d`]);
    if (state.ageMaxD != null) chips.push(["amax", `age ≤ ${state.ageMaxD}d`]);
  } else {
    if (state.ageMinY != null) chips.push(["amin", `age ≥ ${state.ageMinY}y`]);
    if (state.ageMaxY != null) chips.push(["amax", `age ≤ ${state.ageMaxY}y`]);
  }
  if (state.hourBin != null) chips.push(["hbin", `3h bin: ${HOUR_BIN_LABELS[state.hourBin]}`]);
  if (state.weekday != null) chips.push(["wd", `weekday: ${WEEKDAY_LABELS[state.weekday]}`]);
  el.innerHTML = chips
    .map(
      ([key, label]) =>
        `<span class="chip">${label}<button type="button" class="chip-x" data-clear="${key}" aria-label="Clear ${key} filter">×</button></span>`
    )
    .join("");
  el.hidden = chips.length === 0;
}

/* Clear a single filter dimension (the chip × buttons) — everything else is
 * left untouched (Reset stays all-or-nothing). */
function clearFilter(key) {
  switch (key) {
    case "commenters":
      state.commenters.clear();
      document.querySelectorAll("#ms-list input").forEach((cb) => (cb.checked = false));
      updateMsLabel();
      break;
    case "video":
      state.video = "all";
      $("#f-video").value = "all";
      break;
    case "time":
      state.from = null;
      state.to = null;
      syncDateInputs();
      break;
    case "likes":
      state.minLikes = 0;
      $("#f-likes").value = "";
      break;
    case "replies":
      state.repliesOnly = false;
      $("#f-replies").checked = false;
      break;
    case "basis":
      setAgeBasis("analysis");
      return; // setAgeBasis syncs the inputs and schedules the refresh
    case "agebin":
      state.ageBin = null;
      break;
    case "finebin":
      state.ageFineBin = null;
      break;
    case "amin":
      if (state.ageBasis === "release") state.ageMinD = null;
      else state.ageMinY = null;
      $("#f-age-min").value = "";
      break;
    case "amax":
      if (state.ageBasis === "release") state.ageMaxD = null;
      else state.ageMaxY = null;
      $("#f-age-max").value = "";
      break;
    case "hbin":
      state.hourBin = null;
      break;
    case "wd":
      state.weekday = null;
      break;
  }
  state.page = 1; state.cPage = 1;
  scheduleRefresh(0);
}

/* CSV export (1.3): the filtered tables (ALL rows in the selection, not
 * just the current page) are exported in-browser — no backend. */
function csvEscape(v) {
  const s = String(v ?? "");
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}
function toCsv(header, rows) {
  return [header.map(csvEscape).join(","), ...rows.map((r) => r.map(csvEscape).join(","))].join("\r\n");
}
function downloadCsv(filename, csv) {
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
function exportCommentersCsv() {
  const rows = lastCommentersData.map((c) => [
    c.name, c.country, c.created_at,
    c.age_days ?? "", c.age_at_release ?? "",
    c.comments, c.cross_video_count, c.subs ?? "",
  ]);
  downloadCsv(
    "ytcs-commenters.csv",
    toCsv(
      ["name", "country", "created_at", "age_days", "age_at_release", "comments", "cross_video_count", "subscribers"],
      rows
    )
  );
}
function exportCommentsCsv() {
  const rows = lastCommentsData.map((c) => [
    c.ts || "",
    (commenterById.get(c.commenter) || {}).name || c.commenter,
    (videoById.get(c.video) || {}).title || c.video_title || c.video,
    c.len, c.likes ?? "", c.text,
  ]);
  downloadCsv(
    "ytcs-comments.csv",
    toCsv(["timestamp", "author", "video", "length", "likes", "text"], rows)
  );
}

/* Age basis: 'analysis' (default, unchanged behavior) | 'release' (signed
 * age at the video's publish date) | 'comment' (per-comment age at the
 * comment's own timestamp). The toggle drives the age chart, the age KPIs,
 * and the min/max age filter + presets. */
function updateAgeBasisButtons() {
  const a = $("#age-basis-analysis");
  const r = $("#age-basis-release");
  const m = $("#age-basis-comment");
  a.classList.toggle("active", state.ageBasis === "analysis");
  r.classList.toggle("active", state.ageBasis === "release");
  m.classList.toggle("active", state.ageBasis === "comment");
  r.disabled = !releaseAgeAvailable;
  r.title = releaseAgeAvailable
    ? "Age at the input video's publish date — scoped to input-video commenters (cross-video-only accounts are excluded from the release signal)"
    : "Video publish date unknown — release basis unavailable";
  // Comment basis is always available (per-comment ages need no publish date).
  m.disabled = false;
  // ±7d/±30d are release-basis-only presets (days around the release).
  const pm7 = $("#age-preset-pm7");
  const pm30 = $("#age-preset-pm30");
  for (const p of [pm7, pm30]) p.disabled = state.ageBasis !== "release";
}

function updateAgeChartTitle() {
  const t = $("#chart-age-title");
  if (t) {
    if (state.ageBasis === "release") t.textContent = "Account age at video release (signed)";
    else if (state.ageBasis === "comment") t.textContent = "Account age at comment time (per comment)";
    else if (state.ageFine) t.textContent = "Account age distribution (sub-1y detail)";
    else t.textContent = "Account age distribution";
  }
}

/* Age-chart notes (5.1 + 5.2), both in the age chart card's head:
 *  - #chart-age-hint: the release-basis scoping hint (visible only on the
 *    release basis) — explains that cross-video-only accounts are excluded
 *    from the "created after release" signal.
 *  - #chart-age-unenriched: the "N accounts without age data excluded" note
 *    (visible when N > 0) — commenters in the current selection with no
 *    created_at are excluded from every age stat, so the distribution may be
 *    biased when the enrichment cap (by comment count) is hit.
 * Called from refresh() so both track the active basis + selection. */
function updateAgeChartNotes(rows) {
  const hint = $("#chart-age-hint");
  if (hint) {
    if (state.ageBasis === "release") {
      hint.textContent = "input-video commenters only";
      hint.title =
        "The release basis measures age at the INPUT video's publish date. " +
        "Commenters who only commented on cross-videos (published years apart) " +
        "have no meaningful age at that release and are excluded, so they can't " +
        "produce a false 'created after release' bot signal.";
    } else {
      hint.textContent = "";
      hint.title = "";
    }
  }
  const note = $("#chart-age-unenriched");
  if (note) {
    const cids = new Set(rows.map((c) => c.commenter));
    let n = 0;
    for (const id of cids) {
      const c = commenterById.get(id);
      if (!c || !c.created_at) n += 1;
    }
    if (n > 0) {
      note.textContent = `${n} account${n === 1 ? "" : "s"} without age data excluded`;
      note.title =
        "These accounts have no created_at (the enrichment cap was reached) and " +
        "are excluded from all age stats. If the cap hit young accounts, the age " +
        "distribution may be biased. Re-run with a higher --max-commenters or " +
        "--enrich-only to fill in.";
    } else {
      note.textContent = "";
      note.title = "";
    }
  }
}

/* Sub-1y detail toggle (analysis basis only): switches the age chart
 * between the 11-bin 1-year view and the 7-bin week/month view. The fine
 * view is useless for the release basis (signed ages; the diverging chart
 * already has day-level granularity near 0), so it is disabled there. */
function updateAgeFineToggle() {
  const b = $("#age-fine-toggle");
  if (!b) return;
  b.classList.toggle("active", state.ageFine);
  b.disabled = state.ageBasis !== "analysis";
  b.title = state.ageBasis === "analysis"
    ? "Sub-1y week/month granularity (the \"few days or weeks\" signal)"
    : "Sub-1y detail is an analysis-basis view (the release chart already has day-level granularity near 0; the comment-time chart uses the 1-year bins)";
}

function setAgeFine(on) {
  if (state.ageFine === on) return;
  state.ageFine = on;
  state.ageBin = null; // bins are view-specific — never carry an index across
  state.ageFineBin = null;
  updateAgeFineToggle();
  updateAgeChartTitle();
  state.page = 1; state.cPage = 1;
  scheduleRefresh(0);
}

/* Sync the age min/max inputs (attributes + values) to the active basis.
 * Shared by setAgeBasis and restoreStateFromHash (URL-hash restore). */
function syncAgeInputs() {
  const minEl = $("#f-age-min");
  const maxEl = $("#f-age-max");
  if (state.ageBasis === "release") {
    // Signed days: negatives allowed (created after release).
    minEl.min = "-9999"; maxEl.min = "-9999";
    minEl.step = "1"; maxEl.step = "1";
    minEl.placeholder = "Min (d)"; maxEl.placeholder = "Max (d)";
    minEl.value = state.ageMinD ?? "";
    maxEl.value = state.ageMaxD ?? "";
  } else {
    // Analysis + comment-time bases: unsigned years.
    minEl.min = "0"; maxEl.min = "0";
    minEl.step = "0.5"; maxEl.step = "0.5";
    minEl.placeholder = "Min (y)"; maxEl.placeholder = "Max (y)";
    minEl.value = state.ageMinY ?? "";
    maxEl.value = state.ageMaxY ?? "";
  }
}

function setAgeBasis(basis) {
  if (basis === state.ageBasis) return;
  state.ageBasis = basis;
  state.ageBin = null; // bins are basis-specific — never carry an index across
  state.ageFine = false; // the fine view is analysis-basis only
  state.ageFineBin = null;
  syncAgeInputs();
  updateAgeBasisButtons();
  updateAgeChartTitle();
  updateAgeFineToggle();
  state.page = 1; state.cPage = 1;
  scheduleRefresh(0);
}

function bindFilterEvents() {
  const toggle = $("#ms-toggle");
  const panel = $("#ms-panel");
  toggle.addEventListener("click", (e) => {
    e.stopPropagation();
    panel.hidden = !panel.hidden;
  });
  $("#ms-close").addEventListener("click", (e) => {
    e.stopPropagation();
    panel.hidden = true;
  });
  document.addEventListener("click", (e) => {
    if (!panel.hidden && !panel.contains(e.target)) panel.hidden = true;
  });

  $("#f-video").addEventListener("change", (e) => {
    state.video = e.target.value;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  $("#f-from").addEventListener("change", (e) => {
    state.from = e.target.value || null;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  $("#f-to").addEventListener("change", (e) => {
    state.to = e.target.value || null;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  $("#f-gran").addEventListener("change", (e) => {
    state.gran = e.target.value;
    refresh();
  });
  $("#f-likes").addEventListener("input", (e) => {
    state.minLikes = Math.max(0, parseInt(e.target.value, 10) || 0);
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  $("#f-replies").addEventListener("change", (e) => {
    state.repliesOnly = e.target.checked;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  $("#f-age-min").addEventListener("input", (e) => {
    const v = parseFloat(e.target.value);
    if (state.ageBasis === "release") state.ageMinD = isNaN(v) ? null : v;
    else state.ageMinY = isNaN(v) ? null : v;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  $("#f-age-max").addEventListener("input", (e) => {
    const v = parseFloat(e.target.value);
    if (state.ageBasis === "release") state.ageMaxD = isNaN(v) ? null : v;
    else state.ageMaxY = isNaN(v) ? null : v;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  document.querySelectorAll(".age-preset").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = btn.dataset.agePreset;
      if (state.ageBasis === "release") {
        // Release basis: bounds in signed DAYS (1y = 365d, mirroring the
        // bin table). fresh/mid/old keep their positive-side meaning;
        // ±7d/±30d are the direct bot-detection filters.
        const Y = 365;
        if (p === "fresh") { state.ageMinD = null; state.ageMaxD = Y; }
        else if (p === "mid") { state.ageMinD = 3 * Y; state.ageMaxD = 7 * Y; }
        else if (p === "old") { state.ageMinD = 10 * Y; state.ageMaxD = null; }
        else if (p === "pm7") { state.ageMinD = -7; state.ageMaxD = 7; }
        else if (p === "pm30") { state.ageMinD = -30; state.ageMaxD = 30; }
        $("#f-age-min").value = state.ageMinD ?? "";
        $("#f-age-max").value = state.ageMaxD ?? "";
      } else {
        if (p === "fresh") { state.ageMinY = null; state.ageMaxY = 1; }
        else if (p === "mid") { state.ageMinY = 3; state.ageMaxY = 7; }
        else if (p === "old") { state.ageMinY = 10; state.ageMaxY = null; }
        $("#f-age-min").value = state.ageMinY ?? "";
        $("#f-age-max").value = state.ageMaxY ?? "";
      }
      state.page = 1; state.cPage = 1;
      scheduleRefresh(0);
    });
  });
  document.querySelectorAll(".age-basis").forEach((btn) => {
    btn.addEventListener("click", () => setAgeBasis(btn.dataset.ageBasis));
  });
  $("#age-fine-toggle").addEventListener("click", () => setAgeFine(!state.ageFine));
  $("#f-reset").addEventListener("click", resetFilters);

  // Active-filter chips (1.1): delegated × handling (the row is re-rendered).
  $("#active-filters").addEventListener("click", (e) => {
    const btn = e.target.closest ? e.target.closest(".chip-x") : null;
    if (btn) clearFilter(btn.dataset.clear);
  });
  // Empty-state CTA (1.6): "clear filters" on a zero-row selection.
  $("#empty-clear").addEventListener("click", resetFilters);
  // CSV export (1.3): the filtered tables, in-browser.
  $("#export-commenters").addEventListener("click", exportCommentersCsv);
  $("#export-comments").addEventListener("click", exportCommentsCsv);
  // Collapsible table cards (C7): header toggles; the state is persisted in
  // the URL hash (no refresh needed — tables are already rendered).
  $("#collapse-commenters").addEventListener("click", () => {
    state.tblCommentersCollapsed = !state.tblCommentersCollapsed;
    syncTableCollapse();
    updateHash();
  });
  $("#collapse-comments").addEventListener("click", () => {
    state.tblCommentsCollapsed = !state.tblCommentsCollapsed;
    syncTableCollapse();
    updateHash();
  });
  // Expandable comment text (1.8): click a text cell to toggle full text
  // (delegated — the tbody is re-rendered on every refresh).
  $("#comments-table tbody").addEventListener("click", (e) => {
    const cell = e.target.closest ? e.target.closest(".text-cell") : null;
    if (cell) cell.classList.toggle("expanded");
  });

  document.querySelectorAll(".preset").forEach((btn) => {
    if (btn.dataset.agePreset != null) return; // age presets bind separately above
    btn.addEventListener("click", () => {
      const preset = btn.dataset.preset;
      const now = new Date();
      if (preset === "all") {
        state.from = null;
        state.to = null;
      } else if (preset === "7d" || preset === "30d") {
        const days = preset === "7d" ? 7 : 30;
        const from = new Date(now);
        from.setDate(now.getDate() - days);
        state.from = localDateStr(from);
        state.to = localDateStr(now);
      } else if (preset === "year") {
        state.from = `${now.getFullYear()}-01-01`;
        state.to = localDateStr(now);
      }
      syncDateInputs();
      state.page = 1; state.cPage = 1;
      scheduleRefresh(0);
    });
  });

  // Table sorting.
  for (const th of document.querySelectorAll("#commenters-table thead th")) {
    th.addEventListener("click", () => {
      const k = th.dataset.sort;
      if (state.cSortKey === k) state.cSortDir *= -1;
      else {
        state.cSortKey = k;
        state.cSortDir = k === "name" || k === "country" || k === "created_at" ? 1 : -1;
      }
      renderCommentersTable(applyFilters());
    });
  }
  for (const th of document.querySelectorAll("#comments-table thead th")) {
    th.addEventListener("click", () => {
      const k = th.dataset.sort;
      if (!k) return;
      if (state.sortKey === k) state.sortDir *= -1;
      else {
        state.sortKey = k;
        state.sortDir = k === "ts" ? -1 : 1;
      }
      renderCommentsTable(applyFilters());
    });
  }

  window.addEventListener("resize", () => {
    for (const id of Object.keys(charts)) charts[id].resize();
  });
}

/* Collapsible table cards (C7): sync the DOM (table body + pagination
 * visibility, toggle labels) from state. The card head stays visible so a
 * collapsed table can be re-opened. The `hidden` attribute drives the
 * browser; the smoke-test stub observes the same property. */
function syncTableCollapse() {
  const c = state.tblCommentersCollapsed;
  const m = state.tblCommentsCollapsed;
  $("#commenters-table-wrap").hidden = c;
  $("#commenters-pagination").hidden = c;
  $("#collapse-commenters").textContent = c ? "Show" : "Hide";
  $("#comments-table-wrap").hidden = m;
  $("#comments-pagination").hidden = m;
  $("#collapse-comments").textContent = m ? "Show" : "Hide";
}

function resetFilters() {
  state.commenters.clear();
  state.video = "all";
  state.from = null;
  state.to = null;
  state.minLikes = 0;
  state.repliesOnly = false;
  state.ageBin = null;
  state.ageFine = false;
  state.ageFineBin = null;
  state.ageBasis = "analysis";
  state.hourBin = null;
  state.weekday = null;
  state.ageMinY = null;
  state.ageMaxY = null;
  state.ageMinD = null;
  state.ageMaxD = null;
  state.page = 1; state.cPage = 1;
  // Collapse state is view state: reset restores the defaults (commenters
  // expanded, comments collapsed) so the hash re-encodes to empty.
  state.tblCommentersCollapsed = false;
  state.tblCommentsCollapsed = true;
  $("#f-video").value = "all";
  $("#f-from").value = "";
  $("#f-to").value = "";
  $("#f-likes").value = "";
  $("#f-replies").checked = false;
  $("#f-age-min").value = "";
  $("#f-age-max").value = "";
  $("#f-age-min").min = "0"; $("#f-age-min").step = "0.5"; $("#f-age-min").placeholder = "Min (y)";
  $("#f-age-max").min = "0"; $("#f-age-max").step = "0.5"; $("#f-age-max").placeholder = "Max (y)";
  document.querySelectorAll("#ms-list input").forEach((cb) => (cb.checked = false));
  updateMsLabel();
  updateAgeBasisButtons();
  updateAgeChartTitle();
  updateAgeFineToggle();
  syncTableCollapse();
  scheduleRefresh(0);
}

/* ---------------- chart interactions (cross-filtering) ---------------- */
/*
 * The slider (dataZoom) is the continuous input: it is debounced so the
 * graphs update only after the user pauses (~1.2 s), preventing update
 * collisions while dragging. Discrete actions (bar clicks, selects, dates)
 * refresh immediately via scheduleRefresh(0).
 */
function onTimeZoom(params) {
  if (zoomReapplying) return; // re-applying the window fires this again
  const n = timeKeys.length;
  if (!n) return;
  const start = Math.max(0, Math.min(100, params.start ?? 0));
  const end = Math.max(0, Math.min(100, params.end ?? 100));
  if (start <= 0 && end >= 100) {
    state.from = null;
    state.to = null;
  } else {
    const i0 = Math.min(n - 1, Math.round((start / 100) * (n - 1)));
    const i1 = Math.min(n - 1, Math.max(i0, Math.round((end / 100) * (n - 1))));
    state.from = bucketSpan(timeKeys[i0], state.gran)[0];
    state.to = bucketSpan(timeKeys[i1], state.gran)[1];
  }
  syncDateInputs();
  state.page = 1; state.cPage = 1;
  scheduleRefresh(1200);
}

function bindChartEvents() {
  const time = makeChart("chart-time");
  time.on("click", (p) => {
    if (p.dataIndex == null || !timeKeys[p.dataIndex]) return;
    const [f, t] = bucketSpan(timeKeys[p.dataIndex], state.gran);
    if (state.from === f && state.to === t) {
      state.from = null; // clicking the selected bucket again clears it
      state.to = null;
    } else {
      state.from = f;
      state.to = t;
    }
    syncDateInputs();
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  time.on("dataZoom", onTimeZoom);
  makeChart("chart-3h").on("click", (p) => {
    state.hourBin = state.hourBin === p.dataIndex ? null : p.dataIndex;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  makeChart("chart-weekday").on("click", (p) => {
    state.weekday = state.weekday === p.dataIndex ? null : p.dataIndex;
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  makeChart("chart-age").on("click", (p) => {
    // View-aware: release basis / coarse analysis view → ageBin, fine
    // sub-1y view → ageFineBin (the two are mutually exclusive).
    if (state.ageBasis === "release" || !state.ageFine) {
      state.ageBin = state.ageBin === p.dataIndex ? null : p.dataIndex;
    } else {
      state.ageFineBin = state.ageFineBin === p.dataIndex ? null : p.dataIndex;
    }
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
  // Top-commenter click filter (5.3): clicking a bar filters to that
  // commenter (completing the cross-filter set); a re-click clears it.
  makeChart("chart-top").on("click", (p) => {
    const id = topIds[p.dataIndex];
    if (!id) return;
    if (state.commenters.size === 1 && state.commenters.has(id)) {
      state.commenters.clear();
    } else {
      state.commenters = new Set([id]);
    }
    document.querySelectorAll("#ms-list input").forEach((cb) => (cb.checked = state.commenters.has(cb.value)));
    updateMsLabel();
    state.page = 1; state.cPage = 1;
    scheduleRefresh(0);
  });
}

/* ---------------- main ---------------- */
function refresh() {
  const rowsAll = applyFilters();
  // Empty state (1.6): a zero-row selection shows a "clear filters" CTA
  // instead of empty charts and "—" KPIs.
  const empty = rowsAll.length === 0;
  $("#empty-state").hidden = !empty;
  $("#kpis").style.display = empty ? "none" : "";
  $("#charts").style.display = empty ? "none" : "";
  $("#tables").style.display = empty ? "none" : "";
  renderKPIs(rowsAll);
  // Scorecard + heatmap + trend are display-only views: they always render
  // the fully filtered selection (no exclude-self — they are not filter
  // sources), so they respect every active cross-filter.
  renderScorecard(rowsAll);
  renderHeatmap(rowsAll);
  renderAgeTrend(rowsAll);
  // "Exclude-self" rendering: a chart that is the source of an active
  // selection shows the full distribution (selection highlighted) so the
  // user can switch slices without losing context; everything else filters
  // down to the selection.
  const hasTimeSel = state.from != null || state.to != null;
  renderTimeChart(hasTimeSel ? applyFilters("time") : rowsAll);
  render3hChart(state.hourBin != null ? applyFilters("hourBin") : rowsAll);
  renderWeekdayChart(state.weekday != null ? applyFilters("weekday") : rowsAll);
  // Exclude-self for BOTH age views (coarse bin or fine sub-1y bin).
  renderAgeChart(
    state.ageBin != null ? applyFilters("ageBin")
      : state.ageFineBin != null ? applyFilters("ageFineBin")
      : rowsAll
  );
  renderTopChart(rowsAll);
  renderCommentersTable(rowsAll);
  renderCommentsTable(rowsAll);
  updateAgeChartNotes(rowsAll);
  renderActiveFilters();
  updateHash();
}

/* Init robustness: the init chain is wrapped in try/catch so a failure
 * anywhere shows a visible error banner instead of a silent blank page.
 * bindChartEvents() runs BEFORE the first refresh() — it only needs the
 * lazily-created chart instances — so chart click handlers stay active
 * even if refresh() throws. */
function showInitError(err) {
  const banner = $("#init-error");
  if (!banner) return;
  banner.hidden = false;
  const msg = $("#init-error-msg");
  if (msg) msg.textContent = String((err && err.message) || err);
}
try {
  renderHeader();
  buildVideoFilter();
  buildCommenterList();
  bindFilterEvents();
  restoreStateFromHash(); // 1.2: re-open a shared view state (before the first render)
  syncTableCollapse(); // C7: sync the table-card visibility to the (restored) state
  updateAgeBasisButtons();
  updateAgeChartTitle();
  updateAgeFineToggle();
  bindChartEvents(); // before the first refresh: handlers must survive a refresh() failure
  refresh();
} catch (err) {
  showInitError(err);
}

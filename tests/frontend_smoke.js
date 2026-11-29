// Frontend smoke test: run app.js in Node with a stub DOM + stub echarts,
// using the real data.js from an E2E run. Verifies filtering, KPIs, chart
// data, table rendering, and the cross-filtering interactions (chart clicks,
// debounced slider zoom, age MIN/MAX + presets, reset).
"use strict";
const fs = require("fs");
const path = require("path");

const outDir = process.argv[2] || "/work/out_e2e";
// "main" (default): full interaction suite. "decode": app.js is loaded with
// a pre-set URL hash and the restored view state is verified (1.2).
const mode = process.argv[3] || "main";

// ---- stubs ----------------------------------------------------------------
const elements = {};
function makeEl(id) {
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    checked: false,
    hidden: false,
    style: {},
    dataset: {},
    className: "",
    classList: { toggle() {}, add() {}, remove() {} },
    children: [],
    listeners: {},
    addEventListener(ev, fn) {
      (this.listeners[ev] = this.listeners[ev] || []).push(fn);
    },
    appendChild(c) {
      this.children.push(c);
    },
    querySelectorAll() {
      return [];
    },
    querySelector() {
      return null;
    },
    click() {},
    remove() {},
  };
}
function el(id) {
  if (!elements[id]) elements[id] = makeEl(id);
  return elements[id];
}
const chartOptions = {};
const chartInstances = {};
global.window = { addEventListener() {} };
// URL-hash view state (1.2): a minimal location/history stub so the app's
// hash encode/decode is exercisable in Node.
global.location = { hash: "", pathname: "/", search: "" };
global.history = {
  replaceState(_s, _t, url) {
    // Browser semantics: location.hash includes the leading "#".
    location.hash = url.startsWith("#") ? url : "";
  },
};
// CSV export (1.3): Blob/URL stubs capturing the exported content.
const downloads = [];
global.Blob = class {
  constructor(parts, opts) {
    this.content = parts.join("");
    this.type = (opts || {}).type;
  }
};
global.URL = {
  createObjectURL: (b) => {
    downloads.push(b);
    return "blob:fake-" + downloads.length;
  },
  revokeObjectURL: () => {},
};
global.document = {
  body: el("body"),
  getElementById(id) {
    return el(id);
  },
  querySelector(sel) {
    return el(sel.replace(/^#/, ""));
  },
  querySelectorAll(sel) {
    // ".class" selectors are supported (used for the preset buttons);
    // everything else stays a no-op as before.
    if (sel.startsWith(".")) {
      const cls = sel.slice(1);
      return Object.values(elements).filter(
        (e) => (e.className || "").split(/\s+/).includes(cls)
      );
    }
    return [];
  },
  addEventListener() {},
  createElement(tag) {
    return makeEl("created-" + tag);
  },
};
global.echarts = {
  init(chartEl) {
    const inst = {
      el: chartEl.id,
      handlers: {},
      actions: [],
      setOption(opt) {
        chartOptions[chartEl.id] = opt;
      },
      on(ev, fn) {
        (this.handlers[ev] = this.handlers[ev] || []).push(fn);
      },
      dispatchAction(a) {
        this.actions.push(a); // recording no-op
      },
      resize() {},
    };
    chartInstances[chartEl.id] = inst;
    return inst;
  },
};
global.addEventListener = () => {};

// Register the preset buttons the way index.html defines them, so the app's
// ".preset" / ".age-preset" bindings find them.
for (const p of ["all", "7d", "30d", "year"]) {
  const b = el("preset-" + p);
  b.className = "preset";
  b.dataset.preset = p;
}
for (const p of ["fresh", "mid", "old", "pm7", "pm30"]) {
  const b = el("age-preset-" + p);
  b.className = "preset age-preset";
  b.dataset.agePreset = p;
}
// Age-basis segmented control (index.html: .age-basis buttons).
const bAn = el("age-basis-analysis");
bAn.className = "preset age-basis active";
bAn.dataset.ageBasis = "analysis";
const bRel = el("age-basis-release");
bRel.className = "preset age-basis";
bRel.dataset.ageBasis = "release";
const bCom = el("age-basis-comment");
bCom.className = "preset age-basis";
bCom.dataset.ageBasis = "comment";
// Init error banner (index.html: hidden by default, shown only if the
// init chain throws — the page must never be silently blank).
el("init-error").hidden = true;

// ---- load data.js + app.js --------------------------------------------------
eval(fs.readFileSync(path.join(outDir, "data.js"), "utf-8"));
const DATA = window.YTCS_DATA;
console.log("data.js loaded:", DATA.comments.length, "comments,", DATA.commenters.length, "commenters");

// Synthesize the release basis: the E2E data.js predates published_at, so
// inject a known publish date (the real upload date of dQw4w9WgXcQ) and a few
// post-release account creations (the bot signal). Deterministic, dataset-
// independent; the app and the independent re-computation below both read
// the same mutated DATA.
if (!DATA.input_video.published_at) {
  DATA.input_video.published_at = "2009-10-24T00:00:00Z";
}
let nPost = 0;
for (const c of DATA.commenters) {
  if (nPost >= 5) break;
  if (!c.created_at) continue;
  c.created_at = "2010-01-01"; // 69 days AFTER the release
  nPost++;
}

// Synthesize a cross-video scenario (5.1): a commenter who ONLY commented
// on a cross-video (published years apart from the input video), created
// AFTER the input video's release. Without the 5.1 scoping, this account
// would show a false "created after release" bot signal; with it, the
// account is excluded from the release basis.
const CROSS_VIDEO_ID = "CROSSVIDEO123";
const CROSS_ONLY_ID = "CROSSONLYCOMMENTER";
DATA.videos.push({
  id: CROSS_VIDEO_ID, title: "A cross-video (2020)",
  url: "https://www.youtube.com/watch?v=" + CROSS_VIDEO_ID,
  is_input: false, published_at: "2020-05-01T00:00:00Z",
});
DATA.commenters.push({
  id: CROSS_ONLY_ID, name: "Cross-Video Only Bot", country: "",
  created_at: "2010-06-01", // AFTER the input video's release (2009-10-24)
  subs: null, views: null, cross_video_count: 1, enriched: true,
});
DATA.comments.push({
  id: "crosscomment1", commenter: CROSS_ONLY_ID, video: CROSS_VIDEO_ID,
  video_title: "A cross-video (2020)", ts: "2020-05-02T10:00:00Z",
  len: 10, likes: 0, text: "cross-video only comment",
  is_reply: false, source: "cross",
});

// Synthesize unenriched accounts (5.2): commenters with no created_at (the
// enrichment cap was reached). They are excluded from all age stats; the UI
// shows a "N accounts without age data excluded" note on the age chart.
const UNENRICHED_IDS = ["UNENRICHED1", "UNENRICHED2", "UNENRICHED3"];
for (const uid of UNENRICHED_IDS) {
  DATA.commenters.push({
    id: uid, name: "Unenriched " + uid, country: "",
    created_at: "", subs: null, views: null, cross_video_count: 0, enriched: false,
  });
  DATA.comments.push({
    id: "unenrichedcomment" + uid, commenter: uid, video: DATA.input_video.id,
    video_title: DATA.input_video.title, ts: "2015-01-01T10:00:00Z",
    len: 10, likes: 0, text: "unenriched comment", is_reply: false, source: "input",
  });
}

// Decode mode: set the URL hash BEFORE app.js loads, so the restore path
// (restoreStateFromHash) is exercised on the real initial render. Values are
// dataset-derived (top commenter / busiest 3h bin / busiest weekday) so the
// independent re-computation in decodeChecks agrees.
if (mode === "decode") {
  const tc = new Map();
  for (const c of DATA.comments) tc.set(c.commenter, (tc.get(c.commenter) || 0) + 1);
  const topId = [...tc.entries()].sort((a, b) => b[1] - a[1])[0][0];
  const bins = new Array(8).fill(0);
  const wds = new Array(7).fill(0);
  for (const c of DATA.comments) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    bins[Math.min(7, Math.floor(d.getHours() / 3))] += 1;
    wds[(d.getDay() + 6) % 7] += 1;
  }
  location.hash = "#" + [
    "basis=comment", "gran=week", "amin=0", "c=" + topId,
    "hbin=" + bins.indexOf(Math.max(...bins)), "wd=" + wds.indexOf(Math.max(...wds)),
    "tc=1", "td=1", // C7: non-default collapse state (commenters collapsed,
    // comments-details expanded)
  ].join("&");
  console.log("decode mode: hash = " + location.hash);
}

// file:// mode: history.replaceState throws a SecurityError (Chrome ≥45 /
// Safari on file:// pages). The app must render completely and keep the
// chart click handlers active — hash state is best-effort and must never
// abort refresh() or the init chain.
if (mode === "fileproto") {
  global.history.replaceState = () => {
    const err = new Error(
      "SecurityError: History.replaceState() cannot be called on a file:// URL"
    );
    err.name = "SecurityError";
    throw err;
  };
  console.log("fileproto mode: history.replaceState now throws (file:// simulation)");
}

eval(fs.readFileSync(path.join(outDir, "app.js"), "utf-8"));

// ---- helpers ----------------------------------------------------------------
let failures = 0;
function check(name, cond) {
  console.log((cond ? "PASS" : "FAIL") + "  " + name);
  if (!cond) failures++;
}
const fmt = (n) => n.toLocaleString("en-US");
const val = (x) => (x && typeof x === "object" ? x.value : x);
const seriesData = (id) => (chartOptions[id] ? chartOptions[id].series[0].data.map(val) : []);
const seriesItems = (id) => (chartOptions[id] ? chartOptions[id].series[0].data : []);
// The age chart is two-series: [0] = ghost baseline (all scraped),
// [1] = filtered selection (the one the old single-series checks targeted).
const ageSelData = (id) => (chartOptions[id] ? chartOptions[id].series[1].data.map(val) : []);
const ageSelItems = (id) => (chartOptions[id] ? chartOptions[id].series[1].data : []);
const ageBaseData = (id) => (chartOptions[id] ? chartOptions[id].series[0].data.map(val) : []);
const clickChart = (id, dataIndex) =>
  chartInstances[id].handlers.click.forEach((fn) => fn({ dataIndex }));
const fire = (id, ev) =>
  elements[id].listeners[ev].forEach((fn) => fn({ target: elements[id] }));

// Independent re-computation of the app's primitives (dataset-independent).
const capturedAt = DATA.captured_at ? new Date(DATA.captured_at) : new Date();
const ageDays = new Map();
for (const c of DATA.commenters) {
  if (!c.created_at) continue;
  const created = new Date(c.created_at + "T00:00:00Z");
  if (isNaN(created)) continue;
  ageDays.set(c.id, Math.max(0, Math.round((capturedAt - created) / 86400000)));
}
const DPY = 365.25;
const ageBinOf = (a) => Math.min(10, Math.floor(a / DPY));
// Release basis: SIGNED days at the (synthesized) publish date, no clamp.
// Scoped to input-video commenters (5.1) — mirrors app.js: a commenter who
// only commented on a cross-video has no meaningful age at the input
// video's release and is excluded from the release basis.
const inputVideoId = DATA.input_video ? DATA.input_video.id : null;
const inputVideoCommenterIds = new Set();
if (inputVideoId) {
  for (const c of DATA.comments) {
    if (c.video === inputVideoId) inputVideoCommenterIds.add(c.commenter);
  }
}
const publishedAt = new Date(DATA.input_video.published_at);
const releaseAge = new Map();
for (const c of DATA.commenters) {
  if (!inputVideoCommenterIds.has(c.id)) continue; // 5.1: input-video commenters only
  if (!c.created_at) continue;
  const created = new Date(c.created_at + "T00:00:00Z");
  if (isNaN(created)) continue;
  releaseAge.set(c.id, Math.round((publishedAt - created) / 86400000));
}
const relBinOf = (a) => {
  if (a <= -365) return 0;
  if (a <= -181) return 1;
  if (a <= -91) return 2;
  if (a <= -31) return 3;
  if (a <= -8) return 4;
  if (a <= -1) return 5;
  if (a === 0) return 6;
  if (a <= 7) return 7;
  if (a <= 30) return 8;
  if (a <= 90) return 9;
  if (a <= 180) return 10;
  if (a <= 364) return 11;
  return 12;
};
// Comment-time basis: PER-COMMENT age in days (mirrors app.js commentAgeOf).
const createdMs = new Map();
for (const c of DATA.commenters) {
  if (!c.created_at) continue;
  const created = new Date(c.created_at + "T00:00:00Z");
  if (isNaN(created)) continue;
  createdMs.set(c.id, created.getTime());
}
const commentAgeOf = new Map();
for (const c of DATA.comments) {
  const created = createdMs.get(c.commenter);
  if (created == null || !c.ts) {
    commentAgeOf.set(c, null);
    continue;
  }
  const t = new Date(c.ts);
  commentAgeOf.set(c, isNaN(t) ? null : Math.round((t - created) / 86400000));
}
function commentCounts(rows) {
  const counts = new Array(11).fill(0);
  for (const c of rows) {
    const a = commentAgeOf.get(c);
    if (a == null) continue;
    counts[ageBinOf(a)] += 1;
  }
  return counts;
}
const baselineCommentAll = new Array(11).fill(0);
for (const a of commentAgeOf.values()) {
  if (a == null) continue;
  baselineCommentAll[ageBinOf(a)] += 1;
}
function releaseCounts(rows) {
  const cids = new Set(rows.map((c) => c.commenter));
  const counts = new Array(13).fill(0);
  for (const id of cids) {
    const a = releaseAge.get(id);
    if (a != null) counts[relBinOf(a)] += 1;
  }
  return counts;
}
function localDateStr(d) {
  return (
    d.getFullYear() +
    "-" + String(d.getMonth() + 1).padStart(2, "0") +
    "-" + String(d.getDate()).padStart(2, "0")
  );
}
function bucketKey(d, gran) {
  const y = d.getFullYear();
  if (gran === "year") return String(y);
  if (gran === "month") return `${y}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  if (gran === "week") {
    const mon = new Date(d);
    mon.setDate(d.getDate() - ((d.getDay() + 6) % 7));
    return localDateStr(mon);
  }
  return localDateStr(d); // day
}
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
// Filter DATA.comments by the given dimensions (mirrors app.js applyFilters).
function filterRows({ from = null, to = null, ageBin = null, ageFineBin = null, hourBin = null, weekday = null,
                      ageMinY = null, ageMaxY = null, ageBasis = "analysis",
                      ageMinD = null, ageMaxD = null } = {}) {
  return DATA.comments.filter((c) => {
    if (from || to) {
      if (!c.ts) return false;
      const d = localDateStr(new Date(c.ts));
      if (from && d < from) return false;
      if (to && d > to) return false;
    }
    if (ageFineBin != null) {
      const a = ageDays.get(c.commenter);
      if (a == null) return false;
      if (fineBinOf(a) !== ageFineBin) return false;
    }
    if (ageBin != null) {
      if (ageBasis === "release") {
        const a = releaseAge.get(c.commenter);
        if (a == null) return false;
        if (relBinOf(a) !== ageBin) return false;
      } else if (ageBasis === "comment") {
        const a = commentAgeOf.get(c);
        if (a == null) return false;
        if (ageBinOf(a) !== ageBin) return false;
      } else {
        const a = ageDays.get(c.commenter);
        if (a == null) return false;
        if (a < ageBin * DPY || a >= (ageBin + 1) * DPY) return false;
      }
    }
    if (ageBasis === "release") {
      if (ageMinD != null || ageMaxD != null) {
        const a = releaseAge.get(c.commenter);
        if (a == null) return false;
        if (ageMinD != null && a < ageMinD) return false;
        if (ageMaxD != null && a > ageMaxD) return false;
      }
    } else if (ageBasis === "comment") {
      if (ageMinY != null || ageMaxY != null) {
        const a = commentAgeOf.get(c);
        if (a == null) return false;
        if (ageMinY != null && a < ageMinY * DPY) return false;
        if (ageMaxY != null && a > ageMaxY * DPY) return false;
      }
    } else if (ageMinY != null || ageMaxY != null) {
      const a = ageDays.get(c.commenter);
      if (a == null) return false;
      if (ageMinY != null && a < ageMinY * DPY) return false;
      if (ageMaxY != null && a > ageMaxY * DPY) return false;
    }
    if (hourBin != null) {
      if (!c.ts) return false;
      const d = new Date(c.ts);
      if (isNaN(d)) return false;
      if (Math.floor(d.getHours() / 3) !== hourBin) return false;
    }
    if (weekday != null) {
      if (!c.ts) return false;
      const d = new Date(c.ts);
      if (isNaN(d)) return false;
      if ((d.getDay() + 6) % 7 !== weekday) return false;
    }
    return true;
  });
}
function count3h(rows) {
  const bins = new Array(8).fill(0);
  for (const c of rows) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    bins[Math.min(7, Math.floor(d.getHours() / 3))] += 1;
  }
  return bins;
}
function countWeekday(rows) {
  const counts = new Array(7).fill(0);
  for (const c of rows) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    counts[(d.getDay() + 6) % 7] += 1;
  }
  return counts;
}
function ageCounts(rows) {
  const cids = new Set(rows.map((c) => c.commenter));
  const counts = new Array(11).fill(0);
  for (const id of cids) {
    const a = ageDays.get(id);
    if (a != null) counts[ageBinOf(a)] += 1;
  }
  return counts;
}
// Sub-1y fine bins (mirrors app.js FINE_EDGES / fineAgeBinOf).
const FINE_LABELS = ["<7d", "7–14d", "2–4wk", "1–2mo", "2–3mo", "3–6mo", "6–12mo"];
const FINE_EDGES = [0, 7, 14, 28, 56, 91, 182, 365.25];
const fineBinOf = (a) => {
  for (let i = 0; i < 7; i++) if (a >= FINE_EDGES[i] && a < FINE_EDGES[i + 1]) return i;
  return -1;
};
function fineCounts(rows) {
  const cids = new Set(rows.map((c) => c.commenter));
  const counts = new Array(7).fill(0);
  for (const id of cids) {
    const a = ageDays.get(id);
    if (a == null) continue;
    const b = fineBinOf(a);
    if (b >= 0) counts[b] += 1;
  }
  return counts;
}
// Ghost baselines: the UNFILTERED (all scraped) distributions, computed once.
const baselineAgeAll = new Array(11).fill(0);
const baselineFineAll = new Array(7).fill(0);
for (const a of ageDays.values()) {
  baselineAgeAll[ageBinOf(a)] += 1;
  const b = fineBinOf(a);
  if (b >= 0) baselineFineAll[b] += 1;
}
const baselineRelAll = new Array(13).fill(0);
for (const a of releaseAge.values()) baselineRelAll[relBinOf(a)] += 1;
// Share-threshold KPI value for an age list + test (per-comment basis).
function sharePctAges(ages, test) {
  if (!ages.length) return null;
  return ((100 * ages.filter(test).length) / ages.length).toFixed(1) + "%";
}
// Share-threshold KPI value for a row set under a given age map + test.
function sharePct(rows, ageMap, test) {
  const cids = new Set(rows.map((c) => c.commenter));
  return sharePctAges([...cids].map((id) => ageMap.get(id)).filter((a) => a != null), test);
}
// Per-comment age list for a row set (comment-time basis KPIs).
const commentAges = (rows) => rows.map((c) => commentAgeOf.get(c)).filter((a) => a != null);
// Mirrors app.js fmtAge (unsigned for the comment basis).
function fmtAge(days) {
  if (days == null) return "—";
  const sign = days < 0 ? "−" : "";
  const abs = Math.abs(days);
  const y = Math.floor(abs / 365.25);
  const d = Math.round(abs % 365.25);
  return sign + (y > 0 ? `${y}y ${d}d` : `${d}d`);
}
const kpiAge = (label, value) =>
  elements["kpis"].innerHTML.includes(label + '</div><div class="kpi-value">' + value + "</div>");
const SHARE_TESTS = [
  ["Share &lt;7d", (a) => a < 7],
  ["Share &lt;30d", (a) => a < 30],
  ["Share &lt;90d", (a) => a < 90],
  ["Share &lt;1y", (a) => a < 365.25],
  ["Share &gt;10y", (a) => a > 10 * 365.25],
];
const kpiShare = (label, pct) =>
  pct != null && elements["kpis"].innerHTML.includes(label + '</div><div class="kpi-value">' + pct + "</div>");
const countTs = (rows) => rows.filter((c) => c.ts && !isNaN(new Date(c.ts).getTime())).length;
const kpiCommentCount = () => {
  const m = elements["kpis"].innerHTML.match(/Comments<\/div>\s*<div class="kpi-value">([\d,]+)</);
  return m ? m[1] : null;
};
const allOpaque = (id) => seriesItems(id).every((it) => it.itemStyle.opacity === 1);
const allOpaqueAge = (id) => ageSelItems(id).every((it) => it.itemStyle.opacity === 1);

if (mode === "decode") {
  decodeChecks();
  console.log(failures === 0 ? "ALL PASS" : failures + " FAILURES");
  process.exit(failures === 0 ? 0 : 1);
}

if (mode === "fileproto") {
  fileprotoChecks();
  console.log(failures === 0 ? "ALL PASS" : failures + " FAILURES");
  process.exit(failures === 0 ? 0 : 1);
}

// ---- Phase A: initial render -------------------------------------------------
const N = DATA.comments.length;
const N_TS = DATA.comments.filter((c) => c.ts && !isNaN(new Date(c.ts).getTime())).length;
const N_COMMENTERS = new Set(DATA.comments.map((c) => c.commenter)).size;
const N_PAGES = Math.max(1, Math.ceil(N / 50)); // app.js PAGE_SIZE = 50

const kpis = elements["kpis"].innerHTML;
check("KPIs rendered", kpis.includes("Commenters") && kpis.includes("Comments"));
check("KPI comment count = " + N, kpis.includes(">" + fmt(N) + "<"));
check("KPI commenter count = " + N_COMMENTERS, kpis.includes(">" + fmt(N_COMMENTERS) + "<"));

const timeOpt = chartOptions["chart-time"];
check("time chart option set", !!timeOpt);
if (timeOpt) {
  check("time chart total = " + N_TS, seriesData("chart-time").reduce((a, b) => a + b, 0) === N_TS);
}
const b3 = chartOptions["chart-3h"];
check("3h bins option set", !!b3);
if (b3) {
  check("3h bins total = " + N_TS, seriesData("chart-3h").reduce((a, b) => a + b, 0) === N_TS);
  check("3h bins has 8 labels", b3.xAxis.data.length === 8);
}
const wd = chartOptions["chart-weekday"];
if (wd) {
  check("weekday total = " + N_TS, seriesData("chart-weekday").reduce((a, b) => a + b, 0) === N_TS);
}

// Tables (app.js queries "#<id> tbody")
const ct = elements["comments-table tbody"].innerHTML;
check("comments table rows = min(50, N)", (ct.match(/<tr>/g) || []).length === Math.min(50, N));
const cmt = elements["commenters-table tbody"].innerHTML;
// 1.4: the commenters table is paginated (50/page) like the comments table.
const N_CPAGES = Math.max(1, Math.ceil(N_COMMENTERS / 50));
check("commenters table rows = min(50, N_COMMENTERS)",
      (cmt.match(/<tr>/g) || []).length === Math.min(50, N_COMMENTERS));

// Pagination (both tables)
const pg = elements["comments-pagination"].innerHTML;
check("pagination rendered (page 1/" + N_PAGES + ")", pg.includes("page 1/" + N_PAGES));
const cpg = elements["commenters-pagination"].innerHTML;
check("commenters pagination rendered (page 1/" + N_CPAGES + ")", cpg.includes("page 1/" + N_CPAGES));
if (N_COMMENTERS > 50) {
  elements["cpg-next"].onclick();
  check("commenters pagination: page 2 shows the next 50 rows",
    (elements["commenters-table tbody"].innerHTML.match(/<tr>/g) || []).length ===
      Math.min(50, N_COMMENTERS - 50) &&
    elements["commenters-pagination"].innerHTML.includes("page 2/" + N_CPAGES));
  elements["cpg-prev"].onclick();
  check("commenters pagination: back to page 1",
    elements["commenters-pagination"].innerHTML.includes("page 1/" + N_CPAGES));
}

// Filter bar elements exist
check("filter bar elements exist", !!elements["f-video"] && !!elements["f-from"] && !!elements["f-to"]);
check("age filter inputs exist", !!elements["f-age-min"] && !!elements["f-age-max"]);

// Wheel zoom disabled: no "inside" dataZoom on the time chart.
check("no wheel zoom (no inside dataZoom)",
  timeOpt && timeOpt.dataZoom.every((z) => z.type !== "inside"));
// Slider present iff > 40 categories (58 days at gran=day in the test set).
const timeKeyCount = timeOpt ? timeOpt.xAxis.data.length : 0;
check("time slider shown iff > 40 keys",
  timeOpt && (timeKeyCount > 40) === timeOpt.dataZoom.some((z) => z.type === "slider"));

// Video link
check("video title is a link to input_video.url",
  elements["video-title"].innerHTML.includes('<a href="' + DATA.input_video.url));
check("video URL printed verbatim", elements["video-url"].textContent === DATA.input_video.url);

// Publish date in the header (1.7): the release basis depends on it, so the
// date itself is displayed (local date of the payload's published_at).
const pubD = DATA.input_video.published_at ? new Date(DATA.input_video.published_at) : null;
check("header: publish date shown (1.7)",
  !!pubD && elements["capture-meta"].textContent.includes("published " + localDateStr(pubD)));

// Table renames (static check on the shipped index.html)
const html = fs.readFileSync(path.join(outDir, "index.html"), "utf-8");
check("table heading 'Commenters meta data'", html.includes("<h2>Commenters meta data"));
check("table heading 'Comments details'", html.includes("<h2>Comments details"));

// C5 general UX bundle: static checks on the shipped index.html + style.css.
check("C5: active-filter chip row in filter bar (1.1)", html.includes('id="active-filters"'));
check("C5: empty-state CTA in main (1.6)", html.includes('id="empty-state"') && html.includes('id="empty-clear"'));
check("C5: CSV export buttons in both table cards (1.3)",
  html.includes('id="export-commenters"') && html.includes('id="export-comments"'));
check("C5: commenters-table pagination row (1.4)", html.includes('id="commenters-pagination"'));
check("C5: expandable text-cell CSS (1.8)",
  fs.readFileSync(path.join(outDir, "style.css"), "utf-8").includes(".text-cell.expanded"));

// Age bins: 11 uniform 1-year bins
check("age chart has 11 bins", chartOptions["chart-age"].xAxis.data.length === 11);

// Ghost baseline overlay (aspect 3): two series, [0] = unfiltered baseline.
check("age chart has a ghost baseline series (2 series)",
  chartOptions["chart-age"].series.length === 2 &&
  chartOptions["chart-age"].series[0].name === "baseline" &&
  chartOptions["chart-age"].series[1].name === "selection");
check("age chart ghost = all-scraped 11-bin distribution",
  JSON.stringify(ageBaseData("chart-age")) === JSON.stringify(baselineAgeAll));

// Share-threshold KPIs (2.1), analysis basis, full dataset.
for (const [label, test] of SHARE_TESTS) {
  check("KPI " + label.replace(/&lt;/g, "<").replace(/&gt;/g, ">") + " = " + sharePct(DATA.comments, ageDays, test),
    kpiShare(label, sharePct(DATA.comments, ageDays, test)));
}

// Sub-1y detail toggle (2.2) present in the shipped index.html.
check("sub-1y detail toggle in age chart card", html.includes('id="age-fine-toggle"'));

// New UI elements (static checks on the shipped index.html)
check("age basis toggle in filter bar (3 bases)",
  html.includes('data-age-basis="release"') && html.includes('data-age-basis="comment"'));
check("±7d/±30d presets in filter bar",
  html.includes('data-age-preset="pm7"') && html.includes('data-age-preset="pm30"'));
// Test-fidelity guard: the shipped index.html must carry the IDs that
// updateAgeBasisButtons() (site/app.js) looks up — the synthetic test DOM
// always had them, which masked the divergence.
check("±7d/±30d preset buttons carry the IDs app.js looks up",
  html.includes('id="age-preset-pm7"') && html.includes('id="age-preset-pm30"'));
check("ms-panel close button present", html.includes('id="ms-close"'));
check("table has 'Age at release (days)' column", html.includes("Age at release (days)"));
// C7: full-width single scroll surface — the ≥1100px viewport lock (nested
// scroll areas) and the 1500px max-width cap are gone; the page scrolls as
// one document and the content scales to the window width.
const css = fs.readFileSync(path.join(outDir, "style.css"), "utf-8");
// C7: the ≥1100px viewport lock (body overflow:hidden + nested scroll areas)
// is gone. (C8 re-introduces a >=1100px media query for the sidebar, so this
// checks the lock itself, not the mere absence of the media query.)
check("C7: no viewport lock (body overflow:hidden removed)", !/body\s*\{[^}]*overflow:\s*hidden/.test(css));
check("C7: no max-width cap on main (full window width)", !/main\s*\{[^}]*max-width/.test(css));
check("C7: collapse toggles in both table card heads",
  html.includes('id="collapse-commenters"') && html.includes('id="collapse-comments"'));
check("C7: comments-details table starts collapsed (hidden in shipped HTML)",
  html.includes('id="comments-table-wrap" hidden'));
// C8: persistent left sidebar — the panel is a fixed bottom sheet by default
// (mobile/tablet <1100px) and a fixed full-height left column on desktop
// (>=1100px), with the page content offset to make room. The panel is a
// direct child of <body> so its position:fixed is viewport-relative.
check("C8: panel is a fixed bottom sheet by default", css.includes(".ms-panel {\n  position: fixed"));
check("C8: desktop sidebar media query (>=1100px)", css.includes("@media (min-width: 1100px)"));
check("C8: sidebar always visible on desktop (hidden overridden)", css.includes(".ms-panel[hidden] { display: flex; }"));
check("C8: content offset for the sidebar (margin-left 300px)", css.includes("margin-left: 300px"));
check("C8: sidebar head with selection label in shipped HTML",
  html.includes('class="ms-head"') && html.includes('id="ms-label"'));
check("C8: toggle button keeps its own label (mobile/tablet)", html.includes('id="ms-toggle-label"'));
check("C8: panel is a direct child of body (viewport-relative fixed)",
  html.includes('<div class="ms-panel" id="ms-panel" hidden>'));
check("age bin of 2019 days (≈5.5y) is bin 5 ('5–6y')", ageBinOf(2019) === 5);
check("age bin of 2200 days (≈6.0y) is bin 6 ('6–7y') — 1-year edges, not 2-year", ageBinOf(2200) === 6);
const expectedAge = ageCounts(DATA.comments);
check("age chart selection = filtered 1-year-bin distribution",
  JSON.stringify(ageSelData("chart-age")) === JSON.stringify(expectedAge));

// ---- Phase B: age-bin click (cross-filtering) --------------------------------
const binWithData = expectedAge.findIndex((n) => n > 0);
clickChart("chart-age", binWithData);
const rowsAge = filterRows({ ageBin: binWithData });
check("age-bin click: KPI comment count filtered",
  kpiCommentCount() === fmt(rowsAge.length));
check("age-bin click: 3h chart filtered",
  JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsAge)));
check("age-bin click: weekday chart filtered",
  JSON.stringify(seriesData("chart-weekday")) === JSON.stringify(countWeekday(rowsAge)));
check("age-bin click: time chart filtered",
  seriesData("chart-time").reduce((a, b) => a + b, 0) === countTs(rowsAge));
check("age-bin click: age chart stays full (exclude-self)",
  JSON.stringify(ageSelData("chart-age")) === JSON.stringify(expectedAge));
check("age-bin click: ghost baseline unchanged by the selection",
  JSON.stringify(ageBaseData("chart-age")) === JSON.stringify(baselineAgeAll));
check("age-bin click: selected bin highlighted, others dimmed",
  ageSelItems("chart-age")[binWithData].itemStyle.opacity === 1 &&
  ageSelItems("chart-age").every((it, i) =>
    i === binWithData ? it.itemStyle.opacity === 1 : it.itemStyle.opacity === 0.35));
clickChart("chart-age", binWithData);
check("age-bin re-click clears selection",
  kpiCommentCount() === fmt(N) && allOpaqueAge("chart-age"));

// ---- Phase C: 3h-bin click ----------------------------------------------------
const binsAll = count3h(DATA.comments);
const hBin = binsAll.findIndex((n) => n > 0);
clickChart("chart-3h", hBin);
const rows3h = filterRows({ hourBin: hBin });
check("3h-bin click: KPI comment count filtered", kpiCommentCount() === fmt(rows3h.length));
check("3h-bin click: weekday chart filtered",
  JSON.stringify(seriesData("chart-weekday")) === JSON.stringify(countWeekday(rows3h)));
check("3h-bin click: age chart filtered",
  JSON.stringify(ageSelData("chart-age")) === JSON.stringify(ageCounts(rows3h)));
check("3h-bin click: 3h chart stays full + highlighted",
  JSON.stringify(seriesData("chart-3h")) === JSON.stringify(binsAll) &&
  seriesItems("chart-3h")[hBin].itemStyle.opacity === 1 &&
  seriesItems("chart-3h").every((it, i) =>
    i === hBin ? it.itemStyle.opacity === 1 : it.itemStyle.opacity === 0.35));
clickChart("chart-3h", hBin);
check("3h-bin re-click clears selection", kpiCommentCount() === fmt(N) && allOpaque("chart-3h"));

// ---- Phase D: weekday click ----------------------------------------------------
const wdAll = countWeekday(DATA.comments);
const wIdx = wdAll.findIndex((n) => n > 0);
clickChart("chart-weekday", wIdx);
const rowsWd = filterRows({ weekday: wIdx });
check("weekday click: KPI comment count filtered", kpiCommentCount() === fmt(rowsWd.length));
check("weekday click: 3h chart filtered",
  JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsWd)));
check("weekday click: weekday chart stays full + highlighted",
  JSON.stringify(seriesData("chart-weekday")) === JSON.stringify(wdAll) &&
  seriesItems("chart-weekday")[wIdx].itemStyle.opacity === 1);
clickChart("chart-weekday", wIdx);
check("weekday re-click clears selection", kpiCommentCount() === fmt(N) && allOpaque("chart-weekday"));

// ---- Phase E: time-chart bar click ---------------------------------------------
const tKeys = chartOptions["chart-time"].xAxis.data;
clickChart("chart-time", 0);
const [f0, t0] = bucketSpan(tKeys[0], "day");
check("time bar click: from/to set to bucket span + date inputs synced",
  elements["f-from"].value === f0 && elements["f-to"].value === t0);
const rowsDay = filterRows({ from: f0, to: t0 });
check("time bar click: 3h chart filtered",
  JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsDay)));
check("time bar click: time chart stays full + bucket highlighted",
  seriesData("chart-time").reduce((a, b) => a + b, 0) === N_TS &&
  seriesItems("chart-time")[0].itemStyle.opacity === 1 &&
  seriesItems("chart-time").every((it, i) =>
    i === 0 ? it.itemStyle.opacity === 1 : it.itemStyle.opacity === 0.35));
clickChart("chart-time", 0);
check("time bar re-click clears range + date inputs",
  elements["f-from"].value === "" && elements["f-to"].value === "");

// ---- Phase F: time-chart slider (debounced dataZoom) -----------------------------
async function phaseF() {
  const n = tKeys.length;
  if (n <= 40) {
    console.log("SKIP  dataZoom (no slider: " + n + " keys at gran=day)");
    return;
  }
  chartInstances["chart-time"].handlers.dataZoom.forEach((fn) => fn({ start: 25, end: 75 }));
  // Debounced: charts must not update before the pause elapses.
  check("dataZoom: charts not updated before debounce",
    seriesData("chart-3h").reduce((a, b) => a + b, 0) === N_TS);
  await new Promise((r) => setTimeout(r, 1300));
  const i0 = Math.min(n - 1, Math.round(0.25 * (n - 1)));
  const i1 = Math.min(n - 1, Math.round(0.75 * (n - 1)));
  const ef = bucketSpan(tKeys[i0], "day")[0];
  const et = bucketSpan(tKeys[i1], "day")[1];
  check("dataZoom: from/to mapped from window after debounce + date inputs synced",
    elements["f-from"].value === ef && elements["f-to"].value === et);
  const rowsZoom = filterRows({ from: ef, to: et });
  check("dataZoom: 3h chart filtered",
    JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsZoom)));
  check("dataZoom: slider window re-applied via dispatchAction",
    chartInstances["chart-time"].actions.some(
      (a) => a.type === "dataZoom" && a.start >= 0 && a.end <= 100
    ));
  // Reset clears the slider range.
  fire("f-reset", "click");
  check("reset after dataZoom: date inputs cleared",
    elements["f-from"].value === "" && elements["f-to"].value === "");
  check("reset after dataZoom: KPIs back to full", kpiCommentCount() === fmt(N));
}

// ---- Phase G: age MIN/MAX + presets ---------------------------------------------
function phaseG() {
  elements["f-age-min"].value = "3";
  fire("f-age-min", "input");
  elements["f-age-max"].value = "7";
  fire("f-age-max", "input");
  const rowsMid = filterRows({ ageMinY: 3, ageMaxY: 7 });
  check("age MIN/MAX inputs: KPI comment count filtered", kpiCommentCount() === fmt(rowsMid.length));
  check("age MIN/MAX inputs: 3h chart filtered",
    JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsMid)));
  elements["f-age-min"].value = "";
  fire("f-age-min", "input");
  elements["f-age-max"].value = "";
  fire("f-age-max", "input");
  check("age MIN/MAX cleared: KPIs back to full", kpiCommentCount() === fmt(N));

  fire("age-preset-fresh", "click");
  check("preset fresh: max=1 applied + inputs synced",
    String(elements["f-age-max"].value) === "1" && elements["f-age-min"].value === "" &&
    kpiCommentCount() === fmt(filterRows({ ageMaxY: 1 }).length));
  fire("age-preset-mid", "click");
  check("preset mid: min=3 max=7 applied + inputs synced",
    String(elements["f-age-min"].value) === "3" && String(elements["f-age-max"].value) === "7" &&
    kpiCommentCount() === fmt(filterRows({ ageMinY: 3, ageMaxY: 7 }).length));
  fire("age-preset-old", "click");
  check("preset old: min=10 applied + inputs synced",
    String(elements["f-age-min"].value) === "10" && elements["f-age-max"].value === "" &&
    kpiCommentCount() === fmt(filterRows({ ageMinY: 10 }).length));
  // Keep this phase self-contained: clear the preset so later phases start
  // from the full dataset.
  elements["f-age-min"].value = "";
  fire("f-age-min", "input");
  check("preset cleared: KPIs back to full", kpiCommentCount() === fmt(N));
}

// ---- Phase G2: age basis = "at video release" (signed, diverging) ------------------
function phaseG2() {
  // Toggle exists; release basis available (published_at synthesized above).
  check("age basis toggle exists",
    !!elements["age-basis-analysis"] && !!elements["age-basis-release"]);
  check("release basis enabled (published_at present)",
    elements["age-basis-release"].disabled === false);

  fire("age-basis-release", "click");
  const relOpt = chartOptions["chart-age"];
  check("release chart is horizontal diverging (13 bins)",
    relOpt && relOpt.yAxis.type === "category" && relOpt.xAxis.type === "value" &&
    relOpt.yAxis.data.length === 13);
  const expectedRel = releaseCounts(DATA.comments);
  // Diverging: negative bins are drawn with signed (negative) values, so
  // compare absolute counts.
  check("release chart counts match signed 13-bin distribution",
    JSON.stringify(ageSelData("chart-age").map(Math.abs)) === JSON.stringify(expectedRel));
  check("release chart: negative bins extend left of the 0 axis (signed values)",
    ageSelItems("chart-age").slice(0, 6).every((it) => it.value <= 0) &&
    ageSelItems("chart-age").slice(6).every((it) => it.value >= 0));
  check("release chart: negative bins warning hue, zero neutral, positive purple",
    ageSelItems("chart-age")[0].itemStyle.color === "#f87171" &&
    ageSelItems("chart-age")[6].itemStyle.color === "#9aa3b2" &&
    ageSelItems("chart-age")[12].itemStyle.color === "#a78bfa");
  check("release chart ghost = all-scraped signed 13-bin distribution",
    JSON.stringify(ageBaseData("chart-age").map(Math.abs)) === JSON.stringify(baselineRelAll));

  // Share-threshold KPIs (2.1) follow the release basis (signed ages).
  for (const [label, test] of SHARE_TESTS) {
    check("release-basis KPI " + label.replace(/&lt;/g, "<").replace(/&gt;/g, ">") + " = " + sharePct(DATA.comments, releaseAge, test),
      kpiShare(label, sharePct(DATA.comments, releaseAge, test)));
  }

  // Sub-1y toggle is disabled on the release basis.
  check("sub-1y toggle disabled on release basis",
    elements["age-fine-toggle"].disabled === true);

  // Headline bot-signal KPI (the 5 synthesized post-release accounts).
  const knownRel = [...releaseAge.values()];
  const after = knownRel.filter((a) => a < 0).length;
  const pct = (100 * after / knownRel.length).toFixed(1);
  check("KPI 'Created after release' = " + after + " (" + pct + "%)",
    elements["kpis"].innerHTML.includes("Created after release") &&
    elements["kpis"].innerHTML.includes(">" + after + " (" + pct + "%)<"));

  // 5.1 scoping: the cross-video-only commenter (created after the input
  // video's release) must NOT be in the release basis — otherwise it would
  // be a false "created after release" bot signal. The KPI check above
  // already excludes it (releaseAge is scoped); assert it explicitly.
  check("5.1: cross-video-only commenter excluded from release basis",
    !releaseAge.has(CROSS_ONLY_ID));
  // Sanity: the cross-only commenter WOULD be post-release if unscoped
  // (created 2010-06-01 > release 2009-10-24), so the exclusion is meaningful.
  check("5.1: cross-only commenter is post-release if unscoped (exclusion is meaningful)",
    Math.round((publishedAt - new Date("2010-06-01T00:00:00Z")) / 86400000) < 0);

  // 5.2: the unenriched-exclusion note is shown on the age chart (3
  // unenriched accounts in the selection, excluded from all age stats).
  check("5.2: unenriched-exclusion note shown on the age chart",
    elements["chart-age-unenriched"].textContent.includes("3 accounts without age data excluded"));
  // The release-basis scoping hint is visible on the release basis.
  check("5.1: release-basis scoping hint visible on the release basis",
    elements["chart-age-hint"].textContent.includes("input-video commenters only"));

  // Negative-bin cross-filter (bin 4 = −30…−8d: the synthesized accounts land here).
  const negBin = expectedRel.findIndex((n, i) => i < 6 && n > 0);
  clickChart("chart-age", negBin);
  const rowsNeg = filterRows({ ageBin: negBin, ageBasis: "release" });
  check("negative-bin click: KPI comment count filtered",
    kpiCommentCount() === fmt(rowsNeg.length));
  check("negative-bin click: 3h chart filtered",
    JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsNeg)));
  check("negative-bin click: selected bin highlighted, others dimmed",
    ageSelItems("chart-age")[negBin].itemStyle.opacity === 1 &&
    ageSelItems("chart-age").every((it, i) =>
      i === negBin ? it.itemStyle.opacity === 1 : it.itemStyle.opacity === 0.35));
  clickChart("chart-age", negBin);
  check("negative-bin re-click clears selection", kpiCommentCount() === fmt(N));

  // ±7d / ±30d presets (bot-detection filters) + negative min/max inputs.
  fire("age-preset-pm7", "click");
  check("preset ±7d: inputs synced to -7..7 + KPIs filtered",
    String(elements["f-age-min"].value) === "-7" && String(elements["f-age-max"].value) === "7" &&
    kpiCommentCount() === fmt(filterRows({ ageBasis: "release", ageMinD: -7, ageMaxD: 7 }).length));
  fire("age-preset-pm30", "click");
  check("preset ±30d: inputs synced to -30..30 + KPIs filtered",
    String(elements["f-age-min"].value) === "-30" && String(elements["f-age-max"].value) === "30" &&
    kpiCommentCount() === fmt(filterRows({ ageBasis: "release", ageMinD: -30, ageMaxD: 30 }).length));
  check("±7d/±30d presets enabled on release basis",
    elements["age-preset-pm7"].disabled === false && elements["age-preset-pm30"].disabled === false);
  elements["f-age-min"].value = "";
  fire("f-age-min", "input");
  elements["f-age-max"].value = "";
  fire("f-age-max", "input");
  check("release basis: bounds cleared → KPIs back to full", kpiCommentCount() === fmt(N));

  // Signed table column: every post-release (negative) account's age must
  // render with a minus sign (dataset-independent: computed from the
  // release-age map, works with real or synthesized published_at).
  const cmt2 = elements["commenters-table tbody"].innerHTML;
  const negAges = [...releaseAge.values()].filter((a) => a < 0);
  check("table renders negative release ages with a minus sign",
    negAges.length > 0 && negAges.some((a) => cmt2.includes('class="num">' + a + "<")));

  // Back to the analysis basis: 11-bin vertical chart restored, KPI gone.
  fire("age-basis-analysis", "click");
  check("back to analysis basis: 11-bin vertical chart restored",
    chartOptions["chart-age"].xAxis.type === "category" &&
    chartOptions["chart-age"].xAxis.data.length === 11 &&
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(ageCounts(DATA.comments)));
  check("back to analysis basis: 'Created after release' KPI gone",
    !elements["kpis"].innerHTML.includes("Created after release"));
  check("back to analysis basis: sub-1y toggle re-enabled",
    elements["age-fine-toggle"].disabled === false);
}

// ---- Phase G3: sub-1y fine young-age histogram (2.2) -------------------------
function phaseG3() {
  fire("age-fine-toggle", "click");
  const opt = chartOptions["chart-age"];
  check("fine toggle: 7 sub-1y bins (week/month granularity)",
    JSON.stringify(opt.xAxis.data) === JSON.stringify(FINE_LABELS));
  check("fine toggle: chart title updated",
    elements["chart-age-title"].textContent === "Account age distribution (sub-1y detail)");
  const expectedFine = fineCounts(DATA.comments);
  check("fine chart selection = sub-1y distribution",
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(expectedFine));
  check("fine chart ghost = all-scraped sub-1y distribution",
    JSON.stringify(ageBaseData("chart-age")) === JSON.stringify(baselineFineAll));

  // Fine-bin cross-filter (pick the first non-empty fine bin).
  const fBin = expectedFine.findIndex((n) => n > 0);
  clickChart("chart-age", fBin);
  const rowsFine = filterRows({ ageFineBin: fBin });
  check("fine-bin click: KPI comment count filtered",
    kpiCommentCount() === fmt(rowsFine.length));
  check("fine-bin click: 3h chart filtered",
    JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsFine)));
  check("fine-bin click: age chart stays full (exclude-self)",
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(expectedFine));
  check("fine-bin click: selected bin highlighted, others dimmed",
    ageSelItems("chart-age")[fBin].itemStyle.opacity === 1 &&
    ageSelItems("chart-age").every((it, i) =>
      i === fBin ? it.itemStyle.opacity === 1 : it.itemStyle.opacity === 0.35));
  // Share KPIs follow the fine-bin selection.
  for (const [label, test] of SHARE_TESTS) {
    check("fine-bin selection KPI " + label.replace(/&lt;/g, "<").replace(/&gt;/g, ">") + " = " + sharePct(rowsFine, ageDays, test),
      kpiShare(label, sharePct(rowsFine, ageDays, test)));
  }
  clickChart("chart-age", fBin);
  check("fine-bin re-click clears selection",
    kpiCommentCount() === fmt(N) && allOpaqueAge("chart-age"));

  // Toggle off: 11-bin view restored, no fine selection carried over.
  fire("age-fine-toggle", "click");
  check("fine toggle off: 11-bin view restored",
    chartOptions["chart-age"].xAxis.data.length === 11 &&
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(ageCounts(DATA.comments)));
  check("fine toggle off: title restored",
    elements["chart-age-title"].textContent === "Account age distribution");
}

// ---- Phase G4: age basis = "at comment time" (per-comment) ----------------------
function phaseG4() {
  check("comment basis toggle exists", !!elements["age-basis-comment"]);
  check("comment basis enabled (no video publish date needed)",
    elements["age-basis-comment"].disabled === false);

  fire("age-basis-comment", "click");
  const opt = chartOptions["chart-age"];
  check("comment chart is vertical 11-bin (per comment)",
    opt && opt.xAxis.type === "category" && opt.xAxis.data.length === 11 &&
    opt.xAxis.data[0] === "<1y" && opt.xAxis.data[10] === "10y+");
  check("comment chart title updated",
    elements["chart-age-title"].textContent === "Account age at comment time (per comment)");
  const expectedCom = commentCounts(DATA.comments);
  check("comment chart counts = per-comment 11-bin distribution",
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(expectedCom));
  check("comment chart ghost = all-comments per-comment distribution",
    JSON.stringify(ageBaseData("chart-age")) === JSON.stringify(baselineCommentAll));

  // KPIs follow the per-comment basis (per-comment ages, not per-account).
  const comAges = commentAges(DATA.comments);
  const comSorted = [...comAges].sort((a, b) => a - b);
  const comMid = Math.floor(comSorted.length / 2);
  const comMedian = comSorted.length % 2 ? comSorted[comMid] : (comSorted[comMid - 1] + comSorted[comMid]) / 2;
  const comMean = comAges.reduce((a, b) => a + b, 0) / comAges.length;
  check("comment-basis KPI Age min = " + fmtAge(Math.min(...comAges)),
    kpiAge("Age min", fmtAge(Math.min(...comAges))));
  check("comment-basis KPI Age max = " + fmtAge(Math.max(...comAges)),
    kpiAge("Age max", fmtAge(Math.max(...comAges))));
  check("comment-basis KPI Age mean = " + fmtAge(comMean),
    kpiAge("Age mean", fmtAge(comMean)));
  check("comment-basis KPI Age median = " + fmtAge(comMedian),
    kpiAge("Age median", fmtAge(comMedian)));
  check("comment-basis KPIs labelled 'account age (at comment time)'",
    elements["kpis"].innerHTML.includes("account age (at comment time)"));
  for (const [label, test] of SHARE_TESTS) {
    check("comment-basis KPI " + label.replace(/&lt;/g, "<").replace(/&gt;/g, ">") + " = " + sharePctAges(comAges, test),
      kpiShare(label, sharePctAges(comAges, test)));
  }
  check("no 'Created after release' KPI on comment basis",
    !elements["kpis"].innerHTML.includes("Created after release"));

  // Sub-1y toggle + ±7d/±30d presets stay off on the comment basis.
  check("sub-1y toggle disabled on comment basis",
    elements["age-fine-toggle"].disabled === true);
  check("±7d/±30d presets disabled on comment basis",
    elements["age-preset-pm7"].disabled === true && elements["age-preset-pm30"].disabled === true);

  // Bin cross-filter (per-comment age bin; the same account can land in
  // several bins, so the filtered set is comment-based, not account-based).
  const comBin = expectedCom.findIndex((n) => n > 0);
  clickChart("chart-age", comBin);
  const rowsCom = filterRows({ ageBin: comBin, ageBasis: "comment" });
  check("comment-bin click: KPI comment count filtered",
    kpiCommentCount() === fmt(rowsCom.length));
  check("comment-bin click: 3h chart filtered",
    JSON.stringify(seriesData("chart-3h")) === JSON.stringify(count3h(rowsCom)));
  check("comment-bin click: age chart stays full (exclude-self)",
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(expectedCom));
  check("comment-bin click: selected bin highlighted, others dimmed",
    ageSelItems("chart-age")[comBin].itemStyle.opacity === 1 &&
    ageSelItems("chart-age").every((it, i) =>
      i === comBin ? it.itemStyle.opacity === 1 : it.itemStyle.opacity === 0.35));
  check("comment-bin selection: share KPIs follow the per-comment selection",
    kpiShare("Share &lt;1y", sharePctAges(commentAges(rowsCom), (a) => a < 365.25)));
  clickChart("chart-age", comBin);
  check("comment-bin re-click clears selection",
    kpiCommentCount() === fmt(N) && allOpaqueAge("chart-age"));

  // Year-based MIN/MAX + presets on the comment basis.
  elements["f-age-min"].value = "3";
  fire("f-age-min", "input");
  elements["f-age-max"].value = "7";
  fire("f-age-max", "input");
  const rowsComMid = filterRows({ ageBasis: "comment", ageMinY: 3, ageMaxY: 7 });
  check("comment basis: year MIN/MAX inputs filter per-comment ages",
    String(elements["f-age-min"].value) === "3" && String(elements["f-age-max"].value) === "7" &&
    kpiCommentCount() === fmt(rowsComMid.length));
  elements["f-age-min"].value = "";
  fire("f-age-min", "input");
  elements["f-age-max"].value = "";
  fire("f-age-max", "input");
  check("comment basis: bounds cleared → KPIs back to full", kpiCommentCount() === fmt(N));

  fire("age-preset-fresh", "click");
  check("comment basis: preset fresh works (max=1y)",
    String(elements["f-age-max"].value) === "1" && elements["f-age-min"].value === "" &&
    kpiCommentCount() === fmt(filterRows({ ageBasis: "comment", ageMaxY: 1 }).length));
  elements["f-age-min"].value = "";
  fire("f-age-min", "input");
  elements["f-age-max"].value = "";
  fire("f-age-max", "input");
  check("comment basis: preset cleared → KPIs back to full", kpiCommentCount() === fmt(N));

  // Back to the analysis basis: unchanged behavior (regression check).
  fire("age-basis-analysis", "click");
  check("back to analysis: 11-bin chart restored",
    chartOptions["chart-age"].xAxis.type === "category" &&
    chartOptions["chart-age"].xAxis.data.length === 11 &&
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(ageCounts(DATA.comments)));
  check("back to analysis: title restored",
    elements["chart-age-title"].textContent === "Account age distribution");
  check("back to analysis: sub-1y toggle re-enabled",
    elements["age-fine-toggle"].disabled === false);
}

// ---- Phase G5: age-skew scorecard + time×age heatmap + age trend (C3) --------
function phaseG5() {
  // Independent re-computation (mirrors app.js: comment-time basis is
  // per-comment; the release basis is per-account).
  const allAges = commentAges(DATA.comments);
  const allRel = [...releaseAge.values()];
  const afterAll = allRel.filter((a) => a < 0).length / allRel.length;
  const s30All = allAges.filter((a) => a < 30).length / allAges.length;
  const s90All = allAges.filter((a) => a < 90).length / allAges.length;
  const pct1 = (x) => (100 * x).toFixed(1) + "%";
  // Mirrors app.js SKEW_THRESHOLDS + skewLabel (the documented heuristic).
  const skewLabel = (n, s30, s90, after) => {
    if (n < 10) return "insufficient data";
    if (s30 >= 0.25 || (after != null && after >= 0.10 && s90 >= 0.50)) return "strong young skew";
    if (s90 >= 0.50 || s30 >= 0.10 || (after != null && after >= 0.05)) return "young skew";
    if (s90 >= 0.25 || s30 >= 0.05) return "mild young skew";
    return "no strong skew";
  };
  // Heatmap cells: [bucketIndex, ageBinIndex, count] on the comment-time basis.
  const heatOf = (rows) => {
    const counts = new Map();
    for (const c of rows) {
      if (!c.ts) continue;
      const d = new Date(c.ts);
      if (isNaN(d)) continue;
      const a = commentAgeOf.get(c);
      if (a == null) continue;
      const k = bucketKey(d, "day");
      if (!counts.has(k)) counts.set(k, new Array(11).fill(0));
      counts.get(k)[ageBinOf(a)] += 1;
    }
    const keys = [...counts.keys()].sort();
    const data = [];
    keys.forEach((k, xi) => {
      for (let yi = 0; yi < 11; yi++) data.push([xi, yi, counts.get(k)[yi]]);
    });
    return { keys, data };
  };
  const med = (v) => {
    const s = [...v].sort((a, b) => a - b);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
  };
  const q25 = (v) => {
    const s = [...v].sort((a, b) => a - b);
    const p = (s.length - 1) * 0.25;
    const lo = Math.floor(p), hi = Math.ceil(p);
    return s[lo] + (s[hi] - s[lo]) * (p - lo);
  };
  const trendOf = (rows) => {
    const byBucket = new Map();
    for (const c of rows) {
      if (!c.ts) continue;
      const d = new Date(c.ts);
      if (isNaN(d)) continue;
      const a = commentAgeOf.get(c);
      if (a == null) continue;
      const k = bucketKey(d, "day");
      if (!byBucket.has(k)) byBucket.set(k, []);
      byBucket.get(k).push(a);
    }
    const keys = [...byBucket.keys()].sort();
    return { keys, median: keys.map((k) => med(byBucket.get(k))), p25: keys.map((k) => q25(byBucket.get(k))) };
  };
  const heatTotal = (d) => d.reduce((a, x) => a + x[2], 0);
  const sc = () => elements["scorecard"].innerHTML;

  // --- Scorecard (unfiltered) ---
  check("scorecard: 3 stats + heuristic label rendered",
    sc().includes("Created after release") && sc().includes("Share &lt;30d at comment time") &&
    sc().includes("Share &lt;90d at comment time") && sc().includes("skew-badge"));
  check("scorecard: created-after-release = " + pct1(afterAll), sc().includes(">" + pct1(afterAll) + "<"));
  check("scorecard: share <30d = " + pct1(s30All), sc().includes(">" + pct1(s30All) + "<"));
  check("scorecard: share <90d = " + pct1(s90All), sc().includes(">" + pct1(s90All) + "<"));
  check("scorecard: heuristic label = " + skewLabel(allAges.length, s30All, s90All, afterAll),
    sc().includes(skewLabel(allAges.length, s30All, s90All, afterAll)));

  // --- Heatmap (unfiltered) ---
  const heat = heatOf(DATA.comments);
  const heatOpt = chartOptions["chart-heatmap"];
  check("heatmap: series type heatmap + 11 age-bin rows",
    heatOpt && heatOpt.series[0].type === "heatmap" && heatOpt.yAxis.data.length === 11);
  check("heatmap: x-axis buckets = independent re-computation",
    JSON.stringify(heatOpt ? heatOpt.xAxis.data : []) === JSON.stringify(heat.keys));
  check("heatmap: per-cell counts = independent re-computation (comment-time basis)",
    JSON.stringify(heatOpt ? heatOpt.series[0].data : []) === JSON.stringify(heat.data));
  check("heatmap: total = comments with ts + known comment-time age (" + heatTotal(heat.data) + ")",
    heatTotal(heatOpt ? heatOpt.series[0].data : []) === allAges.length);

  // --- Age trend (unfiltered) ---
  const tr = trendOf(DATA.comments);
  const trendOpt = chartOptions["chart-trend"];
  check("trend: two line series (median + p25)",
    trendOpt && trendOpt.series.length === 2 &&
    trendOpt.series[0].name === "median" && trendOpt.series[1].name === "p25" &&
    trendOpt.series[0].type === "line" && trendOpt.series[1].type === "line");
  check("trend: median per bucket = independent re-computation",
    JSON.stringify(trendOpt ? trendOpt.series[0].data : []) === JSON.stringify(tr.median));
  check("trend: p25 per bucket = independent re-computation",
    JSON.stringify(trendOpt ? trendOpt.series[1].data : []) === JSON.stringify(tr.p25));

  // --- Cross-filtering: a time-bar click filters all three views ---
  const tKeys = chartOptions["chart-time"].xAxis.data;
  clickChart("chart-time", 0);
  const [f0, t0] = bucketSpan(tKeys[0], "day");
  const rowsDay = filterRows({ from: f0, to: t0 });
  const dayAges = commentAges(rowsDay);
  const dayS30 = dayAges.length ? dayAges.filter((a) => a < 30).length / dayAges.length : 0;
  const dayS90 = dayAges.length ? dayAges.filter((a) => a < 90).length / dayAges.length : 0;
  const dayRel = [...new Set(rowsDay.map((c) => c.commenter))]
    .map((id) => releaseAge.get(id)).filter((a) => a != null);
  const dayAfter = dayRel.length ? dayRel.filter((a) => a < 0).length / dayRel.length : null;
  check("time-bar click: scorecard follows the filtered selection",
    sc().includes(">" + (dayAges.length ? pct1(dayS30) : "—") + "<") &&
    sc().includes(skewLabel(dayAges.length, dayS30, dayS90, dayAfter)));
  check("time-bar click: heatmap follows the filtered selection",
    JSON.stringify(chartOptions["chart-heatmap"].series[0].data) === JSON.stringify(heatOf(rowsDay).data));
  check("time-bar click: trend follows the filtered selection",
    JSON.stringify(chartOptions["chart-trend"].series[0].data) === JSON.stringify(trendOf(rowsDay).median));
  clickChart("chart-time", 0);
  check("time-bar re-click: scorecard/heatmap/trend back to full",
    sc().includes(">" + pct1(s30All) + "<") &&
    JSON.stringify(chartOptions["chart-heatmap"].series[0].data) === JSON.stringify(heat.data) &&
    JSON.stringify(chartOptions["chart-trend"].series[1].data) === JSON.stringify(tr.p25));

  // --- Static: the new cards are in the shipped index.html ---
  check("index.html: scorecard card present", html.includes('id="scorecard"'));
  check("index.html: heatmap card present", html.includes('id="chart-heatmap"'));
  check("index.html: trend card present", html.includes('id="chart-trend"'));
}

// ---- Phase I: C5 general UX bundle (chips, top-click, empty state, CSV, hash) ----
function phaseI() {
  // --- Active-filter chips (1.1) ---
  const binsAll = count3h(DATA.comments);
  const hBin = binsAll.findIndex((n) => n > 0);
  const HLB = ["00–03", "03–06", "06–09", "09–12", "12–15", "15–18", "18–21", "21–24"];
  clickChart("chart-3h", hBin);
  const chips = elements["active-filters"];
  check("chips: row visible with a 3h-bin chip",
    chips.hidden === false && chips.innerHTML.includes('data-clear="hbin"') &&
    chips.innerHTML.includes("3h bin: " + HLB[hBin]));
  // Clear just that filter via the chip × (delegated handler).
  const chipTarget = { closest: (sel) => (sel === ".chip-x" ? { dataset: { clear: "hbin" } } : null) };
  chips.listeners.click.forEach((fn) => fn({ target: chipTarget }));
  check("chips: × clears just that filter (KPIs back to full, row hidden)",
    kpiCommentCount() === fmt(N) && chips.hidden === true);

  // --- Top-commenter click filter (5.3) ---
  const topCounts = new Map();
  for (const c of DATA.comments) topCounts.set(c.commenter, (topCounts.get(c.commenter) || 0) + 1);
  const topSorted = [...topCounts.entries()].sort((a, b) => b[1] - a[1]);
  // Display order is reversed (top commenter = last index, capped at 15).
  const topDisplayIdx = Math.min(14, topSorted.length - 1);
  clickChart("chart-top", topDisplayIdx);
  // topDisplayIdx is always the last display index = the #1 commenter.
  check("top-click: filters to that commenter",
    kpiCommentCount() === fmt(topSorted[0][1]));
  check("top-click: ms label shows 1 selected", elements["ms-label"].textContent === "1 selected");
  check("top-click: chip row shows the commenter chip",
    chips.innerHTML.includes('data-clear="commenters"'));
  // After the filter, the chart re-renders with a single bar (index 0) —
  // clicking it again clears the selection.
  clickChart("chart-top", 0);
  check("top-click: re-click clears the selection", kpiCommentCount() === fmt(N));

  // --- Empty-state CTA (1.6) ---
  elements["f-likes"].value = "1000000000";
  fire("f-likes", "input");
  check("empty state: CTA visible, KPIs/charts/tables hidden",
    elements["empty-state"].hidden === false &&
    elements["kpis"].style.display === "none" &&
    elements["charts"].style.display === "none" &&
    elements["tables"].style.display === "none");
  fire("empty-clear", "click");
  check("empty state: 'clear filters' restores the full view",
    elements["empty-state"].hidden === true &&
    elements["kpis"].style.display === "" &&
    kpiCommentCount() === fmt(N));

  // --- CSV export (1.3) ---
  downloads.length = 0;
  fire("export-commenters", "click");
  check("CSV: commenters export captured (1 download)", downloads.length === 1);
  const ccsv = downloads.length ? downloads[0].content : "";
  const crows = ccsv.split("\r\n");
  check("CSV: commenters header",
    crows[0] === "name,country,created_at,age_days,age_at_release,comments,cross_video_count,subscribers");
  check("CSV: commenters row count = distinct commenters + header",
    crows.length === N_COMMENTERS + 1);
  downloads.length = 0;
  fire("export-comments", "click");
  const mcsv = downloads.length ? downloads[0].content : "";
  const mrows = mcsv.split("\r\n");
  check("CSV: comments header", mrows[0] === "timestamp,author,video,length,likes,text");
  // Row count via the unquoted timestamp column (text may contain newlines).
  const mrowCount = mrows.filter((l) => /^\d{4}-\d{2}-\d{2}T/.test(l)).length;
  check("CSV: comments row count = N", mrowCount === N);
  const tricky = DATA.comments.find((c) => /[",\n\r]/.test(c.text || ""));
  if (tricky) {
    const esc = '"' + tricky.text.replace(/"/g, '""') + '"';
    check("CSV: text with comma/quote/newline is quoted + escaped", mcsv.includes(esc));
  } else {
    console.log("SKIP  CSV escaping (no tricky text in dataset)");
  }

  // --- Expandable comment text (1.8) ---
  const fakeCell = { classList: { toggled: null, toggle(c) { this.toggled = c; } } };
  const textTarget = { closest: (sel) => (sel === ".text-cell" ? fakeCell : null) };
  elements["comments-table tbody"].listeners.click.forEach((fn) => fn({ target: textTarget }));
  check("text expansion: click toggles the 'expanded' class",
    fakeCell.classList.toggled === "expanded");

  // --- URL-hash view state (1.2): encode ---
  check("hash: default state encodes to an empty hash", location.hash === "");
  clickChart("chart-3h", hBin);
  check("hash: active filter encoded (hbin=" + hBin + ")", location.hash.includes("hbin=" + hBin));
  fire("f-reset", "click");
  check("hash: reset clears the hash", location.hash === "");
}

// ---- Phase J: C7 full-width flow + collapsible table cards ---------------------
function phaseJ() {
  // --- Defaults: commenters expanded, comments-details collapsed ---
  check("collapse: defaults — commenters visible, comments-details hidden",
    elements["commenters-table-wrap"].hidden === false &&
    elements["comments-table-wrap"].hidden === true &&
    elements["commenters-pagination"].hidden === false &&
    elements["comments-pagination"].hidden === true);
  check("collapse: toggle labels (Hide / Show)",
    elements["collapse-commenters"].textContent === "Hide" &&
    elements["collapse-comments"].textContent === "Show");
  check("collapse: default state encodes to an empty hash", location.hash === "");

  // --- Collapse the commenters table ---
  fire("collapse-commenters", "click");
  check("collapse: commenters hidden (body + pagination), label → Show",
    elements["commenters-table-wrap"].hidden === true &&
    elements["commenters-pagination"].hidden === true &&
    elements["collapse-commenters"].textContent === "Show");
  check("collapse: non-default state encoded (tc=1)", location.hash.includes("tc=1"));

  // --- Expand the comments-details table ---
  fire("collapse-comments", "click");
  check("collapse: comments-details visible (body + pagination), label → Hide",
    elements["comments-table-wrap"].hidden === false &&
    elements["comments-pagination"].hidden === false &&
    elements["collapse-comments"].textContent === "Hide");
  check("collapse: both non-default states encoded (tc=1 + td=1)",
    location.hash.includes("tc=1") && location.hash.includes("td=1"));

  // --- Toggle both back to the defaults ---
  fire("collapse-commenters", "click");
  fire("collapse-comments", "click");
  check("collapse: back to defaults (empty hash)",
    elements["commenters-table-wrap"].hidden === false &&
    elements["comments-table-wrap"].hidden === true &&
    location.hash === "");

  // --- Reset restores the collapse defaults ---
  fire("collapse-commenters", "click"); // non-default
  fire("f-reset", "click");
  check("collapse: reset restores the defaults + clears the hash",
    elements["commenters-table-wrap"].hidden === false &&
    elements["comments-table-wrap"].hidden === true &&
    elements["collapse-commenters"].textContent === "Hide" &&
    elements["collapse-comments"].textContent === "Show" &&
    location.hash === "");
}

// ---- Decode mode: URL-hash view state restore (1.2) ----------------------------
function decodeChecks() {
  // Independent re-computation of the restored filter set (top commenter +
  // busiest 3h bin + busiest weekday + comment basis + amin=0).
  const tc = new Map();
  for (const c of DATA.comments) tc.set(c.commenter, (tc.get(c.commenter) || 0) + 1);
  const topId = [...tc.entries()].sort((a, b) => b[1] - a[1])[0][0];
  const bins = new Array(8).fill(0);
  const wds = new Array(7).fill(0);
  for (const c of DATA.comments) {
    if (!c.ts) continue;
    const d = new Date(c.ts);
    if (isNaN(d)) continue;
    bins[Math.min(7, Math.floor(d.getHours() / 3))] += 1;
    wds[(d.getDay() + 6) % 7] += 1;
  }
  const hbin = bins.indexOf(Math.max(...bins));
  const wday = wds.indexOf(Math.max(...wds));
  const rows = DATA.comments.filter((c) => {
    if (c.commenter !== topId) return false;
    if (!c.ts) return false;
    const d = new Date(c.ts);
    if (isNaN(d)) return false;
    if (Math.floor(d.getHours() / 3) !== hbin) return false;
    if ((d.getDay() + 6) % 7 !== wday) return false;
    return true;
  });
  check("decode: gran restored to week", elements["f-gran"].value === "week");
  check("decode: basis restored to comment (chart title)",
    elements["chart-age-title"].textContent === "Account age at comment time (per comment)");
  check("decode: age min input restored (0, years)",
    String(elements["f-age-min"].value) === "0" && elements["f-age-min"].min === "0");
  check("decode: ms label shows 1 selected", elements["ms-label"].textContent === "1 selected");
  check("decode: KPI comment count = independently filtered count (" + rows.length + ")",
    kpiCommentCount() === fmt(rows.length));
  check("decode: time chart follows the restored selection",
    seriesData("chart-time").reduce((a, b) => a + b, 0) === rows.length);
  check("decode: chip row shows the restored filters",
    elements["active-filters"].hidden === false &&
    elements["active-filters"].innerHTML.includes('data-clear="commenters"') &&
    elements["active-filters"].innerHTML.includes('data-clear="hbin"') &&
    elements["active-filters"].innerHTML.includes('data-clear="wd"') &&
    elements["active-filters"].innerHTML.includes('data-clear="basis"'));
  check("decode: hash re-encoded with the restored state (round-trip)",
    location.hash.includes("basis=comment") && location.hash.includes("gran=week") &&
    location.hash.includes("c=" + topId) && location.hash.includes("amin=0") &&
    location.hash.includes("hbin=" + hbin) && location.hash.includes("wd=" + wday) &&
    location.hash.includes("tc=1") && location.hash.includes("td=1"));
  check("decode: table collapse restored (commenters collapsed, comments expanded)",
    elements["commenters-table-wrap"].hidden === true &&
    elements["comments-table-wrap"].hidden === false &&
    elements["collapse-commenters"].textContent === "Show" &&
    elements["collapse-comments"].textContent === "Hide");
}

// ---- file:// mode: throwing history.replaceState (file-protocol guard) -------------
function fileprotoChecks() {
  const N = DATA.comments.length;
  // The init chain completed despite the throwing replaceState:
  // no visible error banner, full initial render.
  check("fileproto: no visible error banner after init", elements["init-error"].hidden === true);
  check("fileproto: KPIs rendered (comment count = N)", kpiCommentCount() === fmt(N));
  check("fileproto: time chart rendered",
    chartOptions["chart-time"] && chartOptions["chart-time"].series[0].data.length > 0);
  check("fileproto: top chart rendered",
    chartOptions["chart-top"] && chartOptions["chart-top"].series[0].data.length > 0);
  check("fileproto: commenters table rendered",
    elements["commenters-table tbody"].innerHTML.length > 0);
  // Chart click handlers are active (bound before the first refresh()).
  check("fileproto: chart-top click handler bound",
    chartInstances["chart-top"] &&
    (chartInstances["chart-top"].handlers.click || []).length > 0);
  // Top-commenter click-to-filter works end-to-end (the C5 5.3 path).
  const topCounts = new Map();
  for (const c of DATA.comments) topCounts.set(c.commenter, (topCounts.get(c.commenter) || 0) + 1);
  const topSorted = [...topCounts.entries()].sort((a, b) => b[1] - a[1]);
  // Display order is reversed (top commenter = last index, capped at 15).
  const topDisplayIdx = Math.min(14, topSorted.length - 1);
  clickChart("chart-top", topDisplayIdx);
  check("fileproto: top-commenter click filters (KPI = " + topSorted[0][1] + ")",
    kpiCommentCount() === fmt(topSorted[0][1]));
  // The throwing replaceState was swallowed: the hash stays untouched.
  check("fileproto: hash untouched (throwing replaceState swallowed)", location.hash === "");
}

// ---- Phase H: reset clears everything ---------------------------------------------
function phaseH() {
  clickChart("chart-age", binWithData);
  elements["f-age-min"].value = "2";
  fire("f-age-min", "input");
  clickChart("chart-time", 0);
  fire("age-basis-release", "click");
  elements["f-age-min"].value = "-7";
  fire("f-age-min", "input");
  fire("age-fine-toggle", "click"); // also arm the fine view before reset
  clickChart("chart-age", 0); // select a fine bin (bin 0 = <7d, may be empty — state set either way)
  fire("f-reset", "click");
  check("reset: KPIs back to full (all new state cleared)", kpiCommentCount() === fmt(N));
  check("reset: age inputs cleared",
    elements["f-age-min"].value === "" && elements["f-age-max"].value === "");
  check("reset: age basis back to analysis (input attrs restored)",
    elements["f-age-min"].min === "0" && elements["f-age-min"].step === "0.5" &&
    !elements["kpis"].innerHTML.includes("Created after release"));
  check("reset: date inputs cleared",
    elements["f-from"].value === "" && elements["f-to"].value === "");
  check("reset: fine view + fine bin selection cleared (11 bins, full selection)",
    chartOptions["chart-age"].xAxis.data.length === 11 &&
    JSON.stringify(ageSelData("chart-age")) === JSON.stringify(ageCounts(DATA.comments)));
  check("reset: no chart highlights remain",
    allOpaqueAge("chart-age") && allOpaque("chart-3h") && allOpaque("chart-weekday") &&
    allOpaque("chart-time"));
}

(async function main() {
  await phaseF();
  phaseG();
  phaseG2();
  phaseG3();
  phaseG4();
  phaseG5();
  phaseH();
  phaseI();
  phaseJ();
  console.log(failures === 0 ? "ALL PASS" : failures + " FAILURES");
  process.exit(failures === 0 ? 0 : 1);
})();

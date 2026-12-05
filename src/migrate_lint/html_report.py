"""Self-contained frosted-glass HTML report (no external URLs, light and dark)."""

from __future__ import annotations

import html
import json

from .analyzer import Report
from .output import report_dict
from .rules import RULES

_CSS = r"""
:root {
  --wall: #cdb9a3; --wall-2: #e9ddcf; --wood: #6b4a33; --wood-2: #8a6447; --floor: #b89a80; --glow: #fff6e6; --leaf: #6f7f52; --sofa-1: #4a3a30; --sofa-2: #2c221c;
  --ink: #2a2019; --ink-2: rgba(42, 32, 25, .66); --ink-3: rgba(42, 32, 25, .42);
  --glass: rgba(255, 250, 244, .20); --glass-edge: rgba(255, 255, 255, .55); --card: rgba(255, 252, 248, .52); --card-hi: rgba(255, 255, 255, .78); --solidcard: rgba(255, 252, 248, .86);
  --shadow: rgba(70, 40, 20, .22);
  --me: #e2583a; --good: #1f9a72; --good-bg: rgba(31, 154, 114, .14); --bad: #c8452c; --bad-bg: rgba(226, 88, 58, .14); --warn: #a8670f; --warn-bg: rgba(200, 130, 20, .15);
  --info: #3c6e8f; --info-bg: rgba(60, 110, 143, .14);
  --solid: #2a2019; --solid-fg: #fbf5ee; --orb-hi: #fff; --orb-lo: #3f6532; --brass: #b8893a; --brass-2: #7a5a22;
  --f-ui: "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif; --f-num: ui-monospace, "Cascadia Mono", "SF Mono", Consolas, monospace;
  --r-lg: 28px; --r-md: 18px; --r-pill: 999px;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --wall: #2a1f19; --wall-2: #3b2c22; --wood: #1d140e; --wood-2: #33241a; --floor: #241a14; --glow: #ffb867; --leaf: #2f3a24;
  --ink: #f6ece2; --ink-2: rgba(246, 236, 226, .68); --ink-3: rgba(246, 236, 226, .42);
  --glass: rgba(34, 24, 18, .32); --glass-edge: rgba(255, 255, 255, .14); --card: rgba(48, 36, 28, .55); --card-hi: rgba(70, 54, 42, .75); --solidcard: rgba(40, 30, 23, .9);
  --shadow: rgba(0, 0, 0, .45); --me: #ff7a55; --good: #4fd1a1; --good-bg: rgba(79, 209, 161, .14); --bad: #ff8a6a; --bad-bg: rgba(255, 122, 85, .16); --warn: #f0b45a; --warn-bg: rgba(240, 180, 90, .15);
  --info: #8cc4e8; --info-bg: rgba(140, 196, 232, .14);
  --solid: #f6ece2; --solid-fg: #2a2019; --brass: #c99a4a; --brass-2: #6b4c1c; color-scheme: dark } }
:root[data-theme="dark"] {
  --wall: #2a1f19; --wall-2: #3b2c22; --wood: #1d140e; --wood-2: #33241a; --floor: #241a14; --glow: #ffb867; --leaf: #2f3a24;
  --ink: #f6ece2; --ink-2: rgba(246, 236, 226, .68); --ink-3: rgba(246, 236, 226, .42);
  --glass: rgba(34, 24, 18, .32); --glass-edge: rgba(255, 255, 255, .14); --card: rgba(48, 36, 28, .55); --card-hi: rgba(70, 54, 42, .75); --solidcard: rgba(40, 30, 23, .9);
  --shadow: rgba(0, 0, 0, .45); --me: #ff7a55; --good: #4fd1a1; --good-bg: rgba(79, 209, 161, .14); --bad: #ff8a6a; --bad-bg: rgba(255, 122, 85, .16); --warn: #f0b45a; --warn-bg: rgba(240, 180, 90, .15);
  --info: #8cc4e8; --info-bg: rgba(140, 196, 232, .14);
  --solid: #f6ece2; --solid-fg: #2a2019; --brass: #c99a4a; --brass-2: #6b4c1c; color-scheme: dark }
* { box-sizing: border-box }
html, body { min-height: 100%; margin: 0 }
body { background: var(--wall); color: var(--ink); font-family: var(--f-ui); font-size: 14px; line-height: 1.5; -webkit-font-smoothing: antialiased }
.num { font-family: var(--f-num); font-variant-numeric: tabular-nums; letter-spacing: -.02em }
.room { position: fixed; inset: 0; z-index: 0; overflow: hidden;
  background: radial-gradient(60% 50% at 78% 18%, var(--glow), transparent 70%), linear-gradient(180deg, var(--wall-2) 0%, var(--wall) 62%, var(--floor) 62.2%, var(--floor) 100%) }
.room i { position: absolute; display: block }
.room .panel { left: 0; top: 0; width: 13%; height: 70%; background: repeating-linear-gradient(90deg, var(--wood) 0 18px, var(--wood-2) 18px 22px) }
.room .shelf { right: 6%; top: 8%; width: 30%; height: 46%; border-radius: 6px; background: repeating-linear-gradient(180deg, transparent 0 22%, var(--wood) 22% 24%), repeating-linear-gradient(90deg, #8f3b2a 0 14px, #2f5a6b 14px 26px, #b58a3c 26px 34px, #4a3a30 34px 46px, #6f7f52 46px 56px); box-shadow: inset 0 0 0 10px var(--wood), inset 0 -14px 0 rgba(0,0,0,.18) }
.room .padlock { left: 24%; top: 14%; width: 120px; height: 110px; border-radius: 18px; background: linear-gradient(160deg, var(--brass), var(--brass-2)); opacity: .55 }
.room .shackle { left: calc(24% + 22px); top: calc(14% - 58px); width: 76px; height: 90px; border-radius: 40px 40px 0 0; border: 14px solid var(--brass-2); border-bottom: 0; opacity: .5 }
.room .sofa { left: -4%; bottom: 8%; width: 34%; height: 22%; border-radius: 40px 40px 12px 12px; background: linear-gradient(180deg, var(--sofa-1), var(--sofa-2)) }
.room .plant { right: 2%; bottom: 14%; width: 120px; height: 240px; border-radius: 60px 60px 20px 20px; background: radial-gradient(ellipse at 50% 30%, var(--leaf), transparent 70%) }
.room .table { left: 40%; bottom: 4%; width: 26%; height: 9%; border-radius: 50%; background: radial-gradient(ellipse, var(--wood-2), var(--wood) 70%, transparent 72%) }
.glass { background: var(--glass); -webkit-backdrop-filter: blur(26px) saturate(150%); backdrop-filter: blur(26px) saturate(150%);
  border: 1px solid var(--glass-edge); box-shadow: inset 0 1px 0 var(--glass-edge), 0 24px 60px -20px var(--shadow) }
.card { background: var(--card); border: 1px solid var(--glass-edge); border-radius: var(--r-md); box-shadow: inset 0 1px 0 var(--glass-edge); transition: transform .25s cubic-bezier(.2,.8,.2,1), background .25s }
.card.lift:hover { transform: translateY(-4px); background: var(--card-hi) }
.card.solid-read { background: var(--solidcard) }
.app { position: relative; z-index: 1; max-width: 1180px; margin: 0 auto; display: flex; flex-direction: column; gap: 14px; padding: 18px 16px 110px }
.bar { display: flex; align-items: center; gap: 12px; padding: 7px 8px; border-radius: var(--r-pill) }
.who { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 13px; white-space: nowrap }
.who b { width: 30px; height: 30px; border-radius: 50%; display: grid; place-items: center; background: var(--solid); color: var(--solid-fg); font-size: 11px; letter-spacing: .04em }
.mid { flex: 1; min-width: 0; display: flex; align-items: center; gap: 8px; max-width: 440px; margin: 0 auto; padding: 7px 14px; border-radius: var(--r-pill); background: var(--card); font-size: 13px; color: var(--ink-2); overflow: hidden; white-space: nowrap; text-overflow: ellipsis }
.mid .orb { flex: none; width: 14px; height: 14px; border-radius: 50%; background: radial-gradient(circle at 35% 35%, var(--orb-hi), var(--me) 55%, var(--orb-lo)) }
.chip { font-size: 12px; padding: 6px 12px; border-radius: var(--r-pill); background: var(--card); white-space: nowrap; color: var(--ink-2); border: 0; font-family: inherit; cursor: pointer }
.stage { border-radius: var(--r-lg); padding: clamp(18px, 3vw, 30px); min-height: 60vh }
.head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 12px; margin-bottom: 20px }
h1 { margin: 0; font-size: clamp(24px, 3.4vw, 32px); font-weight: 600; letter-spacing: -.025em }
.sub { margin: 4px 0 0; color: var(--ink-2); max-width: 66ch }
.tag { font-family: var(--f-num); font-size: 11px; padding: 7px 12px; border-radius: var(--r-pill); background: var(--solid); color: var(--solid-fg); white-space: nowrap }
.view { animation: unfrost .45s cubic-bezier(.2,.8,.2,1) both; display: flex; flex-direction: column; gap: 14px }
@keyframes unfrost { from { filter: blur(14px); opacity: .25; transform: scale(.985) } to { filter: none; opacity: 1; transform: none } }
.tiles { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px }
.tile { padding: 16px 18px; display: flex; flex-direction: column; gap: 6px; min-width: 0 }
.tile .lbl { font-size: 12px; color: var(--ink-2); display: flex; align-items: center; gap: 6px }
.tile .big { font-size: 30px; font-weight: 500 }
.tile .big small { font-size: 16px; opacity: .5 }
.tile.solid { background: var(--solid); color: var(--solid-fg); border-color: transparent }
.tile.solid .lbl, .tile.solid .note { color: inherit; opacity: .75 }
.note { font-size: 12px; color: var(--ink-2) }
.pill { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: var(--r-pill); width: fit-content; white-space: nowrap }
.pill.error { background: var(--bad-bg); color: var(--bad) }
.pill.warning { background: var(--warn-bg); color: var(--warn) }
.pill.info { background: var(--info-bg); color: var(--info) }
.pill.good { background: var(--good-bg); color: var(--good) }
.pill.flat { background: var(--card); color: var(--ink-2) }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr)); gap: 14px }
.panel-card { padding: 18px 20px; min-width: 0 }
.panel-card h2 { margin: 0 0 8px; font-size: 15px; font-weight: 600; display: flex; align-items: center; gap: 6px; flex-wrap: wrap }
.panel-card p { margin: 0 0 10px; max-width: 72ch }
.fc { display: grid; grid-template-columns: minmax(120px, 260px) minmax(0, 1fr) auto; column-gap: 14px; row-gap: 4px; align-items: center }
.fc .row { display: contents }
.fc .name { font-size: 13px; padding: 4px 0; min-width: 0; overflow-wrap: anywhere }
.fc .name small { display: block; font-size: 11px; color: var(--ink-3) }
.ftrack { position: relative; height: 22px; border-radius: 6px }
.ftrack::before { content: ""; position: absolute; inset: 9px 0 auto; height: 4px; background: var(--ink-3); opacity: .25; border-radius: 4px }
.ftrack .fill { position: absolute; left: 0; top: 5px; height: 12px; border-radius: 0 4px 4px 0; background: var(--c) }
.fc .val { font-size: 12px; white-space: nowrap; text-align: right }
table { width: 100%; border-collapse: collapse; font-size: 13px }
th { text-align: left; font-weight: 500; color: var(--ink-2); font-size: 12px; padding: 0 10px 10px; white-space: nowrap }
td { padding: 10px; border-top: 1px solid var(--glass-edge); vertical-align: top; overflow-wrap: anywhere }
tbody tr:hover td { background: var(--card) }
td.n, th.n { text-align: right; white-space: nowrap }
.scroll { overflow-x: auto }
.scroll table { min-width: 560px }
pre, code { font: 12px/1.55 var(--f-num) }
pre { margin: 6px 0 0; overflow-x: auto; white-space: pre; padding: 10px 12px; border-radius: 12px; background: var(--card) }
details summary { cursor: pointer; color: var(--ink-2); font-size: 12px; margin-top: 6px }
.filters { display: flex; flex-wrap: wrap; gap: 6px }
.filters button { font: inherit; font-size: 12px; padding: 6px 12px; border-radius: var(--r-pill); border: 1px solid var(--glass-edge); background: var(--card); color: var(--ink-2); cursor: pointer }
.filters button[aria-pressed="true"] { background: var(--solid); color: var(--solid-fg) }
.i { flex: none; display: inline-grid; place-items: center; width: 15px; height: 15px; border-radius: 50%; font-size: 10px; font-weight: 700; line-height: 1; border: 1px solid currentColor; opacity: .7; cursor: help }
.tip { position: fixed; z-index: 30; left: 0; top: 0; max-width: min(320px, calc(100vw - 24px)); padding: 11px 13px; border-radius: 14px; background: var(--solid); color: var(--solid-fg); font-size: 12.5px; line-height: 1.5; box-shadow: 0 14px 34px -10px var(--shadow); pointer-events: none; opacity: 0; transform: translateY(4px); transition: opacity .15s, transform .15s }
.tip.on { opacity: 1; transform: none }
.tip .t { display: block; font-weight: 600; margin-bottom: 3px }
.dock { position: fixed; z-index: 5; left: 50%; transform: translateX(-50%); bottom: 16px; display: flex; gap: 4px; padding: 6px; border-radius: var(--r-pill); max-width: calc(100vw - 24px); overflow-x: auto }
.dock button { font: inherit; font-size: 13px; font-weight: 500; color: var(--ink-2); background: transparent; border: 0; padding: 9px 15px; border-radius: var(--r-pill); cursor: pointer; white-space: nowrap }
.dock button:hover { color: var(--ink) }
.dock button[aria-current="page"] { background: var(--card-hi); color: var(--ink); box-shadow: 0 4px 14px -6px var(--shadow) }
button:focus-visible, [tabindex]:focus-visible { outline: 2px solid var(--me); outline-offset: 2px }
.empty { padding: 30px; text-align: center; color: var(--ink-2) }
@media (prefers-reduced-motion: reduce) { .view { animation: none } .card, .tip { transition: none } }
@media (max-width: 860px) { .tiles { grid-template-columns: repeat(2, minmax(0, 1fr)) } .bar .chip { display: none } }
@media (max-width: 520px) { .who span { display: none } .fc { grid-template-columns: minmax(0, 1fr) auto } .fc .name { grid-column: 1 / -1; margin-top: 6px } .tile .big { font-size: 24px } .dock button { padding: 9px 11px; font-size: 12.5px } }
"""

_JS = r"""
const D = JSON.parse(document.getElementById("data").textContent);
const stage = document.getElementById("stage"), tip = document.getElementById("tip");
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const TIPS = {
  sev: `<span class="t">Severity</span>error: the statement fails or locks a large table; warning: risky, review it; info: worth knowing. Size hints from the config move size-sensitive rules up to error or down to info.`,
  lock: `<span class="t">Lock</span>The table-level lock the statement takes, summarized from the PostgreSQL docs. Anything from SHARE upward blocks writes.`,
  supp: `<span class="t">Suppressed</span>Findings silenced by an inline comment or a config ignore. Each keeps its reason.`,
  stm: `<span class="t">Statements</span>Statements found by the splitter, after skipping comments and psql meta-commands.`
};
const info = k => `<span class="i" data-tip="${k}" tabindex="0" aria-label="What does this mean?">?</span>`;
const pill = s => `<span class="pill ${s}">${s}</span>`;
const active = D.findings.filter(f => !f.suppressed), supp = D.findings.filter(f => f.suppressed);
const colorOf = s => s === "error" ? "var(--bad)" : s === "warning" ? "var(--warn)" : "var(--info)";
let filter = "all";

function overview() {
  const s = D.summary, byRule = {};
  active.forEach(f => { (byRule[f.rule] = byRule[f.rule] || {n: 0, sev: f.severity, name: f.name}).n++; if (f.severity === "error") byRule[f.rule].sev = "error" });
  const rows = Object.entries(byRule).sort((a, b) => b[1].n - a[1].n);
  const max = Math.max(1, ...rows.map(r => r[1].n));
  const verdict = s.error ? `<span class="tag">${s.error} blocking</span>` : `<span class="tag">no errors</span>`;
  return `<div class="head"><div><h1>Is this migration safe to run?</h1><p class="sub">${esc(D.files.length)} file(s) checked offline against ${Object.keys(D.rules).length} rules for PostgreSQL ${esc(D.config.postgres_version)}. Nothing here touched a database.</p></div>${verdict}</div>
  <div class="tiles">
    <div class="card lift tile solid"><span class="lbl">Errors ${info("sev")}</span><span class="big num">${s.error}</span><span class="note">fail or lock a large table</span></div>
    <div class="card lift tile"><span class="lbl">Warnings</span><span class="big num">${s.warning}</span><span class="pill warning">review</span></div>
    <div class="card lift tile"><span class="lbl">Info</span><span class="big num">${s.info}</span><span class="pill info">worth knowing</span></div>
    <div class="card lift tile"><span class="lbl">Statements ${info("stm")}</span><span class="big num">${s.statements}<small> / ${s.files} files</small></span><span class="pill flat">${s.suppressed} suppressed</span></div>
  </div>
  <section class="card panel-card"><h2>Findings by rule</h2>
  ${rows.length ? `<div class="fc">${rows.map(([id, r]) => `<div class="row"><div class="name">${esc(id)} ${esc(r.name)}<small>${esc(D.rules[id].lock)}</small></div>
    <div class="ftrack"><i class="fill" style="width:${r.n / max * 100}%;--c:${colorOf(r.sev)}"></i></div><div class="val num">${r.n}</div></div>`).join("")}</div>`
    : `<div class="empty">No risky statements found.</div>`}</section>`;
}

function findingCard(f) {
  return `<tr><td>${pill(f.severity)}</td><td><code>${esc(f.rule)}</code><br><small>${esc(f.name)}</small></td>
    <td><code>${esc(f.path)}:${f.line}:${f.col}</code></td>
    <td>${esc(f.message)}<details><summary>SQL and safe pattern</summary><pre>${esc(f.snippet)}</pre><pre>${esc(f.safe)}</pre></details></td>
    <td>${esc(f.lock)}</td></tr>`;
}
function findings() {
  const list = active.filter(f => filter === "all" || f.severity === filter);
  const btn = k => `<button type="button" data-filter="${k}" aria-pressed="${filter === k}">${k}</button>`;
  return `<div class="head"><div><h1>Findings</h1><p class="sub">Every risky statement, with the lock it takes ${info("lock")} and the multi-step pattern that avoids it.</p></div>
    <div class="filters">${["all", "error", "warning", "info"].map(btn).join("")}</div></div>
  <section class="card panel-card solid-read"><div class="scroll"><table><thead><tr><th>Severity</th><th>Rule</th><th>Where</th><th>What</th><th>Lock</th></tr></thead>
  <tbody>${list.map(findingCard).join("") || `<tr><td colspan="5" class="empty">Nothing at this level.</td></tr>`}</tbody></table></div></section>
  ${supp.length ? `<section class="card panel-card solid-read"><h2>Suppressed ${info("supp")}</h2><div class="scroll"><table><thead><tr><th>Rule</th><th>Where</th><th>Reason</th><th>By</th></tr></thead>
  <tbody>${supp.map(f => `<tr><td><code>${esc(f.rule)}</code></td><td><code>${esc(f.path)}:${f.line}</code></td><td>${esc(f.suppressed)}</td><td>${esc(f.suppressed_by)}</td></tr>`).join("")}</tbody></table></div></section>` : ""}`;
}

function files() {
  return `<div class="head"><div><h1>Files</h1><p class="sub">Apply order as the linter read it, with splitter notes (skipped psql meta-commands, unclosed transactions).</p></div></div>
  <section class="card panel-card solid-read"><div class="scroll"><table><thead><tr><th>#</th><th>File</th><th>Layout</th><th class="n">Statements</th><th class="n">Tx blocks</th><th class="n">Findings</th><th>Notes</th></tr></thead>
  <tbody>${D.files.map((f, i) => `<tr><td class="num">${i + 1}</td><td><code>${esc(f.path)}</code></td><td>${esc(f.layout)}</td><td class="n num">${f.statements}</td><td class="n num">${f.transactions}</td>
    <td class="n num">${active.filter(x => x.path === f.path).length}</td><td>${f.notes.map(n => `${n.line}:${n.col} ${esc(n.message)}`).join("<br>")}</td></tr>`).join("")}</tbody></table></div></section>`;
}

function rules() {
  return `<div class="head"><div><h1>Rule catalog</h1><p class="sub">Lock modes are summarized from the PostgreSQL documentation. Size-sensitive rules move with the table size hints in the config.</p></div></div>
  <div class="grid2">${Object.values(D.rules).map(r => `<section class="card panel-card solid-read"><h2><code>${esc(r.id)}</code> ${esc(r.name)} ${pill(r.severity)}</h2>
    <p><b>Lock:</b> ${esc(r.lock)}</p><p>${esc(r.why)}</p><pre>${esc(r.safe)}</pre></section>`).join("")}</div>`;
}

function showTip(el) {
  const h = TIPS[el.dataset.tip]; if (!h) return hideTip();
  tip.innerHTML = h; tip.classList.add("on");
  const r = el.getBoundingClientRect(), t = tip.getBoundingClientRect();
  tip.style.left = Math.max(12, Math.min(r.left + r.width / 2 - t.width / 2, innerWidth - t.width - 12)) + "px";
  let top = r.top - t.height - 10; if (top < 12) top = r.bottom + 10; tip.style.top = top + "px";
}
function hideTip() { tip.classList.remove("on") }
document.addEventListener("pointerover", e => { const el = e.target.closest("[data-tip]"); el ? showTip(el) : hideTip() });
document.addEventListener("focusin", e => { const el = e.target.closest("[data-tip]"); if (el) showTip(el) });
document.addEventListener("focusout", hideTip);
document.addEventListener("keydown", e => { if (e.key === "Escape") hideTip() });
addEventListener("scroll", hideTip, {passive: true});

const VIEWS = {overview, findings, files, rules};
let current = "overview";
function show(name, keepHash) {
  hideTip();
  current = VIEWS[name] ? name : "overview";
  stage.innerHTML = `<div class="view">${VIEWS[current]()}</div>`;
  document.querySelectorAll(".dock button").forEach(b => b.dataset.view === current ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"));
  stage.querySelectorAll("[data-filter]").forEach(b => b.addEventListener("click", () => { filter = b.dataset.filter; show("findings", true) }));
  if (!keepHash) { try { history.replaceState(null, "", "#" + current) } catch (_) {} }
}
document.querySelectorAll(".dock button").forEach(b => b.addEventListener("click", () => show(b.dataset.view)));
document.getElementById("theme").addEventListener("click", () => {
  const root = document.documentElement, dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
});
addEventListener("hashchange", () => show(location.hash.slice(1), true));
show(location.hash.slice(1), true);
"""


def render_html(report: Report, title: str = "Migration Lint Report") -> str:
    data = report_dict(report)
    data["rules"] = {r.id: {"id": r.id, "name": r.name, "severity": r.severity, "lock": r.lock, "why": r.why, "safe": r.safe} for r in RULES.values()}
    payload = json.dumps(data).replace("</", "<\\/").replace("<!--", "<\\!--")
    c = report.counts()
    mid = f"{c['error']} error(s), {c['warning']} warning(s), {c['info']} info"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>{_CSS}</style>
</head>
<body>
<div class="room" aria-hidden="true"><i class="panel"></i><i class="shelf"></i><i class="shackle"></i><i class="padlock"></i><i class="sofa"></i><i class="plant"></i><i class="table"></i></div>
<div class="app">
  <header class="bar glass">
    <div class="who"><b>ML</b><span>migrate-lint</span></div>
    <div class="mid"><span class="orb" aria-hidden="true"></span>{html.escape(mid)}</div>
    <button type="button" class="chip" id="theme" aria-label="Toggle light and dark">Light / dark</button>
  </header>
  <main class="stage glass" id="stage"></main>
</div>
<nav class="dock glass" aria-label="Views">
  <button type="button" data-view="overview">Overview</button>
  <button type="button" data-view="findings">Findings</button>
  <button type="button" data-view="files">Files</button>
  <button type="button" data-view="rules">Rules</button>
</nav>
<div class="tip" id="tip" role="tooltip"></div>
<script type="application/json" id="data">{payload}</script>
<script>{_JS}</script>
</body>
</html>
"""

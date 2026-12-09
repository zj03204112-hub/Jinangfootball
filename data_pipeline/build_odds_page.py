#!/usr/bin/env python3
"""Publish the odds archive as a small page that renders the data in the browser.

Baking every row into the HTML made each hourly commit about three quarters of a megabyte and
would have grown the repository without bound. This version emits a fixed-size shell and copies
the CSV next to it, so a run only adds a small diff.

The page fetches odds_open_close.csv on load and builds the table, the league filter and the
movement leaderboard in the browser. It still works with no external requests, and refreshes
itself every ten minutes.

Usage:
    python data_pipeline/build_odds_page.py
"""

from __future__ import annotations

import argparse
import csv
import os
from datetime import datetime, timedelta, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_FILE = os.path.join(REPO_ROOT, "data", "odds_archive", "odds_open_close.csv")
OUT_DIR = os.path.join(REPO_ROOT, "docs", "odds")
OUT_FILE = os.path.join(OUT_DIR, "table.html")
DATA_FILE = os.path.join(OUT_DIR, "odds_open_close.csv")

HEADERS = ["日期", "编号", "联赛", "比赛", "开球", "竞彩 初→收", "让球 初→收",
           "欧赔 初→收", "亚盘 初→收", "大小球 初→收", "Bet365 初→收",
           "比分", "半场", "胜平负", "让球结果", "快照"]

PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b6">
<meta http-equiv="refresh" content="600">
<title>盘口初盘 / 收盘归档</title>
<style>
  :root { color-scheme: light dark; --fg:#111; --bg:#fff; --muted:#667; --line:#e6e6e6;
          --head:#fafafa; --accent:#0b6; --up:#d33; --down:#0a7; }
  @media (prefers-color-scheme: dark) {
    :root { --fg:#e9e9e9; --bg:#101012; --muted:#9aa; --line:#2a2a2e; --head:#18181c;
            --accent:#3d8; --up:#f66; --down:#4d8; }
  }
  * { box-sizing:border-box; }
  body { margin:0; padding:18px 20px 40px; color:var(--fg); background:var(--bg);
         font:14px/1.55 -apple-system,"Segoe UI",Roboto,"Helvetica Neue","PingFang SC",
              "Microsoft YaHei",sans-serif; }
  h1 { font-size:19px; margin:0 0 3px; }
  h2 { font-size:13.5px; margin:20px 0 8px; color:var(--muted); font-weight:600; }
  .sub { color:var(--muted); font-size:12.5px; margin-bottom:14px; }
  .cards { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:6px; }
  .card { border:1px solid var(--line); border-radius:10px; padding:9px 14px; min-width:112px; }
  .card b { display:block; font-size:21px; font-variant-numeric:tabular-nums; }
  .card span { color:var(--muted); font-size:12px; }
  .bar { display:flex; gap:8px; align-items:center; margin-bottom:12px; flex-wrap:wrap; }
  input[type=search], select { padding:7px 10px; border:1px solid var(--line); border-radius:8px;
                               background:transparent; color:var(--fg); font-size:13.5px; }
  input[type=search] { min-width:220px; }
  button { padding:7px 12px; border:1px solid var(--line); border-radius:8px; background:var(--head);
           color:var(--fg); cursor:pointer; font-size:13.5px; }
  button.on { border-color:var(--accent); color:var(--accent); }
  .wrap { overflow:auto; border:1px solid var(--line); border-radius:10px; }
  table { border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }
  th, td { padding:7px 10px; border-bottom:1px solid var(--line); text-align:left;
           white-space:nowrap; }
  th { position:sticky; top:0; background:var(--head); cursor:pointer; font-weight:600;
       font-size:12.5px; z-index:2; }
  th:hover { color:var(--accent); }
  tbody tr:hover { background:var(--head); }
  td.num { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12.5px; }
  span.sep { color:var(--muted); margin:0 3px; }
  .mv { font-size:11.5px; font-weight:600; margin-left:5px; white-space:nowrap; }
  .mv.up { color:var(--up); }
  .mv.down { color:var(--down); }
  .score { font-weight:600; }
  .ht { color:var(--muted); font-size:11.5px; }
  .tag { font-size:10.5px; padding:1px 6px; border-radius:20px; border:1px solid var(--line);
         color:var(--muted); margin-left:4px; }
  .tag.live { border-color:var(--accent); color:var(--accent); }
  .top { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:6px; }
  .top div { border:1px solid var(--line); border-radius:10px; padding:8px 12px; font-size:12.5px;
             min-width:190px; }
  .top b { display:block; font-size:13px; margin-bottom:2px; }
  footer { margin-top:18px; color:var(--muted); font-size:12px; }
  code { font-size:12px; }
  .empty { padding:24px; color:var(--muted); text-align:center; }
  @media (max-width:760px) {
    body { padding:12px 12px 36px; }
    h1 { font-size:17px; }
    .card { flex:1 1 calc(50% - 5px); min-width:0; padding:8px 11px; }
    .card b { font-size:18px; }
    .bar { position:sticky; top:0; z-index:6; background:var(--bg); padding:8px 0;
           border-bottom:1px solid var(--line); margin-bottom:10px; }
    input[type=search], select { flex:1 1 100%; width:100%; font-size:16px; }
    button { flex:1 1 auto; padding:9px 8px; }
    .wrap { border:0; overflow:visible; }
    table, thead, tbody, tr, td { display:block; width:100%; }
    thead { position:absolute; left:-9999px; }
    tbody tr { border:1px solid var(--line); border-radius:12px; margin-bottom:10px;
               padding:10px 12px; background:var(--head); }
    td { border:0; padding:3px 0; white-space:normal; display:flex; gap:10px;
         justify-content:space-between; align-items:baseline; font-size:13.5px; }
    td::before { content:attr(data-label); color:var(--muted); font-size:12px; flex:0 0 5.2em; }
    td.title { display:block; font-size:15px; font-weight:600; padding:0 0 7px;
               border-bottom:1px solid var(--line); margin-bottom:7px; }
    td.title::before { content:none; }
    td.title .meta { display:block; color:var(--muted); font-size:12px; font-weight:400;
                     margin-top:3px; }
    .top div { min-width:100%; }
  }
</style>
</head>
<body>
<h1>盘口初盘 / 收盘归档</h1>
<div class="sub">数据 <code>odds_open_close.csv</code>（与本页同目录），GitHub Actions 每小时采集；
本页每 10 分钟自动刷新。<br>生成时间 __GENERATED__，数据文件 __SIZE__ KB</div>

<div class="cards">
  <div class="card"><b id="c-total">—</b><span>总场次</span></div>
  <div class="card"><b id="c-live">—</b><span>待开赛</span></div>
  <div class="card"><b id="c-done">—</b><span>已完赛</span></div>
  <div class="card"><b id="c-eu">—</b><span>有欧赔</span></div>
  <div class="card"><b id="c-asian">—</b><span>有亚盘</span></div>
  <div class="card"><b id="c-moved">—</b><span>初盘有变化</span></div>
</div>

<h2>初盘 → 收盘 变化最大（主胜赔率，优先取 Bet365）</h2>
<div class="top" id="movers"><div>加载中…</div></div>

<div class="bar">
  <input type="search" id="q" placeholder="搜索球队 / 联赛 / 编号">
  <select id="date"><option value="">全部日期</option></select>
  <select id="league"><option value="">全部联赛</option></select>
  <button data-filter="all" class="on">全部</button>
  <button data-filter="live">待开赛</button>
  <button data-filter="done">已完赛</button>
  <span id="count" class="sub" style="margin:0"></span>
</div>

<div class="wrap">
<table id="t">
<thead><tr id="head"></tr></thead>
<tbody id="body"><tr><td class="empty">正在加载数据…<br>
<span style="font-size:12px">首次打开约需 1–3 秒</span></td></tr></tbody>
</table>
</div>

<footer>
点击表头可排序。「初→收」显示收盘价，右侧百分比是主队方向的变化：<br>
· <b style="color:var(--up)">红色</b> = 资金流入（赔率下跌 / 水位上涨）　
· <b style="color:var(--down)">绿色</b> = 资金流出（赔率上涨 / 水位下跌）<br>
亚盘与大小球的水位按「涨红跌绿」；其余赔率按「跌红涨绿」。数据每小时由
<code>odds-archive.yml</code> 采集并提交。
</footer>

<script>
const HEADERS = __HEADERS__;
const TODAY = '__TODAY__';
const BUILD = '__BUILD__';
const LIMIT = 400;
const state = { rows: [], filter: 'all', sort: null, asc: true };

function escapeHtml(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[ch]);
}

function splitTriple(value) {
  const parts = String(value || '').split(',').filter(Boolean);
  return parts.length === 3 ? parts : null;
}

function firstNumber(value) {
  const n = parseFloat(String(value || '').split(',')[0]);
  return Number.isFinite(n) ? n : null;
}

function pairCell(open, close, line, kind) {
  const shown = splitTriple(close) || splitTriple(open);
  if (!shown) return '—';
  let out = shown.map(part => escapeHtml(part)).join("<span class='sep'>/</span>");
  // 盘口线本身移动时单独标出，水位的百分比就失去意义了
  const before = splitTriple(open), after = splitTriple(close);
  if (before && after && before[1] && after[1] && before[1] !== after[1]) {
    out += `<span class='tag'>盘口 ${escapeHtml(before[1])}→${escapeHtml(after[1])}</span>`;
  }
  if (line && /^-?[0-9]+(\\.[0-9]+)?$/.test(String(line).trim())) {
    out += `<span class='tag'>${escapeHtml(line)}</span>`;
  }
  const a = firstNumber(open), b = firstNumber(close);
  if (a && b && a !== b) {
    const change = (b - a) / a * 100;
    if (Math.abs(change) >= 0.3) {
      // 水位：涨=红（资金流入），跌=绿；赔率：跌=红，涨=绿
      const rising = change > 0;
      const hot = kind === 'water' ? rising : !rising;
      out += `<span class='mv ${hot ? 'up' : 'down'}'>${rising ? '+' : ''}${change.toFixed(1)}%</span>`;
    }
  }
  return out;
}

function parseCsv(text) {
  const lines = text.split(/\\r?\\n/).filter(line => line.trim().length);
  if (!lines.length) return [];
  const split = line => {
    const out = []; let cell = ''; let quoted = false;
    for (let i = 0; i < line.length; i++) {
      const ch = line[i];
      if (quoted) {
        if (ch === '"' && line[i + 1] === '"') { cell += '"'; i++; }
        else if (ch === '"') quoted = false;
        else cell += ch;
      } else if (ch === '"') quoted = true;
      else if (ch === ',') { out.push(cell); cell = ''; }
      else cell += ch;
    }
    out.push(cell);
    return out;
  };
  const head = split(lines[0]);
  return lines.slice(1).map(line => {
    const cells = split(line);
    const row = {};
    head.forEach((key, index) => { row[key.trim()] = (cells[index] || '').trim(); });
    return row;
  });
}

function driftOf(row) {
  let source = 'Bet365';
  let a = firstNumber(row.b365_open), b = firstNumber(row.b365_close);
  if (!(a && b && a !== b)) {
    source = '竞彩';
    a = firstNumber(row.spf_open); b = firstNumber(row.spf_close);
  }
  if (!(a && b && a !== b)) return null;
  return { change: (b - a) / a * 100, source, before: a, after: b };
}

function render() {
  const needle = document.getElementById('q').value.trim().toLowerCase();
  const league = document.getElementById('league').value;
  const wantDate = document.getElementById('date').value;
  let rows = state.rows.filter(row => {
    if (state.filter === 'live' && row.__done) return false;
    if (state.filter === 'done' && !row.__done) return false;
    if (league && row.league !== league) return false;
    const day = row.business_date || row.match_date;
    if (wantDate && day !== wantDate) return false;
    if (needle) {
      const hay = `${row.home} ${row.away} ${row.league} ${row.match_num}`.toLowerCase();
      if (!hay.includes(needle)) return false;
    }
    return true;
  });

  if (state.sort !== null) {
    const index = state.sort;
    rows = rows.slice().sort((x, y) => {
      const va = x.__plain[index], vb = y.__plain[index];
      const na = parseFloat(va), nb = parseFloat(vb);
      const both = !isNaN(na) && !isNaN(nb);
      const cmp = both ? na - nb : String(va).localeCompare(String(vb), 'zh');
      return state.asc ? cmp : -cmp;
    });
  }

  document.getElementById('body').innerHTML = rows.map(row =>
    '<tr>' + row.__cells.map((value, index) =>
      `<td class="${index === 3 ? 'title' : ([5, 6, 7, 8, 9, 10, 11, 12, 15].includes(index) ? 'num' : '')}"` +
      ` data-label="${escapeHtml(HEADERS[index])}">${value}</td>`).join('') + '</tr>'
  ).join('') || '<tr><td class="empty">没有符合条件的场次</td></tr>';

  const dayNote = wantDate
    ? (wantDate === TODAY ? '今天' : wantDate)
    : '全部';
  document.getElementById('count').textContent =
    `${dayNote} · 显示 ${rows.length} / ${state.rows.length} 场`;
}

async function boot() {
  let raw = '';
  try {
    const response = await fetch(`odds_open_close.csv?v=${BUILD}`, { cache: 'no-store' });
    raw = await response.text();
  } catch (error) {
    document.getElementById('body').innerHTML =
      '<tr><td class="empty">数据加载失败，请刷新重试</td></tr>';
    return;
  }

  const rows = parseCsv(raw).map(row => {
    const done = Boolean(row.result_spf);
    const kickoff = row.kickoff || '';
    const score = (row.home_score && row.away_score)
      ? `<span class='score'>${escapeHtml(row.home_score)}-${escapeHtml(row.away_score)}</span>`
      : '—';
    const title = `${escapeHtml(row.home)}–${escapeHtml(row.away)}` +
      `<span class='meta'>${escapeHtml(row.match_date)} · ${escapeHtml(row.match_num)} · ` +
      `${escapeHtml(row.league)} · ${escapeHtml(kickoff)}` +
      `${done ? '' : " <span class='tag live'>待开赛</span>"}</span>`;
    const line = row.hhad_line_close || row.hhad_line_open || '';
    row.__cells = [
      escapeHtml(row.business_date || row.match_date), escapeHtml(row.match_num),
      escapeHtml(row.league), title,
      escapeHtml(kickoff),
      pairCell(row.spf_open, row.spf_close, '', 'odds'),
      pairCell(row.hhad_open, row.hhad_close, line, 'odds'),
      pairCell(row.eu_open, row.eu_close, '', 'odds'),
      pairCell(row.asian_open, row.asian_close, '', 'water'),
      pairCell(row.dxq_open, row.dxq_close, '', 'water'),
      pairCell(row.b365_open, row.b365_close,
               row.b365_changes ? `${row.b365_changes}次` : '', 'odds'),
      score,
      `<span class='ht'>${escapeHtml(row.half_score || '—')}</span>`,
      escapeHtml(row.result_spf || '—'), escapeHtml(row.result_hhad || '—'),
      escapeHtml(row.snapshots || '0')
    ];
    row.__plain = [
      row.business_date || row.match_date, row.match_num, row.league, `${row.home}-${row.away}`, kickoff,
      row.spf_close, row.hhad_close, row.eu_close, row.asian_close, row.dxq_close,
      row.b365_close, row.home_score, row.half_score, row.result_spf, row.result_hhad,
      row.snapshots
    ];
    row.__done = done;
    row.__drift = driftOf(row);
    return row;
  });

  rows.sort((x, y) => {
    if (x.__done !== y.__done) return x.__done ? 1 : -1;
    const a = x.kickoff || x.match_date, b = y.kickoff || y.match_date;
    return x.__done ? (a < b ? 1 : -1) : (a < b ? -1 : 1);
  });
  state.rows = rows.slice(0, LIMIT);

  const finished = state.rows.filter(row => row.__done).length;
  document.getElementById('c-total').textContent = state.rows.length;
  document.getElementById('c-live').textContent = state.rows.length - finished;
  document.getElementById('c-done').textContent = finished;
  document.getElementById('c-eu').textContent =
    state.rows.filter(row => row.eu_open || row.eu_close).length;
  document.getElementById('c-asian').textContent =
    state.rows.filter(row => row.asian_open || row.asian_close).length;

  const drifting = state.rows.filter(row => row.__drift)
    .sort((a, b) => Math.abs(b.__drift.change) - Math.abs(a.__drift.change));
  document.getElementById('c-moved').textContent = drifting.length;
  document.getElementById('movers').innerHTML = drifting.slice(0, 6).map(row => {
    const drift = row.__drift;
    const cls = drift.change < 0 ? 'down' : 'up';
    return `<div><b>${escapeHtml(row.home)}–${escapeHtml(row.away)}` +
      `<span class='mv ${cls}'>${drift.change > 0 ? '+' : ''}${drift.change.toFixed(0)}%</span></b>` +
      `${escapeHtml(row.match_date)} · ${drift.source} ${drift.before} → ${drift.after}</div>`;
  }).join('') || '<div><b>暂无变化</b>收盘价与初盘一致</div>';

  const dates = {};
  state.rows.forEach(row => {
    const day = row.business_date || row.match_date;
    if (day) dates[day] = (dates[day] || 0) + 1;
  });
  // 手机上几百个日期不好翻，只列最近 90 天，选「全部日期」仍可看完整归档
  const allDays = Object.keys(dates).sort().reverse();
  const days = allDays.slice(0, 90);
  const defaultDay = allDays.includes(TODAY) ? TODAY : (allDays[0] || '');
  document.getElementById('date').innerHTML =
    '<option value="">全部日期</option>' +
    (days.includes(defaultDay) ? '' : `<option value="${escapeHtml(defaultDay)}" selected>` +
      `${escapeHtml(defaultDay)} (${dates[defaultDay] || 0})</option>`) +
    days.map(day => {
      const label = day === TODAY ? `${day} 今天` : day;
      return `<option value="${escapeHtml(day)}"${day === defaultDay ? ' selected' : ''}>` +
        `${escapeHtml(label)} (${dates[day]})</option>`;
    }).join('');

  const leagues = {};
  state.rows.forEach(row => {
    if (row.league) leagues[row.league] = (leagues[row.league] || 0) + 1;
  });
  document.getElementById('league').innerHTML = '<option value="">全部联赛</option>' +
    Object.entries(leagues).sort((a, b) => b[1] - a[1])
      .map(([name, count]) =>
        `<option value="${escapeHtml(name)}">${escapeHtml(name)} (${count})</option>`).join('');

  document.getElementById('head').innerHTML =
    HEADERS.map(header => `<th>${escapeHtml(header)}</th>`).join('');
  document.querySelectorAll('#t th').forEach((th, index) => {
    th.addEventListener('click', () => {
      if (state.sort === index) state.asc = !state.asc;
      else { state.sort = index; state.asc = true; }
      render();
    });
  });
  render();
}

document.getElementById('q').addEventListener('input', render);
document.getElementById('league').addEventListener('change', render);
document.getElementById('date').addEventListener('change', render);
document.querySelectorAll('button[data-filter]').forEach(btn => {
  btn.addEventListener('click', () => {
    state.filter = btn.dataset.filter;
    document.querySelectorAll('button[data-filter]')
      .forEach(other => other.classList.toggle('on', other === btn));
    render();
  });
});
setTimeout(() => {
  const body = document.getElementById('body');
  if (body && body.textContent.includes('正在加载')) {
    body.innerHTML = '<tr><td class="empty">加载超过 15 秒，可能是网络较慢<br>' +
      '<span style="font-size:12px">请下拉刷新，或点此重试</span></td></tr>';
  }
}, 15000);

window.addEventListener('error', event => {
  const body = document.getElementById('body');
  if (body && body.textContent.includes('加载数据中')) {
    body.innerHTML = `<tr><td class="empty">页面脚本出错：${escapeHtml(event.message)}，请刷新</td></tr>`;
  }
});
boot();
</script>
</body>
</html>
"""


def trim(source: str, target: str, days: int, max_rows: int = 1200) -> tuple[int, int]:
    """Publish only the recent window: the page never renders more than a few hundred rows, and a
    megabyte and a half is a poor thing to ask a phone to download."""
    if not os.path.exists(source):
        return 0, 0
    with open(source, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        rows = list(reader)
    cutoff = (datetime.now(timezone.utc) + timedelta(hours=8) - timedelta(days=days)).strftime("%Y-%m-%d")
    keep = [row for row in rows
            if (row.get("business_date") or row.get("match_date") or "") >= cutoff]
    keep.sort(key=lambda r: ((r.get("business_date") or r.get("match_date") or ""),
                             r.get("match_num") or ""), reverse=True)
    keep = keep[:max_rows]
    with open(target, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(keep)
    return len(keep), round(os.path.getsize(target) / 1024)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=20, help="days of history to publish")
    parser.add_argument("--max-rows", type=int, default=1200, help="cap on published rows")
    args = parser.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    kept, size = trim(CSV_FILE, DATA_FILE, args.days, args.max_rows)
    page = (PAGE
            .replace("__HEADERS__", "[" + ",".join(f"'{h}'" for h in HEADERS) + "]")
            .replace("__GENERATED__", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
            .replace("__SIZE__", str(size))
            .replace("__BUILD__", str(int(datetime.now(timezone.utc).timestamp())))
            .replace("__TODAY__",
                     (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")))
    with open(OUT_FILE, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(page)
    print(f"written {os.path.relpath(OUT_FILE, REPO_ROOT)} ({len(page) // 1024} KB shell) "
          f"+ {os.path.relpath(DATA_FILE, REPO_ROOT)} ({size} KB, {kept} rows, last {args.days} days)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

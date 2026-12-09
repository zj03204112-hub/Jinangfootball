#!/usr/bin/env python3
"""Build the two-pane match page: fixture list on the left, markets on the right.

The left column lists the fixtures in the published window. The right column shows one fixture at
a time and switches between five panels:

    欧指   ten mainstream bookmakers: opening and live 1X2, payout rate, Kelly indices,
           plus the six-company European average block from 500.com
    亚指   the Asian line and both water levels per bookmaker, and the over/under line
    情报   unavailable players for either side, and each side's recent run
    排名   the league position the archive's own results imply, labelled as such
    战绩   recent form in badges and the head-to-head record

Reads docs/odds/matches.json, produced by build_match_detail.py.

Usage:
    python data_pipeline/build_match_page.py
"""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, "docs", "odds")
OUT_FILE = os.path.join(OUT_DIR, "index.html")

PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b6">
<title>赛事详情 · 盘口对照</title>
<style>
  :root { color-scheme: dark; --bg:#0e1116; --panel:#151a21; --panel2:#1b2129; --line:#242b34;
          --fg:#e6e9ee; --muted:#8b95a5; --accent:#2ea043; --hot:#ff5c5c; --cool:#3fb950;
          --sel:#1f2937; }
  * { box-sizing:border-box; }
  html, body { margin:0; height:100%; }
  body { background:var(--bg); color:var(--fg); font:13px/1.5 -apple-system,"Segoe UI",Roboto,
         "PingFang SC","Microsoft YaHei",sans-serif; }
  .app { display:grid; grid-template-columns:270px 1fr; height:100vh; }
  /* 左栏 */
  .side { border-right:1px solid var(--line); display:flex; flex-direction:column; min-height:0; }
  .side-head { padding:10px 12px; border-bottom:1px solid var(--line); display:flex; gap:8px;
               align-items:center; }
  .side-head b { font-size:13px; }
  .side-head .badge { background:var(--panel2); border-radius:6px; padding:2px 7px;
                      font-size:11.5px; color:var(--muted); }
  .side-head select { margin-left:auto; background:var(--panel2); color:var(--fg);
                      border:1px solid var(--line); border-radius:6px; padding:4px 6px;
                      font-size:12px; }
  .search { padding:8px 12px; border-bottom:1px solid var(--line); }
  .search input { width:100%; background:var(--panel2); border:1px solid var(--line);
                  border-radius:7px; padding:7px 10px; color:var(--fg); font-size:13px; }
  .list { overflow:auto; flex:1; }
  .item { padding:9px 12px; border-bottom:1px solid var(--line); cursor:pointer; }
  .item:hover { background:var(--panel); }
  .item.on { background:var(--sel); border-left:3px solid var(--accent); padding-left:9px; }
  .item .row1 { display:flex; justify-content:space-between; font-size:11.5px; color:var(--muted); }
  .item .teams { font-size:13.5px; font-weight:600; margin:2px 0 1px; }
  .item .row3 { font-size:11.5px; color:var(--muted); display:flex; gap:8px; }
  .dot { width:6px; height:6px; border-radius:50%; background:var(--accent); display:inline-block; }
  /* 右栏 */
  .main { display:flex; flex-direction:column; min-width:0; min-height:0; }
  .head { padding:12px 16px; border-bottom:1px solid var(--line); display:flex;
          align-items:baseline; gap:10px; flex-wrap:wrap; }
  .head h1 { font-size:17px; margin:0; }
  .head .meta { color:var(--muted); font-size:12.5px; }
  .head .status { margin-left:auto; color:var(--muted); font-size:12px;
                  border:1px solid var(--line); border-radius:20px; padding:2px 10px; }
  .tabs { display:flex; gap:2px; padding:0 12px; border-bottom:1px solid var(--line);
          overflow-x:auto; }
  .tabs button { background:none; border:0; color:var(--muted); padding:10px 14px;
                 font-size:13.5px; cursor:pointer; border-bottom:2px solid transparent;
                 white-space:nowrap; }
  .tabs button.on { color:var(--fg); border-bottom-color:var(--accent); }
  .panel { padding:14px 16px 40px; overflow:auto; flex:1; min-height:0; }
  h2 { font-size:12.5px; color:var(--muted); font-weight:600; margin:18px 0 7px; }
  h2:first-child { margin-top:0; }
  table { border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }
  th, td { padding:7px 9px; border-bottom:1px solid var(--line); text-align:right;
           white-space:nowrap; }
  th { color:var(--muted); font-weight:600; font-size:12px; text-align:right; }
  th:first-child, td:first-child { text-align:left; }
  tbody tr:hover { background:var(--panel); }
  .book { color:var(--fg); font-weight:600; }
  .open { color:var(--muted); }
  .up { color:var(--hot); }
  .down { color:var(--cool); }
  .kelly-hi { color:var(--hot); font-weight:600; }
  .note { color:var(--muted); font-size:12px; margin:6px 0 0; }
  .cards { display:flex; gap:10px; flex-wrap:wrap; }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:10px;
          padding:10px 13px; min-width:150px; flex:1 1 150px; }
  .card b { display:block; font-size:12px; color:var(--muted); font-weight:600; margin-bottom:5px; }
  .card .big { font-size:16px; font-weight:600; }
  .form { display:flex; gap:4px; margin-top:4px; }
  .form span { width:20px; height:20px; border-radius:5px; display:grid; place-items:center;
               font-size:11.5px; font-weight:600; background:var(--panel2); }
  .form .w { background:rgba(63,185,80,.18); color:var(--cool); }
  .form .d { background:rgba(139,149,165,.18); color:var(--muted); }
  .form .l { background:rgba(255,92,92,.16); color:var(--hot); }
  .empty { color:var(--muted); padding:18px 0; }
  .pill { display:inline-block; font-size:11px; padding:1px 7px; border-radius:20px;
          border:1px solid var(--line); color:var(--muted); margin-left:6px; }
  a { color:var(--accent); }
  @media (max-width:820px) {
    .app { grid-template-columns:1fr; grid-template-rows:auto 1fr; }
    .side { border-right:0; border-bottom:1px solid var(--line); max-height:42vh; }
    .main { min-height:0; }
    .head h1 { font-size:15.5px; }
    .panel { padding:12px 12px 40px; }
    th, td { padding:6px 6px; font-size:12.5px; }
  }
</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <div class="side-head">
      <b>比赛列表</b><span class="badge" id="count">—</span>
      <select id="day"></select>
    </div>
    <div class="search"><input id="q" type="search" placeholder="搜索球队 / 联赛 / 编号"></div>
    <div class="list" id="list"><div class="empty" style="padding:16px 12px">加载中…</div></div>
  </aside>
  <main class="main">
    <div class="head">
      <h1 id="title">选择一场比赛</h1>
      <span class="meta" id="meta"></span>
      <span class="status" id="status"></span>
    </div>
    <nav class="tabs" id="tabs">
      <button data-tab="euro" class="on">欧指</button>
      <button data-tab="asia">亚指</button>
      <button data-tab="info">情报</button>
      <button data-tab="rank">排名</button>
      <button data-tab="form">战绩</button>
    </nav>
    <section class="panel" id="panel"><div class="empty">请从左侧选择一场比赛</div></section>
  </main>
</div>
<script>
const BUILD = '__BUILD__';
const TODAY = '__TODAY__';
let DATA = {}, CURRENT = null, TAB = 'euro';

const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

function num(v) { const n = parseFloat(v); return Number.isFinite(n) ? n : null; }

// 赔率跌 = 红（资金流入），涨 = 绿
function oddsCell(open, live) {
  const a = num(open), b = num(live);
  if (b == null) return '<span class="open">—</span>';
  if (a == null || a === b) return `<span class="open">${b.toFixed(2)}</span>`;
  const cls = b < a ? 'up' : 'down';
  return `<span class="${cls}">${b.toFixed(2)}</span>`;
}

function kellyCell(v) {
  const n = num(v);
  if (n == null) return '—';
  return n >= 1 ? `<span class="kelly-hi">${n.toFixed(2)}</span>` : n.toFixed(2);
}

function formBadges(list) {
  if (!list || !list.length) return '<span class="empty" style="padding:0">无记录</span>';
  const cls = { '胜': 'w', '平': 'd', '负': 'l' };
  return '<span class="form">' + list.map(m =>
    `<span class="${cls[m] || ''}">${esc(m)}</span>`).join('') + '</span>';
}

function euroPanel(m) {
  const rows = (m.companies || []);
  if (!rows.length) return '<div class="empty">这场没有抓到公司的欧指数据</div>';
  let html = '<h2>主流公司欧指（初盘 / 即时 / 凯利）</h2><table><thead><tr>' +
    '<th>公司</th><th>初盘 主</th><th>平</th><th>客</th>' +
    '<th>即时 主</th><th>平</th><th>客</th><th>返还率</th><th>凯利 主</th><th>平</th><th>客</th>' +
    '</tr></thead><tbody>';
  for (const c of rows) {
    html += `<tr><td class="book">${esc(c.name)}</td>` +
      c.open.map(v => `<td class="open">${v == null ? '—' : v.toFixed(2)}</td>`).join('') +
      c.live.map((v, i) => `<td>${oddsCell(c.open[i], v)}</td>`).join('') +
      `<td>${c.live_return == null ? '—' : c.live_return.toFixed(2)}</td>` +
      c.kelly.map(v => `<td>${kellyCell(v)}</td>`).join('') +
      '</tr>';
  }
  html += '</tbody></table>' +
    '<p class="note">红色 = 赔率下跌（资金流入），绿色 = 赔率上涨。凯利 ≥1 标红。</p>';

  if ((m.europe || []).length) {
    html += '<h2>欧赔对照（500 · 六家）</h2><table><thead><tr>' +
      '<th>来源</th><th>主胜</th><th>平局</th><th>客胜</th></tr></thead><tbody>';
    for (const e of m.europe) {
      html += `<tr><td class="book">${esc(e.book)}</td><td>${esc(e.home)}</td>` +
        `<td>${esc(e.draw)}</td><td>${esc(e.away)}</td></tr>`;
    }
    html += '</tbody></table>';
  }
  return html;
}

function asiaPanel(m) {
  let html = '<h2>亚指（盘口与水位）</h2>';
  if ((m.asian || []).length) {
    html += '<table><thead><tr><th>公司</th><th>主水</th><th>盘口</th><th>客水</th>' +
      '</tr></thead><tbody>';
    for (const a of m.asian) {
      html += `<tr><td class="book">${esc(a.book)}</td><td>${esc(a.water_home)}</td>` +
        `<td>${esc(a.line)}</td><td>${esc(a.water_away)}</td></tr>`;
    }
    html += '</tbody></table>';
  } else {
    html += '<div class="empty">这场没有亚指数据</div>';
  }
  html += '<h2>大小球</h2>';
  if ((m.overunder || []).length) {
    html += '<table><thead><tr><th>公司</th><th>大球水位</th><th>盘口</th><th>小球水位</th>' +
      '</tr></thead><tbody>';
    for (const o of m.overunder) {
      html += `<tr><td class="book">${esc(o.book)}</td><td>${esc(o.water_over)}</td>` +
        `<td>${esc(o.line)}</td><td>${esc(o.water_under)}</td></tr>`;
    }
    html += '</tbody></table>';
  } else {
    html += '<div class="empty">这场没有大小球数据</div>';
  }
  html += '<p class="note">水位来自 500.com 的当日档案；同一场一天只有一个版本，' +
    '所以这里展示的是最近一次采集到的值。</p>';
  return html;
}

function infoPanel(m) {
  const block = (team, list) => {
    let html = `<h2>${esc(team)} 伤停</h2>`;
    if (!list || !list.length) {
      html += `<div class="empty">暂无伤停记录　` +
        `<a target="_blank" rel="noopener" href="https://www.dongqiudi.com/search?keyword=` +
        `${encodeURIComponent(team)} 伤停">去懂球帝查</a></div>`;
      return html;
    }
    html += '<table><thead><tr><th>球员</th><th>情况</th><th>位置</th><th>预计回归</th></tr>' +
      '</thead><tbody>';
    for (const p of list) {
      html += `<tr><td class="book">${esc(p.player)}</td><td>${esc(p.reason || '—')}</td>` +
        `<td>${esc(p.position || '—')}</td><td>${esc(p.return || '—')}</td></tr>`;
    }
    return html + '</tbody></table>';
  };
  return block(m.home, m.injuries_home) + block(m.away, m.injuries_away);
}

function rankPanel(m) {
  const official = m.official_standings;
  if (official && (official.home || official.away)) {
    const row = (label, e) => {
      if (!e) return `<tr><td class="book">${esc(label)}</td><td colspan="7" class="empty">该队不在表中</td></tr>`;
      const diff = (e.goals || 0) - (e.against || 0);
      return `<tr><td class="book">${esc(e.team || label)}</td><td>${e.rank}</td><td>${e.played}</td>` +
        `<td>${e.won}</td><td>${e.drawn}</td><td>${e.lost}</td>` +
        `<td>${diff > 0 ? '+' : ''}${diff}</td><td>${e.points}</td>` +
        `<td>${esc(e.note || '—')}</td></tr>`;
    };
    return `<h2>${esc(official.league)} 官方积分榜（共 ${official.size} 队）</h2>` +
      '<table><thead><tr><th>球队</th><th>排名</th><th>场次</th><th>胜</th><th>平</th><th>负</th>' +
      '<th>净胜</th><th>积分</th><th>资格</th></tr></thead><tbody>' +
      row(m.home, official.home) + row(m.away, official.away) + '</tbody></table>' +
      '<p class="note">数据来自 honghuo66 的官方联赛积分榜，含欧战 / 升降级资格标记。</p>';
  }
  const s = m.standings;
  if (!s || (!s.home && !s.away)) {
    return '<div class="empty">这个联赛在本库里没有足够的赛果，算不出排名</div>';
  }
  const row = (label, entry) => {
    if (!entry) return `<tr><td class="book">${esc(label)}</td><td colspan="6" class="empty">无数据</td></tr>`;
    return `<tr><td class="book">${esc(entry.team)}</td><td>${entry.rank}</td><td>${entry.played}</td>` +
      `<td>${entry.won}</td><td>${entry.drawn}</td><td>${entry.lost}</td>` +
      `<td>${entry.diff > 0 ? '+' : ''}${entry.diff}</td><td>${entry.points}</td></tr>`;
  };
  return '<h2>' + esc(m.league) + '（共 ' + s.size + ' 队）</h2>' +
    '<table><thead><tr><th>球队</th><th>排名</th><th>场次</th><th>胜</th><th>平</th><th>负</th>' +
    '<th>净胜</th><th>积分</th></tr></thead><tbody>' +
    row(m.home, s.home) + row(m.away, s.away) + '</tbody></table>' +
    '<p class="note">官方榜暂时取不到，这张表是用本库收录的该联赛赛果推算的；' +
    '杯赛（如欧冠、亚冠）会把资格赛一并算进来，所以队伍数会多于正赛。</p>';
}

function formPanel(m) {
  const h2h = m.h2h;
  let h2hText = '暂无交锋记录';
  if (h2h && h2h.n) {
    h2hText = `近 ${h2h.n} 次交锋：${m.home} ${h2h.home_win} 胜 / 平 ${h2h.draw} / ` +
      `${m.away} ${h2h.away_win} 胜`;
  }
  return '<h2>近期状态</h2><div class="cards">' +
    `<div class="card"><b>${esc(m.home)}（主）</b>${formBadges(m.form_home)}</div>` +
    `<div class="card"><b>${esc(m.away)}（客）</b>${formBadges(m.form_away)}</div>` +
    `<div class="card"><b>交锋</b><span class="big" style="font-size:13px">${esc(h2hText)}</span></div>` +
    '</div>';
}

const RENDER = { euro: euroPanel, asia: asiaPanel, info: infoPanel, rank: rankPanel, form: formPanel };

function draw() {
  if (!CURRENT) return;
  const m = DATA[CURRENT];
  document.getElementById('title').textContent = `${m.home} vs ${m.away}`;
  document.getElementById('meta').textContent =
    `${m.date} · ${m.num} · ${m.league} · ${m.kickoff}`;
  document.getElementById('status').textContent =
    m.score ? `已完赛 ${m.score}` : '未开赛';
  document.getElementById('panel').innerHTML = (RENDER[TAB] || euroPanel)(m);
  document.querySelectorAll('#tabs button').forEach(b =>
    b.classList.toggle('on', b.dataset.tab === TAB));
}

function drawList() {
  const needle = document.getElementById('q').value.trim().toLowerCase();
  const day = document.getElementById('day').value;
  const keys = Object.keys(DATA).filter(k => {
    const m = DATA[k];
    if (day && (m.business || m.date) !== day) return false;
    if (!needle) return true;
    return `${m.home} ${m.away} ${m.league} ${m.num}`.toLowerCase().includes(needle);
  }).sort((a, b) => {
    const x = DATA[a], y = DATA[b];
    const xd = x.business || x.date, yd = y.business || y.date;
    if (xd !== yd) return xd < yd ? 1 : -1;
    return x.num < y.num ? -1 : 1;
  });
  document.getElementById('count').textContent = keys.length + ' 场';
  const list = document.getElementById('list');
  if (!keys.length) {
    list.innerHTML = '<div class="empty" style="padding:16px 12px">没有符合条件的比赛</div>';
    return;
  }
  list.innerHTML = keys.map(k => {
    const m = DATA[k];
    const changes = (m.companies || []).length;
    return `<div class="item ${k === CURRENT ? 'on' : ''}" data-key="${esc(k)}">` +
      `<div class="row1"><span>${esc((m.business || m.date).slice(5))} ${esc(m.num)}</span>` +
      `<span>${m.score ? esc(m.score) : '未开赛'}</span></div>` +
      `<div class="teams">${esc(m.home)} vs ${esc(m.away)}</div>` +
      `<div class="row3"><span>${esc(m.league)}</span>` +
      `<span>${changes ? changes + ' 家公司' : '无欧指'}</span>` +
      `<span>${esc((m.kickoff || '').slice(-8, -3))}</span></div></div>`;
  }).join('');
  list.querySelectorAll('.item').forEach(node => {
    node.addEventListener('click', () => {
      CURRENT = node.dataset.key;
      drawList();
      draw();
    });
  });
}

async function boot() {
  try {
    const response = await fetch(`matches.json?v=${BUILD}`, { cache: 'no-store' });
    DATA = await response.json();
  } catch (error) {
    document.getElementById('list').innerHTML =
      '<div class="empty" style="padding:16px 12px">数据加载失败，请刷新</div>';
    return;
  }
  const days = {};
  Object.values(DATA).forEach(m => {
    const day = m.business || m.date;
    days[day] = (days[day] || 0) + 1;
  });
  const all = Object.keys(days).sort().reverse();
  const pick = all.includes(TODAY) ? TODAY : (all[0] || '');
  document.getElementById('day').innerHTML = '<option value="">全部</option>' +
    all.map(d => `<option value="${esc(d)}"${d === pick ? ' selected' : ''}>` +
      `${esc(d)}${d === TODAY ? ' 今天' : ''} (${days[d]})</option>`).join('');
  const first = Object.keys(DATA).filter(k => (DATA[k].business || DATA[k].date) === pick).sort()[0] ||
    Object.keys(DATA)[0];
  CURRENT = first || null;
  document.getElementById('q').addEventListener('input', drawList);
  document.getElementById('day').addEventListener('change', drawList);
  document.querySelectorAll('#tabs button').forEach(btn => {
    btn.addEventListener('click', () => { TAB = btn.dataset.tab; draw(); });
  });
  drawList();
  draw();
}

window.addEventListener('unhandledrejection', e => {
  document.getElementById('panel').innerHTML =
    `<div class="empty">页面出错：${esc(e.reason && e.reason.message || e.reason)}</div>`;
});
boot();
</script>
</body>
</html>
"""


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = str(int(datetime.now(timezone.utc).timestamp()))
    today = (datetime.now(timezone.utc).replace(tzinfo=None)).strftime("%Y-%m-%d")
    from datetime import timedelta
    today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")
    page = PAGE.replace("__BUILD__", stamp).replace("__TODAY__", today)
    with open(OUT_FILE, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(page)
    print(f"written {os.path.relpath(OUT_FILE, REPO_ROOT)} ({len(page) // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

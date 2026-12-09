#!/usr/bin/env python3
"""Render the odds archive as a single self-contained page, for GitHub Pages.

The page is built from data/odds_archive/odds_open_close.csv and carries its own styling and
script, so it works straight from the repository with no build step and no external requests.
It refreshes itself every ten minutes, and the table can be searched and sorted in the browser.

Usage:
    python data_pipeline/build_odds_page.py
"""

from __future__ import annotations

import argparse
import csv
import html
import os
import re
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_FILE = os.path.join(REPO_ROOT, "data", "odds_archive", "odds_open_close.csv")
OUT_FILE = os.path.join(REPO_ROOT, "docs", "odds", "index.html")

COLUMNS = ["日期", "编号", "联赛", "比赛", "开球", "竞彩初盘", "竞彩收盘", "让球初盘", "让球收盘",
           "欧赔初盘", "欧赔收盘", "亚盘初盘", "亚盘收盘", "大小球初盘", "大小球收盘",
           "比分", "胜平负", "让球", "快照"]

PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="600">
<title>盘口初盘 / 收盘归档</title>
<style>
  :root {{ color-scheme: light dark; --fg:#111; --bg:#fff; --muted:#666; --line:#e5e5e5;
           --head:#fafafa; --accent:#0b6; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --fg:#e8e8e8; --bg:#111; --muted:#9aa; --line:#2a2a2a; --head:#1a1a1a; --accent:#3d8; }}
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:20px; font:14px/1.5 -apple-system,"Segoe UI",Roboto,"Helvetica Neue",
          "PingFang SC","Microsoft YaHei",sans-serif; color:var(--fg); background:var(--bg); }}
  h1 {{ font-size:20px; margin:0 0 4px; }}
  .sub {{ color:var(--muted); font-size:13px; margin-bottom:16px; }}
  .cards {{ display:flex; gap:10px; flex-wrap:wrap; margin-bottom:16px; }}
  .card {{ border:1px solid var(--line); border-radius:10px; padding:10px 14px; min-width:120px; }}
  .card b {{ display:block; font-size:22px; }}
  .card span {{ color:var(--muted); font-size:12px; }}
  .bar {{ display:flex; gap:10px; align-items:center; margin-bottom:10px; flex-wrap:wrap; }}
  input[type=search] {{ padding:7px 10px; border:1px solid var(--line); border-radius:8px;
                        background:transparent; color:var(--fg); min-width:220px; }}
  button {{ padding:7px 12px; border:1px solid var(--line); border-radius:8px; background:var(--head);
            color:var(--fg); cursor:pointer; }}
  button.on {{ border-color:var(--accent); color:var(--accent); }}
  .wrap {{ overflow:auto; border:1px solid var(--line); border-radius:10px; }}
  table {{ border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }}
  th, td {{ padding:7px 10px; border-bottom:1px solid var(--line); text-align:left; white-space:nowrap; }}
  th {{ position:sticky; top:0; background:var(--head); cursor:pointer; font-weight:600; font-size:13px; }}
  th:hover {{ color:var(--accent); }}
  tbody tr:hover {{ background:var(--head); }}
  td.num {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12.5px; }}
  .live {{ color:var(--accent); font-weight:600; }}
  .done {{ color:var(--muted); }}
  footer {{ margin-top:14px; color:var(--muted); font-size:12px; }}

  /* 手机端：表格转卡片，每场一张，竖排标签+数值 */
  @media (max-width: 760px) {{
    body {{ padding:14px 12px 40px; }}
    h1 {{ font-size:18px; }}
    .card {{ padding:8px 12px; min-width:calc(50% - 5px); flex:1 1 calc(50% - 5px); }}
    .card b {{ font-size:19px; }}
    .bar {{ position:sticky; top:0; z-index:5; background:var(--bg); padding:8px 0;
            border-bottom:1px solid var(--line); }}
    input[type=search] {{ width:100%; min-width:0; font-size:16px; }}
    button {{ flex:1 1 auto; padding:9px 10px; font-size:14px; }}
    .wrap {{ border:0; overflow:visible; }}
    table, thead, tbody, tr, td {{ display:block; width:100%; }}
    thead {{ position:absolute; left:-9999px; }}
    tbody tr {{ border:1px solid var(--line); border-radius:12px; margin-bottom:10px;
                padding:10px 12px; background:var(--head); }}
    tbody tr:hover {{ background:var(--head); }}
    td {{ border:0; padding:3px 0; white-space:normal; display:flex; gap:10px;
          justify-content:space-between; align-items:baseline; font-size:13.5px; }}
    td::before {{ content:attr(data-label); color:var(--muted); font-size:12px; flex:0 0 5.6em; }}
    td.num {{ font-size:13px; text-align:right; }}
    /* 比赛标题单独放大 */
    td.title {{ display:block; font-size:15px; font-weight:600; padding:0 0 6px;
                border-bottom:1px solid var(--line); margin-bottom:6px; }}
    td.title::before {{ content:none; }}
    td.title .meta {{ display:block; color:var(--muted); font-size:12px; font-weight:400;
                      margin-top:2px; }}
  }}
</style>
</head>
<body>
<h1>盘口初盘 / 收盘归档</h1>
<div class="sub">数据来自仓库内 <code>data/odds_archive/odds_open_close.csv</code>，
由 GitHub Actions 每小时更新一次；本页每 10 分钟自动刷新。<br>生成时间 {generated}</div>

<div class="cards">
  <div class="card"><b>{total}</b><span>总场次</span></div>
  <div class="card"><b>{upcoming}</b><span>待开赛</span></div>
  <div class="card"><b>{finished}</b><span>已完赛</span></div>
  <div class="card"><b>{with_eu}</b><span>有欧赔</span></div>
  <div class="card"><b>{with_asian}</b><span>有亚盘</span></div>
</div>

<div class="bar">
  <input type="search" id="q" placeholder="搜索球队 / 联赛 / 编号">
  <button data-filter="all" class="on">全部</button>
  <button data-filter="live">待开赛</button>
  <button data-filter="done">已完赛</button>
  <span id="count" class="sub" style="margin:0"></span>
</div>

<div class="wrap">
<table id="t">
<thead><tr>{head}</tr></thead>
<tbody>
{body}
</tbody>
</table>
</div>

<footer>提示：点击表头可排序。数据每小时由 <code>odds-archive.yml</code> 采集并提交。</footer>

<script>
const rows = [...document.querySelectorAll('#t tbody tr')];
const q = document.getElementById('q');
const count = document.getElementById('count');
let filter = 'all';

function apply() {{
  const needle = q.value.trim().toLowerCase();
  let shown = 0;
  for (const tr of rows) {{
    const text = tr.dataset.text;
    const done = tr.dataset.done === '1';
    const okFilter = filter === 'all' || (filter === 'done' ? done : !done);
    const okText = !needle || text.includes(needle);
    const show = okFilter && okText;
    tr.style.display = show ? '' : 'none';
    if (show) shown++;
  }}
  count.textContent = `显示 ${{shown}} / ${{rows.length}} 场`;
}}

q.addEventListener('input', apply);
document.querySelectorAll('button[data-filter]').forEach(btn => {{
  btn.addEventListener('click', () => {{
    filter = btn.dataset.filter;
    document.querySelectorAll('button[data-filter]').forEach(b => b.classList.toggle('on', b === btn));
    apply();
  }});
}});

document.querySelectorAll('#t th').forEach((th, index) => {{
  let asc = true;
  th.addEventListener('click', () => {{
    const tbody = document.querySelector('#t tbody');
    const sorted = [...rows].sort((a, b) => {{
      const va = a.children[index].textContent.trim();
      const vb = b.children[index].textContent.trim();
      const na = parseFloat(va), nb = parseFloat(vb);
      const both = !isNaN(na) && !isNaN(nb);
      return (both ? na - nb : va.localeCompare(vb, 'zh')) * (asc ? 1 : -1);
    }});
    asc = !asc;
    sorted.forEach(tr => tbody.appendChild(tr));
  }});
}});

apply();
</script>
</body>
</html>
"""


def split_triple(value: str) -> str:
    parts = [p for p in (value or "").split(",") if p]
    if len(parts) != 3:
        return value or "—"
    return " / ".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=400, help="rows to render, newest first")
    args = parser.parse_args()

    rows = []
    if os.path.exists(CSV_FILE):
        with open(CSV_FILE, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    rows.sort(key=lambda r: (r.get("match_date", ""), r.get("match_num", "")), reverse=True)
    rows = rows[: args.limit]

    body_parts = []
    upcoming = finished = with_eu = with_asian = 0
    for row in rows:
        score = "—"
        if row.get("home_score") and row.get("away_score"):
            score = f"{row['home_score']}-{row['away_score']}"
        done = bool(row.get("result_spf"))
        if done:
            finished += 1
        else:
            upcoming += 1
        if row.get("eu_close") or row.get("eu_open"):
            with_eu += 1
        if row.get("asian_close") or row.get("asian_open"):
            with_asian += 1
        kickoff = (row.get("kickoff") or "").replace(":00", "", 1) if row.get("kickoff") else ""
        cells = [
            ("", row.get("match_date", "")),
            ("", row.get("match_num", "")),
            ("", row.get("league", "")),
            ("title", f"{row.get('home','')}–{row.get('away','')}"
                      f"<span class='meta'>{row.get('match_date','')} · {row.get('match_num','')}"
                      f" · {row.get('league','')} · {kickoff}</span>"),
            ("", kickoff),
            ("num", split_triple(row.get("spf_open", ""))),
            ("num", split_triple(row.get("spf_close", ""))),
            ("num", split_triple(row.get("hhad_open", ""))),
            ("num", split_triple(row.get("hhad_close", ""))),
            ("num", split_triple(row.get("eu_open", ""))),
            ("num", split_triple(row.get("eu_close", ""))),
            ("num", row.get("asian_open") or "—"),
            ("num", row.get("asian_close") or "—"),
            ("num", row.get("dxq_open") or "—"),
            ("num", row.get("dxq_close") or "—"),
            ("num", score),
            ("", row.get("result_spf") or "—"),
            ("", row.get("result_hhad") or "—"),
            ("num", row.get("snapshots") or "0"),
        ]
        tds = "".join(
            f'<td class="{cls}" data-label="{html.escape(COLUMNS[index])}">{value if cls == "title" else html.escape(str(value))}</td>'
            for index, (cls, value) in enumerate(cells))
        text = " ".join(re.sub(r"<[^>]+>", " ", str(v)) for _, v in cells).lower()
        text = html.escape(text).replace('"', "&quot;")
        body_parts.append(f'<tr data-done="{1 if done else 0}" data-text="{text}">{tds}</tr>')

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    page = PAGE.format(
        generated=generated,
        total=len(rows),
        upcoming=upcoming,
        finished=finished,
        with_eu=with_eu,
        with_asian=with_asian,
        head="".join(f"<th>{html.escape(c)}</th>" for c in COLUMNS),
        body="\n".join(body_parts),
    )
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(page)
    print(f"written {os.path.relpath(OUT_FILE, REPO_ROOT)}  rows={len(rows)}  "
          f"finished={finished}  upcoming={upcoming}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""HTML-only scraper for the official Sporttery JJC schedule page.

No JSON/API endpoints are called. A fixture is accepted only when its visible
HTML row contains an explicit JJC match number, both teams, and a parseable
kickoff date/time. Incomplete rows are ignored rather than guessed.
"""
from __future__ import annotations
import datetime as dt
from html.parser import HTMLParser
import re
import urllib.request

URL = "https://www.sporttery.cn/jc/zqszsc/"
USER_AGENT = "OddsRadarV4-SportteryOfficialPageScraper/1.0"
CODE_RE = re.compile(r"周[一二三四五六日天]\d{3}")
DATE_RE = re.compile(r"20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?")
TIME_RE = re.compile(r"(?:[01]?\d|2[0-3]):[0-5]\d")


class _Rows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.cells = []
        self.row_depth = 0
        self.cell_depth = 0
        self.current_cell = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            if self.row_depth == 0:
                self.cells = []
            self.row_depth += 1
        elif tag in ("td", "th") and self.row_depth:
            self.cell_depth += 1
            self.current_cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell_depth:
            self.cells.append(" ".join(" ".join(self.current_cell).split()))
            self.current_cell = []
            self.cell_depth -= 1
        elif tag == "tr" and self.row_depth:
            self.row_depth -= 1
            if self.row_depth == 0 and self.cells:
                self.rows.append(self.cells)

    def handle_data(self, data):
        value = " ".join(data.split())
        if value and self.row_depth and self.cell_depth:
            self.current_cell.append(value)


def _kickoff(row_text):
    date_match = DATE_RE.search(row_text)
    time_match = TIME_RE.search(row_text)
    if not date_match or not time_match:
        return None
    raw = date_match.group(0).replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-").replace(".", "-")
    try:
        date = dt.date.fromisoformat(raw)
        clock = dt.time.fromisoformat(time_match.group(0))
    except ValueError:
        return None
    return dt.datetime.combine(date, clock, tzinfo=dt.timezone(dt.timedelta(hours=8))).astimezone(dt.timezone.utc)


def _teams_from_cells(cells):
    """Read either a combined 'home vs away' cell or adjacent home/VS/away cells."""
    for cell in cells:
        match = re.search(r"(.+?)\\s*(?:vs|ＶＳ)\\s*(.+)", cell, re.I)
        if match:
            return match.group(1).strip(), match.group(2).strip()
    for index, cell in enumerate(cells):
        if re.fullmatch(r"\\s*(?:vs|ＶＳ)\\s*", cell, re.I) and index > 0 and index + 1 < len(cells):
            home, away = cells[index - 1].strip(), cells[index + 1].strip()
            if home and away:
                return home, away
    return None


def parse_html(html):
    parser = _Rows()
    parser.feed(html)
    fixtures = []
    seen = set()
    for cells in parser.rows:
        text = " ".join(cells)
        code = CODE_RE.search(text)
        teams = _teams_from_cells(cells)
        kickoff = _kickoff(text)
        if not code or not teams or not kickoff:
            continue
        home, away = teams
        identity = (code.group(0), _name(home), _name(away), kickoff.isoformat())
        if identity in seen:
            continue
        seen.add(identity)
        fixtures.append({
            "lottery_type": "竞彩",
            "lottery_code": code.group(0),
            "sporttery_match_id": code.group(0),
            "home": home,
            "away": away,
            "kickoff_utc": kickoff.isoformat(),
            "source": "sporttery.cn",
            "source_page": URL,
            "source_row": cells,
        })
    return fixtures
def fetch_page_snapshot(timeout=20):
    """Fetch the public official HTML page and retain diagnostics for parser audits."""
    import hashlib
    request = urllib.request.Request(URL, headers={
        "Accept": "text/html,application/xhtml+xml",
        "User-Agent": USER_AGENT,
        "Referer": "https://www.sporttery.cn/",
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = response.status
        final_url = response.geturl()
        headers = {k: v for k, v in response.headers.items()
                   if k.lower() in ("content-type", "content-length", "last-modified", "etag")}
        charset = response.headers.get_content_charset() or "utf-8"
        raw = response.read()
        html = raw.decode(charset, errors="replace")
    if status != 200:
        raise RuntimeError(f"Sporttery page HTTP {status}")
    fixtures = parse_html(html)
    parser = _Rows()
    parser.feed(html)
    return {
        "source": "sporttery.cn",
        "requested_url": URL,
        "final_url": final_url,
        "http_status": status,
        "response_headers": headers,
        "content_type": headers.get("Content-Type", ""),
        "html_bytes": len(raw),
        "html_sha256": hashlib.sha256(raw).hexdigest(),
        "html": html,
        "parsed_table_rows": len(parser.rows),
        "parsed_fixtures": len(fixtures),
        "fixtures": fixtures,
    }


def fetch_fixtures(timeout=20):
    return fetch_page_snapshot(timeout=timeout)["fixtures"]


def _name(value):
    return re.sub(r"[\s\u3000·・.．,，:：'’‘\u2019\u2018()（）\[\]【】_-]+", "", str(value or "").strip().lower())


def map_to_tipsme(tipsme_fixtures, sporttery_fixtures, tolerance_minutes=90):
    indexed = {}
    for official in sporttery_fixtures:
        indexed.setdefault((_name(official.get("home")), _name(official.get("away"))), []).append(official)
    mappings, ambiguous = {}, []
    for fixture in tipsme_fixtures:
        home = (fixture.get("home") or {}).get("name") or (fixture.get("home") or {}).get("nameOriginal")
        away = (fixture.get("away") or {}).get("name") or (fixture.get("away") or {}).get("nameOriginal")
        kickoff_raw = fixture.get("kickoffUtc")
        if not home or not away or not kickoff_raw:
            continue
        try:
            kickoff = dt.datetime.fromisoformat(str(kickoff_raw).replace("Z", "+00:00"))
            if kickoff.tzinfo is None:
                kickoff = kickoff.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        candidates = indexed.get((_name(home), _name(away)), [])
        candidates = [x for x in candidates if abs((dt.datetime.fromisoformat(x["kickoff_utc"]) - kickoff.astimezone(dt.timezone.utc)).total_seconds()) <= tolerance_minutes * 60]
        if len(candidates) == 1:
            mappings[str(fixture.get("id"))] = candidates[0]
        elif len(candidates) > 1:
            ambiguous.append(str(fixture.get("id")))
    return mappings, ambiguous


if __name__ == "__main__":
    import json
    print(json.dumps(fetch_fixtures(), ensure_ascii=False, indent=2))

#!/usr/bin/env python3
"""Best-effort HTML scraper for Beijing Sports Lottery's official site.

This deliberately uses ordinary public HTML pages only. It does not call any
third-party odds/fixture API, reverse-engineer private endpoints, or infer a
Beidan match from league/team similarity alone. Parsed rows are candidates
until an explicit Beidan period/sequence marker is found.
"""
from __future__ import annotations

import datetime as dt
import hashlib
from html.parser import HTMLParser
import json
import re
import urllib.parse
import urllib.request

BASE = "https://www.bjlot.com.cn/"
HOST = "www.bjlot.com.cn"
USER_AGENT = "OddsRadarV4-BeidanOfficialPageCollector/1.0"
LINK_HINTS = ("北单", "北京单场", "单场", "赛程", "赛事", "开奖", "足球")
DATE_RE = re.compile(r"20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?")
TIME_RE = re.compile(r"(?:[01]?\d|2[0-3]):[0-5]\d")
VS_RE = re.compile(r"(.{2,40}?)\s*(?:VS|vs|ＶＳ|对阵)\s*(.{2,40})")


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.rows = []
        self._row_depth = 0
        self._row_parts = []
        self._text_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self.links.append((attrs["href"], attrs.get("title", "")))
        if tag in ("tr", "li", "article"):
            if self._row_depth == 0:
                self._row_parts = []
            self._row_depth += 1
        for key in ("data-match-no", "data-matchnum", "data-period", "data-issue"):
            if attrs.get(key):
                self._row_parts.append(f"{key}={attrs[key]}")

    def handle_endtag(self, tag):
        if tag in ("tr", "li", "article") and self._row_depth:
            self._row_depth -= 1
            if self._row_depth == 0:
                text = " ".join(" ".join(self._row_parts).split())
                if text:
                    self.rows.append(text)
                self._row_parts = []

    def handle_data(self, data):
        value = " ".join(data.split())
        if not value:
            return
        self._text_parts.append(value)
        if self._row_depth:
            self._row_parts.append(value)

    @property
    def page_text(self):
        return " ".join(self._text_parts)


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={
        "Accept": "text/html,application/xhtml+xml",
        "User-Agent": USER_AGENT,
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read()
        charset = response.headers.get_content_charset() or "utf-8"
        return response.geturl(), response.status, body.decode(charset, errors="replace")


def discover_pages(max_pages=12):
    """Fetch the official homepage and crawl only same-host, relevant links."""
    queue = [BASE]
    visited = set()
    pages = []
    while queue and len(visited) < max_pages:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        try:
            final_url, status, html = _get(url)
        except Exception as exc:
            pages.append({"url": url, "error": str(exc), "status": None, "html": ""})
            continue
        parser = PageParser()
        parser.feed(html)
        pages.append({
            "url": final_url,
            "status": status,
            "html": html,
            "text": parser.page_text,
            "rows": parser.rows,
            "links": parser.links,
        })
        for href, label in parser.links:
            absolute = urllib.parse.urljoin(final_url, href)
            parts = urllib.parse.urlsplit(absolute)
            if parts.hostname not in (HOST, "bjlot.com.cn"):
                continue
            if parts.scheme not in ("http", "https"):
                continue
            hint = (label + " " + parts.path + " " + parts.query).lower()
            if any(word.lower() in hint for word in LINK_HINTS) and absolute not in visited:
                queue.append(absolute)
    return pages


def extract_candidates(pages):
    """Extract visible Beidan-looking rows, without pretending weak rows are confirmed."""
    candidates = []
    for page in pages:
        for row in page.get("rows", []):
            match = VS_RE.search(row)
            if not match:
                continue
            has_beidan_marker = bool(re.search(r"北单|北京单场|单场竞猜", row))
            has_date = bool(DATE_RE.search(row))
            has_time = bool(TIME_RE.search(row))
            # Sequence must be attached to an explicit Beidan/period marker.
            seq = re.search(r"(?:北单|北京单场|场次|期次)[^0-9]{0,8}(\d{2,5})", row)
            candidates.append({
                "source": "bjlot.com.cn",
                "source_page": page.get("url"),
                "row_text": row,
                "home_candidate": match.group(1).strip(),
                "away_candidate": match.group(2).strip(),
                "beidan_marker_present": has_beidan_marker,
                "sequence_candidate": seq.group(1) if seq else "",
                "date_present": has_date,
                "time_present": has_time,
                "confirmed": bool(has_beidan_marker and seq and (has_date or has_time)),
            })
    return candidates


def collect():
    pages = discover_pages()
    candidates = extract_candidates(pages)
    return {
        "source": "bjlot.com.cn",
        "fetched_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "pages_attempted": len(pages),
        "pages_fetched": sum(1 for p in pages if p.get("status") == 200),
        "page_errors": [{"url": p.get("url"), "error": p.get("error")} for p in pages if p.get("error")],
        "pages": [{
            "url": p.get("url"),
            "status": p.get("status"),
            "html_sha256": hashlib.sha256(p.get("html", "").encode("utf-8")).hexdigest(),
            "html": p.get("html", ""),
            "text_excerpt": p.get("text", "")[:6000],
            "rows": p.get("rows", []),
        } for p in pages],
        "candidates": candidates,
        "confirmed_count": sum(1 for x in candidates if x["confirmed"]),
    }


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))

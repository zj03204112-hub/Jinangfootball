import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from odds_radar_v4 import daily_collector as collector
from odds_radar_v4 import sporttery_jc_adapter as sporttery
from odds_radar_v4 import beidan_official_scraper as beidan


def fixture(mid, status="scheduled"):
    return {
        "id": mid,
        "kickoffUtc": "2026-12-16T13:30:00Z",
        "competition": {"name": "Test League"},
        "home": {"name": f"Home {mid}"},
        "away": {"name": f"Away {mid}"},
        "status": status,
        "isHkjc": False,
        "lottery_types": ["竞彩"],
    }


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.patches = [
            patch.object(collector, "OUT", self.out),
            patch.object(collector, "KEY", "unit-test-key"),
            patch.object(collector, "LIMIT", 25),
            patch.object(collector.time, "sleep", lambda _: None),
            patch.object(collector.sporttery_jc_adapter, "fetch_fixtures", return_value=[]),
            patch.object(collector.beidan_official_scraper, "collect", return_value={"source":"bjlot.com.cn","pages_fetched":1,"candidates":[],"confirmed_count":0}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_only_explicit_lottery_classification_is_accepted(self):
        ordinary = fixture(88)
        ordinary.pop("lottery_types")
        ordinary["isHkjc"] = True  # HKJC flag is not a JJC / Beidan flag.
        self.assertEqual(collector.lottery_types(ordinary), [])
        # Provider-side hints/codes must not classify a fixture as an official lottery match.
        self.assertEqual(collector.lottery_types(fixture(89)), [])
        self.assertEqual(collector.lottery_types({**fixture(90), "lottery_code": "周三001"}), [])
        self.assertEqual(collector.lottery_types({**fixture(91), "official_lottery_types": ["竞彩"]}), ["竞彩"])
        self.assertEqual(collector.lottery_types({**fixture(92), "official_lottery_types": ["北单"]}), ["北单"])

    def test_official_sporttery_jc_parser_and_exact_mapping(self):
        html = """<table><tr><td>周四001</td><td>测试联赛</td><td>测试主队 vs 测试客队</td><td>2026-12-17 19:30</td></tr></table>"""
        official = sporttery.parse_html(html)
        self.assertEqual(len(official), 1)
        self.assertEqual(official[0]["lottery_code"], "周四001")
        self.assertEqual(official[0]["home"], "测试主队")
        self.assertEqual(official[0]["away"], "测试客队")
        tipsme = [{
            "id": 123,
            "kickoffUtc": "2026-12-17T11:30:00Z",
            "home": {"name": "测试主队"},
            "away": {"name": "测试客队"},
        }]
        mappings, ambiguous = sporttery.map_to_tipsme(tipsme, official)
        self.assertEqual(ambiguous, [])
        self.assertEqual(mappings["123"]["lottery_code"], "周四001")
    def test_official_sporttery_parser_supports_separate_home_vs_away_cells(self):
        html = """<table><tr><td>周六006</td><td>英超</td><td>布伦特福德</td><td>vs</td><td>纽卡斯尔联</td><td>2026-12-19</td><td>20:30</td></tr></table>"""
        official = sporttery.parse_html(html)
        self.assertEqual(len(official), 1)
        self.assertEqual(official[0]["lottery_code"], "周六006")
        self.assertEqual(official[0]["sporttery_match_id"], "周六006")
        self.assertEqual(official[0]["home"], "布伦特福德")
        self.assertEqual(official[0]["away"], "纽卡斯尔联")
        self.assertEqual(official[0]["kickoff_utc"], "2026-12-19T12:30:00+00:00")

    def test_official_mapping_rejects_team_or_time_mismatch(self):
        official = [{
            "lottery_code": "周四001",
            "home": "测试主队",
            "away": "测试客队",
            "kickoff_utc": "2026-12-17T11:30:00+00:00",
            "sporttery_match_id": "987654",
        }]
        wrong = [{
            "id": 124,
            "kickoffUtc": "2026-12-17T11:30:00Z",
            "home": {"name": "另一支球队"},
            "away": {"name": "测试客队"},
        }]
        mappings, ambiguous = sporttery.map_to_tipsme(wrong, official)
        self.assertEqual(mappings, {})
        self.assertEqual(ambiguous, [])

    def test_beidan_scraper_requires_explicit_official_number_and_marker(self):
        html = "<table><tr><td>北单第12345期 场次 201 2026-12-17 19:30</td><td>主队A vs 客队B</td></tr></table>"
        parser = beidan.PageParser()
        parser.feed(html)
        pages = [{"url":"https://www.bjlot.com.cn/test","rows":parser.rows}]
        candidates = beidan.extract_candidates(pages)
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[0]["confirmed"])
        self.assertEqual(candidates[0]["sequence_candidate"], "12345")

    def test_beidan_scraper_does_not_confirm_ordinary_fixture_row(self):
        html = "<table><tr><td>2026-12-17 19:30 主队A vs 客队B</td></tr></table>"
        parser = beidan.PageParser()
        parser.feed(html)
        candidates = beidan.extract_candidates([{"url":"https://www.bjlot.com.cn/test","rows":parser.rows}])
        self.assertEqual(len(candidates), 1)
        self.assertFalse(candidates[0]["confirmed"])

    def test_fixture_meta_carries_only_verified_official_types(self):
        ordinary = fixture(77)
        self.assertEqual(collector.fixture_meta(ordinary)["official_lottery_types"], [])
        verified = {**ordinary, "official_lottery_types": ["竞彩", "unverified"]}
        meta = collector.fixture_meta(verified)
        self.assertEqual(meta["official_lottery_types"], ["竞彩"])
        self.assertEqual(meta["lottery_types"], ["竞彩"])

    def test_nested_data_and_fixture_metadata(self):
        rows = collector.data_rows({"data": [fixture(17)]})
        self.assertEqual(len(rows), 1)
        meta = collector.fixture_meta(rows[0])
        self.assertEqual(meta["match_id"], "17")
        self.assertEqual(meta["league"], "Test League")
        self.assertEqual(meta["home"], "Home 17")
        self.assertEqual(meta["away"], "Away 17")

    def test_request_cap_and_all_fixtures_kept_in_bundle(self):
        rows = [fixture(i) for i in range(1, 28)]
        calls = []
        def fake_get(path):
            if path.startswith("/matches?"):
                return 200, {"data": rows}, {"x-quota-remaining": "29"}
            calls.append(path)
            return 200, {"data": {"matchId": int(path.split("/")[2]), "matchResult": []}}, {}
        with patch.object(collector, "get", side_effect=fake_get):
            self.assertEqual(collector.main(), 0)
        odds_calls = [x for x in calls if x.startswith("/matches/")]
        self.assertEqual(len(odds_calls), 25)
        bundle = json.loads((self.out / "latest_bundle.json").read_text(encoding="utf-8"))
        self.assertEqual(len(bundle["matches"]), 27)
        self.assertEqual(len(bundle["records"]), 25)
        self.assertEqual(len(bundle["fixture_payload_raw"]["data"]), 27)
        self.assertEqual(len([x for x in bundle["matches"] if x.get("lottery_types")]), 0)
        self.assertIn("lottery_types", bundle["fixture_field_keys"])
        self.assertEqual(bundle["lottery_field_presence"]["lottery_types"], 27)

    def test_existing_success_is_not_requested_again(self):
        rows = [fixture(1), fixture(2)]
        day = collector.dt.datetime.now(collector.dt.timezone(collector.dt.timedelta(minutes=collector.TZ))).date().isoformat()
        path = self.out / f"odds_{day}.jsonl"
        path.write_text(json.dumps({"record_type": "match_odds", "http_status": 200, "match_id": 1}) + "\n", encoding="utf-8")
        calls = []
        def fake_get(url):
            if url.startswith("/matches?"):
                return 200, {"data": rows}, {}
            calls.append(url)
            return 200, {"data": {"matchId": 2}}, {}
        with patch.object(collector, "get", side_effect=fake_get):
            self.assertEqual(collector.main(), 0)
        self.assertEqual(len(calls), 1)
        self.assertIn("/matches/2/odds", calls[0])

    def test_http_429_stops_remaining_requests_and_preserves_error(self):
        rows = [fixture(i) for i in range(1, 5)]
        calls = []
        def fake_get(url):
            if url.startswith("/matches?"):
                return 200, {"data": rows}, {}
            calls.append(url)
            raise urllib.error.HTTPError(url, 429, "rate limited", {}, io.BytesIO(b"rate limited"))
        with patch.object(collector, "get", side_effect=fake_get):
            self.assertEqual(collector.main(), 0)
        self.assertEqual(len(calls), 1)
        day = collector.dt.datetime.now(collector.dt.timezone(collector.dt.timedelta(minutes=collector.TZ))).date().isoformat()
        lines = (self.out / f"odds_{day}.jsonl").read_text(encoding="utf-8").splitlines()
        rec = json.loads(lines[-1])
        self.assertEqual(rec["http_status"], 429)
        self.assertEqual(rec["record_type"], "match_odds_error")


if __name__ == "__main__":
    unittest.main()

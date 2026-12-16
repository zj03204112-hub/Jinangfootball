# Odds Radar V4 — Data Source Audit

Audit date: 2026-12-16
Target branch: feature/odds-radar-v4-independent
Scope: 10 target bookmakers × 5 markets. This is a source-capability audit, not proof that live collection has been deployed.

## Executive findings

- No public evidence has been found identifying the upstream odds feed used by the reference jc-daily-report site. Its public pages are static presentation artifacts; the upstream collector/provider remains unverified.
- Tipsme documents a free tier with 30 general API requests/day, plus 50 fixture-list requests/day. It documents pre-match 1X2, Asian handicap and totals odds, opening/latest quotes, per-bookmaker movement history, and up to 18 bookmaker IDs. The documented odds-history market codes are had, hdp and hilo. This is a limited validation source, not enough to promise high-frequency polling across all fixtures.
- Tipsme bookmaker IDs include Macau (2), Crown (3), Bet365 (4), William Hill (6), Interwetten (10), 188BET (12), and Pinnacle (17). Its public mapping masks some bookmaker display names. The list does not establish coverage for every target book (notably SBOBET, Easybet, 1xBet) in every match.
- Correction after inspecting the detailed Odds endpoint specification: Tipsme HKJC board explicitly includes full-time correct score (`correctScore`) and first-half correct score (`firstHalfCorrectScore`). This is one HKJC board (bookmakerId 1), not correct-score coverage across the 10 target bookmakers. No half-time/full-time combined market is documented.
- Football-Data.co.uk offers free historical CSVs with bookmaker odds and opening/closing snapshots, but its stated usage restriction is private individuals only and excludes commercial use and data-training products using automated bots/scrapers/AI. Do not use it as an automated ingestion/training source for this project without written permission. It is not an hourly live feed.
- Odds-API.io currently says it is not issuing new free API keys; live and pre-match odds require its paid Solo plan (£49/month), which includes two selected bookmakers. Not a free-source solution.

## Target coverage matrix

Status meanings:
- Documented: the provider explicitly documents this market/capability.
- Partial / unverified: some related endpoint exists, but exact market or bookmaker-by-match coverage is not established.
- Not documented: no support found in the public documentation reviewed; do not assume support.

| Target bookmaker | 1X2 | Asian handicap | Totals | Correct score | Half-time/full-time |
|---|---|---|---|---|---|
| Pinnacle | Documented via Tipsme ID 17 | Documented via Tipsme | Documented via Tipsme | Not documented for this bookmaker | Not documented |
| Bet365 | Documented via Tipsme ID 4 | Documented via Tipsme | Documented via Tipsme | Not documented for this bookmaker | Not documented |
| William Hill | Documented via Tipsme ID 6 | Documented via Tipsme | Documented via Tipsme | Not documented for this bookmaker | Not documented |
| SBOBET | Not verified | Not verified | Not verified | Not documented | Not documented |
| Macau | Documented via Tipsme ID 2 | Documented via Tipsme | Documented via Tipsme | Not documented for this bookmaker | Not documented |
| Crown | Documented via Tipsme ID 3 | Documented via Tipsme | Documented via Tipsme | Not documented for this bookmaker | Not documented |
| Easybet | Not verified | Not verified | Not verified | Not documented | Not documented |
| Interwetten | Documented via Tipsme ID 10 | Documented via Tipsme | Documented via Tipsme | Not documented for this bookmaker | Not documented |
| 188BET | Documented via Tipsme ID 12 | Documented via Tipsme | Documented via Tipsme | Not documented for this bookmaker | Not documented |
| 1xBet | Not verified | Not verified | Not verified | Not documented | Not documented |

Important: “Documented via Tipsme” means the API documents the market and bookmaker ID family, not that every match necessarily has a quote. The API docs explicitly allow empty lists and note that available data varies by match and market. Match-level coverage must be measured from real responses.

## Source-by-source assessment

### A. Tipsme API — conditional free validation source

Documented:
- Free plan: HKD 0; 30 requests/day; 30 requests/minute; plus 50 free fixture-list requests/day.
- Free odds endpoints include opening/latest 1X2, Asian handicap and totals quotes across up to 18 bookmakers.
- Movement history endpoint supports market codes: had (1X2), hdp (Asian handicap), hilo (totals).
- Odds history is timestamped; the documented recommended polling interval is not an update guarantee.
- HKJC endpoint exposes 18 markets (10 full-time and 8 first-half).
- Match/odds data is limited to current day, previous 29 Hong Kong calendar days and upcoming fixtures under standard plans; older history requires a separate arrangement.

Limitations:
- 30 daily general requests is far too small for hourly monitoring of many matches × bookmakers × markets.
- The 18-bookmaker mapping contains masked names in public documentation; verify exact identity and per-match availability from actual responses.
- Correct-score and half-time/full-time bookmaker markets are not established by the public odds-history market codes reviewed.
- Do not store API keys in the repository. Use GitHub Actions secrets only after the user creates and authorizes a key.

### B. Football-Data.co.uk — historical research only, permission gate

Documented:
- Free historical CSV files, multiple leagues and bookmakers.
- Opening-time and closing odds since 2019/20; historical 1X2, totals and Asian handicap fields are described.
- Updated at least twice weekly, not hourly.
- Provider's own usage statement limits use to private individuals and excludes commercial use and data-training products using automated bots/scrapers/AI.

Decision:
- Keep it out of automated Odds Radar ingestion and model-training pipelines unless explicit written permission is obtained.
- It may be inspected manually for private historical research subject to its terms.

### C. Odds-API.io — paid, not part of free-first implementation

Current public pricing page says new free API keys are not being issued. Live/pre-match odds begin on Solo at £49/month for two selected bookmakers. Do not integrate unless separately approved.

## Collection design decisions

1. Preserve bookmaker identity and market identity independently. Never merge all books into a single average record.
2. Store each observation with event ID, bookmaker ID/name, market code, handicap/total line, selection, decimal odds, source timestamp, fetch timestamp, and raw payload hash.
3. Store opening and latest as separate observations; do not label “latest” as “closing” unless the provider explicitly confirms final close.
4. Missing bookmaker/market data stays null/absent. No synthetic fill, interpolation, or cross-book substitution.
5. Correct-score and half-time/full-time remain disabled until a source is verified with real sample payloads and terms.
6. Do not enable hourly collection until source terms, API quota, match coverage, and key access have been tested.
7. Keep all work on this independent branch. Do not alter V5.1, historical prediction snapshots, or production workflows.

## Next validation gate

Before writing a live collector:
- Obtain/authorize a Tipsme key if the user chooses to test this source.
- Run a small, quota-bounded sample over several fixtures.
- Record actual bookmaker identity, five-market coverage, timestamp granularity, missingness, and response quotas.
- Decide whether Tipsme is only a fallback validation feed or a permitted primary feed.
- Find an independent lawful source for correct-score and half-time/full-time markets, or leave those markets uncollected.

## Public documentation checked

- Tipsme API overview: https://tipsme.ai/zh-CN/developers/docs
- Tipsme odds endpoints: https://tipsme.ai/zh-CN/developers/docs/odds
- Tipsme bookmaker mappings: https://tipsme.ai/en/developers/docs/mappings
- Tipsme pricing: https://tipsme.ai/zh-TW/developers/pricing
- Football-Data downloads: https://football-data.co.uk/downloadm.php
- Football-Data data/usage notes: https://football-data.co.uk/data
- Odds-API.io pricing: https://odds-api.io/pricing/free


## Detailed HKJC market finding (verified 2026-12-16)

The detailed Odds API reference lists 18 HKJC markets. It explicitly includes:
- Full-time 1X2, Asian handicap, goals over/under, and correct score.
- First-half 1X2, first-half Asian handicap, first-half goals over/under, and first-half correct score.

The HKJC endpoint returns the HKJC board with bookmakerId 1 for all rows. This is useful for validating the five-market data model for one source, but it must not be misrepresented as the 10 target bookmakers' correct-score feed. No half-time/full-time combined market was found in the documented 18-market list.

## Probe implementation

A read-only one-request probe was added at `tipsme_probe.py`. It:
- requires `TIPSME_API_KEY` from the environment;
- performs exactly one request per invocation (no polling loop);
- can request common bookmaker odds or selected HKJC markets;
- preserves the raw JSON response and quota headers in JSONL;
- does not retry-loop on rate limits and does not replace missing data.

No live request has been executed because no API key has been provided in this project session. The probe is code only, not evidence of live data coverage.

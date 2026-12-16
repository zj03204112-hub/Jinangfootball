# Tipsme real-response audit — 2026-12-16

## Evidence
- GitHub Actions workflow: `Odds Radar V4 Manual Tipsme Probe`
- Run ID: `49786392634` (completed successfully)
- Artifact ID: `16994456136` (raw JSONL + import bundle; retention is one day)
- Tipsme match ID: `117570`
- Endpoint result: HTTP 200
- Request fetched at: `2026-12-16T11:30:56.532884+00:00`
- API response `data.matchId`: `117570`

## Observed market coverage
The real response contains:
- `matchResult`: 22 rows
- `asianHandicap`: 22 rows
- `overUnder`: 22 rows

Each market has 20 bookmaker-labelled rows plus the provider's `最小值` and `最大值` aggregate rows. The aggregate rows should not be treated as individual bookmakers. The bookmaker display names are partly masked; do not infer the real bookmaker identity from masked labels or IDs without a provider-confirmed mapping.

The response did not contain `correctScore` or `firstHalfCorrectScore` arrays. This probe therefore confirms only 1X2, Asian handicap and totals for this fixture; it does not establish availability of correct-score or half/full-time markets.

## Timestamp integrity warning
- Record `fetched_at_utc`: `2026-12-16T11:30:56.532884+00:00`
- Provider `data.lastUpdatedUtc`: `2026-12-16T19:28:44.868386Z`
- Provider timestamp is **7h 57m 48.335502s later** than the actual fetch timestamp.

This is an impossible future timestamp for the response as observed. Do not use `lastUpdatedUtc` as the snapshot time or infer an intra-day movement from it. The dashboard normalizer must continue to use `fetched_at_utc` for `updated_at`, and retain `lastUpdatedUtc` only as the separate `provider_updated_at` diagnostic field. Any future-time provider timestamp should be flagged for audit, not silently trusted.

## Quota headers observed
- `X-RateLimit-Limit: 30`
- `X-RateLimit-Remaining: 29`
- `X-Quota-Limit: 30`
- `X-Quota-Remaining: 24`

These are headers from this single response only; do not extrapolate a different quota policy from one sample.

## Consequences for the collector/dashboard
1. Keep raw responses and fetch timestamps unchanged.
2. Exclude `最小值` and `最大值` aggregate rows from company-level counts and movement signals.
3. Keep masked bookmaker labels as raw labels; do not map them to the ten target firms without authoritative evidence.
4. Keep correct-score and half/full-time as unavailable until a successful response demonstrates the relevant market arrays.
5. Use fetch time for all snapshot sequencing; preserve provider time separately and flag future timestamps.

This audit note records a real API response. It is not a backtest, does not validate bookmaker identity mapping, and does not establish market coverage for all fixtures.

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


## Follow-up verification — 2026-12-16

### Official bookmaker mapping documentation
Tipsme's official bookmaker mapping page states that odds-history IDs correspond to `bookmakerId` in odds responses, IDs are locale-independent, and masked display names are for display only. It lists IDs 1–18 and reserves 98/99 for Min/Max aggregates. The official odds reference likewise says to use `bookmakerId`, and that English bookmaker names are partially masked.

This confirms the ID field is the stable join key, but it does **not** reveal the real-world identities behind masked names. Therefore this project still must not map the observed IDs to Pinnacle, Bet365, William Hill, SBOBET, Macau, Crown, 易胜博, Interwetten, 188BET or 1xBet without an unmasked authoritative mapping. Preserve raw IDs and labels. The observed 20 bookmaker-labelled rows should not be assumed to equal the official mapping list; verify any discrepancy against a fresh response and the endpoint mapping list.

Official references:
- https://tipsme.hk/zh-HK/developers/docs/mappings
- https://tipsme.hk/developers/docs/odds

### Dashboard timestamp guard
Commit `48d8824633e4947f46aacd7441a89b5f740a7f10` added a timestamp diagnostic to the experiment dashboard:
- `updated_at` remains based on `fetched_at_utc`, preserving actual collection order.
- `provider_updated_at` remains separately retained.
- `provider_time_anomaly` is true when provider time is more than 300 seconds later than fetch time.
- `provider_time_delta_seconds` records the signed difference.
- The market quote tables display a warning badge for flagged rows.
- Follow-up commit `c7b6cba9f30b542d0482510877d13f0c48f7e072` corrected the badge renderer.

The change is committed only to `feature/odds-radar-v4-independent`; it does not touch production V5.1 or historical prediction snapshots. Static source inspection confirms the diagnostic is attached to normalized snapshots and the three quote-table renderers call the warning formatter. A browser end-to-end test and automated regression execution are still outstanding.

### Daily workflow status
The workflow definition exists and is enabled on `main` (workflow ID 456505540). A recent-run query did not find a matching run among the returned latest 100 runs; no successful scheduled collector execution is verified yet. The separate manual Tipsme probe run 49786392634 succeeded, but that is not the daily collector workflow.

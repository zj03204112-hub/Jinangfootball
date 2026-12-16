# Tipsme bookmaker identity mapping audit — 2026-12-16

## Official-source findings

Checked the official Tipsme developer mapping page:
- https://tipsme.hk/developers/docs/mappings
- https://tipsme.hk/developers/docs/odds

The official mapping page lists public bookmaker IDs 1–18 and aggregate IDs 98/99. It intentionally masks most display names (examples include 香港馬*, 澳*, Crow*, 36*, Interwet*, 平*, BWi*). The odds documentation states that `bookmakerId` corresponds to `/odds/bookmakers`, remains stable across locales, and that rows which cannot be reliably mapped may omit the ID. IDs 98 and 99 are Min/Max aggregates, not bookmakers.

## What can and cannot be concluded

- The numeric IDs are official public Tipsme IDs and should be retained as stable source identifiers.
- The official page does **not** disclose enough unmasked identity information to map every ID to the user's ten target firms.
- A masked label such as `BWi*`, `澳*`, `Crow*`, or `平*` is not sufficient evidence to assign Bet365, Macau, Crown, Pinnacle, or any other full brand identity.
- The official table's visible labels and the previously observed probe's labels are not a reliable basis for guessing hidden names.
- Keep `bookmakerId`, `bookmakerDisplayName`, and raw `bookmaker` values unchanged. Add a canonical target-company mapping only when Tipsme publishes an unmasked authoritative name or confirms it directly.
- Exclude IDs 98 and 99 (and labels Min/Max / 最小值/最大值) from bookmaker counts, consensus, and company-level movement analysis.

## Next verification step

Use the official `GET /v1/football/odds/bookmakers` endpoint (documented as `/odds/bookmakers`) with the authorized API key, then compare its response with the IDs in each odds row. This verifies the canonical provider list, but if its names remain masked it still does not establish the real-world brand behind each masked label. Request written clarification from Tipsme support for the ten target-company identities before creating those mappings.

## Dashboard timestamp safeguard

The dashboard now continues to sequence snapshots using `fetched_at_utc`. It separately stores `provider_updated_at`, `provider_time_delta_seconds`, and `provider_time_anomaly`. A provider timestamp more than 300 seconds later than the fetch time is flagged; it never replaces the fetch timestamp used for ordering or movement detection.

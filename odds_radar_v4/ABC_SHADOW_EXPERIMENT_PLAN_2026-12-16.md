# Odds Radar V4 — A/B/C Shadow Experiment Plan

Date: 2026-12-16  
Branch: `feature/odds-radar-v4-independent`

## Scope and safety
- This is an isolated shadow experiment.
- Production V5.1 and historical prediction snapshots remain unchanged.
- No scheduled polling or additional Tipsme API calls are enabled by this change.
- Raw bookmaker names and IDs are retained; masked names are not guessed or mapped without evidence.

## A — Single-bookmaker movement
For the same match, bookmaker identity, market and selection, compare consecutive snapshots with strictly increasing `updated_at` timestamps. Emit a movement only when the absolute relative change meets the UI threshold (2%, 3%, or 5%). Asian-handicap line changes are tracked separately from water changes.

## B — Same-market bookmaker consensus
Within a rolling 10-minute window, deduplicate by bookmaker ID (fallback: normalized raw name). Require at least two distinct bookmakers. A direction is called consensus only when at least two-thirds of the participating bookmakers move in that direction; otherwise label it direction disagreement. This is a price-movement observation, not a betting recommendation.

## C — Cross-market concurrence
Within a rolling 10-minute window for the same match, detect movement records spanning at least two market types (1X2, Asian handicap, totals). Emit a `cross_market_concurrence` observation. It deliberately does not claim that rises/falls across different market types mean the same outcome direction.

## Synthetic acceptance cases
1. One bookmaker moves +3.2% between two valid timestamps at a 3% threshold: A emits one upward movement.
2. One bookmaker moves +2.9% at a 3% threshold: A emits no movement.
3. Two of three distinct bookmakers move down in the same market/selection within 10 minutes: B marks a two-thirds downward consensus.
4. One bookmaker has two snapshots only: B does not claim consensus.
5. Two market types for the same match move within 10 minutes: C emits a cross-market observation, with no directional betting interpretation.
6. Same market movements split across more than 10 minutes: no shared B/C window signal.
7. Invalid timestamps, non-positive prices, duplicate same-bookmaker snapshots, and unchanged prices do not create movement events.

## Current real sample baseline
Tipsme match ID `117570` (Richards Bay FC vs Orlando Pirates): two independent captures 3m38s apart; 104 imported snapshots; 52 bookmaker/market groups paired; no observed price changes above the 3% threshold. This is a valid no-movement sample, not evidence that movement detection has passed positive-case validation.

## Remaining validation
- Run the synthetic acceptance cases against the browser implementation and record pass/fail.
- Obtain a naturally changing real-market sample before enabling any recurring collection.
- Confirm provider bookmaker-ID mapping before assigning named bookmaker identities.

# Prediction set: Jupiter Predict, 2026-11

`evals/prediction-set.json` holds 1430 replay cases, one per resolved Jupiter Predict
market, each decided 24 hours before it resolved. This note records where the cases came
from, what the window really covers, what was dropped and why, and what the survivors
cannot tell you. The frozen `evals/dataset.json` and `evals/report.json` are untouched.

## Source

Markets, prices and resolutions come from Jupiter Predict's public API (`/events` and the
per-market Polymarket CLOB price history it returns a token for). Spot prices in the
decision facts come from the CoinGecko API. Data by Coingecko API.

Built with:

```
python -m evals.build --cache <cache> \
  --categories crypto,sports,esports,politics,culture,economics,tech \
  --predictions-only --out evals/prediction-set.json
```

The cache is keyed by the full request URL, so a rebuild over a warm cache is a re-read,
not a re-crawl. `resolveAt` from the payload is the resolution instant; `closeTime` is
never used for it. A case's decision instant is `resolveAt - 24h`, and every decision
fact in the snapshot is read at or before that instant (`snapshot.seen_at <= decided_at`).

## Window

Candidates: resolved markets with `resolveAt` in `[2026-09-01, 2026-11-30T23:59:59Z]`.
Cases: decided from `2026-11-05T13:44:02Z` to `2026-11-29T21:07:10Z`, i.e. resolutions
from 6 to 30 November 2026. September and October contribute no cases at all, because
none of their markets carry a usable Polymarket price series (see below).

## Funnel

| stage | count |
| --- | --- |
| closed markets with a CLOB token and a `resolveAt`, 7 categories, 136 pages | 4184 |
| resolved inside the 90-day window (Sep 190, Oct 348, Nov 2017) | 2555 |
| dropped: opened after the decision cutoff | 9 |
| dropped: no usable price at the decision instant | 1116 |
| dropped: no CLOB token | 0 |
| dropped: price outside (0, 1) | 0 |
| cases built | 1430 |

The 1116 are the whole reason the set is November-only. Broken down:

- 1022 markets answer `{"history": []}` for their token: Polymarket's series is empty, so
  there is no price at all, let alone one 24h before resolution. These are mostly the
  September and October markets and thin Jupiter-native tokens.
- 82 markets have a series but no print within an hour of the decision instant, so the
  engine would be pricing off a stale quote.
- 12 markets have a series and a print, but fewer than 8 points in the 7 days before the
  decision, which is the minimum the case needs to describe its own recent price action.

Cases by event category: sports 730, culture 373, politics 171, esports 72, tech 42,
crypto 35, economics 7. Sports is a floor, not a total: the crawl stops at the 64-page cap
that category's listing allows, so more closed sports markets exist than were counted.
`other` is not a category (the API answers 400); these seven are the reachable universe.

## Audit

- Every case replayed through `evals.replay`: 1430 audited, 0 violations.
- Lookahead sweep over every case cutoff: 1432 cutoffs, 0 leaks (`leak_passed` true).
- Set-level consolidate over the settled store: 1430 considered, 1 candidate condition
  tried, 0 proposed. The candidate was refused by the `interval` floor and also failed
  Benjamini-Hochberg (`refused_any`: `fdr` 1, `interval` 1). One screen over 1430 cases
  is a single primary refusal, not a per-floor survey of a wide rule space.

## Survivor frame

These 1430 are the markets that resolved in November 2026 **and** were priced on
Polymarket's CLOB history. That is not a random sample of Jupiter Predict:

- The set is one month wide, not three. September and October markets failed the price
  check en masse (1022 empty series), so any claim from this set is a claim about
  November 2026.
- Illiquid markets are missing by construction: a market with no trades has no series and
  is dropped rather than replayed at a made-up price.
- Categories are weighted by price-series depth, not by how many markets the source lists:
  sports and culture dominate, economics contributes 7 cases.
- Resolution odds are skewed: the case's implied probability is the market's own price at
  the decision instant, so the set inherits that price distribution.

An honest headline for this set is "1430 resolved markets, all November 2026, all with a
live Polymarket price 24h before resolution", not "the whole of Jupiter Predict".

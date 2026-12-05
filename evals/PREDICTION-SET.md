# Prediction set: Jupiter Predict, 2026-09 to 2026-11

`evals/prediction-set.json` holds 2363 replay cases, one per resolved Jupiter Predict
market, each decided 24 hours before it resolved. This note records the two sources behind
a case, the window, every drop and why, and what the survivors cannot tell you. The frozen
`evals/dataset.json` and `evals/report.json` are untouched.

## Sources

Two hosts, and a case names both by public url and fetch timestamp:

- **Markets, rules, resolutions**: `https://api.jup.ag/prediction/v1/events?status=resolved&category={category}&limit=50&start=..&end=..`.
  This is Jupiter Predict's own API, the host `prior/adapters/jupiter_predict.py` reads.
  It supplies the market id, title, rules, `openTime`, `closeTime`, `resolveAt`, `result`,
  and the Polymarket CLOB token ids the market trades under.
- **Prices**: `https://clob.polymarket.com/prices-history?market={token}&startTs={lo}&endTs={hi}&fidelity=60`.
  Jupiter Predict serves no traded price series for these tokens. Every market it lists
  carries `provider: "polymarket"` (114986 of 114986 markets in the crawl), so the series
  comes from Polymarket's CLOB endpoint for the token Jupiter names. The window ends at
  the decision instant: `interval=max` there answers a trailing thirty days rather than
  the market's life, which silently empties every series older than a month.

Spot prices in the decision facts come from the CoinGecko API. Data by Coingecko API.

Built with one command against a cache keyed by the full request url, so a rebuild is a
re-read rather than a re-crawl:

```
python -m evals.build --cache <cache> \
  --categories crypto,sports,esports,politics,culture,economics,tech \
  --predictions-only --out evals/prediction-set.json
```

## Window

Candidates: resolved markets whose `resolveAt` falls in `[2026-09-01, 2026-11-30T23:59:59Z]`.
A case's decision instant is `resolveAt - 24h` (never `closeTime`), and every decision fact
in the snapshot is read at or before that instant (`snapshot.seen_at <= decided_at`).
Cases run from a decision at 2026-08-31T03:40:02Z to one at 2026-11-29T21:07:10Z, i.e.
resolutions from 1 September to 30 November.

## Funnel

| stage | count |
| --- | --- |
| events read, 7 categories, 160 pages | 7817 |
| closed markets carrying a CLOB token and a `resolveAt` | 4377 |
| resolved inside the window (Sep 192, Oct 375, Nov 2185) | 2752 |
| dropped: opened after the decision cutoff | 9 |
| dropped: no usable price at the decision instant | 380 |
| dropped: no CLOB token | 0 |
| dropped: price outside (0, 1) | 0 |
| **cases built** | **2363** |

The 380 in three parts: 166 markets return no print at all in the week ending at the
decision instant (nothing traded, mostly markets listed late in the month), 212 have a
series but no print within an hour of the decision instant (median gap from last print to
the decision: 37 hours), and 2 have a print but fewer than 8 points in that week.

Cases by event category: sports 1089, politics 425, culture 416, crypto 170, tech 128,
esports 73, economics 62. By resolution month: Sep 190, Oct 348, Nov 1825.

`other` is not a category (the API answers 400); these seven are the reachable universe.
Sports is the largest category and was crawled to exhaustion: the listing ends before
`start=5000`, which is 160 pages across all seven categories, so no category is truncated.

## Audit

- Every case replayed through `evals.replay`: 2363 audited, 0 violations.
- Lookahead sweep over every case cutoff: 2365 cutoffs, 0 leaks (`leak_passed` true).
- Set-level `consolidate` over the settled store: 2363 considered, 1 candidate condition
  tried, 0 proposed. The candidate was refused by the `interval` floor and also failed
  Benjamini-Hochberg (`refused_any`: `fdr` 1, `interval` 1). One screen over 2363 cases is
  a single primary refusal, not a per-floor survey of a wide rule space.

## Survivor frame

These 2363 are the resolved markets that had a live traded price within an hour of their
24h-before-resolution decision instant. That is not the whole of Jupiter Predict:

- **Illiquid markets are absent by construction.** A market with no print near the decision
  instant is dropped (380 of them) rather than replayed at a price nobody traded.
- **Categories are weighted by price-series depth**, not by how many markets the source
  lists: sports is 46% of the set, economics contributes 62 cases.
- **The odds are the market's own price.** Each case's implied probability is the price at
  the decision instant, so the set inherits that price distribution rather than sampling
  outcomes evenly.
- **The window is bounded by the crawl date.** November is the densest month because the
  board is fresh; September and October are thinner but present.

An honest headline is "2363 resolved markets over three months, each priced within an hour
of a decision instant 24 hours before resolution", not "all of Jupiter Predict".

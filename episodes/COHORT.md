# Cohort

Weekly Solana pools, first pool 2025-01-01 through 2025-10-01. 38 sampled. Nothing was padded.

Written: 18 rugs. Loss: 0. Survivor: 0.

A rug here is a `withdraw` instruction on the pool's owner program, with this pool in the accounts, inside 30 days of the CoinGecko `pool_created_at`. The discriminator is sha256("global:withdraw")[:8], computed locally. Data by Coingecko API.

No removal event was not treated as a survivor. Pools 1-18 had no withdraw in the transactions fetched, and most of those scans were capped or incomplete, so they stay unknown.

Repeat-deployer rugs: not scanned. That stratum is not filled and is not claimed empty.
Losses: not labeled. A quiet price is not a loss.
Survivors that clear locked LP and top-10 under 40%: 0. Holder concentration and historical liquidity were not used.

All 18 withdraws were already on chain before the 48-hour decision. `lp_removed` is in each snapshot with `as_of` at that withdraw. The checklist declines on it. These are labeled rugs, not a demo delta. A token the checklist accepts is still missing. No notebook skill was added.

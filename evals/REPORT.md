# Prior replay set, 542 cases, Sep to Nov 2026: one dated render

Read at 2026-12-04T23:33:45.739841Z on commit `2f604c1` from the store the frozen set rebuilds to, fingerprint `9b2cc974b05d70b385d4b62ce8aa990af2077f90c0b191232f6f2df806845398`, eval seed 0. The frozen set was built at 2026-12-04T10:21:01.788270Z. Every number below comes from this one run; a second run of the same set at the same instant writes the same file.

| | Cases | Settled |
|---|---|---|
| Whole set | 542 | 542 |

Prior replay set, 542 cases, Sep to Nov 2026. 542 of them settled, one render at 2026-12-04T23:33:45.739841Z on commit `2f604c1`, store fingerprint `9b2cc974b05d70b3`.

| Agent | Arm | Cases | Skips | Mean excess when proceed (%) | Rules active | Rule versions |
|---|---|---|---|---|---|---|
| `ag_replay_prediction` | `no_memory` | 36 | 0 | 33.2021 | 0 | 0 |
| `ag_replay_prediction` | `raw_notes` | 36 | 0 | 33.2021 | 0 | 0 |
| `ag_replay_prediction` | `rules_no_checkback` | 36 | 0 | 33.2021 | 0 | 0 |
| `ag_replay_prediction` | `prior` | 36 | 0 | 33.2021 | 0 | 0 |
| `ag_replay_prediction` | `shuffled` | 36 | 0 | 33.2021 | 0 | 0 |
| `ag_replay_spot` | `no_memory` | 506 | 0 | 0.0788971 | 0 | 0 |
| `ag_replay_spot` | `raw_notes` | 506 | 78 | -0.0161965 | 3 | 5 |
| `ag_replay_spot` | `rules_no_checkback` | 506 | 0 | 0.0788971 | 0 | 0 |
| `ag_replay_spot` | `prior` | 506 | 467 | -0.882292 | 4 | 34 |
| `ag_replay_spot` | `shuffled` | 506 | 78 | -0.0161965 | 3 | 5 |

`prior - no_memory` per set, in % per case, the same read the harness makes of a whole walk: the memory arm's settled excess against the same policy with no memory, where a refused case is a position never taken and so earns zero. Intervals are 1000 block bootstrap resamples by decision day at 95%.

| Agent | Set | Cases | Refusals | `prior - no_memory` (%) | 95% CI |
|---|---|---|---|---|---|
| `ag_replay_prediction` | whole set | 36 | 0 | 0 | [0, 0] |
| `ag_replay_prediction` | tuning weeks | 29 | 0 | 0 | [0, 0] |
| `ag_replay_prediction` | held-out weeks | 7 | 0 | 0 | [0, 0] |
| `ag_replay_spot` | whole set | 506 | 467 | -0.1469 | [-0.817781, 0.534473] |
| `ag_replay_spot` | tuning weeks | 405 | 366 | -0.196744 | [-1.34244, 0.724148] |
| `ag_replay_spot` | held-out weeks | 101 | 101 | 0.0529706 | [-0.738779, 2.3299] |

The cut is the walk's own: the last 20% of each set by decision time, so no other week range was tried and none was chosen to move a sign.

The arms disagree on 467 decisions; `evals/report.json` lists each case id with its real outcome and excess beside it, and the three example changes with the rule id and the evidence ids that fired.

Every case names 1048 decision-time sources and 542 outcome sources by public url and timestamp in `evals/dataset.json`. Data by Coingecko API.

Replay audit over the full set: 542 cases, 0 lookahead violations, passed true. Leak sweep: 544 cutoffs, 0 violations, passed true.

`ag_replay_prediction`: over the held-out weeks, 7 cases from 2026-11-21T10:56:16.099000Z to 2026-11-29T17:04:59.812000Z with 0 of them refused, `prior` reads 0 points per case against `no_memory`, interval [0, 0], so the interval spans zero and this window does not separate the two arms. In the tuning weeks the same read is 0, interval [0, 0], so the interval spans zero and this window does not separate the two arms. The whole set reads 0, interval [0, 0], with 0 of 36 cases refused.

`ag_replay_spot`: over the held-out weeks, 101 cases from 2026-11-16T00:00:00Z to 2026-11-30T00:00:00Z with 101 of them refused, `prior` reads 0.0529706 points per case against `no_memory`, interval [-0.738779, 2.3299], so the interval spans zero and this window does not separate the two arms. In the tuning weeks the same read is -0.196744, interval [-1.34244, 0.724148], so the interval spans zero and this window does not separate the two arms. The whole set reads -0.1469, interval [-0.817781, 0.534473], with 467 of 506 cases refused.

`ag_replay_prediction`: `prior` refused nothing on this set, 0 skips over 36 cases, so there is no refuser to split. The gate priced no condition for it on this set: 0 candidates, 0 refused. At the one-case evidence floor `raw_notes` priced 5 and refused 5 (fdr 4, interval 5, no_holdout 5, undoing 2). Across 36 consolidations its gate priced 0 conditions, refused 0, and the consolidator proposed 0 rule versions. It registers one candidate per numeric fact the losers share, deduped by the set of cases it fires on, and passes over a condition that already answers every case considered, so a book derived only from losses registers no candidate and the family is empty at any size.

`ag_replay_spot`: `prior` skipped 467 of 506 cases, and 41 neighbour evidence with no rule named and 426 of them a memory rule refusing on its evidence. In the tuning weeks a rule refused 325 cases: 178 of those went on to lose and 147 went on to run, so the refusal was right on 178 and wrong on 147; in the held-out weeks it refused every one of the 101 cases and 50 of them ran. The 101 cases it refused in the held-out weeks returned a mean -0.0529706% per case, which is what refusing them gave up. `rule_R-history_points_7d-ge-143` names a level: a threshold struck at a level of a series that trends upward ends up measuring the calendar, and here it covers the whole held-out window. By name: `rule:R-history_points_7d-ge-143` refused 423, `neighbour:loss` refused 41, `rule:R-sol_price_usd-ge-106.49` refused 2; every refused case is listed in `evals/report.json` under `refused_cases` with its refuser, the ids that layer cited and the return the case then made. Across 506 consolidations its gate priced 4 conditions, refused 0, and the consolidator proposed 1331 rule versions.

`ag_replay_prediction`: the five arms take the same decision on all 36 cases and `prior` holds no rule at the end of the walk, so there is no lift to show here. The gate priced no condition for it on this set: 0 candidates, 0 refused. At the one-case evidence floor `raw_notes` priced 5 and refused 5 (fdr 4, interval 5, no_holdout 5, undoing 2). That is why this arm is empty: the search is priced per condition, and 36 cases do not buy one that clears the gate.
`ag_replay_spot`: `prior` is -0.1469 points per case against `no_memory`, interval [-0.817781, 0.534473], so the interval spans zero and this set does not separate the two arms. It holds 4 conditions in 34 versions against `no_memory`'s none, and the arms disagree on 467 of 506 decisions. The gate priced 4 conditions for it and refused 0. In plain words: on this set the memory shows no lift over the same policy without it, so there is nothing here to tune and nothing to claim. The gate, the thresholds and the stats stay as they are until a render separates the two arms.

## `ag_replay_prediction`

Train 29 cases decided 2026-11-05T00:09:48.394000Z through 2026-11-21T06:13:14.327000Z. Test 7 cases decided 2026-11-21T10:56:16.099000Z through 2026-11-29T17:04:59.812000Z: the last 20% of the set by decision time, which is how the walk holds out.

| Arm | Cases | Skips | Mean excess when proceed (%) | Rules active | Rule versions | Conditions priced | Refused |
|---|---|---|---|---|---|---|---|
| `no_memory` | 36 | 0 | 33.2021 | 0 | 0 | 0 | 0 |
| `raw_notes` | 36 | 0 | 33.2021 | 0 | 0 | 5 | 5 |
| `rules_no_checkback` | 36 | 0 | 33.2021 | 0 | 0 | 0 | 0 |
| `prior` | 36 | 0 | 33.2021 | 0 | 0 | 0 | 0 |
| `shuffled` | 36 | 0 | 33.2021 | 0 | 0 | 0 | 0 |

Paired `prior - no_memory`: 0 per case, interval [0, 0], paired mean weighted excess, % per case both arms took, pairs either arm could not price dropped, 0 pairs dropped.

`ag_replay_prediction`: the five arms take the same decision on all 36 cases and `prior` holds no rule at the end of the walk, so there is no lift to show here. The gate priced no condition for it on this set: 0 candidates, 0 refused. At the one-case evidence floor `raw_notes` priced 5 and refused 5 (fdr 4, interval 5, no_holdout 5, undoing 2). That is why this arm is empty: the search is priced per condition, and 36 cases do not buy one that clears the gate.

### With and without, per set

| Set | Cases | From | To | Refusals | `prior - no_memory` (%) | 95% CI |
|---|---|---|---|---|---|---|
| whole set | 36 | 2026-11-05T00:09:48.394000Z | 2026-11-29T17:04:59.812000Z | 0 | 0 | [0, 0] |
| tuning weeks | 29 | 2026-11-05T00:09:48.394000Z | 2026-11-21T06:13:14.327000Z | 0 | 0 | [0, 0] |
| held-out weeks | 7 | 2026-11-21T10:56:16.099000Z | 2026-11-29T17:04:59.812000Z | 0 | 0 | [0, 0] |

### What refused each skip

`prior`'s 0 skips, split by what refused them and by the walk's own cut (29 train cases, 7 test cases).

| Side | Refuser | Cases | Loss avoided | Runner missed | Flat | Unpriced | Rule ids |
|---|---|---|---|---|---|---|---|
| - | - | 0 | 0 | 0 | 0 | 0 | - |

Every arm's own split, by refuser: `no_memory` none; `raw_notes` none; `rules_no_checkback` none; `prior` none; `shuffled` none.

### Who refused, by name

No case was refused on this set, so no refusal carries a name.

### The three cases the memory changed

No case in this set changed the call: no rule was in force on any decision here, so the three examples this report asks for do not exist for `ag_replay_prediction`. The refusals below are what the search produced instead.

### What the gate refused

- `raw_notes`: priced 5, refused 5 (fdr 4, interval 5, no_holdout 5, undoing 2).

## `ag_replay_spot`

Train 405 cases decided 2026-09-07T00:00:00Z through 2026-11-16T00:00:00Z. Test 101 cases decided 2026-11-16T00:00:00Z through 2026-11-30T00:00:00Z: the last 20% of the set by decision time, which is how the walk holds out. The cut falls between two cases decided at the same instant, 2026-11-16T00:00:00Z.

| Arm | Cases | Skips | Mean excess when proceed (%) | Rules active | Rule versions | Conditions priced | Refused |
|---|---|---|---|---|---|---|---|
| `no_memory` | 506 | 0 | 0.0788971 | 0 | 0 | 0 | 0 |
| `raw_notes` | 506 | 78 | -0.0161965 | 3 | 5 | 4 | 1 |
| `rules_no_checkback` | 506 | 0 | 0.0788971 | 0 | 0 | 0 | 0 |
| `prior` | 506 | 467 | -0.882292 | 4 | 34 | 4 | 0 |
| `shuffled` | 506 | 78 | -0.0161965 | 3 | 5 | 4 | 1 |

Paired `prior - no_memory`: -0.1469 per case, interval [-0.817781, 0.534473], paired mean weighted excess, % per case both arms took, pairs either arm could not price dropped, 0 pairs dropped.

`ag_replay_spot`: `prior` is -0.1469 points per case against `no_memory`, interval [-0.817781, 0.534473], so the interval spans zero and this set does not separate the two arms. It holds 4 conditions in 34 versions against `no_memory`'s none, and the arms disagree on 467 of 506 decisions. The gate priced 4 conditions for it and refused 0. In plain words: on this set the memory shows no lift over the same policy without it, so there is nothing here to tune and nothing to claim. The gate, the thresholds and the stats stay as they are until a render separates the two arms.

### With and without, per set

| Set | Cases | From | To | Refusals | `prior - no_memory` (%) | 95% CI |
|---|---|---|---|---|---|---|
| whole set | 506 | 2026-09-07T00:00:00Z | 2026-11-30T00:00:00Z | 467 | -0.1469 | [-0.817781, 0.534473] |
| tuning weeks | 405 | 2026-09-07T00:00:00Z | 2026-11-16T00:00:00Z | 366 | -0.196744 | [-1.34244, 0.724148] |
| held-out weeks | 101 | 2026-11-16T00:00:00Z | 2026-11-30T00:00:00Z | 101 | 0.0529706 | [-0.738779, 2.3299] |

### What refused each skip

`prior`'s 467 skips, split by what refused them and by the walk's own cut (405 train cases, 101 test cases).

| Side | Refuser | Cases | Loss avoided | Runner missed | Flat | Unpriced | Rule ids |
|---|---|---|---|---|---|---|---|
| train | neighbours | 41 | 25 | 16 | 0 | 0 | - |
| train | rule | 325 | 178 | 147 | 0 | 0 | `rule_R-history_points_7d-ge-143`, `rule_R-sol_price_usd-ge-106.49` |
| test | rule | 101 | 51 | 50 | 0 | 0 | `rule_R-history_points_7d-ge-143`, `rule_R-market_cap_usd-ge-1.70874e_06` |

In the tuning weeks a rule refused 325 cases: 178 of those went on to lose and 147 went on to run, so the refusal was right on 178 and wrong on 147; in the held-out weeks it refused every one of the 101 cases and 50 of them ran. The 101 cases it refused in the held-out weeks returned a mean -0.0529706% per case, which is what refusing them gave up. `rule_R-history_points_7d-ge-143` names a level: a threshold struck at a level of a series that trends upward ends up measuring the calendar, and here it covers the whole held-out window.

Every arm's own split, by refuser: `no_memory` none; `raw_notes` rule 78; `rules_no_checkback` none; `prior` neighbours 41, rule 426; `shuffled` rule 78.

### Who refused, by name

| Refuser | Cases | Held out | Loss avoided | Runner missed | Example case | Cited evidence |
|---|---|---|---|---|---|---|
| `rule:R-history_points_7d-ge-143` | 423 | 100 | 226 | 197 | `case_replay_spot_anonymous_cat_20260921` | `rv_R-history_points_7d-ge-143_20260921T000000000000`, `case_replay_spot_act_i_the_ai_prophecy_20260907`, `case_replay_spot_baby_doge_coin_20260907` |
| `neighbour:loss` | 41 | 0 | 25 | 16 | `case_replay_spot_act_i_the_ai_prophecy_20260914` | `case_replay_spot_anonymous_cat_20260907`, `case_replay_spot_baby_doge_coin_20260907`, `case_replay_spot_bertram_the_pomeranian_20260907` |
| `rule:R-sol_price_usd-ge-106.49` | 2 | 0 | 2 | 0 | `case_replay_spot_big_dog_fink_20260921` | `rv_R-sol_price_usd-ge-106.49_20260921T000000000000`, `case_replay_spot_act_i_the_ai_prophecy_20260907`, `case_replay_spot_baby_doge_coin_20260907` |
| `rule:R-market_cap_usd-ge-1.70874e_06` | 1 | 1 | 1 | 0 | `case_replay_spot_big_dog_fink_20261123` | `rv_R-market_cap_usd-ge-1.70874e_06_20261123T000000000000`, `case_replay_spot_act_i_the_ai_prophecy_20260907`, `case_replay_spot_baby_doge_coin_20260907` |

Each row is read from the run itself. The refuser is the layer whose evidence first turns the call into a skip, in the same `<kind>:<name>` vocabulary the runner writes into a live store's attribution: the rule handle and the version id plus the case ids it was derived from, or the similar cases whose losses refused it. `evals/report.json` lists every refused case this way under `refused_cases`, with the return each case went on to make beside it, and its `screen_margins` field is empty on this set because the fixed checklist refused no case here.

### The three cases the memory changed

| Case | Decided | Outcome | Excess (%) | Changed by | Rule id | Handle | Evidence ids |
|---|---|---|---|---|---|---|---|
| `case_replay_spot_anonymous_cat_20260921` | 2026-09-21T00:00:00Z | loss avoided | -16.1984 | rule | `rule_R-history_points_7d-ge-143` | `R-history_points_7d-ge-143` | `case_replay_spot_act_i_the_ai_prophecy_20260907`, `case_replay_spot_baby_doge_coin_20260907`, `case_replay_spot_bertram_the_pomeranian_20260907`, `case_replay_spot_big_dog_fink_20260907`, `case_replay_spot_bonk_20260907`, `case_replay_spot_cat_in_a_dogs_world_20260907` ... |
| `case_replay_spot_big_dog_fink_20260921` | 2026-09-21T00:00:00Z | loss avoided | -0.0852799 | rule | `rule_R-sol_price_usd-ge-106.49` | `R-sol_price_usd-ge-106.49` | `case_replay_spot_act_i_the_ai_prophecy_20260907`, `case_replay_spot_baby_doge_coin_20260907`, `case_replay_spot_bertram_the_pomeranian_20260907`, `case_replay_spot_big_dog_fink_20260907`, `case_replay_spot_bonk_20260907`, `case_replay_spot_cat_in_a_dogs_world_20260907` ... |
| `case_replay_spot_bertram_the_pomeranian_20260921` | 2026-09-21T00:00:00Z | runner missed | 8.27781 | rule | `rule_R-history_points_7d-ge-143` | `R-history_points_7d-ge-143` | `case_replay_spot_act_i_the_ai_prophecy_20260907`, `case_replay_spot_baby_doge_coin_20260907`, `case_replay_spot_bertram_the_pomeranian_20260907`, `case_replay_spot_big_dog_fink_20260907`, `case_replay_spot_bonk_20260907`, `case_replay_spot_cat_in_a_dogs_world_20260907` ... |

Picked by decision date, not by size: the first two that named a rule and avoided a loss, then the first that named a rule and missed a runner. `outcome` reads the case's own excess against the decision it took.

### What the gate refused

- `raw_notes`: priced 4, refused 1 (fdr 1, interval 1).
- `prior`: priced 4, refused 0 (no reason recorded).
- `shuffled`: priced 4, refused 1 (fdr 1, interval 1).

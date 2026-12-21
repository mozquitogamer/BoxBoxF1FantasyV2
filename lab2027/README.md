# BoxBox 2027 championship lab

[Phase 12 setup and results](PHASE12.md) covers the offline 23-round replay.
From the repository root run `python -B lab2027/run_season.py` after installing
`lab2027/requirements-lab.txt`. Add `--all` for all 28 historical paths.
The sections below describe earlier research. Partial starts are retired.

# BoxBox 2027 research branch

**Start with [the manual](GUIDE.md)** for the current replay, field definitions, a hand calculation and the run commands. See [the research log](LOG.md) for decisions and unresolved failures. The original experiments below remain the benchmark. The new replay lives in [results](results), including [round diagnostics](results/rounds.csv), [asset audit](results/asset_replay.csv), [forecast rankings](results/accuracy.csv) and [manager scores](results/seasons.csv). Rebuild the large files locally with the guide.

## Product scope and release decisions

The first two milestones now have runnable code. The shared-draw research replay replaces the approximate team correction for testing. Replaying telemetry ingestion and benchmarking the full live pipeline remain open. Use the log for measured results. Preserve the prior champion until a challenger survives the same restart tests.

| Product | First useful answer | Acceptance check |
|---|---|---|
| A · Budget planner | Which upgrade will this transfer unlock and when? | Compare against holding, charge transfer penalties and show when the gap closes. Budget utility expires at the finale |
| B · Form alert | Is performance changing fast enough to revise my forecast? | Separate team and driver effects. Show the confirming pace evidence, lead time and false alarms |
| C · Portfolio risk | How much could I lose by stacking one team? | Compare two squads on shared draws including doubled points, downside and probability of winning. Offline single-squad diagnostics now exist |
| D · Forecast explanations | Why did this estimate move after practice? | Preserve prior and revised estimates, explain component changes, log overrides and flag systematic shared misses |
| E · Data downloads | Can I import this directly after FP2 or FP3? | One versioned CSV and JSON schema. Require identical expected next price, price probabilities and identifiers across cards and tables |
| F · Saved-team changes | Does the latest release actually change my team? | Show added, dropped and unchanged decisions since the previous release, with UTC timestamps and a mobile view |

Keep the core forecasts accessible. Treat $2 support and $5–6 pro as ideas until pricing and entitlements are approved. No new billing, alerts sent to users or production deployment. Keep product tests separate from forecast experiments.

## Archived baseline

Keep the ingestion adapters, seed history, member workspace and public releases. Replace one decision at a time behind a stable forecast contract. Master remains the comparison system. This branch has no new customer-facing endpoints, payment rules or scheduled publishing.

## Run locally

Use Python with the repo requirements plus pandas, numpy, scikit-learn, threadpoolctl and pytest. Run from the repository root.

```sh
python -m pytest -q tests/test_lab27_scoring.py tests/test_mc_weather.py tests/test_mc_reproducibility.py lab2027/test_research.py
python lab2027/forecast.py
python lab2027/replay.py
python lab2027/robustness.py
python lab2027/ablation.py
python lab2027/repair_trial.py
```

The commands run offline. The standard run writes ignored intermediate files predictions.csv, moves.csv, shared.csv and restarts.csv in this directory. Versioned summaries make drift visible. Benchmarked locally with pandas 2.3.3 and scikit-learn 1.8.0. Enforce identical versions and seeds for a strict comparison. The optional comparator argument to robustness.py takes a private 561-row CSV with r,id,f,b,y (round, historical ID, reference forecast, published forecast, official points), R7–23 only. Keep the comparator outside this repo.

## Evidence and limits

- archive.csv and scores.csv are compact projections of the 19 public snapshots referenced by web/public/2026-season-recap/2026-boxbox-forecast-audit.csv at 111d5f4af2f02fcdaaad61ff3bb406b2d570ddb8. Each release contributes 22 drivers and 11 teams. Scores retain archived confidence, penalties, raw model ranks and calibration. R7 lacked raw scores and uses negated positions. A missing sprint score uses race strength. The loader verifies the release means, times, lock and final scores. Only previous official outcomes enter lagged features. Substitutes use asset IDs for selection and historical IDs for the prior average. Missing history falls back to raw. Formation of the 2026 hypotheses used this season, so the results are exploratory even with chronological fits.
- The four earlier active rounds lack verified pre-lock releases. Their settled scores supply history. Do not pass reconstructed rounds off as published forecasts. The public comparison is the last usable pre-lock snapshot, not a common FP2 cutoff.
- Each ML model is fitted separately by asset class on rounds strictly earlier than the test. The first four audited events use the half blend for learned candidates. Ridge, residual ridge, extra trees and Huber gradient boosting compete with fixed historical, price and trend blends. Adaptive uses nine experts (half, memory, scale, level, trend and four ML models). Weights are proportional to exp(-relative loss / 2) with 20% of the latest round included after settlement. Every method gets the same inputs. No competitor data trains the forecasts.
- MAE = mean absolute points error. The split method had the best combined MAE in this grid at 12.321 vs 13.138 published. Drivers use 50% unblended simulation, 25% prior mean and 25% price normalized to the field. Constructors use the raw rank and gaps, shifting all by the same constant to match the historical field mean. The latter change cannot alter a two-constructor choice under this objective. Lower MAE can therefore be irrelevant to lineup quality.

## Stateful manager test

The first squad is free. Each subsequent decision carries cash, five drivers, two constructors and two or three transfers. One driver scores double. Every transfer beyond the allowance costs ten. Two free transfers refresh and one unused transfer may roll. No chips. A replacement inherits its mapped seat at the archived price (Hadjar / Red Bull Lawson, Racing Bulls Lawson / Tsunoda, Ocon / Hirakawa / Camara). This is a controlled convention, not an exact reconstruction of every live game exception. The optimizer groups driver combinations by swaps and cost, finds a prefix maximum, then joins constructor pairs. It is exact for this additive one-round objective. It does not optimize the entire path with knowledge of future outcomes.

| Forecast | Points only | Reserve | Growth | Growth + reserve |
|---|---:|---:|---:|---:|
| Published | 4773.2 | 4719.3 | 4808.5 | 4820.8 |
| Split | 4997.8 | 4946.5 | 4922.3 | 4873.0 |
| Adaptive | 5099.7 | 5122.8 | 5094.2 | 5078.7 |
| Confirmed trend | 5069.3 | 5018.7 | 5042.0 | 5036.0 |

Mean points across six initial budgets from $100m to $150m, R7–25. Reserve values an unused transfer at two utility points before the finale. Growth weights a five-point price distribution by spending power and remaining races. This is a heuristic. The policies never receive actual future prices. Points-only excludes all price projections. The reference uses published means with the same solver, not the old site optimizer or the V13 bot. Starting at $100m, adaptive points scored 4426 against 4037. Across all budgets the difference was +326.5. Adaptive with reserve led this experiment but reserve hurt the original forecasts. Do not install a universal transfer premium.

Private F1FT comparison, same solver with points only, R7–23. Earlier restarts retain the normal forecasting history; only the manager is reset. Qatar's incomplete reference data ends this contiguous test before R24. Averages are across the six budgets.

| First round | Published | Adaptive | F1FT |
|---|---:|---:|---:|
| 7 | 4241.0 | 4532.7 | 4369.7 |
| 9 | 3719.7 | 3921.7 | 4048.2 |
| 12 | 3093.0 | 3180.8 | 3287.2 |
| 16 | 1865.5 | 2005.8 | 1991.8 |
| 19 | 1233.5 | 1299.0 | 1307.8 |

Forcing every decision to inherit the same published-policy state gave 249.47 / 261.06 / 256.81 per round respectively. The R7-start adaptive advantage over F1FT is concentrated in Canada and Monaco. This is not evidence of stable superiority. The six budgets share race outcomes and do not represent six independent seasons.

## Scoring repair

Classify survivors contiguously before race and sprint awards. Use unadjusted running order as the input to overtakes to avoid treating attrition as passing. Preserve the existing DNF sentinel and official grid semantics. Retain three decimal places in the driver simulation rate. Negate legacy ordinal positions so P1 has highest latent strength.

The paired test uses 2,000 simulations per race per variant and asserts identical retirement masks and qualifying order. Same confidence, grid rules and raw scores on both sides. Freeze history lookups, use a shared mechanical fraction of 0.5, no weather adjustment, and no event-specific historical overrides. Efficiency and reproducibility take priority over reconstructing unavailable inputs. On all 418 drivers, error went from 11.0624 to 10.6912 and signed bias from -1.247 to +0.676. Excluding the R7 fallback yields 10.8840 to 10.4965. The paired test is separate from published MAE.

repair_trial.py adds the paired difference to raw once and retrains all candidates. The constructor proxy sums driver changes. It omits exact vote redistribution, revised tail probabilities and recalibration. This produced driver MAE 10.43 for split, but constructor MAE 16.03. Adaptive + reserve scored 5125.2, close to the unadjusted version. The new field replay supersedes this proxy for research. Its remaining omissions are in GUIDE.md.

## Fourteen-day target

| Days | Deliverable | Acceptance |
|---|---|---|
| 1–2 | Archive contract, repaired simulation and manager harness | Implemented. Verify pinned inputs, scoring invariants, independent brute-force parity, no future-label leakage. |
| 3–4 | Full draw replay and profile | Shared draws, cutoffs, penalties and replay caching implemented. Profile the full live pipeline and cache upstream features next. |
| 5–6 | Overtake volume, retirement hazards and vote probabilities | Test one change at a time. Score field totals, interval coverage, Brier and team residuals. Remove present-day history from retrospective loaders. |
| 7–8 | Optimizer and products A, C | Roll chip states and actual seat transitions. Compare point paths against hold. Price the next feasible upgrade. Show downside against an alternative on the same draws. |
| 9–10 | Products B, D | Separate driver and team form, require a confirming pace signal, explain disagreements and flag shared misses. Score delay and false alarms. |
| 11–12 | Products E, F | Versioned FP2/FP3 CSV and JSON with next change and probability, field parity across views, saved-team revision digest. Preserve current member slots and access rules. |
| 13–14 | UI and release candidate | Run the complete replay, mobile QA and speed benchmarks. Freeze one primary candidate, report all failed starts and preserve rollback to the current workflow. |

Two weeks targets a testable release candidate. Evaluate the frozen candidate prospectively before replacing live rankings. Keep the proposed support and pro tiers configurable. No billing decisions yet.

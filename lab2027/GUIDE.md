# How to read the BoxBox 2027 lab

This is an offline 2026 replay for developing the 2027 product. Open START-HERE.html on the PC. You can inspect the saved reports without running Python. Double-click a CSV to use Excel, or use Data → From Text/CSV with UTF-8, comma separator and decimal point. Keep driver codes as text. For .py, .md and .json files use Open with → Notepad or VS Code. A Python file runs when double-clicked on some systems.

## Ten-minute inspection

1. Open results/seasons.csv. Filter model to adaptive and policy to growth. At start 100 the manager earned 4,371. The baseline published with points scored 4,037. Each row is one path. Six budgets are six scenarios in the same season.
2. Open results/moves.csv and use the same three filters. Sum net across 19 rows. At R25 you should see a $127.4m opening budget, $2.3m bank, two changes, no penalty and VER doubled. The seven assets are BOR CAM HAD PER VER ferrari mercedes. Sum their official scores from results/asset_replay.csv, then add VER once more. That gives 262.
3. Open results/portfolio.csv with those filters. For R25, the selection estimated 214.87. The simulated mean is 214.90. P05 is 138.21, P95 is 273 and the worst 500 draws average 115.29. These are pre-event estimates. They do not guarantee a floor.
4. Open results/draws/R22.csv and find draw 1. VER qualified fifth and started 21st after a penalty. VER scored 53 including Driver of the Day, HAD scored 16, the teamwork bonus was 5 and the donor pit round was R3. Look up red_bull in data/seed/pitstop_points.json for R3 and find 2. Red Bull earned **53 + 16 − 10 + 5 + 2 = 66**. This is a single possible world. The average of all 10,000 red_bull values was 73.414. The official outcome was 90.
5. Open results/rounds.csv. The two rows with r=0 summarize all events. Filter to r=22 and driver. Published MAE was 8.81 and the new simulation scored 8.08. Observed DNF frequency was only 4.55% against 22.82% in our draws. A lower points error can hide a poor risk forecast.

## Which files matter?

All paths here are relative to lab2027 unless a project folder is named. The lab has two generations. Files directly in lab2027 and the attached Virtual Season HTML are the **archived-input benchmark**. Files in **results** come from the new shared-field simulation. File names repeat so comparisons can use identical filters. A fresh branch checkout needs the run commands to generate the large tables.

| File | What to look for |
|---|---|
| README.md | Initial benchmark, design choices, restart results and two-week plan |
| LOG.md | Chronological experiment record, results, failures, decisions and next hypothesis |
| GUIDE.md | This walkthrough, definitions and recovery instructions |
| archive.csv | Stored estimates and prices before lock. Never overwrite with actuals |
| scores.csv | Raw driver model strengths and grid instructions from each archived release |
| weekends.json | Weather at publication, saved phase, race name and known model identities |
| web/public/2026-season-recap/2026-boxbox-forecast-audit.csv | One official score and source link per archived asset. Check timestamps here |
| data/seed/official_fantasy_points.json | Settled driver and constructor points. Prior rounds feed history, current scores evaluate |
| data/seed/pitstop_points.json | Recorded team points, fastest bonus included. The rounds object takes precedence over older comments |
| data/seed/driver_ids.json | Abbreviation to model ID fallback for earlier snapshots |
| results/draws/Rnn.csv | One row per joint simulation. Never sort one column independently |
| results/draws/Rnn.json | Draw count, random seed, input fingerprint and CSV checksum |
| results/asset_replay.csv | One line per asset and event with observed score, estimate and ranges |
| results/rounds.csv | Error, interval and retirement diagnostics by event and asset type |
| results/profile_cold.csv, profile_warm.csv, profile_mixed.csv | Timing, cutoffs and provenance. Mixed exists only after a partial rebuild |
| accuracy.csv and results/accuracy.csv | One line per forecast method. Lower errors are better |
| predictions.csv and results/predictions.csv | Model estimates beside the features consumed by those models |
| seasons.csv and results/seasons.csv | Final scores over all 384 runs |
| moves.csv and results/moves.csv | The 7,296 decisions behind the final scores |
| results/portfolio.csv | Retrospective shared-draw risk for published, raw, adaptive and split, each with four policies |
| repair.csv | Old/new driver means, score, delta and raw-score availability for the paired repair |
| corrected_accuracy.csv, corrected_seasons.csv | Earlier approximation using the change in driver means. Superseded for joint risk |
| shared.csv, restarts.csv | Same-squad and alternative-start comparisons. The original local reference rows cover R7–23 only. Running robustness without a private reference writes BoxBox-only results |

## Field dictionary

**Identification.** r is the internal calendar round. R4 and R5 were cancelled. R1, R2, R3 and R6 supply earlier outcomes only. kind distinguishes driver from constructor. asset identifies the purchasable slot, team links both drivers to a constructor, id is the historical scoring key. sprint is 1 on sprint weekends. Start, bank, price and budget are measured in millions. Generated and lock times are UTC. Each archived release must precede its lock. This is the last usable forecast, which can include FP3. It is not a fixed Friday cutoff.

**Simulation inputs.** quali and finish are deterministic projected positions. Higher predicted_*_raw means stronger model preference. R7 uses negated positions. Missing sprint strength falls back to race strength. confidence and the noise multipliers scale uncertainty. Grid penalty places, back-of-grid flag and optional order affect the start only. Risk is the archived pre-simulation probability. For constructors the archived risk field is a summary. It is not used to sample an extra team retirement. Published is the original customer number. Raw is the unblended mean from the experiment in that directory.

**Draws.** draw is a within-round index. Bare asset columns are points. dotd identifies the vote winner. pit_round is the shared earlier event sampled for all teams. bonus_ is the teamwork award. dnf_ is 1 for a race retirement. passes_ is simulated race overtakes. q_ and grid_ separate qualification from the penalized start. Fractional scores can occur because the existing simulator varies retirement severity. Independent race draws are not season-long scenarios.

**Scoring.** Mean is the arithmetic average. sd measures spread. p05, p25, p50, p75 and p95 are ordered percentiles. The middle 50% spans p25 to p75. The middle 90% spans p05 to p95. Covered flags test inclusive bounds. Error is predicted minus actual. Positive bias means overestimation. MAE averages absolute errors. RMSE gives large misses more weight. Coverage is the fraction inside an interval. Check mean_width90 alongside it. Brier is the average squared difference between probability and the observed 0 or 1. Lower is better. Input and replay Brier use the archived risk and sampled race DNF rate respectively. The all column weights each asset equally, so drivers have twice the combined weight of constructors. Late means R19 onward. Wins count rounds with lower mean absolute error than published within that class. Blank values generally mean the field does not apply.

**History and forecasts.** Season is the prior arithmetic mean. Recent exponentially weights prior observations with a three-event half-life. Last3 is the latest three average. Events counts observations, volatility is past standard deviation and prevsum sums the previous two scores. Relative subtracts the class mean from raw. Pair sums both raw driver projections for a team. Width is p95 minus p05. Price_signal scales the prior field average by relative price. Risk, passes and pit are probability, race passes and expected pit points respectively. Always compare the same experiment.

**Managers.** Start is initial budget, budget includes held assets at current prices and bank is cash after transfers. Free_before and free_after are allowances. Transfers counts replacements and hits is the points deduction. Captain is counted twice. Expected and selection_mean already include the penalty. Net and realized are official scores after penalties. End_budget is buying power at the final decision. Vs_reference subtracts published with points at the same opening budget. Initial on the restart table means budget while start there means first event. Reference identifies F1FT only in the private comparison.

**Portfolio risk.** Simulation_mean uses the raw draw distribution, even when another forecast chose the team. Joint_sd measures the spread of the whole lineup with a doubled captain. Independent_sd assumes zero covariance between slots. Compare them to see concentration or diversification. Worst_5pct_mean averages the lowest 5% of draws. The risk table diagnoses selected teams. It does not yet price risk in the transfer search.

**Runtime.** Seed reproduces random choices, inputs identifies the data and simulation code, sha256 checks the written file. Cache_hit means both fingerprints matched. Seconds measures each worker's event task. Wall_seconds is repeated for the entire run. Do not add it across rows. Workers counts Python processes. The old and new speed measurements cover different stages.

## What each model and policy does

| Method | Rule |
|---|---|
| published, raw, season, recent | Customer release, unblended simulation, prior mean, weighted prior mean |
| half, memory | Equal parts simulation and season, or simulation and recent |
| scale | Half raw, quarter prior mean, quarter normalized price signal |
| level | Keep raw gaps but recenter the field on its prior average |
| split | Scale for drivers and level for constructors |
| trend | Move half toward confirmed recent changes. Require raw and recent to agree on direction. Add 35% of a change capped at ±8 |
| ridge | Standardized regularized linear regression |
| residual | Predict the error of the half blend using regularized regression |
| trees | Average 80 randomized trees trained on prior rounds |
| boost | Fit 45 shallow trees sequentially using Huber loss to limit sensitivity to outliers |
| committee | Equal weights across the four learned forecasts, half and scale |
| adaptive | Reweight half, memory, scale, level, trend and four learned models after each event. Smooth relative losses with a 20% update. Use weights proportional to exp(−loss / 2) |

Fit drivers and constructors separately. The first four archived weekends use half for learned candidates. Every future round is withheld from training until settled. Never train on the competitor. The conditions for historical publication and availability are proxies where only a season seed exists.

**Points** maximizes immediate expected score. **Reserve** adds two utility points for carrying an extra transfer before the final round. **Growth** values a predicted price change using five weighted points in the forecast and a multiplier based on remaining events and funds. **Balanced** combines growth and reserve. These bonuses influence selection only. They never increase official scores. Even published with growth uses the ranges from its current experiment, so its path can change between runs. Published with points is the fixed reference.

The manager evaluates legal driver sets and constructor pairs, grouping by changes and cost. It finds the best affordable one-week combination for that objective. It cannot see future outcomes. Two free transfers refresh each round and one unused transfer can roll. Each extra transfer costs ten points. A seat convention maps LAW_RED_BULL to HAD, TSU_RACING_BULLS to LAW and HIR_HAAS or CAM to OCO. Chips and exceptional substitution rules still require validation.

## Run and maintain

Open PowerShell at the project root, the directory containing lab2027. On this PC use the BoxBox-2027 folder inside outputs. The local copy already has data and reports. Close any CSV files in Excel before rebuilding. If moving to a new machine use a separate Python environment with the versions in lab2027/requirements-lab.txt. The verified local interpreter was Python 3.14.2.

```powershell
python -B -m pytest -q -p no:cacheprovider tests/test_lab27_scoring.py tests/test_mc_weather.py tests/test_mc_reproducibility.py lab2027/test_research.py lab2027/test_field.py
python -B lab2027/field_replay.py --jobs 4
python -B lab2027/field_report.py
python -B lab2027/check_results.py
python -B lab2027/build_guide.py
```

The first command tests code in isolation. The second verifies inputs and builds draws. The third fits models and plays every strategy. The fourth independently checks saved scores, budget, transfers, captain and totals. The last rebuilds the offline index. Default commands replace generated reports in results. Repeating the second command with the same inputs should show warm cache hits. Use --refresh to ignore cached files.

For a quick separate experiment use the following commands. The 200-draw version tests plumbing only. Its estimates are too noisy for a release decision.

```powershell
python -B lab2027/field_replay.py --jobs 2 --draws 200 --seed 3700 --output lab2027/trial
python -B lab2027/field_report.py --output lab2027/trial
python -B lab2027/check_results.py --output lab2027/trial
```

Do not copy trial files into results. A locked file usually means Excel has it open. A timestamp failure needs the correct pre-lock source. Never move a lock time just to clear it. For a hash mismatch, check the input changes and rerun the complete sequence. Avoid editing individual draw files. To roll back, keep production unchanged and return to the original dashboard or baseline experiment in README.md. Refresh this snapshot deliberately from the branch and keep manual notes outside generated folders.

## Implementation map

- forecast.py checks the audit, joins settled results, makes history features and fits forecasts. replay.py prices legal transfers and tracks the squad. robustness.py measures sensitivity to the starting event and a shared inherited team.
- ablation.py holds the random inputs fixed to compare retirement scoring. repair_trial.py applies approximate deltas once. Neither is used in the new draw run.
- field_replay.py validates cutoffs, isolates simulation from live lookups, rebuilds teams, fingerprints inputs and writes CSVs. field_report.py produces the forecast and strategy tables plus portfolio risk. check_results.py independently reconciles the stored outputs. build_guide.py creates the local HTML from a limited list of project files.
- pipeline/08_monte_carlo_fantasy.py contains the simulator. Its optional frozen_history mode disables present-day overtake and driver lookups and assumes one-half mechanical share. pipeline/08_export_website_json.py is present for export reference. Do not publish from the offline copy.
- config/fantasy_scoring.py contains point rules. grid_penalties.py alters the grid. settings.py supplies paths. track_classifications.py and team_driver_ratings.py supply circuit and weather adjustments. The remaining copied config and seed files support the original project. Their presence does not imply use as live inputs.
- test_research.py checks chronology and manager logic. test_field.py checks forecast cutoffs, pit history, constructor math, grid penalties, caching and lineup risk. The three files in tests cover MC scoring, weather and reproducibility.

## Limits of the reconstruction

The replay begins with archived model strengths. It does not retrain the original telemetry and ranking pipeline. R7 has neither original raw gaps nor published weather settings. Eighteen later releases include weather source times. The archived sprint grid is incomplete, so sprint starts use simulated qualifying. Track and rating logic use the research branch version. No manual vote overrides are reintroduced. Pit scores are sampled from earlier round numbers, with no guarantee of their exact first publication timestamp. Season outcomes were known when we designed the experiments. Prospective validation is essential.

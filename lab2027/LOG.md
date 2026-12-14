# BoxBox 2027 | Research log

Use this as the handover between sessions. Keep one entry per experiment, including failures. The active branch is [codex/boxbox-2027-lab](https://github.com/mozquitogamer/BoxBoxF1FantasyV2/tree/codex/boxbox-2027-lab/lab2027). The local OneDrive folder is a runnable research snapshot. It is inside an ignored outputs folder and does not follow Git updates automatically. Record the current source revision when updating the snapshot. Do not push this directory into master.

## 13 December 2026 | 01 | Archived championship

**Question.** Can forecast changes improve real decisions under a common manager?

**Starting point.** The branch starts at 3cdbe72c574ec7fc5246ce049df60358c929c5b6. Commits 0990d67b and 651b9ce3 introduced the lab and the controlled repair. No production release or pricing change. The working production copy already had edits and an unresolved merge. Keep that work separate.

**Test.** 19 events, six opening budgets, 16 methods, four policies. The published points-only reference averaged 4,773.17. The best archived-input result averaged 5,122.83 for adaptive with reserve. At $100m those scores were 4,037 and 4,473. The first attached offline dashboard covers this experiment. Preserve it for comparison.

**Competitor caution.** R7–23 only. Adaptive with points led F1FT by 163 on average. Restarting at R9 lost 126.5. Only two of five starts led. The shared-squad experiment scored 261.06 vs 256.81 per event. These are old results. We have not rerun F1FT with the new simulation. Our common manager is not the competitor’s own optimizer. The reference inputs remain private. The optional comparator files in the local snapshot contain outcomes from the earlier comparison.

## 13 December 2026 | 02 | Retirement scoring

**Defect.** A retired car could leave a hole in the order. Surviving drivers now move into consecutive places. Overtakes use the running order before attrition. Legacy position fallback is negated so P1 ranks best. The website exporter preserves three decimals of simulated retirement rates.

**Controlled test.** 2,000 draws per version per event, same qualifying and retirement outcomes. Driver MAE fell from 11.0624 to 10.6912. Fifteen of 19 weekends improved. The repair_trial sensitivity run shifted both drivers’ means into the constructor estimate. It did not rebuild the distribution. Its outputs are retained as historical evidence only.

## 13 December 2026 | 03 | Shared race draws

**Change.** Assemble all 33 scores in the same draw. Apply archived grid penalties to each sampled qualifying order. Keep the official vote out of the constructor score. Use one earlier pit-stop weekend for the whole field in each draw. Rebuild the uncertainty ranges and the simulated pass and pit inputs before training the ensemble. The production path keeps its existing history behavior. New replay code explicitly disables live history readers.

**Run.** 10,000 draws per event, seeds 2707 through 2725. Four local worker processes. 64.31 seconds cold and 11.86 seconds with cached draws. Cold and warm asset reports matched byte for byte. SHA-256 of the original local asset report is c50924cc5ecf4e30284254a5847d5f700d4e590f138984c63ce91b9f62775d33. Training and diagnostics took 5.62 seconds. Manager search took 52.42 seconds. The report including portfolio calculations took 71.50 seconds. These are local timings with overlapping workloads, excluding telemetry ingestion and website deployment.

| Metric | Published | New simulation |
|---|---:|---:|
| Driver MAE | 11.065 | 10.624 |
| Constructor MAE | 17.285 | 15.925 |
| All-asset MAE | 13.138 | 12.391 |

The best point-error blend was scale at 12.187. Adaptive with growth won the new manager grid at 5,091.5, up 318.33 on published points-only but **31.33 below the earlier grid winner**. The same adaptive reserve policy fell from 5,122.83 to 5,061.17. At $100m the new grid leader scored 4,371, including 20 penalty points. The original adaptive reserve run still wins that comparison by 102. Retain both candidates. No basis for a production switch yet.

**Risks.** Nominal 90% ranges covered 85.4% of driver and 85.6% of constructor scores. The archived driver risk averaged 15.31%, simulated race DNFs averaged 17.76% and observed race DNFs were 16.03%. Brier error worsened from 0.13026 to 0.13202. Team and incident shocks can raise an already unconditional probability. That is a hypothesis for a paired test. Across the 1,824 inspected manager decisions, joint volatility ranged from 69% to 127% of the independent estimate. Pricing risk from individual bars can mislead in both directions.

**Decision.** Keep this as a research candidate. The 2026 field influenced our design. Freeze the next candidate before collecting prospective scores. Repeated budgets and seeds share outcomes. Changes in the new simulation bundle cannot be attributed to a single fix.

## Next experiment | 04 | Risk calibration

1. Freeze the same scores, grids, weather and pit donor policy. Test incident, team, weather and retirement severity adjustments independently. Separate mechanical failures from collisions. Use comparable random draws and log seed sensitivity.
2. Measure marginal risk and event calibration by risk group, sprint status and weather. Compare against the archived input and a prior-only field rate. Investigate the worst range misses individually.
3. Require improved Brier score and coverage without buying coverage through excessively wide intervals. Also check lineup points, the worst 5% of scores and alternative start dates. Keep a failed result in this log.
4. Recheck F1FT on matched snapshots when available. Keep late releases and FP2-only comparisons separate. Verify exact substitution rules and chips before making rank promises.

## Entry template

Date and ID • question • change and baseline • input version and omissions • commands and seed • tests • accuracy and manager results • failures • decision • next action • owner. Update the field guide whenever a column or scoring rule changes. Update the roadmap when a milestone passes its checks.

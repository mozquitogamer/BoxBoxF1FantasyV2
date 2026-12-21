# Phase 12 | Reproduce the 2026 championship

21 December 2026

The purpose of this release is to give future experiments a stable starting point.
Every manager starts with $100m in Australia. The simulator selects five drivers
and two constructors, carries the roster, free changes, available chips and bank
through 23 locks, and finishes in Abu Dhabi. R4 and R5 are absent from the active
calendar. There is no mid-season start.

## Run it

Use CPython 3.14.2. The installation step needs a package source or a local wheel
cache. The replay itself reads only local files. From the repository root on Windows
use the following once in PowerShell.

```powershell
python -m venv lab2027/.venv
lab2027/.venv/Scripts/python.exe -m pip install -r lab2027/requirements-lab.txt
```

For a normal run use this one command.

```powershell
lab2027/.venv/Scripts/python.exe -B lab2027/run_season.py
```

For the tests and the extended comparison use the following commands.
In an environment with the dependencies already installed, substitute `python`
for the virtual environment executable.

```powershell
lab2027/.venv/Scripts/python.exe -B -m pytest -q lab2027/test_phase12.py
lab2027/.venv/Scripts/python.exe -B lab2027/run_season.py --all
```

[run_season.py](run_season.py) writes the last successful results under
`lab2027/runs/controls` or `lab2027/runs/all`. Open standings.csv for points,
fees and final unspent cash. Open rounds.csv for the team, changes, chips,
boosts and scores. The budget column is buying power before the lock. The bank
column is cash left for the permanent team. A Limitless lineup disappears after the
round. The run.json file records versions, elapsed time and the input contract ID.
If a run fails, existing reports may belong to a previous run. Check the console
for the final verification message.

## Which teams should I see?

| Manager | Driver forecast | Constructor forecast | Budget rule | Chip timing | Control points |
|---|---|---|---|---|---:|
| Veteran | Scale | Veteran | Balanced | Fixed | 6,091 |
| Balanced | Scale | Log form | Balanced | Fixed | 6,037 |
| Reserve | Adaptive | Adaptive | Value a spare transfer | Fixed | 5,964 |
| Marginal | Adaptive | Adaptive | Estimate what the next $1m unlocks | Conditional | 5,919 |

Control means the original rule for that manager. The six experimental alternatives
are Three, Five, Protect, Threshold, Patience and Continuity. Each manages its own
full season. The four managers share the same race outcomes. The 28 paths therefore
provide a regression test on one season. They cannot establish a 2027 edge or a
win against another provider.

## What the engine does

1. [season2026.json](season2026.json) pins eight input checksums, the calendar,
   opening cash and the Phase 10 totals and full weekly records by hash. Newline
   conversion on Windows is tolerated. A missing or changed input stops the run.
2. [inputs.py](season/inputs.py) loads the historical tables. The old China and
   Japan prices matched for every asset. Australia uses the opening price file.
   China is inferred from Australia. Japan onward uses archived markets. Six
   later movements remain unexplained. Upstream forecast features stay frozen.
3. [manager.py](season/manager.py) and [replay.py](replay.py) produce the reference
   lineup for each current team. The latter adds support for the second boosted
   driver when using 3x. The historical chip calendars and thresholds are preserved.
4. [engine.py](season/engine.py) builds a lock request with current forecasts,
   known prices, previous scores, squad and publicly scheduled races. The
   [optimiser](season/optimizer.py) ranks the choices using the [search and
   scenario code](season/strategy.py). The request carries no current results.
   The runner uses the supplied manager reference for Control. Omitting it from
   a standalone optimiser request falls back to a Balanced-style choice.
5. After the choice, the engine settles actual scores, transfers and chip effects.
   The runner independently recomputes cash, carry, free transfers, penalties,
   boosts and score. It checks each complete sequence against the original ledger.
   A policy experiment should use a distinct output and baseline. Never overwrite
   the reference hashes just to make a test green.

## How to read a Final Fix row

In Belgium the Marginal control held Antonelli with 2x. He cost $25.3m and the bank
held $0.7m. Norris cost $25.7m, so the temporary change left $0.3m available.
Antonelli kept 10 earlier points and Norris supplied 32 race points. Their slot
earned 2 × (10 + 32) = 84 points. The team scored 252. Antonelli remained in
the permanent squad. In rounds.csv, boost identifies the original slot and
race_boost its race driver. retained_pre_race and incoming_race are unmultiplied.
The fixed calendar uses the historical R22 forecast and an affordable swap.
The conditional manager uses a separate post-qualifying recovery screen.
These are historical rules. A stricter penalty-only rule is a separate experiment.

## Source boundaries

| Table | What it supplies |
|---|---|
| [calendar.csv](inputs/calendar.csv) | Active weekends and sprint flags |
| [opening.csv](inputs/opening.csv) | Opening asset prices |
| [predictions.csv](inputs/predictions.csv) | Frozen driver and market inputs plus outcomes used for history and settlement |
| [constructors.csv](inputs/constructors.csv) | The three retained constructor forecasts |
| [post_quali.csv](inputs/post_quali.csv) | Conditional Final Fix opportunities after qualifying |
| [fix_forecasts.csv](inputs/fix_forecasts.csv) | Historical Final Fix windows |
| [protection.csv](inputs/protection.csv) | No Negative scores from component protection |
| [settlements.csv](inputs/settlements.csv) | Race-only driver points for Final Fix |

R1 and R2 are offline reconstructions. R3 and R6 use Git archives. The other
19 locks use archived forecasts. Forecast timestamps show when the underlying
records were generated. They cannot prove the public release time. The model
columns are retrospective experiments. The replay recalculates decisions from
those columns. It does not retrain forecasting models from raw practice data.

The release deliberately excludes historical backup scripts, large simulations,
private analysis and website dependencies. The old research archive remains
separate. The next forecasting experiment should keep the original forecast
and learn only errors remaining after its existing form adjustment. Run it
alongside this control with identical deadlines and manager rules.

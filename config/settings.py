"""
BoxBoxF1Fantasy — Global configuration settings.

All paths, constants, and feature/target column definitions live here.
"""

import os
from pathlib import Path

# -- Project root --------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# -- Season --------------------------------------------------------------------
CURRENT_SEASON: int = 2026
HISTORICAL_SEASONS: list[int] = [2020, 2021, 2022, 2023, 2024, 2025]

# 2026 has new regulations — weight recent data more heavily during training
REGULATION_CHANGE_YEAR: int = 2026
# R13 audit: strict event-prequential screening across all 11 contested 2026
# rounds selected 4.0x over 1.0/1.5/2.5/6.0. Versus 2.5x it improved the
# actionability-weighted event score in 8/11 rounds (mean -0.074 position;
# race-cluster bootstrap 95% CI [-0.124, -0.019]).
REGULATION_WEIGHT_MULTIPLIER: float = 4.0

# -- Data paths ----------------------------------------------------------------
DATA_DIR          = PROJECT_ROOT / "data"
RAW_DIR           = DATA_DIR / "raw"
FASTF1_RAW_DIR    = RAW_DIR / "fastf1"
JOLPICA_RAW_DIR   = RAW_DIR / "jolpica"
PROCESSED_DIR     = DATA_DIR / "processed"
LAPS_DIR          = PROCESSED_DIR / "laps"
FEATURES_DIR      = PROCESSED_DIR / "features"
MODEL_INPUTS_DIR  = PROCESSED_DIR / "model_inputs"
PREDICTIONS_DIR   = DATA_DIR / "predictions"
SEED_DIR          = DATA_DIR / "seed"
FORECAST_ARCHIVE_DIR = DATA_DIR / "forecasts"

# -- Jolpica processed paths ---------------------------------------------------
JOLPICA_NORMALIZED_DIR = PROCESSED_DIR / "jolpica" / "normalized"
JOLPICA_MODEL_ROWS_DIR = PROCESSED_DIR / "jolpica" / "model_rows"

MODELS_DIR        = PROJECT_ROOT / "models"
TRAINED_DIR       = MODELS_DIR / "trained"
TRAINING_DATA_DIR = MODELS_DIR / "training_data"

WEB_DATA_DIR      = PROJECT_ROOT / "web" / "public" / "data"

# FastF1 cache (speeds up repeated downloads)
FASTF1_CACHE_DIR  = FASTF1_RAW_DIR / "cache"

# -- Jolpica API ---------------------------------------------------------------
JOLPICA_BASE_URL: str = "https://api.jolpi.ca/ergast/f1"

# -- Model settings ------------------------------------------------------------
MODEL_RANDOM_STATE: int = 42
MIN_LONG_RUN_LAPS: int = 5

# Algorithm for the RACE finish models (race_model + race_model_fp) ONLY.
# The R13 audit corrected CatBoost group weighting and compared both learners
# under identical strict 2026 prequential inputs. They were statistically tied;
# XGBoost was better on the actionable race_fp path for the selected 4x,
# no-unversioned-ratings policy (mean -0.077 position; 5 wins, 3 ties, 3
# losses), so production uses the simpler single-ranker stack.
RACE_MODEL_ALGORITHM: str = "xgboost"  # "catboost" | "xgboost"

# -- Sessions ------------------------------------------------------------------
ALL_SESSIONS: list[str] = ["FP1", "FP2", "FP3", "Qualifying", "Race", "Sprint", "Sprint Shootout"]
FP_SESSIONS: list[str] = ["FP1", "FP2", "FP3"]
SPRINT_FP_SESSIONS: list[str] = ["FP1"]  # Sprint weekends only have FP1

# -- Feature columns (produced by 03_extract_features.py) ----------------------
FEATURE_COLUMNS: list[str] = [
    # Pace metrics
    "avg_lap_time",
    "best_lap_time",
    "median_lap_time",
    "pace_rank",
    "best_3_lap_avg",
    "best_5_lap_avg",
    "best_10_lap_avg",
    "p50_to_p95_avg",
    # Consistency
    "lap_time_std",
    "lap_time_variance",
    # Degradation
    "degradation_rate",
    # Long run
    "long_run_avg",
    "long_run_rank",
    # Short run
    "short_run_best",
    # Sector pace
    "avg_sector_1",
    "avg_sector_2",
    "avg_sector_3",
    "best_sector_1",
    "best_sector_2",
    "best_sector_3",
    # Compound-specific evidence
    "soft_best_lap",
    "soft_avg_lap",
    "soft_long_run_avg",
    "soft_degradation",
    "medium_long_run_avg",
    "hard_long_run_avg",
    "medium_degradation",
    "hard_degradation",
    # Session-relative pace (portable across circuits and conditions)
    "pace_delta_to_fastest",
    "pace_delta_to_median",
    "avg_pace_delta_to_median",
    "race_pace_delta_to_median",
    "long_run_delta_to_median",
    "sector_1_delta_to_fastest",
    "sector_2_delta_to_fastest",
    "sector_3_delta_to_fastest",
]

# -- Target columns (used by 04 & 05) -----------------------------------------
TARGET_COLUMNS: list[str] = [
    "qualifying_position",
    "race_finish_position",
    "fantasy_points",
]

# -- Sprint weekends for 2026 --------------------------------------------------
SPRINT_ROUNDS_2026: list[int] = [2, 6, 7, 11, 14, 19]

# -- Cancelled rounds for 2026 ------------------------------------------------
CANCELLED_ROUNDS_2026: list[int] = [4, 5]


def fastf1_round(internal_round: int, year: int = CURRENT_SEASON) -> int:
    """Map an internal round to FastF1/Jolpica's compressed round number.

    Both APIs omit cancelled races; OpenF1 preserves original calendar order
    and must not use this mapping. Internal paths always retain the original
    round number.
    """
    if internal_round < 1:
        raise ValueError(f"Round must be positive: {internal_round}")
    if year != 2026:
        return internal_round
    if internal_round in CANCELLED_ROUNDS_2026:
        raise ValueError(f"2026 round {internal_round} was cancelled")
    skipped = sum(1 for r in CANCELLED_ROUNDS_2026 if r < internal_round)
    return internal_round - skipped


def internal_round_from_api(api_round: int, year: int = CURRENT_SEASON) -> int:
    """Invert FastF1/Jolpica numbering for an active round (never OpenF1)."""
    if api_round < 1:
        raise ValueError(f"API round must be positive: {api_round}")
    if year != 2026:
        return api_round
    internal_round = api_round
    for cancelled_round in sorted(CANCELLED_ROUNDS_2026):
        if cancelled_round <= internal_round:
            internal_round += 1
    return internal_round


def internal_rounds_for_year(year: int, api_round_count: int) -> list[int]:
    """Internal round IDs represented by a compressed API season schedule."""
    return [internal_round_from_api(api_round, year)
            for api_round in range(1, api_round_count + 1)]


def is_race_completed(round_num: int, year: int = CURRENT_SEASON) -> bool:
    """Return True if the race date for the given round is in the past.

    Used by prediction scripts to refuse to overwrite archived predictions
    for races that have already happened (which would pollute the accuracy
    archive with hindsight). Reads race date from data/seed/races.json.

    Returns False if the round is not found, is cancelled, or has no date.
    """
    import json
    from datetime import datetime
    races_path = SEED_DIR / "races.json"
    if not races_path.exists():
        return False
    try:
        with open(races_path) as f:
            races = json.load(f).get("races", [])
    except Exception:
        return False
    for r in races:
        if r.get("round") != round_num:
            continue
        if r.get("cancelled"):
            return False
        date_str = r.get("date")
        if not date_str:
            return False
        try:
            race_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            return False
        return race_date < datetime.now().date()
    return False


def race_name_for_round(round_num: int, year: int = CURRENT_SEASON) -> str:
    """Return the Grand Prix name for an internal round (from races.json).

    Returns '' if the round isn't found. Used to resolve a circuit_id via
    track_classifications.get_circuit_id_from_race_name() at predict/score time.
    """
    import json
    races_path = SEED_DIR / "races.json"
    if not races_path.exists():
        return ""
    try:
        with open(races_path) as f:
            races = json.load(f).get("races", [])
    except Exception:
        return ""
    for r in races:
        if r.get("round") == round_num:
            return r.get("name", "") or ""
    return ""


# Driver of the Day is a fan vote, and the same favourites win repeatedly. Each
# award this season counts as one vote against this many for the position-based
# heuristic. Walk-forward on 2026 R7-R25: log loss 2.68 -> 1.96.
DOTD_PRIOR_VOTES = 8


def load_dotd_winners(before_round: int) -> list[str]:
    """Return the driver codes that won Driver of the Day before a round this season."""
    import json
    try:
        with open(SEED_DIR / "dotd_winners.json", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if data.get("season") != CURRENT_SEASON:
        return []
    return [code for rnd, code in data.get("winners", {}).items() if int(rnd) < before_round and code]


def load_dotd_overrides(round_num: int) -> dict:
    """Return manual Driver-of-the-Day probability overrides for a round.

    Reads data/seed/dotd_overrides.json — a judgment-call mechanism for fan-vote
    favourites the position heuristic can't see (e.g. a home hero near-certain to
    win DOTD). Returns {jolpica_driver_id: probability} for the given internal
    round, or {} if none. Both 07_calculate_fantasy.py (display %) and
    08_monte_carlo_fantasy.py (sim points) read this so they stay consistent.
    """
    import json
    path = SEED_DIR / "dotd_overrides.json"
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception:
        return {}
    raw = data.get(str(round_num), {}) or {}
    out = {}
    for did, prob in raw.items():
        try:
            out[did] = max(0.0, min(1.0, float(prob)))
        except (TypeError, ValueError):
            continue
    return out


def load_pace_overrides(round_num: int) -> dict:
    """Return manual per-round position overrides for specific drivers.

    Reads data/seed/pace_overrides.json — a judgment-call mechanism for weekends
    where same-session evidence (FP race pace, sprint qualifying) clearly
    contradicts the model's predicted position for a driver, and the deadline
    leaves no time to retrain/gate a general fix. Keyed
    {round -> {session -> {driver_abbrev: target_rank}}} where session is
    'quali' | 'race' | 'sprint'. Returns the round's session dict or {}.

    Consumed ONLY by 06_run_predictions.py, which places the named drivers at
    their target ranks and re-ranks the field (reassigning raw scores so the
    imposed order also flows to 08's MC re-rank). Because it runs in 06 before
    scoring, every downstream artifact (07 fantasy, 08 MC, constructor totals,
    export) inherits it consistently. Delete a round's entry to revert to pure
    model output. This is an override, NOT a model change — no backtest claim.
    """
    import json
    path = SEED_DIR / "pace_overrides.json"
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception:
        return {}
    raw = data.get(str(round_num), {}) or {}
    out = {}
    for session, targets in raw.items():
        if session not in ("quali", "race", "sprint") or not isinstance(targets, dict):
            continue
        clean = {}
        for abbrev, rank in targets.items():
            try:
                clean[str(abbrev)] = int(rank)
            except (TypeError, ValueError):
                continue
        if clean:
            out[session] = clean
    return out


def load_grid_penalties(round_num: int) -> dict:
    """Return known race-grid penalties for a prediction round.

    Reads ``data/seed/grid_penalties.json`` keyed by round and driver
    abbreviation. Each rule supports ``places`` (a positive grid drop) or
    ``back_of_grid``. Optional positive ``back_of_grid_order`` fixes the relative
    order of back-of-grid starters (lower first). The qualifying forecast remains
    unchanged; consumers use these rules to construct a separate race starting grid.
    """
    import json
    path = SEED_DIR / "grid_penalties.json"
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception:
        return {}

    raw = data.get(str(round_num), {}) or {}
    out = {}
    for abbrev, rule in raw.items():
        if str(abbrev).startswith("_") or not isinstance(rule, dict):
            continue
        clean = {}
        if bool(rule.get("back_of_grid", False)):
            clean["back_of_grid"] = True
        try:
            places = max(0, int(rule.get("places", 0)))
        except (TypeError, ValueError):
            places = 0
        if places:
            clean["places"] = places
        if clean.get("back_of_grid"):
            try:
                back_order = max(0, int(rule.get("back_of_grid_order", 0)))
            except (TypeError, ValueError):
                back_order = 0
            if back_order:
                clean["back_of_grid_order"] = back_order
        if clean:
            out[str(abbrev).upper()] = clean
    return out


def load_official_pitstop_points() -> dict:
    """Return manually-recorded official F1 Fantasy pit-stop points per round.

    Reads data/seed/pitstop_points.json — the pit-stop component of constructor
    scoring (bracket points + the +5 overall-fastest-stop bonus). Returns
    {round:int -> {constructor_id: points}}. Our OpenF1-derived pit points are
    unreliable (null stationary times on SC/VSC stops, 1dp rounding), so these
    official numbers are the ground truth: used for ACTUAL constructor scoring
    (11_actual_fantasy_points) and as the prior for FUTURE expected pit points
    (07_calculate_fantasy / 08_monte_carlo_fantasy).
    """
    import json
    path = SEED_DIR / "pitstop_points.json"
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception:
        return {}
    out = {}
    for rnd, teams in (data.get("rounds", {}) or {}).items():
        try:
            r = int(rnd)
        except (TypeError, ValueError):
            continue
        out[r] = {cid: v for cid, v in (teams or {}).items()
                  if isinstance(v, (int, float))}
    return out


def official_pitstop_history() -> dict:
    """Per-constructor list of official pit-stop points across recorded rounds.

    Returns {constructor_id: [pts, ...]}. The reliable basis for FUTURE pit-point
    estimation (our OpenF1 computation is too noisy). 08's MC bootstraps from
    these lists; the per-race official value already includes the +5 overall-
    fastest bonus when earned, so the distribution captures it naturally.
    """
    hist = {}
    for _r, teams in load_official_pitstop_points().items():
        for cid, pts in teams.items():
            hist.setdefault(cid, []).append(pts)
    return hist


def official_pitstop_expected(prior_k: float = 3.0) -> dict:
    """Shrunk per-constructor expected pit points from official history.

    Mean of a team's official pit points, shrunk toward the field mean by
    `prior_k` pseudo-races for stability. Used by 07 for the deterministic
    expected pit-stop points. {} when no official data exists.
    """
    hist = official_pitstop_history()
    if not hist:
        return {}
    allvals = [v for lst in hist.values() for v in lst]
    field_mean = (sum(allvals) / len(allvals)) if allvals else 0.0
    out = {}
    for cid, lst in hist.items():
        n = len(lst)
        out[cid] = ((sum(lst) + prior_k * field_mean) / (n + prior_k)) if n else field_mean
    return out


def load_dnf_causes(year: int = CURRENT_SEASON) -> dict:
    """Return manual DNF cause overrides, keyed {round:int -> {jolpica_id: cause}}.

    Jolpica AND FastF1 report every recent-season DNF as a generic "Retired"
    with no cause, so 2026 DNF causes are hand-curated in
    data/seed/dnf_causes_{year}.json. Causes: mechanical | collision |
    driver_error | other. The seed file is keyed by driver ABBREVIATION (LEC)
    for readability; this loader maps to the Jolpica id (leclerc) used by the
    pipeline. Empty/blank causes are skipped (fall back to generic handling).

    Consumed by 03b_build_jolpica_features.py to override `dnf_cause` for the
    current season before the per-cause rolling-rate features are computed.
    """
    import json
    path = SEED_DIR / f"dnf_causes_{year}.json"
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception:
        return {}

    # abbrev -> jolpica id map
    abbrev_to_jolpica = {}
    ids_path = SEED_DIR / "driver_ids.json"
    if ids_path.exists():
        try:
            with open(ids_path) as f:
                for m in json.load(f).get("mappings", []):
                    abbrev_to_jolpica[m["abbrev"]] = m["jolpica"]
        except Exception:
            pass

    valid = {"mechanical", "collision", "driver_error", "other"}
    out: dict[int, dict] = {}
    for rnd_str, drivers in (data.get("causes", {}) or {}).items():
        try:
            rnd = int(rnd_str)
        except (TypeError, ValueError):
            continue
        for abbrev, cause in (drivers or {}).items():
            if not cause or cause not in valid:
                continue
            jid = abbrev_to_jolpica.get(abbrev)
            if jid is None:
                # Unknown abbrev never joins to model_rows — warn instead of
                # silently passing it through (would drop the cause label).
                print(f"  [WARN] load_dnf_causes: unknown driver abbrev '{abbrev}' "
                      f"(round {rnd}); no driver_ids.json mapping — cause skipped.")
                continue
            out.setdefault(rnd, {})[jid] = cause
    return out

# -- Number of grid positions (11 teams × 2 drivers) --------------------------
GRID_SIZE: int = 22
NUM_CONSTRUCTORS: int = 11

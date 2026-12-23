"""
Script 08 — Monte Carlo Fantasy Points Simulation

Simulates thousands of race outcomes by sampling from probability distributions
derived from the ML model predictions. This captures the nonlinearity of F1
Fantasy scoring (position points aren't linear, DNFs wipe all race points,
overtakes are variable) that deterministic point estimates miss.

Algorithm:
  1. Load ML predictions (raw continuous model scores + confidence)
  2. For each simulation (default 10,000):
     a. Add calibrated noise to raw model scores and re-rank -> sampled positions
     b. Sample DNFs based on each driver's risk_rating
     c. Estimate overtakes from sampled grid->finish with stochastic variation
     d. Sample fastest lap (1 driver) and DOTD (1 driver) probabilistically
     e. Calculate full fantasy points using official 2026 scoring rules
  3. Aggregate: mean, median, std, P5/P25/P75/P95 percentiles per driver
  4. Output enhanced predictions with confidence intervals

Key insight: The expected fantasy points of a position DISTRIBUTION != the
fantasy points of the expected position, because scoring is nonlinear.
E.g., a driver with 50% chance P1 (25pts) and 50% P5 (10pts) has expected
17.5pts — not the 15pts you'd get from their "expected P3".

Usage:
    python pipeline/08_monte_carlo_fantasy.py --round 3
    python pipeline/08_monte_carlo_fantasy.py --round 3 --simulations 50000
    python pipeline/08_monte_carlo_fantasy.py --round 3 --seed 42

Output:
    data/predictions/round{N}/monte_carlo_fantasy.json
    data/predictions/round{N}/monte_carlo_fantasy.parquet
    web/public/data/predictions.json  (updated with MC confidence intervals)
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.settings import (
    CURRENT_SEASON,
    PREDICTIONS_DIR,
    JOLPICA_MODEL_ROWS_DIR,
    SEED_DIR,
    WEB_DATA_DIR,
    SPRINT_ROUNDS_2026,
    CANCELLED_ROUNDS_2026,
    GRID_SIZE,
    is_race_completed,
    race_name_for_round,
    DOTD_PRIOR_VOTES,
    load_dotd_overrides,
    load_dotd_winners,
    official_pitstop_history,
)
from config.track_classifications import (
    get_circuit_id_from_race_name,
    overtake_multiplier,
    position_noise_multiplier,
)
from config.fantasy_scoring import (
    QUALIFYING_POSITION_POINTS,
    RACE_POSITION_POINTS,
    RACE_POSITIONS_GAINED_PER_POS,
    RACE_FASTEST_LAP_BONUS,
    RACE_DRIVER_OF_THE_DAY_BONUS,
    RACE_DNF_DSQ_PENALTY,
    DNF_EXPECTED_PENALTY_FACTOR,
    RETIREE_OT_MEAN,
    RETIREE_OT_STD,
    SPRINT_POSITION_POINTS,
    SPRINT_POSITIONS_GAINED_PER_POS,
    SPRINT_FASTEST_LAP_BONUS,
    SPRINT_DNF_DSQ_PENALTY,
    FASTEST_PITSTOP_BONUS,
    calc_pitstop_points_single,
    calc_constructor_quali_bonus_from_positions,
)
from config.team_driver_ratings import (
    get_driver_wet_skill,
    get_constructor_cold_skill,
)
from config.grid_penalties import apply_grid_penalties
from config.fantasy_prices import load_fantasy_price_maps
from config.driver_assets import active_driver_assets, roster_provenance
from config.pitstop_priors import FALLBACK_PITSTOP_PRIOR, load_pitstop_priors
from config.seed_roster import load_seed_driver_map, load_seed_constructor_map


# ==============================================================================
# Configuration — Data-Driven Calibration
# ==============================================================================
#
# All parameters below are calibrated from actual 2026 data:
#   - Position noise: derived from R1 prediction residuals (RMSE) and scaled
#     by confidence. R1 had conf=91 with FP data (RMSE ~1.4 quali, ~0.5 race).
#     Without FP data (conf ~67), errors are expected ~3-4x larger.
#   - Overtake distributions: fitted from OpenF1 R1+R2 actual data (32 samples).
#   - DNF rate: 13.6% actual across R1+R2 (6/44 drivers).
#
# With only 2 calibration rounds, these estimates have uncertainty.
# As more rounds are completed, re-run calibration for tighter estimates.
# ==============================================================================

DEFAULT_SIMULATIONS = 10_000
DEFAULT_SEED = 42

# --- Position noise calibration ---
# Source: R1 prediction errors (with FP data, confidence ~91):
#   Quali RMSE = 1.4, Race RMSE = 0.5
# These are the noise scales at confidence=100 (perfect data).
# The confidence factor scales noise UP for low-confidence predictions
# (no FP data, less history).
QUALI_NOISE_BASE = 0.3    # Calibrated for z-scored values (std=1.0).
                           # Adjacent gaps average ~0.2-0.3, so 0.3 gives
                           # ±1-2 position swaps while preserving model gaps.
RACE_NOISE_BASE = 0.3     # Same scale as quali. Z-score normalization
                           # preserves the actual performance gaps the model
                           # predicted, so noise doesn't need to compensate
                           # for uneven raw score spacing.

# Confidence scaling: how much extra noise at low confidence.
# At conf=86 (with FP): multiplier ~1.4x -> noise ≈ base * 1.4
# At conf=67 (no FP):   multiplier ~2.0x -> noise ≈ base * 2.0
# This means without FP data, position uncertainty roughly doubles.
# Formula: multiplier = 1 + CONFIDENCE_NOISE_FACTOR * (100 - confidence) / 50
CONFIDENCE_NOISE_FACTOR = 1.5

# --- Overtake calibration (retuned 2026-06-28 on 7 rounds of F1 Fantasy
# overtake data: overtakes.csv joined to starting grid, normal-track rounds
# R1/2/3/6/7/9, Monaco R8 EXCLUDED so its overtake_multiplier doesn't
# double-damp). The old R1-R2 bases assumed overtakes ramp toward the back and
# over-predicted total field passes by ~2.4x (262 vs observed ~111/race).
# Reality: overtakes are roughly FLAT (~5) across the grid — even front-runners
# rack up sensor-counted passes (DRS trains, recoveries, lapped traffic).
# Model: overtakes = base[bucket] + max(0, positions_gained), so each base is
# (mean overtakes - mean positions gained) for that bucket. Predicted total
# under this model ~112/race, matching observed ~111.
OVERTAKE_BASE = {
    "front": 6,       # Grid P1-3:  obs mean 6.11, gp 0.17 (n=18)
    "upper_mid": 4,   # Grid P4-6:  obs mean 4.72, gp 0.78 (n=18)
    "mid": 4,         # Grid P7-12: obs mean 5.28, gp 1.39 (n=36)
    "back": 2,        # Grid P13+:  obs mean 4.70, gp 2.70 (n=60)
}

# Standard deviation as fraction of mean (coefficient of variation). Observed
# per-driver CV is high (~0.7-0.9), but 0.35 is kept deliberately tight here:
# the driver-history blend (below) supplies most of the per-driver variance,
# and this CV only governs the no-history fallback.
OVERTAKE_CV = 0.35

# --- Sprint overtake calibration (retuned 2026-06-28 on 3 sprints: internal
# R2/R6/R7, overtakes.csv sprint_overtakes joined to sprint grid, n=66). Same
# base + max(0, positions_gained) model as the race. Sprints see fewer passes
# (shorter, less DRS-train chaos) and are flatter still (~3).
SPRINT_OVERTAKE_BASE = {
    "front": 2,       # obs mean 2.22, gp 0.22 (n=9)
    "upper_mid": 2,   # obs mean 3.00, gp 1.00 (n=9)
    "mid": 3,         # obs mean 3.17, gp 0.33 (n=18)
    "back": 2,        # obs mean 3.77, gp 2.17 (n=30)
}
SPRINT_OVERTAKE_CV = 0.45  # Higher CV in sprints (more volatile, fewer laps)

# --- Teammate correlation (Fix 1.2) ---
# ~35% of position variance is shared between teammates (team setup, car issues)
# and ~65% is individual (driver skill, luck, errors).
TEAMMATE_CORRELATION_ALPHA = 0.35

# --- Grid-conditioned race sampling: INVESTIGATED + REJECTED 2026-07-03 ---
# Idea: within each sim, blend the race score toward THIS sim's sampled grid
# (race_score = (1-a)*race_raw_z + a*grid_z) so the finish tracks the start,
# instead of drawing quali and race from independent noise. Swept a in
# {0,0.2,0.35,0.5,0.65} through the re-forecast gate (backtest_forecast.py
# --reforecast): NULL RESULT — driver rho 0.574->0.575, MAE 12.61->12.52 (within
# sim noise), coverage flat, constructor bias slightly worse. Root cause: the
# race model (race_fp) already uses quali_position/grid_advantage as features, so
# race_raw already encodes the grid; and the rho~0.57 ceiling is the MODEL's
# ordering, not the MC's sampling — an 08 change can't lift a 06 limitation. Not
# shipped. The real MC-layer lever is CI coverage on chaotic rounds (see below).

# --- Chaos-aware position noise (2026-07-03) ---
# CI coverage is fine on clean rounds (Suzuka/Austria 100%) but far too low on
# CHAOTIC ones (Monaco 46%, sprint weekends 64-68%): big surprises fall outside
# the P5-P95 band because the noise is calibrated to the average round. Widen the
# position noise by a per-round chaos factor built from track + format signals
# that empirically separate the low-coverage rounds: sprint format, safety-car
# probability, and overtaking difficulty (Monaco's extreme value). alpha-style
# strength is env-overridable (MC_CHAOS_STRENGTH) so the backtest gate can sweep.
import os as _os
MC_CHAOS_TUNABLES = {
    # 2.0 chosen on the re-forecast gate: driver coverage 78%->86%, constructor
    # 81%->88%, MAE slightly improved, rho held; clean rounds untouched (chaos~0).
    # Beyond 2.0 driver coverage plateaus on the R8 Monaco model-miss outlier.
    "strength": float(_os.environ.get("MC_CHAOS_STRENGTH", "2.0")),
    "w_sprint": 0.50,   # sprint weekends: less practice, more variance
    "w_sc": 0.45,       # safety-car probability (normalized)
    "w_ovt": 0.30,      # overtaking difficulty (Monaco = 10, extreme)
    "sc_pivot": 4.0, "sc_span": 5.0,     # SC 4->0 .. 9->1
    "ovt_pivot": 6.0, "ovt_span": 4.0,   # ovt 6->0 .. 10->1
    "score_cap": 1.0,   # max chaos score before strength
    "quali_factor": 0.5,  # quali noise widened at half the race amount
}


def compute_chaos_noise_mult(circuit_id: str, is_sprint: bool) -> float:
    """Race-noise multiplier (>=1) for an unpredictable round. 1.0 = clean."""
    from config.track_classifications import TRACK_DATABASE
    t = MC_CHAOS_TUNABLES
    tf = TRACK_DATABASE.get(circuit_id, {})
    sc = float(tf.get("safety_car_probability", 5))
    ovt = float(tf.get("overtaking_difficulty", 5))
    sc_norm = min(max((sc - t["sc_pivot"]) / t["sc_span"], 0.0), 1.0)
    ovt_norm = min(max((ovt - t["ovt_pivot"]) / t["ovt_span"], 0.0), 1.0)
    chaos = (t["w_sprint"] * (1.0 if is_sprint else 0.0)
             + t["w_sc"] * sc_norm + t["w_ovt"] * ovt_norm)
    chaos = min(chaos, t["score_cap"])
    return 1.0 + t["strength"] * chaos

# --- Correlated DNF modeling (Fix 1.5) ---
# Trimmed 2026-06-05 (0.30 -> 0.15), then VALIDATED empirically 2026-06-15:
# across 2020-2026, P(teammate DNF | this car DNF) = 0.198 vs a 0.136 base — a
# modest 1.46x lift (only 2.7% of team-races are double-DNFs). The current 0.15
# setting (plus the incident mechanism) reproduces roughly that, so the dampening
# was right and no change is warranted. NOTE on cause-gating: ideally only shared
# CAR/mechanical failures would correlate (not a team-mate's solo crash), but that
# is DATA-BLOCKED — Jolpica AND FastF1 report every 2026 DNF as a generic
# "Retired" with no cause, so mechanical-vs-collision can't be distinguished
# without a hand-curated cause seed. The blunt all-cause 0.15 is the honest
# setting until such a seed exists.
TEAM_DNF_CORRELATION = 0.22  # base P(teammate elevated | one DNFs) for a FULLY-
#  mechanical failure. Scaled per sim by the DNF-ing car's mechanical share
#  (see load_mechanical_shares) so a team-mate's CRASH does not raise the other
#  car's risk — only shared car/PU failures do. 0.22 * the ~0.68 field-average
#  mechanical share ~= the 0.15 that reproduced the empirical 0.198 teammate
#  conditional, so the field-average correlation is preserved while it's
#  redistributed toward mechanically-fragile cars. Cause data: 2022 raw + the
#  hand-curated data/seed/dnf_causes_2026.json.
INCIDENT_DNF_BOOST = 0.012   # Base probability of a multi-car incident per sim
DNF_MECH_SHARE_DEFAULT = 0.68  # field-average mechanical share of DNFs (fallback)

# --- DNF severity + retiree overtakes (re-fit 2026-07-02 on corrected actuals) ---
# When a driver is sampled as a DNF, the race component is the FULL -20 penalty
# PLUS the overtake points they banked before retiring. The corrected R1-R10
# actuals (32 true-DNF driver-rounds) show the -20 is applied in full every time
# (severity is a constant 1.0, std 0) — the real spread in DNF outcomes comes
# entirely from the retiree OVERTAKE count (mean 3.6, std 3.2, range 0-16), not a
# severity multiplier. So severity is now essentially fixed and the spread is
# supplied by sampling retiree overtakes (RETIREE_OT_MEAN/STD from fantasy_scoring).
# The old severity std of 0.30 (+/-6 pts on -20) was both too negative (ignored the
# +3.6 overtake credit) and too wide; this matches the data far better.
MC_DNF_SEVERITY = {
    "mean": 1.0,
    "std": 0.05,   # -20 is fixed in official scoring; tiny residual for the unseen
    "min": 0.85,   # (we can't observe partial/late-DNF running from results alone)
    "max": 1.15,
}


# ==============================================================================
# Weather widening (Level 3 Option B)
# ==============================================================================
# Conditionally widen position noise + DNF rate and apply per-driver wet/cold
# perturbations based on weather.json forecast for the race session.
#
# Design notes (see docs/WEATHER_LEVEL3_IMPLEMENTATION_PLAN.md):
#   - Mean expected_points is the MC mean — widening noise alone doesn't shift
#     the headline number. But wet_skill / cold_skill perturbations DO shift
#     individual driver means (a wet-strong driver should genuinely score more
#     on a rain race). The "conservative bias" comes from:
#       (a) wider downside band (P5 drops) on every driver — visible on cards
#       (b) higher DNF rate (genuinely true historically: 15.3% wet vs 12.2% dry)
#   - Perturbations are applied in z-score space (raw scores normalized by
#     run_simulations) so the magnitudes here are in std-units, not raw points.
#   - Total per-driver perturbation magnitude capped at ±0.4 std-units to
#     prevent runaway when wet + cold both hit (rare but real, e.g. Imola 2022).

MC_WEATHER_TUNABLES = {
    # Per rain risk bucket: (position_noise_mult, dnf_rate_mult, wet_skill_perturb_weight)
    # The wet_skill weight is the z-score-space coefficient applied to
    # (wet_skill - 5), so a wet_skill=10 driver in HIGH rain gets +0.30 boost.
    "rain": {
        "NONE":   {"noise_mult": 1.00, "dnf_mult": 1.00, "wet_weight": 0.00},
        # LOW is a low-probability / early-forecast bucket (e.g. ~30% race-day
        # rain, often days out and likely to firm up dry). Kept a light touch so
        # a small chance of rain doesn't materially inflate the CI; real widening
        # is reserved for MEDIUM/HIGH where rain is genuinely likely.
        # Historical wet races show ~1.23x dry DNF incidence and only a modest
        # increase in grid-to-finish movement. Forecast buckets are mixtures of
        # wet/dry outcomes, so their multipliers stay below (or at HIGH, close
        # to) that observed full-wet uplift. This also removes the former cliff
        # where a 50% / 0.0mm forecast jumped straight to 1.90x DNF risk.
        "LOW":    {"noise_mult": 1.02, "dnf_mult": 1.05, "wet_weight": 0.01},
        "MEDIUM": {"noise_mult": 1.08, "dnf_mult": 1.13, "wet_weight": 0.03},
        "HIGH":   {"noise_mult": 1.15, "dnf_mult": 1.25, "wet_weight": 0.05},
    },
    # Per air-temp bucket (Celsius): cold_skill weight only. Cold doesn't widen
    # noise (cold races aren't more chaotic on average, just different in pace).
    "cold_weight_by_air_temp": [
        (-99.0, 12.0, 0.05),   # very cold (<12C)
        (12.0,  18.0, 0.03),   # cold (12-18C)
        (18.0,  22.0, 0.01),   # cool (18-22C)
        (22.0,  99.0, 0.00),   # neutral / warm
    ],
    # Cap on absolute per-driver perturbation magnitude (z-score units).
    "max_perturb_zscore": 0.40,
    # Cap on DNF probability after multiplier (avoid absurd 100% DNF predictions
    # even in worst-case scenarios).
    "max_dnf_prob": 0.60,
}


def load_weather_for_mc(round_num: int) -> dict:
    """Read web/public/data/weather.json and resolve MC weather adjustments.

    Returns a dict with:
        rain_risk:           NONE|LOW|MEDIUM|HIGH (or NONE if forecast missing)
        race_air_temp:       float or None
        noise_mult:          position noise multiplier (>=1)
        dnf_mult:            DNF probability multiplier (>=1)
        wet_weight:          per-driver wet_skill perturbation coefficient
        cold_weight:         per-driver cold_skill perturbation coefficient
        is_active:           True if any adjustment is non-neutral
        source:              weather.json last_updated timestamp (or "missing")
    """
    weather_path = WEB_DATA_DIR / "weather.json"
    result = {
        "rain_risk": "NONE",
        "race_air_temp": None,
        "noise_mult": 1.0,
        "dnf_mult": 1.0,
        "wet_weight": 0.0,
        "cold_weight": 0.0,
        "is_active": False,
        "source": "missing",
        "overall_rain_risk": None,
    }
    if not weather_path.exists():
        return result
    try:
        with open(weather_path) as f:
            wjson = json.load(f)
    except (json.JSONDecodeError, OSError):
        return result

    # Sanity check: weather file is for this round
    wr = wjson.get("round")
    if wr is not None and wr != round_num:
        # Stale weather (different round) — don't apply
        return result

    result["source"] = wjson.get("last_updated") or "unknown"
    result["round"] = wr
    result["forecast_snapshot_id"] = wjson.get("forecast_snapshot_id")
    result["overall_rain_risk"] = wjson.get("overall_rain_risk")

    # Find the Race session specifically
    race_session = None
    for sess in wjson.get("sessions", []) or []:
        name = (sess.get("name") or "").lower()
        if "race" in name and "sprint" not in name:
            race_session = sess
            break

    if race_session is None:
        return result

    # Race-session rain risk takes precedence over overall_rain_risk (sometimes
    # only practice was wet but race forecast is dry).
    race_risk = (race_session.get("rain_risk") or "NONE").upper()
    if race_risk not in ("NONE", "LOW", "MEDIUM", "HIGH"):
        race_risk = "NONE"
    result["rain_risk"] = race_risk
    result["race_rain_probability"] = race_session.get("rain_probability")

    rain_cfg = MC_WEATHER_TUNABLES["rain"][race_risk]
    result["noise_mult"] = rain_cfg["noise_mult"]
    result["dnf_mult"] = rain_cfg["dnf_mult"]
    result["wet_weight"] = rain_cfg["wet_weight"]

    # Cold weight from air temp bucket
    air_t = race_session.get("avg_temp")
    if air_t is not None:
        result["race_air_temp"] = float(air_t)
        for lo, hi, w in MC_WEATHER_TUNABLES["cold_weight_by_air_temp"]:
            if lo <= air_t < hi:
                result["cold_weight"] = w
                break

    result["is_active"] = (
        result["noise_mult"] != 1.0
        or result["dnf_mult"] != 1.0
        or result["wet_weight"] != 0.0
        or result["cold_weight"] != 0.0
    )
    return result


def compute_weather_perturbations(
    abbrevs: np.ndarray,
    constructors: np.ndarray,
    abbrev_to_driver_id: dict[str, str],
    weather: dict,
) -> np.ndarray:
    """Per-driver score perturbation (z-score units) from wet + cold skills.

    Capped at ±MC_WEATHER_TUNABLES['max_perturb_zscore'] per driver. Returns a
    1-D array shape (n_drivers,) added to normalized race/sprint raw scores
    before noise sampling.
    """
    n = len(abbrevs)
    if not weather["is_active"]:
        return np.zeros(n)

    cap = MC_WEATHER_TUNABLES["max_perturb_zscore"]
    wet_w = weather["wet_weight"]
    cold_w = weather["cold_weight"]

    perturbs = np.zeros(n)
    for i, ab in enumerate(abbrevs):
        # Wet perturbation (per-driver)
        driver_id = abbrev_to_driver_id.get(ab, ab)
        wet_skill = get_driver_wet_skill(driver_id)
        # Cold perturbation (per-constructor)
        cold_skill = get_constructor_cold_skill(constructors[i])

        p = wet_w * (wet_skill - 5.0) + cold_w * (cold_skill - 5.0)
        # Cap magnitude
        if p > cap:
            p = cap
        elif p < -cap:
            p = -cap
        perturbs[i] = p
    return perturbs


# ==============================================================================
# Calibration loading
# ==============================================================================

def load_prediction_phase(round_num: int) -> str:
    """Resolve the predictor phase from the sidecar written by script 06."""
    path = (
        PREDICTIONS_DIR
        / f"round{round_num}"
        / "prediction_metadata.json"
    )
    if path.exists():
        try:
            with open(path) as f:
                phase = json.load(f).get("phase")
            if phase in {"pre_fp", "post_fp", "post_quali"}:
                return phase
        except (OSError, json.JSONDecodeError):
            pass
    return "post_fp"


def load_calibration(
    round_num: int | None = None,
    phase: str | None = None,
) -> dict:
    """Load calibration parameters from data/seed/mc_calibration.json.

    Returns dict with noise_multiplier (default 1.0) and optional bias correction.
    The calibration is produced by calibrate_confidence.py which compares
    MC predictions against actual results across completed rounds.

    When a round_num is supplied and per-round calibration is available for a
    *similar* (not necessarily identical) round, the global multiplier is used
    as the default but can be overridden by the per-round entry. For the target
    round itself we never use its own calibration (that would leak future data),
    so the lookup only matches rounds strictly earlier than round_num.
    """
    path = SEED_DIR / "mc_calibration.json"
    if not path.exists():
        return {"noise_multiplier": 1.0, "bias_correction": 0.0, "source": "default"}
    with open(path) as f:
        raw = json.load(f)

    if raw.get("schema_version") == 2:
        selected_phase = phase or raw.get("default_phase", "post_fp")
        cal = raw.get("phases", {}).get(selected_phase)
        if not isinstance(cal, dict):
            return {
                "noise_multiplier": 1.0,
                "bias_correction": 0.0,
                "source": f"default_missing_phase:{selected_phase}",
                "calibration_phase": selected_phase,
            }
        calibration_phase = selected_phase
    else:
        # Backward-compatible read only. New calibrations are always phase-safe.
        cal = raw
        calibration_phase = "legacy_mixed"

    # Per-tier bias dict (front / midfield / back). calibrate_confidence.py
    # writes these alongside the global bias because front-runners are
    # systematically more over-predicted than back-markers. Applying a tier-
    # specific correction is more accurate than the global value. Fallback to
    # global bias if per_tier is missing or empty.
    per_tier = cal.get("per_tier") or {}
    per_tier_bias = {
        tier: float(per_tier[tier].get("bias", cal.get("bias_correction", 0.0)))
        for tier in ("front", "midfield", "back")
        if tier in per_tier
    }

    result = {
        "noise_multiplier": cal.get("noise_multiplier", 1.0),
        "bias_correction": cal.get("bias_correction", 0.0),
        "per_tier_bias": per_tier_bias,
        "n_rounds": cal.get("n_rounds", 0),
        "coverage_90": cal.get("coverage_90", None),
        "source": "global",
        "calibration_phase": calibration_phase,
    }

    # Version-2 calibration stores cumulative snapshots. Select the latest one
    # ending STRICTLY before the target round. Averaging independently clamped
    # per-round multipliers is statistically invalid and can let later rounds
    # leak into a historical replay.
    if round_num is not None and isinstance(cal.get("cumulative"), list):
        eligible = [
            entry
            for entry in cal["cumulative"]
            if entry.get("through_round") is not None
            and int(entry["through_round"]) < int(round_num)
        ]
        if eligible:
            selected = max(
                eligible,
                key=lambda entry: int(entry["through_round"]),
            )
            result["noise_multiplier"] = float(
                selected.get("noise_multiplier", 1.0)
            )
            result["bias_correction"] = float(
                selected.get("bias_correction", 0.0)
            )
            result["n_rounds"] = int(selected.get("n_rounds", 0))
            result["coverage_90"] = selected.get("coverage_90")
            result["per_tier_bias"] = {
                tier: float(values.get("bias", 0.0))
                for tier, values in (selected.get("per_tier") or {}).items()
            }
            result["source"] = (
                f"cumulative_through_R{selected['through_round']}"
            )
    return result


# ==============================================================================
# Data loading
# ==============================================================================

def load_predictions(round_num: int) -> pd.DataFrame:
    """Load ML predictions for a round."""
    path = PREDICTIONS_DIR / f"round{round_num}" / "predictions.parquet"
    if not path.exists():
        raise FileNotFoundError(f"No predictions found at {path}")
    return pd.read_parquet(path)


def load_fantasy_points(round_num: int) -> pd.DataFrame:
    """Load deterministic fantasy points (for DNF probabilities etc.)."""
    path = PREDICTIONS_DIR / f"round{round_num}" / "fantasy_points.parquet"
    if not path.exists():
        raise FileNotFoundError(f"No fantasy points found at {path}")
    return pd.read_parquet(path)


def load_driver_prices(round_num: int | None = None) -> dict[str, float]:
    """Load current Fantasy prices by active round asset ID."""
    driver_prices, _ = load_fantasy_price_maps(round_num=round_num)
    return driver_prices


def load_constructor_prices(round_num: int | None = None) -> dict[str, float]:
    """Load current Fantasy constructor prices by constructor ID."""
    _, constructor_prices = load_fantasy_price_maps(round_num=round_num)
    return constructor_prices


def load_drivers_info(round_num: int | None = None, year: int = CURRENT_SEASON) -> dict:
    """Load active driver asset metadata keyed by Fantasy asset ID.

    With no round argument this preserves the legacy canonical seed behavior;
    the MC entry point passes the target round so constructor aggregation uses
    the correct R14 seat pairing.
    """
    if round_num is None:
        return load_seed_driver_map()
    return {
        asset["asset_id"]: {
            **asset,
            # aggregate_constructors historically uses driver_id for its
            # abbreviation key; make the round-scoped asset explicit there.
            "driver_id": asset["asset_id"],
            "abbreviation": asset["asset_id"],
        }
        for asset in active_driver_assets(round_num, year)
    }


def load_constructors_info() -> dict:
    """Load constructor seed data keyed by constructor_id."""
    return load_seed_constructor_map()


def load_mechanical_shares(driver_id_list: list[str],
                           default: float = DNF_MECH_SHARE_DEFAULT) -> np.ndarray:
    """Per-driver share of DNFs that are mechanical (vs crash/incident).

    Returns an array aligned to driver_id_list (Jolpica ids). Used to gate the
    teammate DNF correlation: only a mechanical failure (shared car/PU) should
    elevate the team-mate's risk, not a solo crash. Computed from the latest
    rolling rates in model_rows (roll_mech_dnf_rate_5 / roll_dnf_rate_5), shrunk
    toward the field-average prior for stability; missing/thin history falls back
    to the default. Cause labels come from 2022 raw + dnf_causes_{year}.json.
    """
    shares = np.full(len(driver_id_list), float(default))
    path = JOLPICA_MODEL_ROWS_DIR / "all_model_rows.parquet"
    if not path.exists():
        return shares
    try:
        mr = pd.read_parquet(path, columns=[
            "season", "round", "driver_id",
            "roll_dnf_rate_5", "roll_mech_dnf_rate_5_driver",
        ])
    except Exception:
        return shares
    latest = mr.sort_values(["season", "round"]).groupby("driver_id").last()
    for i, did in enumerate(driver_id_list):
        if did in latest.index:
            tot = latest.loc[did, "roll_dnf_rate_5"]
            mech = latest.loc[did, "roll_mech_dnf_rate_5_driver"]
            if pd.notna(tot) and tot > 0.01 and pd.notna(mech):
                raw = mech / tot
                # 70% driver signal, 30% prior — small DNF samples are noisy
                shares[i] = float(np.clip(0.7 * raw + 0.3 * default, 0.0, 1.0))
    return shares


def load_overtake_history() -> dict:
    """Load manual overtake data from data/seed/overtakes.csv.

    Returns dict keyed by driver_id with:
      - avg_overtakes: mean overtakes per race
      - avg_pos_gained: mean positions gained per race
      - avg_pos_lost: mean positions lost per race
      - races: number of data points
    """
    path = SEED_DIR / "overtakes.csv"
    if not path.exists():
        print(f"  No overtake history found at {path}")
        return {}

    df = pd.read_csv(path)
    # Drop rows where overtakes_made is empty (unfilled)
    df = df.dropna(subset=["overtakes_made"])
    if df.empty:
        print(f"  Overtakes CSV exists but has no filled data yet")
        return {}

    result = {}
    for driver_id, grp in df.groupby("driver_id"):
        entry = {
            "avg_overtakes": grp["overtakes_made"].mean(),
            "avg_pos_gained": grp["positions_gained"].mean() if "positions_gained" in grp.columns else 0,
            "avg_pos_lost": grp["positions_lost"].mean() if "positions_lost" in grp.columns else 0,
            "races": len(grp),
        }
        # Sprint data (optional columns)
        if "sprint_overtakes" in grp.columns:
            sprint_data = grp["sprint_overtakes"].dropna()
            sprint_data = sprint_data[sprint_data > 0]  # Only count rounds with actual sprint data
            entry["avg_sprint_overtakes"] = sprint_data.mean() if len(sprint_data) > 0 else 0
        if "sprint_positions_gained" in grp.columns:
            entry["avg_sprint_pos_gained"] = grp["sprint_positions_gained"].dropna().mean()
        if "sprint_positions_lost" in grp.columns:
            entry["avg_sprint_pos_lost"] = grp["sprint_positions_lost"].dropna().mean()
        result[driver_id] = entry

    print(f"  Loaded overtake history for {len(result)} drivers ({int(df['round'].max())} rounds)")
    return result


# ==============================================================================
# Simulation engine
# ==============================================================================

def sample_positions(raw_scores: np.ndarray, noise_base: float,
                     confidences: np.ndarray, rng: np.random.Generator,
                     constructor_ids: np.ndarray | None = None,
                     team_shocks: np.ndarray | None = None,
                     asset_noise_multipliers: np.ndarray | None = None) -> np.ndarray:
    """Sample a full grid of positions by adding noise to raw model scores.

    This naturally enforces the constraint that each position is used exactly
    once (since we re-rank after adding noise).

    Noise is scaled by confidence:
      multiplier = 1 + CONFIDENCE_NOISE_FACTOR * (100 - confidence) / 50
      At conf=91 (with FP data): multiplier ≈ 1.3 -> tight predictions
      At conf=67 (no FP data):   multiplier ≈ 2.0 -> wider uncertainty

    When team_shocks is provided, noise is split into a shared team component
    (~35%) and an individual component (~65%), creating realistic teammate
    correlation.

    Args:
        raw_scores: Continuous model output scores (higher = better, XGBRanker relevance)
        noise_base: Base standard deviation of the noise (from calibration)
        confidences: Per-driver confidence scores (0-100)
        rng: Random number generator
        constructor_ids: Per-driver constructor IDs (for team correlation)
        team_shocks: Pre-sampled per-driver team shock values (or None)

    Returns:
        Array of sampled positions (1-indexed, each position used once)
    """
    n = len(raw_scores)
    # Scale noise inversely with confidence
    confidence_multipliers = 1.0 + CONFIDENCE_NOISE_FACTOR * (100.0 - confidences) / 50.0
    if asset_noise_multipliers is not None:
        # Substitution assets have no same-seat evidence before FP1.  Their
        # explicit multiplier widens only their own distribution and leaves
        # the calibrated field noise untouched.
        confidence_multipliers = confidence_multipliers * np.asarray(
            asset_noise_multipliers, dtype=float
        )

    if team_shocks is not None:
        # Team-correlated noise: shared team component + individual component
        individual_noise = rng.normal(0, noise_base * (1 - TEAMMATE_CORRELATION_ALPHA), size=n) * confidence_multipliers
        noise = team_shocks + individual_noise
    else:
        noise = rng.normal(0, noise_base, size=n) * confidence_multipliers

    perturbed = raw_scores + noise
    # Rank to get positions (1-based)
    # Higher raw score = better (P1) for XGBRanker, so negate before argsort
    order = (-perturbed).argsort()
    positions = np.empty(n, dtype=int)
    positions[order] = np.arange(1, n + 1)
    return positions


def classified_positions(positions: np.ndarray, retired: np.ndarray) -> np.ndarray:
    """Close up a 1-based running order behind retirements.

    Survivors move up one place for every retired car ahead of them. Retired
    cars keep the field-size sentinel used by the scoring step.
    """
    if not retired.any():
        return positions
    n = len(positions)
    holes = np.zeros(n + 1, dtype=int)
    holes[positions[retired]] = 1
    finish = positions - holes.cumsum()[positions]
    finish[retired] = n
    return finish


def sample_dotd_favourite(winner_idx: list[int | None], dnf_mask: np.ndarray,
                          rng: np.random.Generator) -> int:
    """Return a past Driver of the Day winner's index, or -1 for no fan-vote pick.

    One draw from earlier winners plus DOTD_PRIOR_VOTES votes for the
    position-based heuristic, so fan favourites gain weight as the season's
    awards accumulate. Winners who retired or are not entered return -1.
    """
    if not winner_idx:
        return -1
    pick = int(rng.integers(0, len(winner_idx) + DOTD_PRIOR_VOTES))
    if pick >= len(winner_idx):
        return -1
    idx = winner_idx[pick]
    return -1 if idx is None or dnf_mask[idx] else idx


def distribution_bins(pts: np.ndarray, n_bins: int = 20) -> list[float]:
    """Mean of each equal-probability slice, worst to best.

    A compact outline of the simulated scores. The site uses it to value No
    Negative on outcomes instead of clamping the average.
    """
    return [round(float(b.mean()), 1) for b in np.array_split(np.sort(pts), n_bins)]


def sample_overtakes(grid_positions: np.ndarray, race_positions: np.ndarray,
                     dnf_mask: np.ndarray, rng: np.random.Generator,
                     is_sprint: bool = False,
                     driver_ids: list[str] | None = None,
                     overtake_history: dict | None = None,
                     overtake_mult: float = 1.0) -> np.ndarray:
    """Sample overtake counts for each driver.

    Uses driver-specific overtake history from data/seed/overtakes.csv when
    available. Falls back to grid-bucket estimates calibrated from OpenF1 data.

    When driver history is available:
      - Mean = driver's actual average overtakes per race
      - Std = 30% of mean (tight) since we have real data
      - Adjusted for simulated position change vs their typical gains

    When no history available:
      - Uses grid-bucket base + positions gained (bases calibrated as mean
        overtakes minus mean gains per bucket, so unbiased at the mean)
      - Distribution: Normal with CV from actual data
    """
    n = len(grid_positions)
    overtakes = np.zeros(n, dtype=int)

    base_map = SPRINT_OVERTAKE_BASE if is_sprint else OVERTAKE_BASE
    cv = SPRINT_OVERTAKE_CV if is_sprint else OVERTAKE_CV

    for i in range(n):
        if dnf_mask[i]:
            overtakes[i] = 0
            continue

        grid = grid_positions[i]
        if grid <= 3:
            bucket = "front"
        elif grid <= 6:
            bucket = "upper_mid"
        elif grid <= 12:
            bucket = "mid"
        else:
            bucket = "back"

        # Grid-bucket estimate (always computed as baseline).
        # overtakes = base[bucket] + positions gained (bases are calibrated as
        # mean overtakes minus mean gains, so this is unbiased at the mean).
        base = base_map[bucket]
        pos_gained = max(0, grid - race_positions[i])
        bucket_ot = base + pos_gained

        # Check for driver-specific overtake data
        driver_id = driver_ids[i] if driver_ids else None
        hist = overtake_history.get(driver_id) if (overtake_history and driver_id) else None

        if hist and hist["races"] >= 1:
            # Blend driver history with bucket estimate
            # Weight driver data more as we get more races
            # At 2 races: 50% driver, 50% bucket
            # At 5 races: 80% driver, 20% bucket
            n_races = hist["races"]
            driver_weight = min(0.3 + n_races * 0.1, 0.85)

            driver_avg_ot = hist["avg_overtakes"]
            driver_avg_gained = hist["avg_pos_gained"]

            # Adjust driver average for this sim's position change vs typical
            sim_gained = max(0, grid - race_positions[i])
            gain_diff = sim_gained - max(0, driver_avg_gained)
            adjusted_driver_ot = max(0, driver_avg_ot + gain_diff * 0.5)

            if is_sprint:
                # Use sprint-specific data if available
                sprint_avg = hist.get("avg_sprint_overtakes", 0)
                if sprint_avg > 0:
                    adjusted_driver_ot = sprint_avg
                else:
                    adjusted_driver_ot *= 0.45

            expected_ot = driver_weight * adjusted_driver_ot + (1 - driver_weight) * bucket_ot
            # Wider std early on since small sample
            cv_adj = max(0.25, 0.45 - n_races * 0.03)
            std = max(1.5, expected_ot * cv_adj)
        else:
            expected_ot = bucket_ot
            std = max(1.5, expected_ot * cv)

        # overtake_mult (<=1) damps overtakes on hard-to-pass circuits (Monaco)
        sampled = rng.normal(expected_ot, std) * overtake_mult
        # Cap at 30 as a safety bound — real-world per-race per-driver overtakes
        # rarely exceed ~15 even in chaos races; 30 protects against noise tail
        # samples from producing absurd fantasy point totals.
        overtakes[i] = min(max(0, round(sampled)), 30)

    return overtakes


def sample_fastest_lap(race_positions: np.ndarray, dnf_mask: np.ndarray,
                       rng: np.random.Generator) -> int:
    """Sample which driver gets fastest lap.

    Probability weighted by race position (front-runners more likely).
    Returns index of the driver with fastest lap, or -1 if none.
    """
    n = len(race_positions)
    weights = np.zeros(n)
    for i in range(n):
        if dnf_mask[i]:
            continue
        pos = race_positions[i]
        if pos <= 3:
            weights[i] = 0.25
        elif pos <= 6:
            weights[i] = 0.12
        elif pos <= 10:
            weights[i] = 0.05
        else:
            weights[i] = 0.02

    total = weights.sum()
    if total == 0:
        return -1

    weights /= total
    return rng.choice(n, p=weights)


def sample_dotd(race_positions: np.ndarray, grid_positions: np.ndarray,
                dnf_mask: np.ndarray, rng: np.random.Generator) -> int:
    """Sample Driver of the Day.

    DOTD tends to go to drivers who made big gains or had impressive drives.
    Weight by combination of finishing position and positions gained.
    """
    n = len(race_positions)
    weights = np.zeros(n)
    for i in range(n):
        if dnf_mask[i]:
            continue
        pos = race_positions[i]
        gained = max(0, grid_positions[i] - pos)

        # Base weight from finishing position
        if pos <= 3:
            base_w = 0.15
        elif pos <= 6:
            base_w = 0.08
        elif pos <= 10:
            base_w = 0.05
        else:
            base_w = 0.02

        # Bonus for big gainers
        gain_bonus = gained * 0.02
        weights[i] = base_w + gain_bonus

    total = weights.sum()
    if total == 0:
        return -1

    weights /= total
    return rng.choice(n, p=weights)


def calc_driver_fantasy_points_sim(
    quali_pos: int,
    race_pos: int,
    grid_pos: int,
    overtakes: int,
    is_fastest_lap: bool,
    is_dotd: bool,
    is_dnf: bool,
    is_sprint_weekend: bool,
    sprint_pos: int = 0,
    sprint_grid: int = 0,
    sprint_overtakes: int = 0,
    sprint_fastest_lap: bool = False,
    sprint_dnf: bool = False,
    dnf_severity: float = DNF_EXPECTED_PENALTY_FACTOR,
    quali_points_override: float | None = None,
) -> dict:
    """Calculate full fantasy points for a single driver in one simulation."""

    # Qualifying points
    quali_pts = QUALIFYING_POSITION_POINTS.get(quali_pos, 0)
    if quali_points_override is not None:
        quali_pts = float(quali_points_override)

    # Race points
    if is_dnf:
        # DNF = full -20 penalty (severity ~1.0, essentially fixed) PLUS the
        # overtake points banked before retiring (`overtakes` is a retiree sample
        # from the caller). Matches the corrected official rule (R10 retirees
        # scored -20 + their overtakes). Quali points are kept (quali happened).
        overtake_pts = overtakes
        race_pts = RACE_DNF_DSQ_PENALTY * dnf_severity + overtake_pts
        race_finish_pts = 0
        pos_change_pts = 0
        fl_pts = 0
        dotd_pts = 0
    else:
        race_finish_pts = RACE_POSITION_POINTS.get(race_pos, 0)
        pos_change = grid_pos - race_pos
        pos_change_pts = pos_change  # +1/-1 per position
        overtake_pts = overtakes
        fl_pts = RACE_FASTEST_LAP_BONUS if is_fastest_lap else 0
        dotd_pts = RACE_DRIVER_OF_THE_DAY_BONUS if is_dotd else 0
        race_pts = race_finish_pts + pos_change_pts + overtake_pts + fl_pts + dotd_pts

    # Sprint points
    sprint_pts = 0
    if is_sprint_weekend:
        if sprint_dnf:
            sprint_pts = SPRINT_DNF_DSQ_PENALTY
        elif sprint_pos > 0:
            sprint_finish_pts = SPRINT_POSITION_POINTS.get(sprint_pos, 0)
            sprint_pos_change = sprint_grid - sprint_pos
            sprint_pts = (sprint_finish_pts + sprint_pos_change +
                         sprint_overtakes +
                         (SPRINT_FASTEST_LAP_BONUS if sprint_fastest_lap else 0))

    total = quali_pts + race_pts + sprint_pts

    return {
        "quali_pts": quali_pts,
        "race_pts": race_pts,
        "sprint_pts": sprint_pts,
        "total_pts": total,
        "race_finish_pts": race_finish_pts if not is_dnf else 0,
        "pos_change_pts": pos_change_pts if not is_dnf else 0,
        "overtake_pts": overtake_pts,  # retirees keep overtake credit
        "fl_pts": fl_pts if not is_dnf else 0,
        "dotd_pts": dotd_pts if not is_dnf else 0,
    }


def run_simulations(
    pred_df: pd.DataFrame,
    fantasy_df: pd.DataFrame,
    n_sims: int = DEFAULT_SIMULATIONS,
    seed: int = DEFAULT_SEED,
    is_sprint: bool = False,
    calibration: dict | None = None,
    weather: dict | None = None,
    overtake_mult: float = 1.0,
    position_noise_mult: float = 1.0,
    dotd_overrides: dict | None = None,
    chaos_mult: float = 1.0,
    dotd_winners: list[str] | None = None,
) -> dict:
    """Run Monte Carlo simulations and return aggregated results.

    Args:
        pred_df: Predictions DataFrame with raw model scores
        fantasy_df: Fantasy points DataFrame with dnf_probability etc.
        n_sims: Number of simulations to run
        seed: Random seed for reproducibility
        is_sprint: Whether this is a sprint weekend
        calibration: Dict with noise_multiplier and bias_correction from
                     calibrate_confidence.py. If None, uses defaults.
        dotd_winners: Driver codes that won Driver of the Day in earlier rounds.
                      None or empty uses the position-based heuristic alone.

    Returns:
        Dict with per-driver simulation statistics
    """
    rng = np.random.default_rng(seed)
    n_drivers = len(pred_df)

    # Handle different prediction formats (older rounds may lack some columns)
    # Get driver abbreviations
    if "driver_abbrev" in pred_df.columns:
        abbrevs = pred_df["driver_abbrev"].values
    else:
        # Fall back to fantasy_df which always has driver_abbrev
        # Match by driver_id
        id_to_abbrev = dict(zip(fantasy_df["driver_id"], fantasy_df["driver_abbrev"]))
        abbrevs = pred_df["driver_id"].map(id_to_abbrev).values

    constructors = pred_df["constructor_id"].values

    # Reapply known penalties to every sampled qualifying order. This preserves
    # qualifying uncertainty/points while ensuring race positions-gained,
    # overtakes and DOTD are measured from the penalized starting grid.
    grid_penalty_rules: dict[str, dict] = {}
    for idx, abbrev in enumerate(abbrevs):
        rule = {}
        if "grid_penalty_places" in pred_df.columns:
            value = pred_df.iloc[idx]["grid_penalty_places"]
            if pd.notna(value) and int(value) > 0:
                rule["places"] = int(value)
        if "grid_back_of_grid" in pred_df.columns:
            value = pred_df.iloc[idx]["grid_back_of_grid"]
            if pd.notna(value) and bool(value):
                rule["back_of_grid"] = True
        if rule.get("back_of_grid") and "grid_back_of_grid_order" in pred_df.columns:
            value = pred_df.iloc[idx]["grid_back_of_grid_order"]
            if pd.notna(value) and int(value) > 0:
                rule["back_of_grid_order"] = int(value)
        if rule:
            grid_penalty_rules[str(abbrev).upper()] = rule
    if grid_penalty_rules:
        print(f"  Grid penalties active in every simulation: {grid_penalty_rules}")

    # Post-qualifying mode: qualifying classification and the penalized starting
    # grid are known facts. Freeze both so the remaining uncertainty is race-only.
    fixed_quali_positions = None
    fixed_grid_positions = None
    fixed_quali_points = None
    if "actual_quali_position" in pred_df.columns:
        actual_quali = pd.to_numeric(
            pred_df["actual_quali_position"], errors="coerce"
        )
        if actual_quali.notna().all():
            fixed_quali_positions = actual_quali.astype(int).to_numpy()
            fixed_grid_positions = pd.to_numeric(
                pred_df["predicted_grid_position"], errors="raise"
            ).astype(int).to_numpy()
            print("  Post-quali mode: actual qualifying and starting grid fixed across sims")
            if 'actual_quali_points' in pred_df.columns and pred_df['actual_quali_points'].notna().all():
                fixed_quali_points = pred_df['actual_quali_points'].to_numpy(dtype=float)

    # Manual DOTD overrides: map jolpica driver_id -> sim index -> forced prob.
    # In each sim, with this probability we assign DOTD to that driver directly
    # (if they didn't DNF), otherwise the normal fan-weighted sample_dotd runs.
    # Lets a judgment call (e.g. home-hero fan favourite) flow into the MC mean,
    # which is what the site displays as expected points.
    dotd_force = {}
    if dotd_overrides:
        ids = pred_df["driver_id"].values
        for idx, did in enumerate(ids):
            if did in dotd_overrides:
                dotd_force[idx] = float(dotd_overrides[did])
        if dotd_force:
            print(f"  Manual DOTD overrides active: "
                  f"{ {pred_df['driver_id'].values[i]: p for i, p in dotd_force.items()} }")

    # Earlier winners this season as sim indices (None = not entered this round).
    index_by_code = {str(a).split("_")[0]: i for i, a in enumerate(abbrevs)}
    dotd_winner_idx = [index_by_code.get(code) for code in (dotd_winners or [])]

    # Get raw model scores (or synthesize from positions if not available)
    if "predicted_quali_raw" in pred_df.columns:
        quali_raw = pred_df["predicted_quali_raw"].values.astype(float)
        race_raw = pred_df["predicted_race_raw"].values.astype(float)
    else:
        # Older format: synthesize continuous scores from discrete positions
        # (negated: sample_positions ranks the highest score first)
        quali_raw = -pred_df["predicted_quali_position"].values.astype(float)
        race_raw = -pred_df["predicted_race_position"].values.astype(float)

    # Z-score normalize raw scores, preserving performance gaps.
    # Unlike quantile transform (which destroys gaps by mapping to uniform spacing),
    # z-score normalization keeps the relative gaps the model predicted while putting
    # scores on a consistent scale (mean=0, std=1).
    def normalize_scores(scores):
        """Z-score normalize raw model scores, preserving gaps."""
        mean = scores.mean()
        std = scores.std()
        if std < 1e-6:
            return scores - mean
        return (scores - mean) / std

    quali_raw = normalize_scores(quali_raw)
    race_raw = normalize_scores(race_raw)
    # NOTE: weather perturbations applied AFTER normalization (below) — they
    # are in z-score units, so adding them post-normalize keeps the magnitudes
    # interpretable. See compute_weather_perturbations.

    # Sprint raw scores: use dedicated sprint model scores when available
    sprint_raw = None
    if is_sprint:
        if "predicted_sprint_raw" in pred_df.columns:
            sprint_raw = normalize_scores(pred_df["predicted_sprint_raw"].values.astype(float))
            print(f"  Applied z-score normalization (preserving performance gaps, incl dedicated sprint model)")
        else:
            # Fallback: use race raw scores for sprint
            sprint_raw = race_raw.copy()
            print(f"  Applied z-score normalization (sprint using race model fallback)")
    else:
        print(f"  Applied z-score normalization (preserving performance gaps)")

    confidences = pred_df["confidence"].values.astype(float)
    if "asset_mc_noise_multiplier" in pred_df.columns:
        asset_noise_multipliers = pd.to_numeric(
            pred_df["asset_mc_noise_multiplier"], errors="coerce"
        ).fillna(1.0).to_numpy(dtype=float)
    else:
        asset_noise_multipliers = np.ones(n_drivers, dtype=float)
    if np.any(np.abs(asset_noise_multipliers - 1.0) > 1e-9):
        print(
            "  Seat-context MC widening active: "
            + ", ".join(
                f"{abbrev} x{mult:.2f}"
                for abbrev, mult in zip(abbrevs, asset_noise_multipliers)
                if abs(mult - 1.0) > 1e-9
            )
        )

    # Apply calibration noise multiplier
    cal = calibration or {"noise_multiplier": 1.0, "bias_correction": 0.0}
    noise_mult = cal.get("noise_multiplier", 1.0)
    cal_quali_noise = QUALI_NOISE_BASE * noise_mult
    cal_race_noise = RACE_NOISE_BASE * noise_mult
    if noise_mult != 1.0:
        cal_rounds = cal.get("n_rounds", "?")
        print(f"  Calibration applied: noise x{noise_mult:.3f} "
              f"(from {cal_rounds} rounds of data)")

    # Apply weather widening on top of calibration. Wet weekends widen position
    # noise + DNF rate; cold weekends only apply per-driver perturbations.
    wx = weather or {"is_active": False, "noise_mult": 1.0, "dnf_mult": 1.0,
                     "wet_weight": 0.0, "cold_weight": 0.0, "rain_risk": "NONE",
                     "race_air_temp": None}
    if wx["is_active"]:
        # Widen race noise (quali typically less affected by race-day rain, so
        # we apply a milder widening to quali — half the race widening above 1.0).
        quali_widen = 1.0 + (wx["noise_mult"] - 1.0) * 0.5
        cal_quali_noise *= quali_widen
        cal_race_noise *= wx["noise_mult"]
        # Compute per-driver perturbations once
        abbrev_to_id_for_weather = {}
        if "driver_id" in pred_df.columns:
            for _, prow in pred_df.iterrows():
                ab = prow.get("driver_abbrev", "")
                if ab:
                    abbrev_to_id_for_weather[ab] = prow["driver_id"]
        weather_perturbations = compute_weather_perturbations(
            abbrevs, constructors, abbrev_to_id_for_weather, wx,
        )
        # Apply DNF multiplier (capped to prevent absurd 100% DNF)
        dnf_cap = MC_WEATHER_TUNABLES["max_dnf_prob"]
        print(f"  Weather widening active: rain={wx['rain_risk']}, "
              f"air_temp={wx['race_air_temp']}C, "
              f"noise x{wx['noise_mult']:.2f}, DNF x{wx['dnf_mult']:.2f}, "
              f"wet_weight={wx['wet_weight']}, cold_weight={wx['cold_weight']}")
    else:
        weather_perturbations = np.zeros(n_drivers)
        dnf_cap = 0.95  # original cap when no weather

    # Track stickiness: hard-to-overtake circuits (e.g. Monaco) shuffle far less.
    # Tighten position noise on top of calibration + weather.
    if position_noise_mult != 1.0:
        cal_quali_noise *= position_noise_mult
        cal_race_noise *= position_noise_mult
        print(f"  Track position-noise damping: x{position_noise_mult:.2f}")

    # Chaos-aware widening: on unpredictable rounds (sprint / high-SC / Monaco)
    # the outcome spread is far larger than the calibrated noise, so CIs miss
    # (coverage 46% at Monaco). Widen AFTER the stickiness damping so a chaotic-
    # but-sticky track (Monaco) is widened net-up. Race full, quali at half.
    if chaos_mult != 1.0:
        cal_race_noise *= chaos_mult
        cal_quali_noise *= (1.0 + (chaos_mult - 1.0) * MC_CHAOS_TUNABLES["quali_factor"])
        print(f"  Chaos-aware noise widening: race x{chaos_mult:.2f}")

    # DNF probabilities from fantasy_df (matched by driver_abbrev)
    dnf_probs = np.zeros(n_drivers)
    fp_lookup = fantasy_df.set_index("driver_abbrev")
    for i, abbrev in enumerate(abbrevs):
        if abbrev in fp_lookup.index:
            dnf_probs[i] = fp_lookup.loc[abbrev, "dnf_probability"]

    # Apply weather perturbations and DNF widening
    if wx["is_active"]:
        race_raw = race_raw + weather_perturbations
        # Quali weather perturbations apply too but lighter (rain affects
        # qualifying less than the race for skilled drivers)
        quali_raw = quali_raw + (weather_perturbations * 0.5)
        if sprint_raw is not None:
            sprint_raw = sprint_raw + weather_perturbations
        dnf_probs = np.minimum(dnf_probs * wx["dnf_mult"], dnf_cap)
    else:
        # Honour existing cap behaviour
        dnf_probs = np.minimum(dnf_probs, dnf_cap)

    # Load driver-specific overtake history from seed data
    overtake_hist = load_overtake_history()
    # Map abbreviations to full driver_ids for overtake lookup
    abbrev_to_id = {}
    driver_info = load_drivers_info()
    for did, info in driver_info.items():
        abbrev_to_id[info.get("abbreviation", did)] = did
    # Also try pred_df driver_id column directly
    if "driver_id" in pred_df.columns:
        for i, row in pred_df.iterrows():
            abbrev_to_id[row.get("driver_abbrev", "")] = row["driver_id"]
    driver_id_list = [abbrev_to_id.get(a, a) for a in abbrevs]

    # Per-driver mechanical share of DNFs — gates teammate correlation so only
    # shared mechanical failures (not a team-mate's crash) elevate the other car.
    mech_shares = load_mechanical_shares(driver_id_list)

    # Storage for all simulation results
    all_total_pts = np.zeros((n_sims, n_drivers))
    all_quali_pts = np.zeros((n_sims, n_drivers))
    all_race_pts = np.zeros((n_sims, n_drivers))
    all_sprint_pts = np.zeros((n_sims, n_drivers))
    all_quali_pos = np.zeros((n_sims, n_drivers), dtype=int)
    all_grid_pos = np.zeros((n_sims, n_drivers), dtype=int)
    all_race_pos = np.zeros((n_sims, n_drivers), dtype=int)
    all_overtakes = np.zeros((n_sims, n_drivers), dtype=int)
    all_dnf = np.zeros((n_sims, n_drivers), dtype=bool)
    all_dotd_idx = np.full(n_sims, -1, dtype=int)  # Track DOTD winner per sim

    print(f"  Running {n_sims:,} simulations for {n_drivers} drivers...")

    # Pre-compute unique constructors and per-driver constructor mapping for correlation
    # Hash-randomized set order must not assign random team shocks differently
    # in separate Python processes that use identical inputs and the same seed.
    unique_constructors = sorted(set(constructors))

    # Sprint grid (B4): post-sprint-qualifying the sprint grid is KNOWN, so fix it
    # every sim (positions-gained is measured from the real grid). Pre-SQ it's a
    # proxy and we fall back to each sim's sampled Sunday-quali order.
    sprint_grid_actual = None
    if is_sprint:
        is_actual = ("sprint_grid_is_actual" in pred_df.columns
                     and bool(pred_df["sprint_grid_is_actual"].iloc[0]))
        grid_col = ("sprint_grid" if "sprint_grid" in pred_df.columns
                    else "predicted_sprint_quali_position"
                    if "predicted_sprint_quali_position" in pred_df.columns else None)
        if is_actual and grid_col is not None:
            sprint_grid_actual = pred_df[grid_col].astype(int).values
            print(f"  Sprint grid is ACTUAL (post-SQ, col={grid_col}) — fixed across sims")
        else:
            print(f"  Sprint grid is a pre-SQ proxy — resampled from Sunday quali per sim")

    for sim in range(n_sims):
        # 1. Qualifying/grid: fixed after qualifying, sampled before qualifying.
        if fixed_quali_positions is not None:
            quali_positions = fixed_quali_positions
            grid_positions = fixed_grid_positions
        else:
            quali_team_shocks = np.zeros(n_drivers)
            quali_shock_by_cid = {
                cid: rng.normal(0, TEAMMATE_CORRELATION_ALPHA * cal_quali_noise)
                for cid in unique_constructors
            }
            for i in range(n_drivers):
                quali_team_shocks[i] = quali_shock_by_cid[constructors[i]]

            quali_positions = sample_positions(
                quali_raw, cal_quali_noise, confidences, rng,
                constructor_ids=constructors, team_shocks=quali_team_shocks,
                asset_noise_multipliers=asset_noise_multipliers,
            )
            grid_positions = apply_grid_penalties(
                quali_positions, abbrevs, grid_penalty_rules
            )

        # 2. Correlated DNF sampling
        adjusted_probs = dnf_probs.copy()

        # Multi-car incident simulation
        if rng.random() < INCIDENT_DNF_BOOST * n_drivers:
            adjusted_probs = np.minimum(adjusted_probs + 0.05, 0.95)

        # Initial DNF sampling
        dnf_mask = rng.random(n_drivers) < adjusted_probs

        # Team-correlated failures
        for cid in unique_constructors:
            team_indices = [i for i in range(n_drivers) if constructors[i] == cid]
            if len(team_indices) == 2:
                i1, i2 = team_indices
                # Gate on the DNF-ing car's mechanical share — a team-mate's
                # crash/incident shouldn't elevate the other car, only a shared
                # car/PU failure should.
                if dnf_mask[i1] and not dnf_mask[i2]:
                    if rng.random() < TEAM_DNF_CORRELATION * mech_shares[i1]:
                        dnf_mask[i2] = rng.random() < min(dnf_probs[i2] * 1.5, 0.25)
                elif dnf_mask[i2] and not dnf_mask[i1]:
                    if rng.random() < TEAM_DNF_CORRELATION * mech_shares[i2]:
                        dnf_mask[i1] = rng.random() < min(dnf_probs[i1] * 1.5, 0.25)

        # 3. Sample race positions with teammate correlation (separate shocks from quali)
        race_team_shocks = np.zeros(n_drivers)
        race_shock_by_cid = {cid: rng.normal(0, TEAMMATE_CORRELATION_ALPHA * cal_race_noise)
                             for cid in unique_constructors}
        for i in range(n_drivers):
            race_team_shocks[i] = race_shock_by_cid[constructors[i]]

        race_positions = sample_positions(
            race_raw, cal_race_noise, confidences, rng,
            constructor_ids=constructors, team_shocks=race_team_shocks,
            asset_noise_multipliers=asset_noise_multipliers,
        )
        # Survivors inherit the places of retired cars. Those places count for
        # finishing points and places gained, but are not on-track overtakes.
        running_order = race_positions
        race_positions = classified_positions(running_order, dnf_mask)

        # 4. Sample overtakes (use driver-specific history when available)
        overtakes = sample_overtakes(grid_positions, running_order, dnf_mask, rng,
                                     driver_ids=driver_id_list, overtake_history=overtake_hist,
                                     overtake_mult=overtake_mult)
        # Retirees keep the overtakes they made before retiring (sample_overtakes
        # zeros DNFs). Draw from the fitted retiree distribution so mc_overtakes_mean
        # and DNF race points both reflect the ~+3.6 credit (corrected official rule).
        if dnf_mask.any():
            dnf_ot = np.clip(
                np.round(rng.normal(RETIREE_OT_MEAN, RETIREE_OT_STD, size=n_drivers)),
                0, 15,
            ).astype(int)
            overtakes[dnf_mask] = dnf_ot[dnf_mask]

        # 5. Sample fastest lap & DOTD
        fl_idx = sample_fastest_lap(race_positions, dnf_mask, rng)
        dotd_idx = sample_dotd(race_positions, grid_positions, dnf_mask, rng)
        # Fan-vote prior from this season's earlier winners.
        favourite = sample_dotd_favourite(dotd_winner_idx, dnf_mask, rng)
        if favourite >= 0:
            dotd_idx = favourite
        # Manual DOTD override: force the favoured driver at the set probability
        # (only when they finished — a DNF can't win DOTD).
        for ov_idx, ov_prob in dotd_force.items():
            if not dnf_mask[ov_idx] and rng.random() < ov_prob:
                dotd_idx = ov_idx
                break
        all_dotd_idx[sim] = dotd_idx

        # 6. Sprint simulation (if applicable)
        sprint_positions = np.zeros(n_drivers, dtype=int)
        sprint_overtakes = np.zeros(n_drivers, dtype=int)
        sprint_dnf_mask = np.zeros(n_drivers, dtype=bool)
        sprint_fl_idx = -1

        if is_sprint:
            # Sprint uses dedicated sprint model scores (or race fallback)
            # with separate team shocks and reduced noise (shorter race)
            sprint_team_shocks = np.zeros(n_drivers)
            sprint_shock_by_cid = {cid: rng.normal(0, TEAMMATE_CORRELATION_ALPHA * cal_race_noise * 0.8)
                                   for cid in unique_constructors}
            for i in range(n_drivers):
                sprint_team_shocks[i] = sprint_shock_by_cid[constructors[i]]

            sprint_positions = sample_positions(sprint_raw, cal_race_noise * 0.8,
                                                confidences, rng,
                                                constructor_ids=constructors,
                                                team_shocks=sprint_team_shocks,
                                                asset_noise_multipliers=asset_noise_multipliers)
            sprint_dnf_mask = rng.random(n_drivers) < (dnf_probs * 0.5)  # Lower DNF in sprint
            sprint_order = sprint_positions
            sprint_positions = classified_positions(sprint_order, sprint_dnf_mask)
            # Sprint grid: fixed actual (post-SQ) or this sim's sampled quali (pre-SQ)
            sprint_grid_for_sim = sprint_grid_actual if sprint_grid_actual is not None else quali_positions
            sprint_overtakes = sample_overtakes(
                sprint_grid_for_sim, sprint_order, sprint_dnf_mask, rng, is_sprint=True,
                driver_ids=driver_id_list, overtake_history=overtake_hist,
                overtake_mult=overtake_mult
            )
            sprint_fl_idx = sample_fastest_lap(sprint_positions, sprint_dnf_mask, rng)

        # 7. Calculate fantasy points for each driver
        for i in range(n_drivers):
            # Sample DNF severity per retirement (full vs late/partial), so the
            # MC reproduces the real spread of DNF outcomes, not a fixed -12.
            dnf_sev = (float(np.clip(rng.normal(MC_DNF_SEVERITY["mean"], MC_DNF_SEVERITY["std"]),
                                     MC_DNF_SEVERITY["min"], MC_DNF_SEVERITY["max"]))
                       if dnf_mask[i] else DNF_EXPECTED_PENALTY_FACTOR)
            result = calc_driver_fantasy_points_sim(
                quali_pos=quali_positions[i],
                race_pos=race_positions[i],
                grid_pos=grid_positions[i],
                overtakes=overtakes[i],
                is_fastest_lap=(i == fl_idx),
                is_dotd=(i == dotd_idx),
                is_dnf=dnf_mask[i],
                is_sprint_weekend=is_sprint,
                sprint_pos=sprint_positions[i] if is_sprint else 0,
                sprint_grid=(int(sprint_grid_actual[i]) if sprint_grid_actual is not None
                             else quali_positions[i]) if is_sprint else 0,
                sprint_overtakes=sprint_overtakes[i] if is_sprint else 0,
                sprint_fastest_lap=(i == sprint_fl_idx) if is_sprint else False,
                sprint_dnf=sprint_dnf_mask[i] if is_sprint else False,
                dnf_severity=dnf_sev,
                quali_points_override=fixed_quali_points[i] if fixed_quali_points is not None else None,
            )

            all_total_pts[sim, i] = result["total_pts"]
            all_quali_pts[sim, i] = result["quali_pts"]
            all_race_pts[sim, i] = result["race_pts"]
            all_sprint_pts[sim, i] = result["sprint_pts"]
            all_quali_pos[sim, i] = quali_positions[i]
            all_grid_pos[sim, i] = grid_positions[i]
            all_race_pos[sim, i] = race_positions[i]
            all_overtakes[sim, i] = overtakes[i]
            all_dnf[sim, i] = dnf_mask[i]

    # Aggregate statistics
    print(f"  Aggregating results...")
    driver_results = []

    # Per-tier bias correction. calibrate_confidence.py measures systematic
    # over-prediction (negative bias = predicted > actual). We shift each
    # driver's full distribution by the calibrated tier-specific bias so all
    # downstream percentiles inherit the correction automatically. Component
    # breakdowns (mc_quali_pts_mean / mc_race_pts_mean) are NOT shifted —
    # those are informational decompositions; only the total is corrected.
    # Tiers from calibrate_confidence.py: front ≤5, midfield 6-12, back >12
    # (by predicted_race_position).
    # NOTE (2026-06-01): per-tier bias subtraction was REMOVED. It was measured
    # on the PRE-retrain model (front −6.59, midfield −5.95) and then applied
    # to the RETRAINED model's output — subtracting points to correct an error
    # the current model may not even make. The net effect was pessimizing every
    # front-runner by ~6.6 pts (e.g. predicted winner 32 → 25.5), which is a
    # regression, not a correction. A bias correction is only valid if measured
    # on the SAME model it's applied to AND held out leave-one-round-out. Until
    # that's rebuilt properly (see pending_features.md), we ship the raw
    # model+MC output. The noise-multiplier calibration (CI widening) is kept —
    # that one is model-agnostic and sound.
    for i in range(n_drivers):
        pts = all_total_pts[:, i]
        q_pts = all_quali_pts[:, i]
        r_pts = all_race_pts[:, i]
        s_pts = all_sprint_pts[:, i]
        q_pos = all_quali_pos[:, i]
        grid_pos = all_grid_pos[:, i]
        r_pos = all_race_pos[:, i]
        ot = all_overtakes[:, i]
        dnf = all_dnf[:, i]

        driver_results.append({
            "driver_abbrev": abbrevs[i],
            "asset_id": pred_df.iloc[i].get("asset_id", abbrevs[i]),
            "model_driver_id": pred_df.iloc[i].get("model_driver_id", pred_df.iloc[i].get("driver_id", "")),
            "driver_name": pred_df.iloc[i].get("driver_name", ""),
            "constructor_id": constructors[i],
            "asset_context": pred_df.iloc[i].get("asset_context", "canonical_season_asset"),
            "asset_confidence_multiplier": float(pred_df.iloc[i].get("asset_confidence_multiplier", 1.0)),
            "asset_mc_noise_multiplier": float(asset_noise_multipliers[i]),
            # Point predictions (deterministic, for reference)
            "det_quali_position": int(
                pred_df.iloc[i]["actual_quali_position"]
                if (
                    "actual_quali_position" in pred_df.columns
                    and pd.notna(pred_df.iloc[i]["actual_quali_position"])
                )
                else pred_df.iloc[i]["predicted_quali_position"]
            ),
            "det_grid_position": int(pred_df.iloc[i].get(
                "predicted_grid_position", pred_df.iloc[i]["predicted_quali_position"]
            )),
            "det_race_position": int(pred_df.iloc[i]["predicted_race_position"]),
            # Monte Carlo results — total points
            "mc_total_mean": round(float(pts.mean()), 1),
            "mc_total_median": round(float(np.median(pts)), 1),
            "mc_total_std": round(float(pts.std()), 1),
            "mc_total_p5": round(float(np.percentile(pts, 5)), 1),
            "mc_total_p25": round(float(np.percentile(pts, 25)), 1),
            "mc_total_p75": round(float(np.percentile(pts, 75)), 1),
            "mc_total_p95": round(float(np.percentile(pts, 95)), 1),
            "mc_total_bins": distribution_bins(pts),
            "mc_total_min": round(float(pts.min()), 1),
            "mc_total_max": round(float(pts.max()), 1),
            # Component breakdowns
            "mc_quali_pts_mean": round(float(q_pts.mean()), 1),
            "mc_race_pts_mean": round(float(r_pts.mean()), 1),
            "mc_race_pts_p5": round(float(np.percentile(r_pts, 5)), 1),
            "mc_race_pts_p25": round(float(np.percentile(r_pts, 25)), 1),
            "mc_race_pts_median": round(float(np.median(r_pts)), 1),
            "mc_race_pts_p75": round(float(np.percentile(r_pts, 75)), 1),
            "mc_race_pts_p95": round(float(np.percentile(r_pts, 95)), 1),
            "mc_sprint_pts_mean": round(float(s_pts.mean()), 1),
            # Position distributions
            "mc_quali_pos_mean": round(float(q_pos.mean()), 1),
            "mc_grid_pos_mean": round(float(grid_pos.mean()), 1),
            "mc_race_pos_mean": round(float(r_pos.mean()), 1),
            "mc_quali_pos_std": round(float(q_pos.std()), 1),
            "mc_grid_pos_std": round(float(grid_pos.std()), 1),
            "mc_race_pos_std": round(float(r_pos.std()), 1),
            # Overtakes & DNF
            "mc_overtakes_mean": round(float(ot.mean()), 1),
            "mc_overtakes_std": round(float(ot.std()), 1),
            "mc_dnf_rate": round(float(dnf.mean()), 3),
            # Upside/downside
            "mc_upside": round(float(np.percentile(pts, 90) - pts.mean()), 1),
            "mc_downside": round(float(pts.mean() - np.percentile(pts, 10)), 1),
            # Position probabilities (useful for team optimizer)
            "prob_top3": round(float((r_pos <= 3).mean()), 3),
            "prob_top5": round(float((r_pos <= 5).mean()), 3),
            "prob_top10": round(float((r_pos <= 10).mean()), 3),
            "prob_points_finish": round(float(((r_pos <= 10) & ~dnf).mean()), 3),
        })

    return {
        "drivers": driver_results,
        "simulation_params": {
            "n_simulations": n_sims,
            "seed": seed,
            "constructor_sampling_order": unique_constructors,
            "quali_noise_base": QUALI_NOISE_BASE,
            "race_noise_base": RACE_NOISE_BASE,
            "calibrated_quali_noise": round(cal_quali_noise, 4),
            "calibrated_race_noise": round(cal_race_noise, 4),
            "noise_multiplier": round(noise_mult, 4),
            "bias_correction_per_tier": {},
            "bias_correction_global": 0.0,
            "bias_correction_applied": False,
            "confidence_noise_factor": CONFIDENCE_NOISE_FACTOR,
            "overtake_cv": OVERTAKE_CV,
            "teammate_correlation_alpha": TEAMMATE_CORRELATION_ALPHA,
            "team_dnf_correlation": TEAM_DNF_CORRELATION,
            "incident_dnf_boost": INCIDENT_DNF_BOOST,
            "calibration_source": cal.get("source", "default"),
            "calibration_phase": cal.get("calibration_phase"),
            "calibration_rounds": cal.get("n_rounds", 0),
            "is_sprint_weekend": is_sprint,
            "qualifying_locked": fixed_quali_positions is not None,
            "weather_adjustments_active": {
                "provenance_version": 1,
                "round": wx.get("round"),
                "forecast_snapshot_id": wx.get("forecast_snapshot_id"),
                "race_rain_probability": wx.get("race_rain_probability"),
                "is_active": bool(wx["is_active"]),
                "rain_risk": wx.get("rain_risk", "NONE"),
                "race_air_temp_C": wx.get("race_air_temp"),
                "noise_mult": wx.get("noise_mult", 1.0),
                "dnf_mult": wx.get("dnf_mult", 1.0),
                "wet_weight": wx.get("wet_weight", 0.0),
                "cold_weight": wx.get("cold_weight", 0.0),
                "source": wx.get("source", "missing"),
            },
            "driver_assets": {
                "substitution_assets_active": bool(
                    np.any(np.abs(asset_noise_multipliers - 1.0) > 1e-9)
                ),
                "widened_asset_ids": [
                    str(abbrev)
                    for abbrev, mult in zip(abbrevs, asset_noise_multipliers)
                    if abs(mult - 1.0) > 1e-9
                ],
                "noise_multipliers": {
                    str(abbrev): round(float(mult), 3)
                    for abbrev, mult in zip(abbrevs, asset_noise_multipliers)
                },
            },
        },
        # Return raw arrays for constructor per-iteration simulation
        "_sim_arrays": {
            "all_total_pts": all_total_pts,
            "all_quali_pts": all_quali_pts,
            "all_race_pts": all_race_pts,
            "all_quali_pos": all_quali_pos,
            "all_dnf": all_dnf,
            "all_dotd_idx": all_dotd_idx,
            "abbrevs": abbrevs,
            "constructors": constructors,
        },
    }


# ==============================================================================
# Constructor aggregation
# ==============================================================================

def aggregate_constructors(driver_results: list[dict], drivers_info: dict,
                           constructors_info: dict, constructor_prices: dict,
                           sim_arrays=None, pitstop_priors=None,
                           n_sims=DEFAULT_SIMULATIONS, seed=DEFAULT_SEED,
                           banked_quali=None) -> list[dict]:
    """Aggregate driver MC results into constructor-level statistics.

    Constructor F1 Fantasy scoring (2026):
      - Sum of both drivers' total points (excluding DOTD)
      - PLUS constructor qualifying tier bonus (computed per-iteration from
        actual simulated qualifying positions)
      - PLUS pit stop points (sampled per-iteration from team priors)

    When sim_arrays are provided, this does proper per-iteration simulation
    instead of approximating from summary statistics.
    """
    # Per-team official pit-points history (reliable; our OpenF1 time model is
    # too noisy). Each sim bootstraps a past official value — its mean matches
    # the team's true average and the +10 overall-fastest bonus is already baked
    # into those values. Falls back to the time-prior for teams with no history.
    official_pit_history = official_pitstop_history()

    # Map constructor -> drivers (abbreviations)
    constructor_drivers: dict[str, list[str]] = {}
    for d in drivers_info.values():
        cid = d["constructor_id"]
        constructor_drivers.setdefault(cid, []).append(d["driver_id"])

    # Build lookup by abbreviation for fallback
    dr_lookup = {d["driver_abbrev"]: d for d in driver_results}

    # Build abbreviation -> sim array index mapping
    abbrev_to_idx = {}
    if sim_arrays is not None:
        abbrevs = sim_arrays["abbrevs"]
        for idx, abbrev in enumerate(abbrevs):
            abbrev_to_idx[abbrev] = idx

    rng = np.random.default_rng(seed + 999)  # Different seed from main sim

    constructor_results = []
    for cid, cinfo in constructors_info.items():
        c_drivers = constructor_drivers.get(cid, [])
        if len(c_drivers) < 2:
            continue

        d1_abbrev = c_drivers[0]
        d2_abbrev = c_drivers[1]

        d1 = dr_lookup.get(d1_abbrev, {})
        d2 = dr_lookup.get(d2_abbrev, {})

        if not d1 or not d2:
            continue

        c_price = constructor_prices.get(cid, 0.0)

        # Per-iteration simulation when we have the raw arrays
        if sim_arrays is not None and d1_abbrev in abbrev_to_idx and d2_abbrev in abbrev_to_idx:
            all_total_pts = sim_arrays["all_total_pts"]
            all_quali_pos = sim_arrays["all_quali_pos"]
            all_dnf = sim_arrays["all_dnf"]
            all_dotd_idx = sim_arrays.get("all_dotd_idx")

            d1_idx = abbrev_to_idx[d1_abbrev]
            d2_idx = abbrev_to_idx[d2_abbrev]

            constructor_pts = np.zeros(n_sims)
            pit_stop_pts_arr = np.zeros(n_sims)
            quali_bonus_arr = np.zeros(n_sims)  # track bonus directly (C6)
            for sim in range(n_sims):
                d1_pts = all_total_pts[sim, d1_idx]
                d2_pts = all_total_pts[sim, d2_idx]

                # Exact DOTD subtraction (DOTD doesn't count for constructors)
                # Subtract the actual 10-pt bonus from whichever driver won it
                if all_dotd_idx is not None:
                    sim_dotd = all_dotd_idx[sim]
                    if sim_dotd == d1_idx:
                        d1_pts -= RACE_DRIVER_OF_THE_DAY_BONUS
                    elif sim_dotd == d2_idx:
                        d2_pts -= RACE_DRIVER_OF_THE_DAY_BONUS

                # Quali teamwork bonus (from actual simulated positions)
                q1 = all_quali_pos[sim, d1_idx]
                q2 = all_quali_pos[sim, d2_idx]
                quali_bonus = calc_constructor_quali_bonus_from_positions(q1, q2)
                if banked_quali and cid in banked_quali:
                    quali_bonus = (banked_quali[cid] - sim_arrays['all_quali_pts'][sim, d1_idx]
                                   - sim_arrays['all_quali_pts'][sim, d2_idx])

                quali_bonus_arr[sim] = quali_bonus
                constructor_pts[sim] = d1_pts + d2_pts + quali_bonus

            # Add pit stop points (sampled independently for each sim).
            cid_hist = official_pit_history.get(cid)
            if cid_hist:
                # Bootstrap from this team's actual official pit points. Mean
                # equals their true average; the +10 overall-fastest bonus is
                # already inside these values, so no separate EV add-on.
                hist_arr = np.asarray(cid_hist, dtype=float)
                draws = hist_arr[rng.integers(0, len(hist_arr), size=n_sims)]
                pit_stop_pts_arr[:] = draws
                constructor_pts += draws
            elif pitstop_priors:
                prior = pitstop_priors.get(cid, FALLBACK_PITSTOP_PRIOR)
                for sim in range(n_sims):
                    n_stops = 2 if rng.random() < (prior["stops_per_race"] - 1.0) else 1
                    pit_pts = 0
                    for _ in range(n_stops):
                        t = max(1.5, rng.normal(prior["mean"], prior["std"]))
                        pit_pts += calc_pitstop_points_single(t)
                    pit_stop_pts_arr[sim] = pit_pts
                    constructor_pts[sim] += pit_pts
                # Fastest-stop bonus EV (only in the time-prior fallback; the
                # official-history path already includes it).
                fastest_bonus_ev = FASTEST_PITSTOP_BONUS / len(constructors_info)
                constructor_pts += fastest_bonus_ev
                pit_stop_pts_arr += fastest_bonus_ev

            avg_pit_stop_pts = float(pit_stop_pts_arr.mean())

            # DNF impact: average points lost due to DNF across simulations
            # Compare driver pts in DNF sims vs non-DNF sims
            d1_dnf_rate = float(all_dnf[:, d1_idx].mean())
            d2_dnf_rate = float(all_dnf[:, d2_idx].mean())
            avg_dnf_prob = (d1_dnf_rate + d2_dnf_rate) / 2

            combined_mean = float(constructor_pts.mean())
            combined_std = float(constructor_pts.std())
            combined_p5 = float(np.percentile(constructor_pts, 5))
            combined_p25 = float(np.percentile(constructor_pts, 25))
            combined_p75 = float(np.percentile(constructor_pts, 75))
            combined_p95 = float(np.percentile(constructor_pts, 95))
            combined_bins = distribution_bins(constructor_pts)
            # Mean quali teamwork bonus, tracked directly per sim (C6). The old
            # subtraction method was contaminated by the per-sim DOTD removal.
            avg_quali_bonus = float(quali_bonus_arr.mean())

        else:
            # Fallback: approximate from summary stats (no sim arrays)
            def est_dotd_pts(d):
                pos = d.get("mc_race_pos_mean", 11)
                if pos <= 5: return 10 * 0.07
                elif pos <= 10: return 10 * 0.05
                else: return 10 * 0.03

            d1_pts = d1.get("mc_total_mean", 0) - est_dotd_pts(d1)
            d2_pts = d2.get("mc_total_mean", 0) - est_dotd_pts(d2)

            # Approximate quali bonus from mean positions
            q1 = d1.get("mc_quali_pos_mean", 15)
            q2 = d2.get("mc_quali_pos_mean", 15)
            def q_tier_probs(mean_pos):
                # Q2 ramp reaches 0 at P18 (Q2 cutoff P16 in 2026's 22-car field).
                p_q3 = max(0, min(1, (12 - mean_pos) / 5))
                p_q2 = max(0, min(1 - p_q3, (18 - mean_pos) / 5))
                p_q1 = 1 - p_q3 - p_q2
                return p_q3, p_q2, p_q1
            p1_q3, p1_q2, p1_q1 = q_tier_probs(q1)
            p2_q3, p2_q2, p2_q1 = q_tier_probs(q2)
            quali_bonus_est = 0.0
            quali_bonus_est += (p1_q3 * p2_q3) * 10
            quali_bonus_est += (p1_q3 * (1 - p2_q3) + p2_q3 * (1 - p1_q3)) * 5
            quali_bonus_est += ((1 - p1_q3) * p1_q2 * (1 - p2_q3) * p2_q2) * 3
            quali_bonus_est += ((1 - p1_q3) * p1_q2 * p2_q1 + (1 - p2_q3) * p2_q2 * p1_q1) * 1
            quali_bonus_est += (p1_q1 * p2_q1) * (-1)

            combined_mean = d1_pts + d2_pts + quali_bonus_est
            d1_std = d1.get("mc_total_std", 0)
            d2_std = d2.get("mc_total_std", 0)
            correlation = 0.3
            combined_std = float(np.sqrt(d1_std**2 + d2_std**2 +
                                         2 * correlation * d1_std * d2_std))
            combined_p5 = combined_mean - 1.65 * combined_std
            combined_p25 = combined_mean - 0.675 * combined_std
            combined_p75 = combined_mean + 0.675 * combined_std
            combined_p95 = combined_mean + 1.65 * combined_std
            combined_bins = None
            avg_quali_bonus = quali_bonus_est
            avg_pit_stop_pts = 0.0
            avg_dnf_prob = (d1.get("mc_dnf_rate", 0.02) + d2.get("mc_dnf_rate", 0.02)) / 2

        constructor_results.append({
            "constructor_id": cid,
            "name": cinfo["name"],
            "driver_1": c_drivers[0],
            "driver_2": c_drivers[1],
            "mc_total_mean": round(combined_mean, 1),
            "mc_total_std": round(combined_std, 1),
            "mc_total_p5": round(combined_p5, 1),
            "mc_total_p25": round(combined_p25, 1),
            "mc_total_p75": round(combined_p75, 1),
            "mc_total_p95": round(combined_p95, 1),
            "mc_total_bins": combined_bins,
            "mc_pit_stop_pts": round(avg_pit_stop_pts, 1),
            "mc_dnf_prob": round(avg_dnf_prob, 3),
            "mc_value_score": round(combined_mean / c_price, 2) if c_price > 0 else 0.0,
            "price": c_price,
            "quali_bonus": round(avg_quali_bonus, 1),
        })

    constructor_results.sort(key=lambda x: x["mc_total_mean"], reverse=True)
    return constructor_results


# ==============================================================================
# Output and display
# ==============================================================================

def print_summary(results: dict, constructor_results: list[dict]) -> None:
    """Print a formatted summary of Monte Carlo results."""
    drivers = results["drivers"]
    params = results["simulation_params"]

    # Sort by MC mean total points
    drivers_sorted = sorted(drivers, key=lambda d: d["mc_total_mean"], reverse=True)

    print(f"\n{'=' * 90}")
    print(f"MONTE CARLO FANTASY POINTS — {params['n_simulations']:,} Simulations")
    print(f"{'=' * 90}")

    print(f"\n{'Rk':>2} {'Driver':<6} {'Team':<14} {'Det':>4} {'MC Mean':>7} {'MC Med':>6} "
          f"{'Std':>5} {'P5':>5} {'P25':>5} {'P75':>5} {'P95':>5} "
          f"{'Top3%':>5} {'DNF%':>5}")
    print("-" * 90)

    for rank, d in enumerate(drivers_sorted, 1):
        det_pos = f"P{d['det_race_position']}"
        print(f"{rank:>2} {d['driver_abbrev']:<6} {d['constructor_id']:<14} "
              f"{det_pos:>4} {d['mc_total_mean']:>7.1f} {d['mc_total_median']:>6.1f} "
              f"{d['mc_total_std']:>5.1f} {d['mc_total_p5']:>5.1f} {d['mc_total_p25']:>5.1f} "
              f"{d['mc_total_p75']:>5.1f} {d['mc_total_p95']:>5.1f} "
              f"{d['prob_top3']*100:>5.1f} {d['mc_dnf_rate']*100:>5.1f}")

    # Constructors
    if constructor_results:
        print(f"\n{'Rk':>2} {'Constructor':<15} {'D1':<5} {'D2':<5} "
              f"{'MC Mean':>7} {'Std':>5} {'P5':>5} {'P95':>5} {'Val':>5}")
        print("-" * 60)
        for rank, c in enumerate(constructor_results, 1):
            print(f"{rank:>2} {c['name']:<15} {c['driver_1']:<5} {c['driver_2']:<5} "
                  f"{c['mc_total_mean']:>7.1f} {c['mc_total_std']:>5.1f} "
                  f"{c['mc_total_p5']:>5.1f} {c['mc_total_p95']:>5.1f} "
                  f"{c['mc_value_score']:>5.2f}")


def save_outputs(results: dict, constructor_results: list[dict],
                 round_num: int, driver_prices: dict, *, update_website: bool = True) -> None:
    """Save Monte Carlo results to disk."""
    pred_dir = PREDICTIONS_DIR / f"round{round_num}"
    pred_dir.mkdir(parents=True, exist_ok=True)

    # Add prices and value scores to driver results
    for d in results["drivers"]:
        price = driver_prices.get(d["driver_abbrev"], 0.0)
        d["price"] = price
        d["mc_value_score"] = round(d["mc_total_mean"] / price, 2) if price > 0 else 0.0

    # Save full MC results as JSON
    output = {
        "round": round_num,
        "simulation_params": results["simulation_params"],
        "drivers": sorted(results["drivers"],
                          key=lambda d: d["mc_total_mean"], reverse=True),
        "constructors": constructor_results,
    }

    json_path = pred_dir / "monte_carlo_fantasy.json"
    with open(json_path, "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n  Saved -> {json_path}")

    # Save as parquet for downstream use
    drivers_df = pd.DataFrame(results["drivers"])
    parquet_path = pred_dir / "monte_carlo_fantasy.parquet"
    drivers_df.to_parquet(parquet_path, index=False)
    print(f"  Saved -> {parquet_path}")

    if update_website:
        update_web_predictions(round_num, results, constructor_results)


def update_web_predictions(round_num: int, results: dict,
                           constructor_results: list[dict]) -> None:
    """Update the web predictions.json to include MC confidence intervals."""
    web_path = WEB_DATA_DIR / "predictions.json"
    if not web_path.exists():
        print(f"  Warning: {web_path} not found, skipping web update")
        return

    with open(web_path) as f:
        web_data = json.load(f)

    # Only update if this is for the current round
    if web_data.get("round") != round_num:
        print(f"  Warning: predictions.json is for round {web_data.get('round')}, "
              f"not round {round_num}. Skipping web update.")
        return

    # Build MC lookup
    mc_lookup = {d["driver_abbrev"]: d for d in results["drivers"]}
    mc_c_lookup = {c["constructor_id"]: c for c in constructor_results}

    # Enrich driver data
    for driver in web_data.get("drivers", []):
        abbrev = driver.get("driver_abbrev") or driver.get("driver_id")
        mc = mc_lookup.get(abbrev)
        if mc:
            driver["mc_total_mean"] = mc["mc_total_mean"]
            driver["mc_total_median"] = mc["mc_total_median"]
            driver["mc_total_std"] = mc["mc_total_std"]
            driver["mc_total_p5"] = mc["mc_total_p5"]
            driver["mc_total_p25"] = mc["mc_total_p25"]
            driver["mc_total_p75"] = mc["mc_total_p75"]
            driver["mc_total_p95"] = mc["mc_total_p95"]
            driver["mc_upside"] = mc["mc_upside"]
            driver["mc_downside"] = mc["mc_downside"]
            driver["prob_top3"] = mc["prob_top3"]
            driver["prob_top5"] = mc["prob_top5"]
            driver["prob_top10"] = mc["prob_top10"]
            driver["mc_value_score"] = mc.get("mc_value_score", 0)

    # Enrich constructor data
    for constructor in web_data.get("constructors", []):
        cid = constructor.get("constructor_id")
        mc_c = mc_c_lookup.get(cid)
        if mc_c:
            constructor["mc_total_mean"] = mc_c["mc_total_mean"]
            constructor["mc_total_std"] = mc_c["mc_total_std"]
            constructor["mc_total_p5"] = mc_c["mc_total_p5"]
            constructor["mc_total_p25"] = mc_c.get("mc_total_p25", 0)
            constructor["mc_total_p75"] = mc_c.get("mc_total_p75", 0)
            constructor["mc_total_p95"] = mc_c["mc_total_p95"]
            constructor["mc_value_score"] = mc_c["mc_value_score"]

    # Add MC metadata
    web_data["monte_carlo"] = {
        "n_simulations": results["simulation_params"]["n_simulations"],
        "seed": results["simulation_params"]["seed"],
    }

    with open(web_path, "w") as f:
        json.dump(web_data, f, indent=2)
    print(f"  Updated -> {web_path} (with MC confidence intervals)")

    # Also update the per-round archive file — but ONLY if the race hasn't happened yet.
    # If the race is past, the canonical archive is frozen as the pre-race prediction
    # (see 08_export_website_json.py write_archive_safely). Skip silently here.
    archive_path = WEB_DATA_DIR / f"predictions_round{round_num}.json"
    if archive_path.exists() and not is_race_completed(round_num):
        with open(archive_path, "w") as f:
            json.dump(web_data, f, indent=2)
        print(f"  Updated -> {archive_path} (with MC confidence intervals)")


# ==============================================================================
# Main
# ==============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Monte Carlo Fantasy Points Simulation"
    )
    parser.add_argument("--round", type=int, required=True, help="Round number")
    parser.add_argument("--year", type=int, default=CURRENT_SEASON, help="Season year")
    parser.add_argument("--simulations", "-n", type=int, default=DEFAULT_SIMULATIONS,
                        help=f"Number of simulations (default: {DEFAULT_SIMULATIONS:,})")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED,
                        help=f"Random seed (default: {DEFAULT_SEED})")
    parser.add_argument("--force", action="store_true",
                        help="Override the race-completed guard (overwrite existing MC outputs)")
    parser.add_argument("--no-website-update", action="store_true",
                        help="Save simulation outputs for the website exporter")
    args = parser.parse_args()

    if args.round in CANCELLED_ROUNDS_2026:
        print(f"Round {args.round} is cancelled.")
        return

    # Race-completed guard: don't overwrite MC outputs for a past race.
    mc_path = PREDICTIONS_DIR / f"round{args.round}" / "monte_carlo_fantasy.parquet"
    if not args.force and is_race_completed(args.round, args.year) and mc_path.exists():
        print(f"\n  [SKIP] Race for round {args.round} has already happened and "
              f"monte_carlo_fantasy.parquet exists.")
        print(f"  Refusing to overwrite — this would pollute the accuracy archive.")
        print(f"  Pass --force to override.")
        return

    is_sprint = args.round in SPRINT_ROUNDS_2026

    print("=" * 90)
    print(f"BoxBoxF1Fantasy — Monte Carlo Fantasy Simulation")
    print(f"  Round {args.round} | {args.simulations:,} simulations | "
          f"Seed {args.seed} | Sprint: {is_sprint}")
    print("=" * 90)

    # Load data
    print("\n  Loading predictions...")
    pred_df = load_predictions(args.round)
    fantasy_df = load_fantasy_points(args.round)
    driver_prices = load_driver_prices(args.round)
    constructor_prices = load_constructor_prices(args.round)
    drivers_info = load_drivers_info(args.round, args.year)
    constructors_info = load_constructors_info()

    print(f"  {len(pred_df)} drivers loaded")

    # Load calibration (from calibrate_confidence.py) — use per-round averaging
    # of calibration from strictly-earlier rounds when available.
    prediction_phase = load_prediction_phase(args.round)
    calibration = load_calibration(
        round_num=args.round,
        phase=prediction_phase,
    )
    if calibration.get("noise_multiplier", 1.0) != 1.0:
        cov = calibration.get("coverage_90")
        cov_str = f", coverage_90={cov*100:.1f}%" if cov else ""
        src = calibration.get("source", "global")
        print(f"  Calibration loaded: noise_mult={calibration['noise_multiplier']:.3f}"
              f" ({calibration.get('n_rounds', '?')} rounds{cov_str}, src={src}, "
              f"phase={calibration.get('calibration_phase')})")

    # Load weather forecast for the race session and resolve MC adjustments
    # (Level 3 Option B: widen CI + DNF on wet, bias toward wet-strong drivers
    # and cold-weather teams). See MC_WEATHER_TUNABLES.
    weather = load_weather_for_mc(args.round)
    from pipeline.weather_provenance import validate_simulation_weather
    weather_metadata_path = PREDICTIONS_DIR / f'round{args.round}' / 'prediction_metadata.json'
    weather_metadata = json.loads(weather_metadata_path.read_text(encoding='utf-8'))
    validate_simulation_weather(weather_metadata, weather)
    if weather["is_active"]:
        print(f"  Weather adjustments: rain={weather['rain_risk']}, "
              f"air_temp={weather['race_air_temp']}C")

    # Track-difficulty modifiers (overtake damping + position-noise tightening).
    # Hard-to-overtake circuits (Monaco, Singapore) get fewer overtakes and a
    # stickier grid; normal tracks are unaffected.
    circuit_id = get_circuit_id_from_race_name(race_name_for_round(args.round))
    ot_mult = overtake_multiplier(circuit_id)
    pos_noise_mult = position_noise_multiplier(circuit_id)
    if ot_mult < 1.0 or pos_noise_mult < 1.0:
        print(f"  Track modifiers for {circuit_id}: overtakes x{ot_mult:.2f}, "
              f"position-noise x{pos_noise_mult:.2f}")

    # Chaos-aware noise widener for unpredictable rounds (sprint / high-SC / Monaco)
    chaos_mult = compute_chaos_noise_mult(circuit_id, is_sprint)
    if chaos_mult > 1.0:
        print(f"  Chaos noise widener for {circuit_id}: x{chaos_mult:.2f}")

    # Manual per-round DOTD overrides (judgment calls for fan-vote favourites).
    dotd_overrides = load_dotd_overrides(args.round)
    dotd_winners = load_dotd_winners(args.round)

    # Run simulations
    results = run_simulations(
        pred_df=pred_df,
        fantasy_df=fantasy_df,
        n_sims=args.simulations,
        seed=args.seed,
        is_sprint=is_sprint,
        calibration=calibration,
        weather=weather,
        overtake_mult=ot_mult,
        position_noise_mult=pos_noise_mult,
        dotd_overrides=dotd_overrides,
        dotd_winners=dotd_winners,
        chaos_mult=chaos_mult,
    )

    # Load pitstop priors for constructor simulation
    pitstop_priors = load_pitstop_priors()
    print(f"  Loaded pit stop priors for {len(pitstop_priors)} teams")

    # Aggregate constructors (per-iteration simulation with pit stops)
    from config.post_quali import load_post_quali_results
    banked_quali = (load_post_quali_results(args.round, args.year).get('constructors', {})
                    if results['simulation_params']['qualifying_locked'] else {})
    constructor_results = aggregate_constructors(
        results["drivers"], drivers_info, constructors_info, constructor_prices,
        sim_arrays=results.get("_sim_arrays"),
        pitstop_priors=pitstop_priors,
        n_sims=args.simulations,
        seed=args.seed,
        banked_quali=banked_quali,
    )

    from pipeline.prediction_replay import freeze_simulation_inputs
    metadata_path = PREDICTIONS_DIR / f'round{args.round}' / 'prediction_metadata.json'
    if metadata_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        simulation_path = freeze_simulation_inputs(Path(__file__).resolve().parents[1], metadata,
            {'scoring_predictions': pred_df, 'driver_fantasy': fantasy_df},
            {'seed': args.seed, 'n_simulations': args.simulations, 'is_sprint': is_sprint,
             'calibration': calibration, 'weather': weather, 'overtake_multiplier': ot_mult,
             'position_noise_multiplier': pos_noise_mult, 'chaos_multiplier': chaos_mult,
             'dotd_overrides': dotd_overrides, 'dotd_winners': dotd_winners,
             'driver_prices': driver_prices,
             'constructor_prices': constructor_prices, 'drivers': drivers_info,
             'constructors': constructors_info, 'pitstop_priors': pitstop_priors,
             'banked_quali': banked_quali,
             'overtake_history': load_overtake_history(),
             'mechanical_shares': load_mechanical_shares(pred_df['driver_id'].tolist()).tolist()})
        if simulation_path:
            from pipeline.prediction_replay import digest
            metadata['simulation_bundle'] = {
                'manifest': simulation_path.relative_to(Path(__file__).resolve().parents[1]).as_posix(),
                'sha256': digest(simulation_path)}
            metadata_path.write_text(json.dumps(metadata, indent=2), encoding='utf-8')


    # Display and save
    print_summary(results, constructor_results)
    save_outputs(results, constructor_results, args.round, driver_prices,
                 update_website=not args.no_website_update)

    print(f"\n{'=' * 90}")
    print("Done.")


if __name__ == "__main__":
    main()

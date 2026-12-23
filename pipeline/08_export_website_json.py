"""
Script 08 — Export Website JSON

Exports all data for the website frontend:
- Current round predictions + fantasy points
- Historical round results and predictions archive
- FP analysis (if available)
- Post-race analysis (if available)
- Season summary (standings, price trends, PPM)

Usage:
    python pipeline/08_export_website_json.py --round 3

Output:
    web/public/data/predictions.json        (current round)
    web/public/data/predictions_round{N}.json (archive)
    web/public/data/season_summary.json     (cumulative)
    web/public/data/fp_analysis.json        (current round FP)
    web/public/data/post_race_round{N}.json (per-round post-race)
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.settings import (
    CURRENT_SEASON,
    PREDICTIONS_DIR,
    WEB_DATA_DIR,
    SEED_DIR,
    RAW_DIR,
    FEATURES_DIR,
    SPRINT_ROUNDS_2026,
    CANCELLED_ROUNDS_2026,
    is_race_completed,
)
from config.track_classifications import (
    TRACK_DATABASE,
    TRACK_FEATURE_NAMES,
    RACE_NAME_TO_CIRCUIT,
)
from pipeline.audit import (
    record_prediction_event,
    load_prediction_metadata,
    load_actuals,
)
from pipeline.prediction_sanity import print_report as _sanity_report
from pipeline.prospective_holdout import freeze_phase_archive
from pipeline.forecast_archive import build_accuracy_prelock_index
from pipeline.form_blend import apply_form_blend
from config.fantasy_prices import (
    current_price_mismatches,
    load_fantasy_price_data,
)
from config.driver_assets import active_driver_assets, roster_provenance
from config.seed_roster import load_seed_driver_map, load_seed_constructor_map


VALID_PHASES = ("pre_fp", "post_fp", "post_quali")


def _normalise_asset_legacy_ids(value) -> list[str]:
    """Return legacy seat IDs as plain JSON-safe strings.

    Parquet round-trips a list-valued column as a NumPy array on some pandas/
    Arrow combinations.  Keep the public payload stable and serialisable while
    retaining the aliases used to resolve saved line-ups.
    """
    if value is None:
        return []
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item]
    return [str(value)]


def refresh_v13_after_export(round_num: int, phase: str, *, reconstructed: bool = False):
    """A newly published actionable simulation must carry its V13 decision."""
    if reconstructed or phase not in {"pre_fp", "post_fp"}:
        return None
    from config.settings import is_race_completed
    from pipeline import publish_v13_decision as publisher
    if is_race_completed(round_num):
        return None
    live = json.loads((WEB_DATA_DIR / "predictions.json").read_text(encoding="utf-8"))
    if live.get("round") != round_num or live.get("phase") != phase:
        return None
    if publisher._parse_time(live["generated_at"]) >= publisher._parse_time(publisher._lock_deadline(round_num)):
        return None
    # Deliberately fail the export if this fails: a stale choice cannot ship.
    decision = publisher.publish_live(round_num, phase)
    if decision.get("source_generated_at") != live["generated_at"]:
        raise RuntimeError("V13 did not refresh to the exported simulation")
    return decision


def detect_phase(round_num: int, year: int = CURRENT_SEASON) -> str:
    """Detect which pipeline phase produced the current predictions.

    Used to tag the prediction archive (predictions_round{N}_{phase}.json) so
    the accuracy page can show how the forecast evolved as data arrived.

    PRIORITY ORDER:
      1. **prediction_metadata.json sidecar** — written by 06_run_predictions
         at predict time. Definitive: records the phase the predictor actually
         ran in, including whether it loaded FP features and whether actual
         quali was available. This is the source of truth when present.
      2. Data-state inference (legacy fallback) — best-effort lookup based on
         what's available now. Less reliable: current data state can differ
         from what was available when the prediction was made.
    """
    # Source of truth: the sidecar written by 06_run_predictions.
    sidecar = PREDICTIONS_DIR / f"round{round_num}" / "prediction_metadata.json"
    if sidecar.exists():
        try:
            with open(sidecar) as f:
                meta = json.load(f)
            phase = meta.get("phase")
            if phase in VALID_PHASES:
                return phase
        except Exception:
            pass

    # Legacy fallback: infer from data files. Only used when the sidecar is
    # missing (e.g. for archives generated before the sidecar mechanism existed).
    quali_path = RAW_DIR / "jolpica" / f"year{year}" / f"round{round_num}" / "qualifying.json"
    if quali_path.exists():
        try:
            with open(quali_path) as f:
                data = json.load(f)
            races = data.get("MRData", {}).get("RaceTable", {}).get("Races", [])
            if races and races[0].get("QualifyingResults"):
                return "post_quali"
        except Exception:
            pass

    fp_features_dir = FEATURES_DIR / f"round{round_num}"
    if fp_features_dir.exists() and any(fp_features_dir.glob("*.parquet")):
        return "post_fp"

    return "pre_fp"


def write_archive_safely(
    archive_path: Path,
    payload: dict,
    round_num: int,
    label: str,
    force: bool = False,
) -> None:
    """Write a per-round archive, refusing to overwrite a past-race archive
    unless force=True. This is the second line of defense against accidentally
    polluting the accuracy archive.
    """
    if archive_path.exists() and is_race_completed(round_num) and not force:
        print(f"  [SKIP] {label}: race for round {round_num} has happened and "
              f"archive exists — refusing to overwrite (use --force to override)")
        return
    with open(archive_path, "w") as f:
        json.dump(payload, f, indent=2)
    print(f"  Wrote -> {archive_path}")


def write_phase_archive_safely(
    archive_path: Path,
    payload: dict,
    round_num: int,
    phase: str,
    replace: bool = False,
) -> bool:
    """Write a phase archive once, unless an explicit correction is requested.

    A phase archive is the public accuracy record for what was available at one
    race-week deadline. Unlike ``predictions.json`` it must not drift when the
    pipeline is rerun. The timestamped audit snapshot still records every run,
    including a requested correction.

    Returns ``True`` when the public phase archive was written.
    """
    if phase not in VALID_PHASES:
        raise ValueError(f"Invalid prediction phase: {phase!r}")
    payload_phase = payload.get("phase")
    if payload_phase != phase:
        raise ValueError(
            f"Phase archive payload says {payload_phase!r}, expected {phase!r}"
        )

    if archive_path.exists() and not replace:
        print(
            f"  [FROZEN] phase archive R{round_num} {phase} already exists; "
            "leaving the public accuracy record unchanged. Use "
            "--replace-phase-archive only for an explicit correction."
        )
        return False

    if archive_path.exists():
        print(
            f"  [CORRECTION] explicitly replacing frozen R{round_num} {phase} "
            "phase archive; the prior run remains in data/audit/snapshots."
        )

    with open(archive_path, "w") as f:
        json.dump(payload, f, indent=2)
    print(f"  Wrote phase archive -> {archive_path}")
    return True



def session_version(payload: dict) -> str | None:
    """Refine post_fp into FP1/FP2/FP3/SQ without changing frozen phase records."""
    if payload.get("phase") != "post_fp":
        return None
    if payload.get("sprint_grid_is_actual"):
        return "sq"
    return next((code.lower() for code in ("FP3", "FP2", "FP1")
                 if code in payload.get("fp_sessions_included", [])), None)


def write_session_archive(payload: dict, round_num: int) -> bool:
    version = session_version(payload)
    if version is None:
        return False
    return write_phase_archive_safely(
        WEB_DATA_DIR / f"predictions_round{round_num}_post_fp_{version}.json",
        payload, round_num, "post_fp",
    )


def load_race_info() -> dict:
    """Load race calendar."""
    with open(SEED_DIR / "races.json") as f:
        data = json.load(f)
    return {r["round"]: r for r in data["races"]}


def load_driver_info(round_num: int | None = None) -> dict:
    """Load driver metadata keyed by canonical or active asset ID."""
    if round_num is None:
        return load_seed_driver_map()
    return {asset["asset_id"]: asset for asset in active_driver_assets(round_num)}


def load_constructor_info() -> dict:
    """Load constructor metadata."""
    return load_seed_constructor_map()


def _warn_if_prices_stale() -> None:
    """Warn when price history is behind or top-level prices are inconsistent.

    Without this check, you can run a whole prediction phase with stale prices
    and silently produce wrong price-change brackets, wrong value scores, and a
    wrong PPM rating — exactly the trap that hit us at Miami (R6).
    """
    prices_path = SEED_DIR / "fantasy_prices.json"
    races_path = SEED_DIR / "races.json"
    actuals_dir = SEED_DIR.parent / "predictions"
    if not prices_path.exists() or not races_path.exists():
        return
    try:
        with open(prices_path) as f:
            prices = json.load(f)
        with open(races_path) as f:
            races = json.load(f).get("races", [])
    except Exception:
        return

    price_history = prices.get("price_history", {})
    if not price_history:
        return
    latest_priced_round = max(int(k) for k in price_history.keys())
    mismatches = current_price_mismatches(prices)

    if mismatches:
        mismatch_count = sum(len(group) for group in mismatches.values())
        print()
        print("  " + "!" * 78)
        print("  ! WARNING: top-level current prices disagree with the latest")
        print(f"  ! price_history snapshot for {mismatch_count} asset(s).")
        print("  ! Runtime consumers will use the history snapshot, but the seed")
        print("  ! file should be synchronized before committing.")
        print("  " + "!" * 78)
        print()

    # Find the highest completed round (has actual_fantasy_points.json on disk)
    highest_actual = 0
    for r in races:
        rnd = r.get("round", 0)
        if r.get("cancelled"):
            continue
        actual_path = actuals_dir / f"round{rnd}" / "actual_fantasy_points.json"
        if actual_path.exists():
            highest_actual = max(highest_actual, rnd)

    if highest_actual > latest_priced_round:
        print()
        print("  " + "!" * 78)
        print(f"  ! WARNING: prices in fantasy_prices.json look stale.")
        print(f"  !   - latest price_history entry: round {latest_priced_round}")
        print(f"  !   - highest completed race:     round {highest_actual}")
        print(f"  !")
        print(f"  ! Every downstream value (price-change brackets, PPM ratings, ")
        print(f"  ! value scores, optimizer 'budget_gain' strategy) is being computed ")
        print(f"  ! with prices from BEFORE round {highest_actual}.")
        print(f"  !")
        print(f"  ! Fix: update data/seed/fantasy_prices.json with the post-round-")
        print(f"  ! {highest_actual} prices for every driver and constructor, then re-run.")
        print("  " + "!" * 78)
        print()


def load_fantasy_prices(round_num: int | None = None) -> dict:
    """Load current fantasy prices, applying any round-scoped overlay."""
    return load_fantasy_price_data(round_num=round_num)


def build_predictions_json(round_num: int) -> dict | None:
    """Build the main predictions.json for a round."""
    race_info = load_race_info()
    driver_info = load_driver_info(round_num)
    constructor_info = load_constructor_info()
    prices = load_fantasy_prices(round_num)

    race = race_info.get(round_num, {})
    race_name = race.get("name", f"Round {round_num}")
    is_sprint = round_num in SPRINT_ROUNDS_2026

    # Load fantasy points
    driver_path = PREDICTIONS_DIR / f"round{round_num}" / "fantasy_points.parquet"
    constructor_path = PREDICTIONS_DIR / f"round{round_num}" / "fantasy_points_constructors.parquet"

    if not driver_path.exists():
        print(f"  No fantasy data for round {round_num}")
        return None

    driver_df = pd.read_parquet(driver_path)
    constructor_df = pd.read_parquet(constructor_path) if constructor_path.exists() else pd.DataFrame()

    # Load raw XGBRanker scores from predictions.parquet so the website can do
    # client-side what-if re-ranking (see web/public/scenarios.js). Without these
    # the user-scenarios overlay can't simulate per-driver pace bumps.
    raw_by_driver: dict[str, dict[str, float]] = {}
    sprint_pos_by_driver: dict[str, int] = {}
    pred_parquet_path = PREDICTIONS_DIR / f"round{round_num}" / "predictions.parquet"
    if pred_parquet_path.exists():
        try:
            pred_df = pd.read_parquet(pred_parquet_path)
            for _, prow in pred_df.iterrows():
                abbrev = prow.get("driver_abbrev", prow.get("driver_id"))
                if not abbrev:
                    continue
                entry = {}
                for col, key in [
                    ("predicted_quali_raw", "quali"),
                    ("predicted_race_raw", "race"),
                    ("predicted_sprint_raw", "sprint"),
                ]:
                    if col in prow and pd.notna(prow[col]):
                        entry[key] = float(prow[col])
                raw_by_driver[abbrev] = entry
                if "predicted_sprint_position" in prow and pd.notna(prow.get("predicted_sprint_position")):
                    sprint_pos_by_driver[abbrev] = int(prow["predicted_sprint_position"])
        except Exception as e:
            print(f"  Warning: Could not load raw scores: {e}")

    # Build price lookup from latest fantasy_prices.json
    driver_prices = {}
    if prices and "drivers" in prices:
        for abbrev, p in prices["drivers"].items():
            driver_prices[abbrev] = p["current_price"]
    constructor_prices = {}
    if prices and "constructors" in prices:
        for cid, p in prices["constructors"].items():
            constructor_prices[cid] = p["current_price"]

    # Build driver entries
    drivers_json = []
    for _, row in driver_df.sort_values("total_expected_fantasy_points", ascending=False).iterrows():
        abbrev = row.get("driver_abbrev", row.get("driver_id", ""))
        info = driver_info.get(abbrev, {})

        entry = {
            "driver_id": abbrev,
            "asset_id": row.get("asset_id", abbrev),
            "model_driver_id": row.get("model_driver_id", row.get("driver_id", "")),
            "asset_context": row.get("asset_context", "canonical_season_asset"),
            "asset_legacy_ids": _normalise_asset_legacy_ids(
                row.get("asset_legacy_ids", [])
            ),
            "name": f"{info.get('first_name', '')} {info.get('last_name', '')}".strip() or abbrev,
            "constructor": info.get("constructor_id", row.get("constructor_id", "")),
            "number": info.get("number", 0),
            "asset_note": info.get("asset_note", ""),
            "price_provisional": bool(info.get("price_provisional", False)),
            "replaces_asset_id": info.get("replaces_asset_id"),
            "predicted_quali": int(row["predicted_quali_position"]),
            "qualifying_status": row.get("qualifying_status", "classified"),
            "predicted_grid": int(row.get(
                "predicted_grid_position", row["predicted_quali_position"]
            )),
            "grid_penalty_places": int(row.get("grid_penalty_places", 0)),
            "grid_back_of_grid": bool(row.get("grid_back_of_grid", False)),
            "grid_back_of_grid_order": int(row.get("grid_back_of_grid_order", 0)),
            "predicted_finish": int(row["predicted_race_position"]),
            # projected_points = deterministic total (score if the predicted finishing
            # order holds). expected_points is overwritten below with the risk-adjusted
            # MC mean; we keep BOTH so the UI can show projected vs risk-adjusted.
            "projected_points": round(float(row["total_expected_fantasy_points"]), 1),
            "projected_points_quali": round(float(row.get(
                "expected_quali_pts", row.get("expected_fantasy_points_from_quali", 0)
            )), 1),
            "projected_points_race": round(float(row.get(
                "expected_race_pts", row.get("expected_fantasy_points_from_race", 0)
            )), 1),
            "expected_points": round(float(row["total_expected_fantasy_points"]), 1),
            "expected_points_quali": round(float(row.get("expected_quali_pts", row.get("expected_fantasy_points_from_quali", 0))), 1),
            "expected_points_race": round(float(row.get("expected_race_pts", row.get("expected_fantasy_points_from_race", 0))), 1),
            "confidence": int(row.get("confidence", 50)),
            "confidence_base": int(row.get("confidence_base", row.get("confidence", 50))),
            "asset_confidence_multiplier": float(row.get("asset_confidence_multiplier", 1.0)),
            "asset_mc_noise_multiplier": float(row.get("asset_mc_noise_multiplier", 1.0)),
            "risk": row.get("risk_label", "MEDIUM"),
            "risk_rating": float(row.get("risk_rating", 15)),
            "dnf_probability": float(row.get("dnf_probability", 0.15)),
            "expected_overtakes": int(row.get("expected_overtakes", 0)),
            "expected_positions_gained_lost": int(row.get("expected_positions_gained_lost", 0)),
            "fastest_lap_probability": float(row.get("fastest_lap_probability", 0.05)),
            "dotd_probability": float(row.get("dotd_probability", 0.05)),
            "points_per_million": float(row.get("points_per_million", 0)),
            "value_score": float(row.get("value_score", 0)),
            "current_price": float(row.get("current_price", 10)),
        }

        # Override price from latest fantasy_prices.json if available
        if abbrev in driver_prices:
            entry["current_price"] = driver_prices[abbrev]

        if is_sprint:
            entry["projected_points_sprint_race"] = round(
                float(row.get("expected_sprint_race_pts", 0)), 1
            )
            entry["expected_points_sprint_quali"] = round(
                float(row.get("expected_sprint_quali_pts", 0)), 1
            )
            entry["expected_points_sprint_race"] = round(
                float(row.get("expected_sprint_race_pts", 0)), 1
            )

        # Raw XGBRanker scores per session — consumed by the client-side
        # user-scenarios overlay to re-rank when the user dials a pace bump.
        raw = raw_by_driver.get(abbrev) or {}
        if raw:
            entry["raw_scores"] = {k: round(v, 6) for k, v in raw.items()}
        if abbrev in sprint_pos_by_driver:
            entry["predicted_sprint"] = sprint_pos_by_driver[abbrev]

        drivers_json.append(entry)

    # Merge Monte Carlo data if available
    mc_path = PREDICTIONS_DIR / f"round{round_num}" / "monte_carlo_fantasy.json"
    weather_adjustments_active = None
    calibration_meta = None
    final_fix_meta = None
    if mc_path.exists():
        try:
            with open(mc_path) as f:
                mc_data = json.load(f)
            # Capture weather adjustments metadata for the frontend badges
            sim_params = mc_data.get("simulation_params", {})
            weather_adjustments_active = sim_params.get("weather_adjustments_active")
            final_fix_meta = {
                "qualifying_locked": bool(sim_params.get("qualifying_locked", False)),
                "race_only_ranges": True,
                "points_basis": "projected",
            }
            # Surface calibration metadata so the frontend can show users which
            # adjustments are being applied to predictions. None of these fields
            # change the numbers (those are already baked into the per-driver
            # values above) — they only document what was done.
            calibration_meta = {
                "noise_multiplier": sim_params.get("noise_multiplier"),
                "bias_correction_global": sim_params.get("bias_correction_global"),
                "bias_correction_per_tier": sim_params.get("bias_correction_per_tier"),
                "bias_correction_applied": sim_params.get("bias_correction_applied", False),
                "calibration_rounds": sim_params.get("calibration_rounds"),
                "calibration_source": sim_params.get("calibration_source"),
                "calibration_phase": sim_params.get("calibration_phase"),
            }
            mc_by_driver = {d["driver_abbrev"]: d for d in mc_data.get("drivers", [])}
            for entry in drivers_json:
                mc = mc_by_driver.get(entry["driver_id"])
                if mc:
                    entry["mc_total_mean"] = round(mc.get("mc_total_mean", 0), 1)
                    entry["mc_total_median"] = round(
                        mc.get("mc_total_median", mc.get("mc_total_mean", 0)),
                        1,
                    )
                    entry["mc_total_std"] = round(mc.get("mc_total_std", 0), 1)
                    entry["mc_total_p5"] = round(mc.get("mc_total_p5", 0), 1)
                    entry["mc_total_p25"] = round(mc.get("mc_total_p25", 0), 1)
                    entry["mc_total_p75"] = round(mc.get("mc_total_p75", 0), 1)
                    entry["mc_total_p95"] = round(mc.get("mc_total_p95", 0), 1)
                    if mc.get("mc_total_bins"):
                        entry["mc_total_bins"] = mc["mc_total_bins"]
                    entry["mc_upside"] = round(mc.get("mc_upside", 0), 1)
                    entry["mc_dnf_rate"] = round(mc.get("mc_dnf_rate", 0), 3)
                    entry["mc_overtakes_mean"] = round(mc.get("mc_overtakes_mean", 0), 1)
                    entry["mc_quali_pts_mean"] = round(mc.get("mc_quali_pts_mean", 0), 1)
                    entry["mc_race_pts_mean"] = round(mc.get("mc_race_pts_mean", 0), 1)
                    entry["mc_race_pts_p5"] = round(mc.get("mc_race_pts_p5", 0), 1)
                    entry["mc_race_pts_p25"] = round(mc.get("mc_race_pts_p25", 0), 1)
                    entry["mc_race_pts_median"] = round(mc.get("mc_race_pts_median", 0), 1)
                    entry["mc_race_pts_p75"] = round(mc.get("mc_race_pts_p75", 0), 1)
                    entry["mc_race_pts_p95"] = round(mc.get("mc_race_pts_p95", 0), 1)
                    entry["mc_asset_id"] = mc.get("asset_id", entry.get("asset_id", entry["driver_id"]))
                    entry["mc_model_driver_id"] = mc.get("model_driver_id", entry.get("model_driver_id", ""))
                    entry["mc_asset_noise_multiplier"] = round(
                        float(mc.get("asset_mc_noise_multiplier", entry.get("asset_mc_noise_multiplier", 1.0))),
                        3,
                    )
                    # Use MC mean as primary expected_points (more accurate than deterministic)
                    entry["expected_points"] = round(mc.get("mc_total_mean", 0), 1)
                    entry["expected_points_quali"] = round(mc.get("mc_quali_pts_mean", 0), 1)
                    entry["expected_points_race"] = round(mc.get("mc_race_pts_mean", 0), 1)
                    # Recalculate value score with MC points
                    price = entry.get("current_price", 0)
                    if price > 0:
                        entry["value_score"] = round(entry["expected_points"] / price, 2)
            mc_by_con = {c["constructor_id"]: c for c in mc_data.get("constructors", [])}
        except Exception as e:
            print(f"  Warning: Could not load MC data: {e}")
            mc_by_con = {}
    else:
        mc_by_con = {}

    # Build constructor entries
    constructors_json = []
    for _, row in constructor_df.sort_values("total_expected_fantasy_points", ascending=False).iterrows():
        cid = row["constructor_id"]
        info = constructor_info.get(cid, {})

        entry = {
            "constructor_id": cid,
            "name": info.get("name", row.get("constructor_name", "")),
            "full_name": info.get("full_name", ""),
            "driver_1": row.get("driver_1", ""),
            "driver_2": row.get("driver_2", ""),
            # projected_points = deterministic; expected_points overwritten below with MC mean.
            "projected_points": round(float(row["total_expected_fantasy_points"]), 1),
            "expected_points": round(float(row["total_expected_fantasy_points"]), 1),
            "expected_points_quali": round(float(row.get("expected_quali_pts", 0)), 1),
            "expected_points_race": round(float(row.get("expected_race_pts", 0)), 1),
            "expected_pit_stop_pts": round(float(row.get("expected_pit_stop_pts", 0)), 1),
            "expected_dnf_impact": round(float(row.get("expected_dnf_impact", 0)), 1),
            "dnf_probability": round(float(row.get("dnf_probability", 0.02)), 2),
            "quali_bonus": int(row.get("quali_bonus", 0)),
            "risk": row.get("risk_label", "MEDIUM"),
            "risk_rating": float(row.get("risk_rating", 15)),
            "value_score": float(row.get("value_score", 0)),
            "current_price": float(row.get("current_price", 10)),
        }
        for key in ("driver_1", "driver_2"):
            asset = driver_info.get(entry[key], {})
            entry[f"{key}_name"] = (
                f"{asset.get('first_name', '')} {asset.get('last_name', '')}".strip()
                or asset.get("name", entry[key])
            )

        # Override price from latest fantasy_prices.json if available
        if cid in constructor_prices:
            entry["current_price"] = constructor_prices[cid]

        if is_sprint:
            entry["expected_points_sprint_quali"] = round(float(row.get("expected_sprint_quali_pts", 0)), 1)
            entry["expected_points_sprint_race"] = round(float(row.get("expected_sprint_race_pts", 0)), 1)

        # Merge MC data for constructor if available
        mc_c = mc_by_con.get(cid) if mc_by_con else None
        if mc_c:
            entry["mc_total_mean"] = round(mc_c.get("mc_total_mean", 0), 1)
            entry["mc_total_std"] = round(mc_c.get("mc_total_std", 0), 1)
            entry["mc_total_p5"] = round(mc_c.get("mc_total_p5", 0), 1)
            entry["mc_total_p25"] = round(mc_c.get("mc_total_p25", 0), 1)
            entry["mc_total_p75"] = round(mc_c.get("mc_total_p75", 0), 1)
            entry["mc_total_p95"] = round(mc_c.get("mc_total_p95", 0), 1)
            if mc_c.get("mc_total_bins"):
                entry["mc_total_bins"] = mc_c["mc_total_bins"]
            entry["mc_pit_stop_pts"] = round(mc_c.get("mc_pit_stop_pts", 0), 1)
            entry["mc_dnf_prob"] = round(mc_c.get("mc_dnf_prob", 0.02), 3)
            # Use MC mean as primary expected_points
            entry["expected_points"] = round(mc_c.get("mc_total_mean", 0), 1)
            # Override pit stop pts from MC if available
            if mc_c.get("mc_pit_stop_pts", 0) > 0:
                entry["expected_pit_stop_pts"] = round(mc_c["mc_pit_stop_pts"], 1)
            price = entry.get("current_price", 0)
            if price > 0:
                entry["value_score"] = round(entry["expected_points"] / price, 2)

        constructors_json.append(entry)

    # ----- Team upgrade adjustments (manual modifiers) -----
    # If pipeline/apply_upgrades.py wrote an adjustments.json for this round,
    # merge per-driver adjusted_expected_points / predicted_finish_adjusted etc.
    # The base ML fields (expected_points, predicted_finish) are NOT touched —
    # the adjusted values live alongside as a toggle-able overlay on the site.
    adj_path = PREDICTIONS_DIR / f"round{round_num}" / "adjustments.json"
    upgrade_meta = None
    if adj_path.exists():
        try:
            with open(adj_path) as f:
                adj_data = json.load(f)
            by_driver = {d["driver_abbrev"]: d for d in adj_data.get("drivers", [])}
            modifiers_applied = adj_data.get("modifiers_applied", {})
            driver_modifiers_applied = adj_data.get("driver_modifiers_applied", {})
            constructor_pts_delta = {cid: 0.0 for cid in modifiers_applied}
            for entry in drivers_json:
                d_adj = by_driver.get(entry["driver_id"])
                if not d_adj:
                    continue
                pts_delta = float(d_adj.get("total_points_delta", 0))
                entry["expected_points_adjusted"] = round(entry["expected_points"] + pts_delta, 1)
                entry["points_delta"] = round(pts_delta, 1)
                entry["predicted_quali_adjusted"] = d_adj["adjusted"]["quali"]
                entry["predicted_finish_adjusted"] = d_adj["adjusted"]["race"]
                if "sprint" in d_adj["adjusted"]:
                    entry["predicted_sprint_adjusted"] = d_adj["adjusted"]["sprint"]
                entry["pace_bump"] = round(float(d_adj.get("pace_bump", 0)), 2)
                # Roll up the constructor's points delta = sum of both drivers'
                # quali + race + sprint deltas (driver-level position-points only,
                # excludes DOTD — same exclusion the real constructor scoring uses).
                cid = entry.get("constructor")
                if cid in constructor_pts_delta:
                    q = d_adj.get("points_delta", {}).get("quali", 0)
                    r = d_adj.get("points_delta", {}).get("race", 0)
                    s = d_adj.get("points_delta", {}).get("sprint", 0)
                    constructor_pts_delta[cid] += float(q + r + s)
            for c_entry in constructors_json:
                cid = c_entry.get("constructor_id")
                if cid in constructor_pts_delta:
                    delta = constructor_pts_delta[cid]
                    c_entry["expected_points_adjusted"] = round(c_entry["expected_points"] + delta, 1)
                    c_entry["points_delta"] = round(delta, 1)
                    c_entry["pace_bump"] = round(float(modifiers_applied.get(cid, 0)), 2)
            upgrade_meta = {
                "modifiers": modifiers_applied,
                "driver_modifiers": driver_modifiers_applied,
                "scope": adj_data.get("scope", "all"),
            }
            print(f"  Merged upgrade adjustments: {len(modifiers_applied)} team(s), {len(driver_modifiers_applied)} driver(s), scope={upgrade_meta['scope']}")
        except Exception as e:
            print(f"  Warning: Could not load team upgrade adjustments: {e}")

    # Per-session adjacent-gap median in raw-score space. The user-scenarios
    # overlay uses these to convert "positions gained" (UI surface unit) into
    # raw-score bumps: bump_per_position ≈ gap_median. A wider gap means it
    # takes more pace to gain a position on that session.
    score_unit = {}
    for key in ("quali", "race", "sprint"):
        values = sorted(
            (r.get(key) for r in raw_by_driver.values() if key in r),
            reverse=True,
        )
        if len(values) < 2:
            continue
        gaps = [abs(values[i] - values[i + 1]) for i in range(len(values) - 1)]
        gaps.sort()
        mid = len(gaps) // 2
        median = gaps[mid] if len(gaps) % 2 else 0.5 * (gaps[mid - 1] + gaps[mid])
        # Guard against degenerate (all-zero) raw scores.
        if median > 1e-9:
            score_unit[f"{key}_gap_median"] = round(median, 6)

    payload = {
        "race": race_name,
        "round": round_num,
        "season": CURRENT_SEASON,
        "circuit": race.get("circuit", ""),
        "date": race.get("date", ""),
        "is_sprint_weekend": is_sprint,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "drivers": drivers_json,
        "constructors": constructors_json,
    }
    if score_unit:
        payload["score_unit"] = score_unit
    if upgrade_meta:
        payload["upgrade_adjustments"] = upgrade_meta
    if weather_adjustments_active is not None:
        if weather_adjustments_active.get("provenance_version") == 1:
            from pipeline.weather_provenance import validate_simulation_weather
            validate_simulation_weather(load_prediction_metadata(round_num), weather_adjustments_active)
        # Surfaced to the frontend so driver/constructor cards can show
        # wet/cold badges and the weather widget can render an explainer
        # of what's being adjusted in the Monte Carlo.
        payload["weather_adjustments"] = weather_adjustments_active
    if calibration_meta is not None:
        payload["calibration"] = calibration_meta
    if final_fix_meta is not None:
        payload["final_fix"] = final_fix_meta
    price_assumption = (prices.get("active_round_override") or {}).get("price_change_assumption")
    if isinstance(price_assumption, dict) and price_assumption.get("round") == round_num:
        # Site price brackets and both email audiences use the same explicit
        # provisional rule. It does not alter recorded historical points.
        payload["price_change_assumption"] = price_assumption
    payload["driver_assets"] = roster_provenance(round_num)
    return payload


def build_season_summary(current_round: int | None = None) -> dict:
    """
    Build season summary: completed rounds with results,
    price history, cumulative PPM, and standings.
    """
    race_info = load_race_info()
    # Summary remains historical/canonical by default; current R14 live
    # prices/roster are exposed by build_predictions_json without rewriting
    # prior driver history rows.
    driver_info = load_driver_info(current_round)
    prices = load_fantasy_prices(current_round)

    # Gather completed rounds
    completed_rounds = []
    for rnd_num in sorted(race_info):
        pred_path = PREDICTIONS_DIR / f"round{rnd_num}" / "fantasy_points.parquet"
        post_race_path = PREDICTIONS_DIR / f"round{rnd_num}" / "post_race_analysis.json"
        actual_path = PREDICTIONS_DIR / f"round{rnd_num}" / "actual_fantasy_points.json"

        race = race_info.get(rnd_num, {})
        if race.get("cancelled"):
            continue

        round_entry = {
            "round": rnd_num,
            "name": race.get("name", f"Round {rnd_num}"),
            "circuit": race.get("circuit", ""),
            "date": race.get("date", ""),
            "has_predictions": pred_path.exists() or (WEB_DATA_DIR / f"predictions_round{rnd_num}.json").exists(),
            "has_post_race": post_race_path.exists() or (WEB_DATA_DIR / f"post_race_round{rnd_num}.json").exists(),
            "has_actual": actual_path.exists() or (WEB_DATA_DIR / f"actual_round{rnd_num}.json").exists(),
        }
        completed_rounds.append(round_entry)

    # Driver price data
    driver_prices = {}
    if prices and "drivers" in prices:
        for abbrev, p in prices["drivers"].items():
            info = driver_info.get(abbrev, {})
            change = p["current_price"] - p["starting_price"]
            driver_prices[abbrev] = {
                "name": f"{info.get('first_name', '')} {info.get('last_name', '')}".strip() or abbrev,
                "constructor": info.get("constructor_id", ""),
                "current_price": p["current_price"],
                "starting_price": p["starting_price"],
                "price_change": round(change, 1),
                "price_trend": "up" if change > 0.2 else ("down" if change < -0.2 else "stable"),
            }

    # Constructor price data
    constructor_price_data = {}
    constructor_info = load_constructor_info()
    if prices and "constructors" in prices:
        for cid, p in prices["constructors"].items():
            info = constructor_info.get(cid, {})
            change = p["current_price"] - p["starting_price"]
            constructor_price_data[cid] = {
                "name": info.get("name", cid),
                "full_name": info.get("full_name", cid),
                "current_price": p["current_price"],
                "starting_price": p["starting_price"],
                "price_change": round(change, 1),
                "price_trend": "up" if change > 0.2 else ("down" if change < -0.2 else "stable"),
            }

    return {
        "season": CURRENT_SEASON,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rounds": completed_rounds,
        "driver_prices": driver_prices,
        "constructor_prices": constructor_price_data,
    }


def copy_analysis_files(round_num: int, *, include_fp: bool = True) -> None:
    """Copy FP and post-race analysis JSONs to web data dir."""
    # FP analysis
    fp_path = PREDICTIONS_DIR / f"round{round_num}" / "fp_analysis.json"
    if include_fp and fp_path.exists():
        with open(fp_path) as f:
            data = json.load(f)
        out = WEB_DATA_DIR / "fp_analysis.json"
        with open(out, "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Copied FP analysis -> {out}")

    # Post-race analysis (copy all available)
    for rnd in sorted(load_race_info()):
        pr_path = PREDICTIONS_DIR / f"round{rnd}" / "post_race_analysis.json"
        if pr_path.exists():
            with open(pr_path) as f:
                data = json.load(f)
            out = WEB_DATA_DIR / f"post_race_round{rnd}.json"
            with open(out, "w") as f:
                json.dump(data, f, indent=2)


def sync_official_points() -> None:
    """Sync official fantasy points from seed to web data directory."""
    src = SEED_DIR / "official_fantasy_points.json"
    dst = WEB_DATA_DIR / "official_points.json"
    if src.exists():
        with open(src) as f:
            data = json.load(f)
        with open(dst, "w") as f:
            json.dump(data, f, indent=2)
        n_rounds = len(data.get("rounds", {}))
        print(f"  Synced official points ({n_rounds} rounds) -> {dst}")
    else:
        print("  No official_fantasy_points.json seed file found, skipping")


def sync_pitstop_points() -> None:
    """Sync manually-recorded official pit-stop points from seed to web data."""
    src = SEED_DIR / "pitstop_points.json"
    dst = WEB_DATA_DIR / "pitstop_points.json"
    if src.exists():
        with open(src) as f:
            data = json.load(f)
        with open(dst, "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Synced official pit-stop points ({len(data.get('rounds', {}))} rounds) -> {dst}")
    else:
        print("  No pitstop_points.json seed file found, skipping")


def build_track_data_json() -> dict:
    """Export track classification data for frontend track similarity engine.

    Exports the 9-dimensional feature vectors, race-to-circuit mapping, and
    feature names for computing cosine similarity in the browser.
    Only includes circuits on the 2026 calendar (not historical one-offs).
    """
    # Load race calendar to get active circuit IDs
    with open(SEED_DIR / "races.json") as f:
        races = json.load(f)["races"]

    active_circuits = set()
    race_circuit_map = {}
    for race in races:
        if race.get("cancelled"):
            continue
        race_name = race["name"].lower().strip()
        circuit_id = RACE_NAME_TO_CIRCUIT.get(race_name, "unknown")
        if circuit_id != "unknown":
            active_circuits.add(circuit_id)
            race_circuit_map[race["name"]] = circuit_id

    # Export track features (only active circuits + some similar ones for similarity)
    track_features = {}
    for cid, features in TRACK_DATABASE.items():
        if cid in active_circuits:
            track_features[cid] = features

    return {
        "track_features": track_features,
        "race_circuit_map": race_circuit_map,
        "feature_names": TRACK_FEATURE_NAMES,
        "sprint_rounds": SPRINT_ROUNDS_2026,
    }


def build_driver_history_json() -> dict:
    """Export per-driver and per-constructor actual fantasy points by round.

    Aggregates from actual_round{N}.json files in web data directory.
    Used by the multi-week planner for track-affinity scoring.
    """
    race_info = load_race_info()
    drivers = {}
    constructors = {}

    for rnd_num in sorted(race_info):
        if rnd_num in CANCELLED_ROUNDS_2026:
            continue

        actual_path = WEB_DATA_DIR / f"actual_round{rnd_num}.json"
        if not actual_path.exists():
            continue

        with open(actual_path) as f:
            actual = json.load(f)

        race = race_info.get(rnd_num, {})
        race_name = race.get("name", "").lower().strip()
        circuit_id = RACE_NAME_TO_CIRCUIT.get(race_name, "unknown")

        # Driver points
        for d in actual.get("drivers", []):
            did = d["driver_id"]
            if did not in drivers:
                drivers[did] = {"rounds": []}
            drivers[did]["rounds"].append({
                "round": rnd_num,
                "circuit_id": circuit_id,
                "points": d.get("total_points", 0),
                "is_dnf": d.get("is_dnf", False),
            })

        # Constructor points
        for c in actual.get("constructors", []):
            cid = c["constructor_id"]
            if cid not in constructors:
                constructors[cid] = {"rounds": []}
            constructors[cid]["rounds"].append({
                "round": rnd_num,
                "circuit_id": circuit_id,
                "points": c.get("total_points", 0),
            })

    return {
        "season": CURRENT_SEASON,
        "drivers": drivers,
        "constructors": constructors,
    }


def main():
    parser = argparse.ArgumentParser(description="Export website JSON data")
    parser.add_argument("--round", type=int, required=True)
    parser.add_argument("--actuals-only", action="store_true",
                        help="Refresh completed-race data without rewriting pre-race forecasts or live FP data")
    parser.add_argument("--phase", choices=("auto", *VALID_PHASES), default="auto",
                        help="Pipeline phase that produced this prediction "
                             "(pre_fp/post_fp/post_quali). Default 'auto' detects from data state.")
    parser.add_argument("--force", action="store_true",
                        help="Override race-completed guards (overwrite existing per-round archives)")
    parser.add_argument(
        "--replace-phase-archive",
        action="store_true",
        help=(
            "Explicitly correct an existing frozen phase archive. --force does "
            "not imply this; every run is still retained in data/audit."
        ),
    )
    parser.add_argument("--reconstructed", action="store_true",
                        help="Mark this export as a post-hoc reconstruction (sets reconstructed=true in JSON)")
    parser.add_argument("--audit-label", type=str, default=None,
                        help="Free-form note to attach to the audit log entry (e.g. 'recovery', 'manual_rerun')")
    parser.add_argument("--no-audit", action="store_true",
                        help="Skip writing an audit log entry (use sparingly; defeats the safety net)")
    args = parser.parse_args()

    round_num = args.round
    print("=" * 70)
    print(f"BoxBoxF1Fantasy — Export Website JSON (Round {round_num})")
    print("=" * 70)

    if round_num in CANCELLED_ROUNDS_2026:
        print(f"Round {round_num} is cancelled.")
        return

    # Resolve phase
    phase = args.phase if args.phase != "auto" else detect_phase(round_num)
    print(f"  Phase: {phase}{' (auto-detected)' if args.phase == 'auto' else ''}")

    # Stale-price-check: warn if seasonSummary has more actuals than fantasy_prices
    # has price_history entries. After each race, prices in F1 Fantasy update — if
    # we forget to record the new prices in fantasy_prices.json, every downstream
    # calculation (price-change brackets, value scores, PPM) uses stale prices.
    _warn_if_prices_stale()

    WEB_DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Current round predictions
    print("\n[1] Exporting predictions...")
    predictions = None if args.actuals_only else build_predictions_json(round_num)
    if predictions:
        # Sanity guard: flag grossly-broken predictions (all zeros, NaNs, a
        # winner predicted to score single digits, ranking collapse) BEFORE we
        # write them to the live site. This is a smoke alarm — it does not block
        # the export (model output is the user's call), but it prints loud
        # problems so a regression like the bias-nerf can't ship silently.
        sane = _sanity_report(predictions, label=f"R{round_num} {phase}")
        if not sane and not args.force:
            print("  NOTE: sanity problems above. Export continues; re-check the model/MC "
                  "output. Pass --force to silence this note.")

        # Tag the payload with phase + reconstruction info
        predictions["phase"] = phase
        predictions["exported_at"] = datetime.now(timezone.utc).isoformat()
        # Recency-form blend (pipeline/form_blend.py). Runs before any file is
        # written so the live file, phase archives, audit snapshot and V13 all
        # carry the same published numbers. Pre-FP and post-FP only.
        form_blend = apply_form_blend(predictions, round_num, phase)
        print(f"  Form blend: {form_blend}")
        metadata = load_prediction_metadata(round_num) or {}
        # Re-exporting actuals must not make an old forecast look newly simulated.
        if metadata.get("round") == round_num and metadata.get("generated_at"):
            predictions["simulation_generated_at"] = metadata["generated_at"]
        if (phase in {"post_fp", "post_quali"} and metadata.get("phase") == phase
                and metadata.get("round") == round_num):
            predictions["fp_sessions_included"] = metadata.get("fp_sessions_included", [])
            predictions["fp_data_sources"] = metadata.get("fp_data_sources", [])
            predictions["fp_coverage_note"] = metadata.get("fp_coverage_note")
            predictions["sprint_grid_is_actual"] = bool(metadata.get("sprint_grid_is_actual"))
        if args.reconstructed:
            predictions["reconstructed"] = True

        # Current-round live file: this is what the homepage shows. Guard against
        # accidentally overwriting it with a past round's data — that happens when
        # you re-run --round N on a completed round to refresh derived data (e.g.
        # post-race pit stop corrections). The fix is to only overwrite the live
        # file when this round is genuinely the current/next upcoming round.
        live_path = WEB_DATA_DIR / "predictions.json"
        live_round = None
        if live_path.exists():
            try:
                with open(live_path) as f:
                    live_round = json.load(f).get("round")
            except (json.JSONDecodeError, OSError):
                live_round = None

        # If the current live file is for a LATER round than the one we're
        # exporting, the user is doing a backfill/refresh — don't downgrade
        # the homepage. The phase archive + canonical archive still get written.
        if (live_round is not None and isinstance(live_round, int)
                and round_num < live_round and not args.force):
            print(f"  [SKIP] live predictions.json: file shows round {live_round}, "
                  f"refusing to overwrite with older round {round_num} "
                  f"(use --force to override)")
        else:
            with open(live_path, "w") as f:
                json.dump(predictions, f, indent=2)

        # Phase-tagged archive: frozen on first write. Later reruns still update
        # live predictions and append to data/audit, but they cannot silently
        # rewrite the public accuracy record.
        phase_archive = WEB_DATA_DIR / f"predictions_round{round_num}_{phase}.json"
        phase_archive_written = write_phase_archive_safely(
            phase_archive,
            predictions,
            round_num,
            phase,
            replace=args.replace_phase_archive,
        )
        if phase_archive_written and not args.reconstructed:
            try:
                holdout_path = freeze_phase_archive(
                    phase_archive,
                    round_num,
                    phase,
                    prediction_metadata=load_prediction_metadata(round_num),
                )
                print(f"  Prospective holdout -> {holdout_path}")
            except Exception as exc:
                print(f"  WARNING: prospective holdout registration failed: {exc}")

        # Preserve each practice/SQ version as well as the original phase holdout.
        write_session_archive(predictions, round_num)

        # Canonical archive: guarded against post-race overwrite
        canonical_archive = WEB_DATA_DIR / f"predictions_round{round_num}.json"
        write_archive_safely(
            canonical_archive,
            predictions,
            round_num,
            label="canonical archive",
            force=args.force,
        )
        print(f"  {len(predictions['drivers'])} drivers, {len(predictions['constructors'])} constructors")

        # Append-only audit log: record this prediction event with a full snapshot
        # in data/audit/. Survives canonical-archive overwrites and gives us a
        # recovery path if web/public/data/ files get corrupted.
        if not args.no_audit:
            try:
                audit_result = record_prediction_event(
                    round_num=round_num,
                    phase=phase,
                    predictions_json=predictions,
                    prediction_metadata=load_prediction_metadata(round_num),
                    actuals_json=load_actuals(round_num),
                    event_label=args.audit_label or ("reconstructed" if args.reconstructed else None),
                )
                print(f"  Audit -> {audit_result['snapshot_path']}")
            except Exception as e:
                print(f"  WARNING: audit logging failed: {e}")

    # 2. Season summary
    print("[2] Building season summary...")
    summary = build_season_summary(round_num)
    with open(WEB_DATA_DIR / "season_summary.json", "w") as f:
        json.dump(summary, f, indent=2)
    print(f"  {len(summary['rounds'])} rounds, {len(summary['driver_prices'])} driver prices, {len(summary.get('constructor_prices', {}))} constructor prices")

    # 3. Sync official fantasy points
    print("[3] Syncing official points...")
    sync_official_points()
    sync_pitstop_points()

    # 4. Analysis files
    print("[4] Copying analysis files...")
    copy_analysis_files(round_num, include_fp=not args.actuals_only)

    # 5. Track data for multi-week planner
    print("[5] Exporting track data...")
    track_data = build_track_data_json()
    with open(WEB_DATA_DIR / "track_data.json", "w") as f:
        json.dump(track_data, f, indent=2)
    print(f"  {len(track_data['track_features'])} circuits, {len(track_data['race_circuit_map'])} race mappings")

    # 6. Driver history for multi-week planner
    print("[6] Exporting driver history...")
    history = build_driver_history_json()
    with open(WEB_DATA_DIR / "driver_history.json", "w") as f:
        json.dump(history, f, indent=2)
    print(f"  {len(history['drivers'])} drivers, {len(history['constructors'])} constructors with history")

    accuracy = build_accuracy_prelock_index(WEB_DATA_DIR)
    (WEB_DATA_DIR / 'accuracy_prelock.json').write_text(
        json.dumps(accuracy, separators=(',', ':')), encoding='utf-8')
    print(f"  Accuracy: {len(accuracy['rounds'])} complete pre-lock forecasts")

    if not args.actuals_only:
        decision = refresh_v13_after_export(round_num, phase, reconstructed=args.reconstructed)
        if decision:
            print(f"  V13 refreshed -> {decision['source_generated_at']}")

    print(f"\nAll data exported to {WEB_DATA_DIR}")
    print("=" * 70)


if __name__ == "__main__":
    main()

"""Finishing order, fan votes, outcome bins and retirement history in the simulation."""
import importlib
import json

import numpy as np
import pandas as pd
import pytest

from config import settings

mc = importlib.import_module("pipeline.08_monte_carlo_fantasy")
fantasy = importlib.import_module("pipeline.07_calculate_fantasy")


def test_survivors_close_up_behind_retired_cars():
    order = np.array([1, 2, 3, 4, 5])
    retired = np.array([True, False, True, False, False])
    assert mc.classified_positions(order, retired).tolist() == [5, 1, 5, 2, 3]
    assert mc.classified_positions(order, np.zeros(5, dtype=bool)).tolist() == order.tolist()


def simulate(monkeypatch, **kwargs):
    monkeypatch.setattr(mc, "load_overtake_history", lambda: {})
    monkeypatch.setattr(mc, "load_drivers_info", lambda: {})
    monkeypatch.setattr(mc, "load_mechanical_shares", lambda ids: np.full(len(ids), 0.5))
    n = 22
    ids = [f"D{i:02d}" for i in range(n)]
    pred = pd.DataFrame({
        "driver_id": ids, "driver_abbrev": ids, "constructor_id": [f"team_{i // 2}" for i in range(n)],
        "confidence": 70, "predicted_quali_position": range(1, n + 1), "predicted_race_position": range(1, n + 1),
    })
    points = pd.DataFrame({"driver_id": ids, "driver_abbrev": ids, "dnf_probability": 0.2})
    return mc.run_simulations(pred, points, n_sims=400, seed=7, **kwargs)


def test_every_race_awards_a_full_top_ten(monkeypatch):
    drivers = simulate(monkeypatch)["drivers"]
    assert sum(d["prob_top10"] for d in drivers) == pytest.approx(10, abs=0.02)
    # Without raw model scores the predicted winner must still be the favourite.
    by_id = {d["driver_abbrev"]: d for d in drivers}
    assert by_id["D00"]["mc_total_mean"] > by_id["D21"]["mc_total_mean"]


def test_past_winners_raise_driver_of_the_day_odds(monkeypatch):
    def share(**kwargs):
        return float((simulate(monkeypatch, **kwargs)["_sim_arrays"]["all_dotd_idx"] == 10).mean())
    # Eight wins against eight prior votes: about half the draws, less retirements.
    assert share() < 0.15
    assert 0.35 < share(dotd_winners=["D10"] * 8) < 0.6
    assert mc.sample_dotd_favourite([None], np.array([False]), np.random.default_rng(0)) == -1


def test_dotd_history_stops_before_the_forecast_round():
    winners = json.loads((settings.SEED_DIR / "dotd_winners.json").read_text())["winners"]
    assert settings.load_dotd_winners(1) == []
    assert settings.load_dotd_winners(8) == [winners[r] for r in ("1", "2", "3", "6", "7")]


def test_outcome_bins_keep_the_mean_and_the_losses():
    pts = np.random.default_rng(1).normal(5, 20, 10_000)
    bins = mc.distribution_bins(pts)
    assert len(bins) == 20 and bins == sorted(bins)
    assert np.mean(bins) == pytest.approx(pts.mean(), abs=0.1)
    assert np.maximum(bins, 0).mean() == pytest.approx(np.maximum(pts, 0).mean(), abs=0.1)


def test_retirement_history_survives_an_empty_prediction_cache(tmp_path, monkeypatch):
    web, cache = tmp_path / "web", tmp_path / "predictions"
    web.mkdir(), cache.mkdir()
    monkeypatch.setattr(fantasy, "PREDICTIONS_DIR", cache)
    monkeypatch.setattr(fantasy, "WEB_DATA_DIR", web)
    monkeypatch.setattr(fantasy, "JOLPICA_MODEL_ROWS_DIR", tmp_path)
    field = pd.DataFrame({"driver_id": ["fragile", "mate", "solid"], "constructor_id": ["red", "red", "blue"]})

    def results(season=settings.CURRENT_SEASON):
        return json.dumps({"season": season, "drivers": [
            {"driver_id": "fragile", "constructor": "red", "is_dnf": True},
            {"driver_id": "mate", "constructor": "red", "is_dnf": False},
            {"driver_id": "solid", "constructor": "blue", "is_dnf": False}]})

    for rnd in range(1, 9):
        (web / f"actual_round{rnd}.json").write_text(results())
    risk = fantasy.calculate_risk_ratings(field)
    # An unreliable car also raises its team-mate above the rest of the field.
    assert risk["fragile"] > risk["mate"] > risk["solid"]

    for rnd in range(1, 9):
        (web / f"actual_round{rnd}.json").write_text(results(settings.CURRENT_SEASON - 1))
    assert len(set(fantasy.calculate_risk_ratings(field).values())) == 1

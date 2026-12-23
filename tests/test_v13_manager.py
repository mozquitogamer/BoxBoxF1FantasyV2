from datetime import datetime
import json

import pytest

from pipeline import build_v13_manager as v13
from pipeline import publish_v13_decision as publish

pytestmark = pytest.mark.usefixtures("uncorrected_v13_history")


def test_v13_replay_preserves_full_season_score_and_provenance() -> None:
    payload = v13.build_payload(use_correction=False)
    replay = payload["research_replay"]

    assert replay["base_points_before_final_fix"] == 2572.0
    assert replay["final_fix_adjustment"] == 22.0
    assert replay["total_points"] == 2594.0
    assert replay["final_budget"] == 125.3

    rounds = replay["rounds"]
    assert [row["round"] for row in rounds] == [1, 2, 3, 6, 7, 8, 9, 10, 11, 12, 13]
    assert all(row["post_fp_final"]["phase"] == "post_fp" for row in rounds)
    assert all(len(row["post_fp_final"]["archive_sha256"]) == 64 for row in rounds)
    assert [row["provenance"] for row in rounds[:3]] == ["reconstructed"] * 3


def test_v13_uses_only_qualifying_locked_data_for_final_fix() -> None:
    payload = v13.build_payload(use_correction=False)
    round_13 = payload["research_replay"]["rounds"][-1]
    final_fix = round_13["final_fix"]

    assert final_fix["phase"] == "post_quali"
    assert final_fix["points_basis"] == "projected_points_race"
    assert final_fix["outgoing"] == "HAM"
    assert final_fix["incoming"] == "NOR"
    assert final_fix["actual_gain"] == 22.0
    assert round_13["actual_points"] == 223.0
    assert round_13["cumulative_points"] == 2594.0

    # Historical assertions stay tied to R14 as the live season advances.
    live = next(row for row in payload["live_history"] if row["round"] == 14)
    assert live["budget_after"] == 127.0
    assert live["actual_points"] == 246.0
    assert live["projected_points"] == 221.6
    assert live["score_delta_vs_projection"] == 24.4
    assert live["cumulative_points"] == 2840.0


def test_r14_early_thoughts_are_frozen_from_a_pre_lock_archive() -> None:
    decision = v13._live_decision(14, "pre_fp")

    assert decision["phase"] == "pre_fp"
    assert decision["status"] == "corrected_provisional"
    assert decision["revision"] == 6
    assert "Sprint start" in decision["correction_reason"]
    assert decision["lock_deadline"] == "2026-08-22T10:00:00Z"
    assert datetime.fromisoformat(decision["source_generated_at"]) < datetime.fromisoformat(
        decision["lock_deadline"].replace("Z", "+00:00")
    )
    assert v13._archive_sha256_matches(v13.ROOT / decision["archive"], decision["archive_sha256"])
    assert "HAD" not in decision["drivers"]
    assert "LAW" not in decision["drivers"]
    assert set(decision["drivers"]).issubset(
        {row["asset_id"] for row in v13.active_driver_assets(14)}
    )
    assert {"HAD", "LAW"}.issubset(decision["changes"]["drivers_out"])
    assert not {"HAD", "LAW"}.intersection(decision["drivers"])
    assert decision["transfers"] == 3
    assert decision["transfer_penalty"] == 10


def test_publishing_an_existing_decision_is_idempotent(tmp_path, monkeypatch) -> None:
    path = v13.DECISION_DIR / "round14_pre_fp.json"
    before = path.read_bytes()
    public_path = tmp_path / "v13_manager.json"
    public_path.write_text(json.dumps(v13.build_payload(use_correction=False)), encoding="utf-8")
    monkeypatch.setattr(publish, "PUBLIC_PATH", public_path)
    monkeypatch.setattr(v13, "main", lambda: None)
    decision = publish.publish(14, "pre_fp")

    assert path.read_bytes() == before
    assert v13._archive_sha256_matches(v13.ROOT / decision["archive"], decision["archive_sha256"])


def test_live_price_gain_value_is_horizon_aware_and_calibrated() -> None:
    assert 4.4 < v13.live_price_gain_value(15) < 4.7
    assert v13.live_price_gain_value(25) == 0.0
    assert v13.live_price_gain_value(20) > v13.live_price_gain_value(23)


def test_live_madrid_policy_respects_corrected_budget() -> None:
    public = v13.build_payload(use_correction=False)
    history = {row["round"]: row for row in public["live_history"]}
    monza = history[15]
    prior_budget = history[14]["budget_after"]
    madrid_opening = publish.season.TeamState(
        drivers=tuple(monza["post_fp_final"]["drivers"]),
        constructors=tuple(monza["post_fp_final"]["constructors"]),
        bank=round(prior_budget - monza["post_fp_final"]["team_cost"], 1),
        budget=monza["budget_after"],
        free_transfers=monza["free_transfers_next"],
    )
    round_data = publish._round_input(16, "pre_fp")
    candidate = publish.season.choose_lineup(
        round_data=round_data,
        combos=publish.season.build_combo_matrices(round_data),
        state=madrid_opening,
        strategy=v13.V13_STRATEGY,
        chip=None,
        risk_profile=v13.V13_RISK_PROFILE,
        price_gain_value=v13.live_price_gain_value(16),
    )

    assert candidate.constructors == ("mercedes", "ferrari")
    assert candidate.projected_points == 209.4
    assert candidate.cost == 127.1
    assert candidate.cost <= madrid_opening.budget
    assert candidate.transfer_penalty == 0


def test_public_manager_distinguishes_live_policy_from_replay_policy() -> None:
    payload = v13.build_payload(use_correction=False)

    assert payload["manager"]["policy_version"] == "2026.3"
    assert payload["manager"]["policy"]["price_gain_weight"] == round(
        v13.live_price_gain_value(payload["current_state"]["next_round"]), 3
    )
    assert payload["manager"]["policy"]["research_replay_price_gain_weight"] == 20.0

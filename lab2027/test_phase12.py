"""Fast regression checks on only the compact branch data."""
import json
from pathlib import Path
import shutil
import numpy as np

import pandas as pd
import pytest

from run_season import LAB, audit, fingerprint, verify_inputs

from season import engine


def test_inputs_cover_every_lock():
    config = verify_inputs()
    assert config["rounds"] == [1, 2, 3, *range(6, 26)]
    df = pd.read_csv(LAB / "inputs/predictions.csv")
    assert list(df.r.unique()) == config["rounds"]
    assert not df.duplicated(["r", "asset"]).any()
    assert df.groupby("r").size().eq(33).all()
    assert df.query("kind == 'driver'").groupby("r").size().eq(22).all()
    assert df.query("kind == 'constructor'").groupby("r").size().eq(11).all()
    assert set(df.loc[df.origin == "Reconstructed", "r"]) == {1, 2}
    archived = df.loc[df.r > 2]
    assert (pd.to_datetime(archived.forecast_generated_utc, utc=True, format="mixed") <=
            pd.to_datetime(archived.team_lock_utc, utc=True, format="mixed")).all()


def test_contract_rejects_modified_or_missing_inputs(tmp_path):
    config = verify_inputs()
    for name in ["season2026.json", *config["files"]]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(LAB / name, path)
    cal = tmp_path / "inputs/calendar.csv"
    cal.write_bytes(cal.read_bytes().replace(b"\n", b"\r\n"))
    verify_inputs(tmp_path)
    cal.write_bytes(cal.read_bytes().split(b"\n", 1)[1])
    with pytest.raises(ValueError, match="Changed replay input"):
        verify_inputs(tmp_path)
    cal.unlink()
    with pytest.raises(ValueError, match="Missing replay input"):
        verify_inputs(tmp_path)


def test_current_and_future_results_cannot_change_china_request():
    inputs = engine.Inputs()
    sim = engine.Season("Veteran", inputs)
    st = engine.Manager()
    row, picks = sim.initial(0, st)
    st, _ = sim.settle(0, st, picks, row["chip"])
    before = engine.snapshot(sim, 1, st)
    assert before["round"] == 2 and before["held"] == list(st.assets)
    for frame in inputs.chunks[1:]:
        frame["actual"] = -99999
    fresh = engine.Season("Veteran", inputs)
    assert engine.snapshot(fresh, 1, st) == before



def test_gated_control_scores_and_boost_migration():
    inputs = engine.Inputs()
    sim = engine.Season("Marginal", inputs)
    state = engine.Manager()
    rows = []
    for i, r in enumerate(engine.ROUNDS):
        request = engine.snapshot(sim, i, state)
        # The retained manager supplies the exact Control choice.
        picks = [request["assets"].index(k) for k in request["reference"]]
        after, row = sim.settle(i, state, np.array(picks), request["calendar"][0]["chip"])
        row.update(policy="Control", candidate="Reference")
        info = audit(sim, i, state, after, row, inputs)
        if r == 12:
            assert (row["fix_out"], row["fix_in"], row["boost"]) == ("ANT", "NOR", "ANT")
            assert info == dict(race_boost="NOR", retained_pre_race=10, incoming_race=32)
            assert "ANT" in after.assets and "NOR" not in after.assets
            with pytest.raises(ValueError, match="score"):
                audit(sim, i, state, after, dict(row, net=row["net"] - 32), inputs)
        rows.append(row)
        state = after
    expected = verify_inputs()["baseline"]["Marginal/Control"]
    assert state.total == expected["total"]
    assert len(set(state.used)) == 6
    assert fingerprint(rows) == expected["ledger_sha256"]
    rows[0]["boost"] = "changed"
    assert fingerprint(rows) != expected["ledger_sha256"]

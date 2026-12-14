"""Safety checks for the research replay. Uses small draws and temporary outputs."""
from copy import deepcopy
import numpy as np
import pandas as pd
import pytest
from forecast import archive, HERE
from field_replay import read_json, SEED, prepare, simulate, mc, weekend, digest
from field_report import risk


def sample(r=22):
    rows = archive()[0].query("r==@r").copy()
    scores = pd.read_csv(HERE/"scores.csv").query("r==@r")
    ctx = read_json(HERE/"weekends.json")[str(r)]
    pits = read_json(SEED/"pitstop_points.json")["rounds"]
    return rows,scores,ctx,pits


def test_prelock_and_future_exclusion():
    rows,scores,ctx,pits = sample(12)
    p,past = prepare(rows,scores,ctx,pits)
    assert past.index.max()==11
    rows["actual"] = -12345
    pits["12"]["mercedes"] = 909
    pits["25"]["mercedes"] = 909
    other,prior = prepare(rows,scores,ctx,pits)
    pd.testing.assert_frame_equal(p,other)
    pd.testing.assert_frame_equal(past,prior)
    late = deepcopy(ctx)
    late["weather"]["source"] = "2026-12-31T00:00:00Z"
    with pytest.raises(ValueError,match="future"):
        prepare(rows,scores,late,pits)
    rows["team_lock_utc"] = ctx["generated"]
    with pytest.raises(ValueError,match="late"):
        prepare(rows,scores,ctx,pits)


@pytest.mark.parametrize("r",[7,19,22])
def test_constructor_identity_grid_and_frozen_history(r,monkeypatch):
    def fail(*args,**kwargs):
        raise AssertionError("Read a live data file")
    for name in ["load_overtake_history","load_drivers_info","load_mechanical_shares","official_pitstop_history"]:
        monkeypatch.setattr(mc,name,fail)
    args = sample(r)
    p,prior = prepare(*args)
    d = simulate(p,prior,args[2],40,2700+r)
    for prefix in ["q_","grid_"]:
        assert (np.sort(d[[prefix+c for c in p.driver_abbrev]].values)==np.arange(1,23)).all()
    if r==22:
        assert d.grid_VER.eq(21).all() and d.grid_PER.eq(22).all()
    for team,drivers in p.groupby("constructor_id"):
        a,b = drivers.driver_abbrev.tolist()
        expected = d[a]+d[b]-10*d.dotd.isin([a,b])+d.pit_round.map(prior[team])
        expected += [mc.calc_constructor_quali_bonus_from_positions(x,y)
                     for x,y in zip(d["q_"+a],d["q_"+b])]
        np.testing.assert_allclose(d[team],expected,atol=1e-10)


def test_cache_input_and_corruption(tmp_path):
    args = sample()
    job = (*args,10,2700,tmp_path,False)
    fresh,profile = weekend(job)
    assert not profile["cache_hit"]
    warm,profile = weekend(job)
    assert profile["cache_hit"]
    pd.testing.assert_frame_equal(fresh,warm)
    (tmp_path/"R22.csv").write_text("truncated")
    assert not weekend(job)[1]["cache_hit"]
    assert not weekend((*args,10,2701,tmp_path,False))[1]["cache_hit"]
    p,prior = prepare(*args)
    key = digest(p,prior,args[2],10,2722)
    prior.iloc[0,0]+=1
    assert digest(p,prior,args[2],10,2722)!=key


def test_risk_uses_shared_draws_and_captain():
    x = pd.DataFrame({letter:[0.,1.,2.] for letter in "ABCDEFG"})
    moves = pd.DataFrame([dict(start=100,r=7,model="raw",policy="points",captain="A",
                            team="A B C D E F G",hits=10,net=0,expected=0)])
    item = next(risk(moves,x))
    assert item["simulation_mean"]==-2 and item["worst_5pct_mean"]==-10
    assert item["joint_sd"]>item["independent_sd"]

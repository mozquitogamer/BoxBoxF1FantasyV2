import importlib
import numpy as np
import pandas as pd
import pytest

mc = importlib.import_module("pipeline.08_monte_carlo_fantasy")


def test_every_finish_awarded_once():
    rng = np.random.default_rng(12)
    for n in range(23):
        for _ in range(40):
            running = rng.permutation(22)+1
            old = running.copy()
            retired = rng.permutation(22)<n
            result = mc.classified_positions(running, retired)
            np.testing.assert_array_equal(running,old)
            ordered = result[~retired][running[~retired].argsort()]
            np.testing.assert_array_equal(ordered,np.arange(1,23-n))
            assert (result[retired]==22).all()
            if n<=12:
                assert sum(mc.RACE_POSITION_POINTS.get(p,0) for p in ordered)==101
                assert sum(mc.SPRINT_POSITION_POINTS.get(p,0) for p in ordered)==36


@pytest.mark.parametrize("sprint",[True,False])
def test_scoring_order_and_pass_order(monkeypatch,sprint):
    ids=list("ABCDEF")
    pred=pd.DataFrame(dict(driver_id=ids,driver_abbrev=ids,constructor_id=list("aabbcc"),
            confidence=95,predicted_quali_position=range(1,7),predicted_race_position=range(1,7)))
    fantasy=pd.DataFrame(dict(driver_id=ids,driver_abbrev=ids,dnf_probability=.35))
    monkeypatch.setattr(mc,"load_drivers_info",lambda:{})
    monkeypatch.setattr(mc,"load_mechanical_shares",lambda ids:np.zeros(len(ids)))
    monkeypatch.setattr(mc,"load_overtake_history",lambda:{})
    order=np.arange(1,7)
    def positions(raw,*args,**kwargs):
        assert raw[0]>raw[-1]
        return order.copy()
    monkeypatch.setattr(mc,"sample_positions",positions)
    def overtakes(grid,finish,*args,**kwargs):
        np.testing.assert_array_equal(finish,order)
        return np.zeros(6,int)
    monkeypatch.setattr(mc,"sample_overtakes",overtakes)
    masks=[]
    def check(finish,mask,rng):
        np.testing.assert_array_equal(finish[~mask],np.arange(1,7-mask.sum()))
        masks.append(mask.copy())
        return -1
    monkeypatch.setattr(mc,"sample_fastest_lap",check)
    mc.run_simulations(pred,fantasy,n_sims=50,seed=30,is_sprint=sprint)
    assert len(masks)==(100 if sprint else 50)
    assert any(m[0] for m in masks)

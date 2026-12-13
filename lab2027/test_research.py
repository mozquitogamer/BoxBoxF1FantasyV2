from itertools import combinations
import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_limits
from forecast import archive, features, predict, CANDIDATES
from replay import choose, Weekend, State


def test_current_and_future_results_cannot_change_forecasts():
    df,history = archive()
    df = df[df.r<=12].copy()
    with threadpool_limits(1):
        first = predict(features(df,history))
        df.loc[df.r>=11,"actual"] = 999
        for r in history:
            if r>=11:
                for group in ("drivers","constructors"):
                    history[r][group] = {key:999 for key in history[r][group]}
        second = predict(features(df,history))
    pd.testing.assert_frame_equal(first[first.r<=11][CANDIDATES],second[second.r<=11][CANDIDATES])


def test_prefix_solver_matches_exhaustive_legal_transfers():
    rng = np.random.default_rng(22)
    drivers = np.array(list(combinations(range(8),5)))
    pairs = np.array(list(combinations(range(8,12),2)))
    for _ in range(50):
        price = rng.integers(30,340,12)
        score = rng.normal(10,15,12)
        utility = score + rng.normal(0,2,12)
        held = np.zeros(12,bool)
        held[rng.choice(8,5,replace=False)] = True
        held[rng.choice(4,2,replace=False)+8] = True
        budget = int(price[held].sum()+rng.integers(0,20))
        free = int(rng.choice([2,3]))
        baseline = []
        for d in drivers:
            for c in pairs:
                pick=np.r_[d,c]
                if price[pick].sum() <= budget:
                    moves = (~held[pick]).sum()
                    baseline.append(utility[pick].sum()+score[d].max()-10*max(0,moves-free)+2*(moves<free))
        value,pick,n,hits = choose(price,score,utility,held,budget,free,2,drivers,pairs)
        assert value == pytest.approx(max(baseline))
        assert price[pick].sum() <= budget and n == (~held[pick]).sum()
        assert hits == 10*max(0,n-free)


def test_season_budget_and_seats():
    data=features(*archive())
    for key in CANDIDATES:
        if key not in data:
            data[key]=data.published
    state=State(1000)
    for r,t in data.groupby("r"):
        race=Weekend(t)
        previous=state
        state,record=race.play(previous,"published","points")
        assert state.free in (2,3) and state.bank>=0
        assert record["hits"]==10*max(0,record["transfers"]-previous.free)
        if previous.held:
            assert set(previous.held).issubset(race.seats)
            assert record["transfers"]==len(set(state.held)-set(previous.held))
        in_squad = np.isin(race.seats,state.held)
        assert record["budget"]==pytest.approx((race.price[in_squad].sum()+state.bank)/10)
        assert record["captain"] in race.assets[:22][in_squad[:22]]
        assert record["net"]==race.actual[in_squad].sum()+race.actual[race.assets==record["captain"]][0]-record["hits"]

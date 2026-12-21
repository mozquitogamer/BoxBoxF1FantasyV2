"""Stateful walk-forward, one captain, no chips. Exact additive transfer search."""
from dataclasses import dataclass
from itertools import combinations
from time import perf_counter
import numpy as np
import pandas as pd
from forecast import CANDIDATES, HERE

BUDGETS = (100,110,120,130,140,150)
FIVE = np.array(list(combinations(range(22),5)))
TWO = np.array(list(combinations(range(22,33),2)))
POLICIES = ("points","reserve","growth","balanced")


@dataclass(frozen=True)
class State:
    bank: int  # tenths of a million, unspent cash only
    held: tuple = ()
    free: int = 2


def seat(asset):
    # Explicit analytical convention for substitute weekends. No free price jump for LAW.
    return {"LAW_RED_BULL":"HAD","TSU_RACING_BULLS":"LAW","HIR_HAAS":"OCO","CAM":"OCO"}.get(asset,asset)


def price_delta(frame,score):
    price = frame.price.to_numpy()
    size = np.minimum(frame.events.to_numpy()+1,3)
    ppm = (frame.prevsum.to_numpy()+score)/(price*size)
    delta = np.select([ppm>=1.195,ppm>=.9,ppm>=.605],[.3,.1,-.1],default=-.3)
    return np.clip(price + delta*np.where(price<18.5,2,1),3,34)-price


def choose(price,score,utility,held,budget,free,reserve=0,drivers=FIVE,pairs=TWO,triple=False):
    """Best legal lineup. Group driver sets by transfer count then use prefix maxima by cost."""
    changes = (~held[drivers]).sum(axis=1) if held.any() else np.zeros(len(drivers),int)
    cc = (~held[pairs]).sum(axis=1) if held.any() else np.zeros(len(pairs),int)
    dc = price[drivers].sum(1)
    available = budget-price[pairs].sum(1)
    ds = utility[drivers].sum(1)+score[drivers].max(1)
    if triple:
        ds += np.partition(score[drivers],-2,axis=1)[:,-2:].sum(1)
    cs = utility[pairs].sum(1)
    best = None
    for count in np.unique(changes):
        good = np.flatnonzero((changes==count)&(dc<=available.max()))
        if not len(good):
            continue
        idx = good[np.argsort(dc[good],kind="stable")]
        values = ds[idx]
        prefix = np.maximum.accumulate(np.where(values>np.r_[-np.inf,np.maximum.accumulate(values)[:-1]],
                                                np.arange(len(idx)),0))
        pos = np.searchsorted(dc[idx],available,side="right")-1
        if pos.max()<0:
            continue
        selected = idx[prefix[pos]]
        n = cc+count
        hits = np.maximum(n-free,0)*10
        objective = cs+ds[selected]-hits+reserve*(n<free)
        objective[pos<0] = -np.inf
        j = int(np.argmax(objective))
        if best is None or best[0]<objective[j]:
            lineup = np.r_[drivers[selected[j]],pairs[j]]
            best = (objective[j],lineup,int(n[j]),int(hits[j]))
    if best is None:
        raise ValueError("No affordable team")
    return best


class Weekend:
    def __init__(self,frame):
        frame = frame.sort_values(["kind","asset"],ascending=[False,True])
        self.frame = frame
        self.r = int(frame.r.iloc[0])
        self.assets = np.array(frame.asset)
        self.seats = np.array([seat(i) for i in self.assets])
        assert len(set(self.seats)) == 33 and (frame.kind.values[:22]=="driver").all()
        self.price = np.rint(frame.price.to_numpy()*10).astype(int)
        self.actual = frame.actual.to_numpy()
        self.models = {}
        for name in CANDIDATES:
            scores = frame[name].to_numpy()
            proxy = .15*price_delta(frame,frame.p05.to_numpy())+.225*price_delta(frame,frame.p25.to_numpy())
            proxy += .25*price_delta(frame,scores)+.225*price_delta(frame,frame.p75.to_numpy())
            proxy += .15*price_delta(frame,frame.p95.to_numpy())
            self.models[name] = scores,proxy

    def play(self,state,model,policy):
        held = np.isin(self.seats,state.held)
        assert int(held.sum()) == len(state.held)
        money = state.bank + int(self.price[held].sum())
        score,delta = self.models[model]
        left = 25-self.r
        premium = 2 if policy in ("reserve","balanced") and left else 0
        # Heuristic trial, end-of-season future budget value must be zero.
        weight = min(10,left*1.25)*np.clip((155-money/10)/45,.25,1) if policy in ("growth","balanced") else 0
        _,p,n,hits = choose(self.price,score,score+weight*delta,held,money,state.free,premium)
        captain = p[np.argmax(score[p[:5]])]
        cost = int(self.price[p].sum())
        free = 2 if not state.held else 2+int(n<state.free)
        new = State(money-cost,tuple(self.seats[p]),free)
        assert new.bank >= 0
        record = dict(r=self.r,model=model,policy=policy,budget=money/10,bank=new.bank/10,
                      transfers=n,free_before=state.free,free_after=free,hits=hits,
                      captain=self.assets[captain],team=" ".join(self.assets[p]),
                      expected=score[p].sum()+score[captain]-hits,
                      net=int(self.actual[p].sum()+self.actual[captain]-hits))
        return new,record


def replay(df,models=CANDIDATES,policies=POLICIES,budgets=BUDGETS):
    weekends = [Weekend(t) for _,t in df.groupby("r",sort=True)]
    records = []
    for model in models:
        for policy in policies:
            for start in budgets:
                state = State(start*10)
                for race in weekends:
                    state,row = race.play(state,model,policy)
                    records.append(dict(start=start,**row))
    return pd.DataFrame(records)


def summary(log):
    season = log.groupby(["model","policy","start"]).agg(points=("net","sum"),hits=("hits","sum"),
                       transfers=("transfers","sum"),end_budget=("budget","last")).reset_index()
    ref = season.query("model=='published' and policy=='points'").set_index("start").points
    season["vs_reference"] = season.points-season.start.map(ref)
    return season


if __name__=="__main__":
    start_time=perf_counter()
    log=replay(pd.read_csv(HERE/"predictions.csv"))
    result=summary(log)
    print(len(log),"decisions in",round(perf_counter()-start_time,2),"s")
    result.to_csv(HERE/"seasons.csv",index=False)
    log.to_csv(HERE/"moves.csv",index=False,float_format="%.4f")
    print(result.groupby(["model","policy"]).points.mean().unstack().round(1).to_string())

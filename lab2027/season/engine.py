"""Lock a team before settling it. The same rules run on every historical path."""
from dataclasses import replace
import numpy as np
import pandas as pd
from .inputs import Inputs
from .manager import Manager, Weekend, ROUNDS, SCHEDULE, final_fix, swap
from .optimizer import advise
from .strategy import RULE

CONFIG = {
    'Reserve': ('adaptive', 'adaptive', 'reserve', 'fixed'),
    'Balanced': ('scale', 'log_form', 'balanced', 'fixed'),
    'Marginal': ('adaptive', 'adaptive', 'marginal', 'gated'),
    'Veteran': ('scale', 'veteran', 'balanced', 'fixed'),
}
CORE = tuple(CONFIG)

def position(score,p,chip):
    rank=p[:5][np.argsort(-score[p[:5]],kind='stable')]
    return (rank[1],rank[0]) if chip=='3x' else (rank[0],None)

class Season:
    def __init__(self,name,inputs):
        self.name=name
        self.inputs=inputs
        dr,model,self.policy,self.plan=CONFIG[name]
        self.weeks=[];self.values=[];self.ids=[]
        self.cache={}
        for i,g in enumerate(self.inputs.chunks):
            r=ROUNDS[i]
            x=g.drop(columns=['actual']).copy()
            t=self.inputs.forecast.loc[[(r,k) for k in g.team.iloc[22:]],model].values
            x['trial']=np.r_[g[dr].values[:22],t]
            w=Weekend(x,'trial',i,inputs.calendar)
            w.team_codes=g.team.values
            self.weeks.append(w)
            self.values.append(dict(zip(g.asset,g.actual)));self.ids.append(dict(zip(g.asset,g.id)))
    def initial(self,i,state):
        w=self.weeks[i];key=(i,state.cash,state.assets,state.free,state.used)
        if key not in self.cache:
            s,row=w.lock(replace(state,total=0),self.policy,self.plan)
            t=np.array([np.flatnonzero(w.ids==a)[0] for a in row['team'].split()])
            self.cache[key]=(row,t)
        return self.cache[key]

    def advance(self,i,state,t,chip):
        """Build a legal new portfolio without reading this weekend's results."""
        w=self.weeks[i];temp=chip=='Limitless';waive=temp or chip=='Wildcard'
        assets=tuple(w.ids[t]);n=len(set(assets)-set(state.assets)) if state.assets else 0
        fees=0 if waive else max(0,n-state.free)*10
        money=int(state.cash+sum(w.market[a] for a in state.assets))
        cost=int(w.price[t].sum())
        free=2+int(bool(state.assets) and not waive and n<state.free)
        after=Manager(state.cash if temp else money-cost,state.assets if temp else assets,free,
                  state.used+((chip,) if chip else ()),state.total)
        assert after.cash>=0 and len(set(after.used))==len(after.used)
        return after,assets,money,cost,n,fees
    def settle(self,i,state,t,chip):
        w=self.weeks[i]
        s,assets,money,cost,n,hits=self.advance(i,state,t,chip)
        ca,tr=position(w.s,t,chip)
        cap=w.ids[ca];star=w.ids[tr] if tr is not None else ''
        row=dict(model=self.name,policy=self.policy,r=w.r,race=w.race,chip=chip,team=' '.join(assets),boost=cap,triple=star,
           budget=money/10,cost=cost/10,bank=s.cash/10,carried=' '.join(s.assets),free_before=state.free,
           free_after=s.free,changes=n,hits=hits,fix_out='',fix_in='')
        fix=None
        if self.plan=='fixed' and chip=='Final Fix':
            f=final_fix(assets[:5],cap,s.cash,self.inputs.ff);fix=f['fix_out'],f['fix_in'],f['fix_forecast_gain']
        if self.plan=='gated':
            fix=swap(self.inputs.post[w.r],s,row,self.plan,[])
            if fix:
                row['chip']='Final Fix';s=replace(s,used=s.used+('Final Fix',))
        ids=self.ids[i];score=self.values[i].copy()
        if chip=='No Negative':score={a:self.inputs.safe[w.r,ids[a]] for a in assets}
        if chip=='Autopilot':cap=max(assets[:5],key=score.get);row['boost']=cap
        if fix:
            a,b,_=fix;row.update(fix_out=a,fix_in=b)
            score[a]+=self.inputs.race[w.r,ids[b]]-self.inputs.race[w.r,ids[a]]
        net=sum(score[a] for a in assets)+score[cap]+2*score.get(star,0)-hits
        s=replace(s,total=state.total+net)
        row.update(net=net,total=s.total,constructor_points=sum(score[a] for a in assets[5:]))
        return s,row

def snapshot(sim,i,st):
    w=sim.weeks[i];r=w.r;g=sim.inputs.chunks[i]
    row,t=sim.initial(i,st)
    codes=list(w.team_codes[22:])
    prev=sim.inputs.chunks[i-1].set_index('id').actual.reindex(g.id).fillna(0).values if i else np.zeros(33)
    recent=[]
    for j in range(max(0,i-3),i):
        z=sim.inputs.chunks[j].set_index('id').actual.reindex(g.id).to_numpy()
        recent.append(z/(1+.22*sim.weeks[j].sprint))
    fallback=w.s/(1+.22*w.sprint)
    rec=pd.DataFrame(recent).mean().to_numpy() if i else fallback
    cal=[dict(round=int(v.r),sprint=int(v.sprint),chip=(row['chip'] if v.r==r else SCHEDULE.get(v.r,'') if sim.plan=='fixed' else '')) for v in sim.weeks[i:i+5]]
    return dict(round=int(r),calendar=cal,remaining=int(w.left),assets=w.ids.tolist(),team_index=[codes.index(x) for x in w.team_codes],
         held=list(st.assets),inactive={k:int(w.market[k]) for k in st.assets if k not in w.ids},bank=int(st.cash),free=int(st.free),
         price=w.price.tolist(),forecast=w.s.tolist(),growth=w.delta.tolist(),reference=w.ids[t].tolist(),events=g.events.tolist(),
         latest=prev.tolist(),older=(g.prevsum.values-prev).tolist(),recent=np.where(np.isfinite(rec),rec,fallback).tolist())
def replay(rules, *, on_control=None, managers=None):
    """Run fresh season states. Yield only after the lock decision and settlement."""
    inputs = Inputs()
    for name in (CORE if managers is None else managers):
        sim=Season(name, inputs)
        states={k:Manager() for k in rules}
        for i,r in enumerate(ROUNDS):
            for rule,st in states.items():
                x=snapshot(sim,i,st)
                out=advise(x,rule)
                if rule=='Control' and on_control is not None:
                    on_control(name,r,x,out)
                p=np.array([x['assets'].index(k) for k in out['lineup']])
                after,row=sim.settle(i,st,p,out['chip'])
                states[rule]=after
                yield sim,i,st,after,dict(row,policy=rule,candidate=out['selection'])


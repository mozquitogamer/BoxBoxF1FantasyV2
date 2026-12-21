"""Reference managers and their 2026 chip rules. Prices use integer tenths."""
from dataclasses import dataclass
from functools import lru_cache
import numpy as np
from replay import choose, price_delta, FIVE, TWO

ROUNDS = (1, 2, 3, *range(6, 26))
SCHEDULE = {2:'Autopilot', 6:'Limitless', 8:'No Negative', 14:'Wildcard', 19:'3x', 22:'Final Fix'}
# Last recorded sale price for retired IDs, in tenths of USD millions.
INACTIVE={14:{'HAD':145,'LAW':103},17:{'LAW_RED_BULL':151,'TSU_RACING_BULLS':97},
          21:{'OCO':101},22:{'HIR_HAAS':60}}

@dataclass(frozen=True)
class Manager:
    cash:int=1000
    assets:tuple=()
    free:int=2
    used:tuple=()
    total:int=0

def final_fix(drivers,boost,cash,forecasts):
    """Choose one temporary driver swap. Only forecast tenths and prices enter."""
    if len(set(drivers))!=5 or boost not in drivers: raise ValueError('Invalid locked drivers')
    moves=[]
    for old in drivers:
        cost,x=forecasts[old]
        for new,(price,y) in forecasts.items():
            if new not in drivers and price<=cash+cost:
                gain=(y-x)*(2 if old==boost else 1)
                moves.append((gain,cost-price,old,new))
    if not moves: raise ValueError('No affordable Final Fix transfer')
    gain,refund,old,new=max(moves)
    return {'fix_out':old,'fix_in':new,'fix_forecast_gain':gain/10,'race_bank':(cash+refund)/10,
            'race_boost':new if old==boost else boost}

def swap(post,state,row,plan,opps):
    guard=plan in ('gated','hold')
    team=row['team'].split();r=row['r'];bank=round(row['budget']*10)-round(row['cost']*10)
    choices=[]
    for a,x in post.items():
        if not x.eligible and not x.wide:continue
        # Expose missed opportunities even when this race has a different chip.
        valid=[]
        for old in team[:5]:
            spare=bank+round(10*post[old].price)-round(10*x.price)
            if spare<0 or a in team:continue
            factor=2 if old==row['boost'] else 1
            score=(x.race_mean-post[old].race_mean)*factor
            if guard:
                # Preserve a recovery car already on the team and give high-quality
                # grid drops credit for gains and overtakes separately.
                def recovery(u):
                    return min(14,max(0,min(u.places,u.slower_ahead)*1.35)) if u.confirmed else 0.
                score+=(recovery(x)-recovery(post[old]))*factor
                if post[old].confirmed and post[old].places>=5 and post[old].pace_rank<=10:continue
                if x.places<5 or x.slower_ahead<4:continue
            valid.append((score,spare,old,a,factor))
        blocked='other chip' if row['chip'] else 'used' if 'Final Fix' in state.used else ''
        reason='owned' if a in team else ('screened' if any(bank+round(10*post[k].price)>=round(10*x.price) for k in team[:5]) else 'unaffordable') if not valid else 'available'
        rec=dict(plan=plan,model=row['model'],policy=row['policy'],r=r,candidate=a,strict=x.eligible,
                 q=x.q,grid=x.grid,slower=x.slower_ahead,price=x.price,bank=bank/10,
                 status=reason,blocked=blocked,selected=False)
        if valid:
            gain,spare,old,a,factor=max(valid)
            rec.update(outgoing=old,forecast_gain=gain,room=spare/10,factor=factor)
            if not blocked and (x.eligible or plan=='wide' or guard):choices.append((gain,spare,old,a,rec))
        opps.append(rec)
    if not choices:return None
    gain,spare,old,a,rec=max(choices)
    threshold=10 if r<=14 else 6 if r<=20 else 2
    if guard:threshold=5 if r<18 else 2
    if gain<threshold or (plan=='patient' and r<18):return None
    rec['selected']=True
    return old,a,gain

NN_DATES={3,8,9,10,12,13,15,16,17,18,20,22,23}

SLOTS=np.r_[np.zeros(22,int),np.ones(11,int)]
def market_value(price,score):
    # Entire affordable frontier at once. No transfers, used only to value an extra $1m.
    ds=score[FIVE].sum(1)+score[FIVE].max(1)
    cs=score[TWO].sum(1)
    def frontier(cost,value):
        a=np.full(2601,-np.inf)
        np.maximum.at(a,cost,value)
        return np.maximum.accumulate(a)
    df=frontier(price[FIVE].sum(1),ds)
    cc=price[TWO].sum(1)
    @lru_cache(None)
    def best(money):
        return float((cs+df[np.maximum(0,money-cc)]).max())
    return best
def make(delta):
    return np.rint(10*delta).astype(int)
def weekly(score,p):
    return float(score[p].sum()+score[p[:5]].max())
def move_once(p,cash,price,s):
    # Greedy legal swap including captain changes within a future scenario.
    mask=np.ones(33,bool);mask[p]=False
    valid=(SLOTS[p,None]==SLOTS[None,:]) & mask & (price<=price[p,None]+cash)
    gain=s[None,:]-s[p,None]
    prior=s[p[:5]].max()
    other=np.where(np.eye(5,dtype=bool),-np.inf,s[p[:5]]).max(axis=1)
    gain[:5]+=np.maximum(other[:,None],s[None,:])-prior
    gain[~valid]=-np.inf
    i,j=np.unravel_index(gain.argmax(),gain.shape)
    if gain[i,j]<=0:return False,cash
    cash+=price[p[i]]-price[j];p[i]=j
    return True,cash

class Weekend:
    def __init__(self,g,model,idx,calendar):
        self.idx=idx;self.r=r=int(g.r.iloc[0]);self.left=len(ROUNDS)-idx-1
        self.ids=g.asset.to_numpy();self.price=make(g.price.to_numpy())
        self.market={**INACTIVE.get(r,{}),**dict(zip(self.ids,self.price))}
        self.model=model;self.s=g[model].to_numpy()
        self.risk=g.risk.to_numpy().clip(.02,.48)
        self.pen=np.minimum(g.prior_drop.to_numpy(),np.maximum(0,22-g.quali.fillna(22).to_numpy()))
        self.move=g.movement.iloc[0]
        self.sprint=int(g.sprint.iloc[0]);self.race=g.race.iloc[0]
        col='legacy_' if model=='baseline' else ''
        self.delta=.25*price_delta(g,self.s)
        for k,w in [('p05',.15),('p25',.225),('p75',.225),('p95',.15)]:
            self.delta+=w*price_delta(g,self.s if r<3 else g[col+k].to_numpy())
        self.nextprice=(self.price+make(self.delta)).clip(30,340)
        self.future=[]
        for h,nxt in enumerate(ROUNDS[idx+1:idx+4],1):
            # Project next three events from current information and known sprint flags alone.
            decay=.56**h
            self.future.append((decay*self.s/(1+.22*self.sprint)+(1-decay)*g.recent.to_numpy())*(1+.22*int(calendar.loc[nxt,'sprint'])))
        self.frontier=None;self.cache={}
    def project(self,choice,money,free):
        _,p,n,hits=choice
        value=weekly(self.s,p)-hits
        cash=money-int(self.price[p].sum());p=p.copy()
        for j,s in enumerate(self.future):
            used=0
            for _ in range(free):
                moved,cash=move_once(p,cash,self.nextprice,s)
                if not moved:break
                used+=1
            free=2+int(used<free)
            value+=(.78**(j+1))*weekly(s,p)
        return value
    def lock(self,state,policy,plan):
        r=self.r;left=self.left
        held=np.isin(self.ids,state.assets)
        money=int(state.cash+sum(self.market[x] for x in state.assets))
        assert not state.assets or held.any()
        def solve(w=0,res=0,kind=''):
            free=7 if kind in ('Limitless','Wildcard') else state.free
            cash=3000 if kind=='Limitless' else money
            key=(state.assets,free,cash,round(float(w),7),res,kind)
            if key not in self.cache:
                self.cache[key]=choose(self.price,self.s,self.s+w*self.delta,held,cash,free,res,triple=kind=='3x')
            return self.cache[key]
        reserve=2 if left and state.assets else 0
        grow=min(10,left*1.25)*np.clip((155-money/10)/45,.25,1)
        if self.frontier is None and left:self.frontier=market_value(self.nextprice,self.future[0])
        mark=money+int(make(self.delta)[held].sum())
        extra=self.frontier(mark+10)-self.frontier(mark) if left else 0.
        weight=min(14,(extra+.4)*min(3,left)) if left else 0.
        selected=solve()
        if policy=='reserve':selected=solve(0,reserve)
        if policy=='growth':selected=solve(grow)
        if policy=='balanced':selected=solve(grow,reserve)
        if policy=='marginal':selected=solve(weight,reserve)
        if policy=='horizon' and left:
            opts=[selected,solve(0,reserve),solve(grow,reserve),solve(weight,reserve),solve(16)]
            unique={tuple(v[1]):v for v in opts}
            selected=max(unique.values(),key=lambda v:self.project(v,money,2+int(bool(state.assets) and v[2]<state.free)))
        regular=selected
        _,p,n,hits=regular
        base=weekly(self.s,p)-hits
        scores={};choices={}
        def consider(ch,c,value,threshold):
            if ch not in state.used:
                scores[ch]=float(value-threshold);choices[ch]=c
        if plan=='fixed':
            chip=SCHEDULE.get(r,'')
            if chip in ('Limitless','Wildcard','3x'):
                w=0 if chip=='Limitless' else grow if policy in ('growth','balanced','horizon') else weight if policy=='marginal' else 0
                selected=solve(w,reserve if chip=='3x' and policy in ('reserve','balanced','marginal','horizon') else 0,chip)
        else:
            late=plan in ('patient','hold')
            guard=plan in ('gated','hold')
            # Each threshold is a reservation value. Never use future realized performance.
            if state.assets and 'Wildcard' not in state.used:
                wild=solve(grow if policy in ('balanced','growth','horizon') else 0,0,'Wildcard')
                gain=weekly(self.s,wild[1])-base
                consider('Wildcard',wild,gain,14 if left>9 else 6 if left>3 else 0)
            if state.assets and 'Limitless' not in state.used and (not late or left<=7):
                ll=solve(0,0,'Limitless')
                advantage=weekly(self.s,ll[1])-base
                stability=10*np.clip(3.4-self.move,-1.0,1.4)
                attacks=np.minimum(self.pen[ll[1]],12).sum()
                consider('Limitless',ll,advantage+stability+.85*attacks,68 if left>8 else 46 if left>3 else 12 if left>1 else 0)
            if '3x' not in state.used and (not late or left<=6):
                triple=solve(0,0,'3x')
                pp=triple[1]; stars=pp[:5][np.argsort(-self.s[pp[:5]],kind='stable')[:2]]
                value=weekly(self.s,pp)+self.s[stars].sum()-triple[3]-base
                # Reward a second genuinely strong driver plus confirmed recovery opportunities.
                both=self.s[stars].min()
                consider('3x',triple,value+min(15,self.pen[stars].sum())-max(0,21-both)*2,
                         78 if left>8 else 68 if left>3 else 48 if left>1 else 0)
            top=np.sort(self.s[p[:5]])[-2:]
            ap=(11-abs(top[1]-top[0]))+18*self.risk[p[:5]].mean()+5*self.sprint
            consider('Autopilot',regular,ap,15 if left>6 else 10 if left>2 else -10)
            if r in NN_DATES:
                risk=20*(self.risk[p[:5]].sum()+2*self.risk[p[5:]].sum()+self.risk[p[np.argmax(self.s[p[:5]])]])
                consider('No Negative',regular,risk,43 if left>10 else 36 if left>5 else 20 if left>2 else 0)
            if guard:
                # Second trial after reviewing the first set. Suppress scale jumps on V1
                # and value the original roster lost for price appreciation under Limitless.
                if 'Limitless' in scores:
                    if self.idx<2:del scores['Limitless']
                    else:
                        scores['Limitless']-=max(0,float(self.delta[p].sum()))*grow
                        scores['Limitless']+=self.sprint*12
                if 'Wildcard' in scores and self.idx<4:del scores['Wildcard']
                if '3x' in scores:
                    scores['3x']+=min(10,self.pen[stars].sum())-max(0,26-both)
                    if left>7:scores['3x']-=7
                if 'Autopilot' in scores:
                    scores['Autopilot']+=10*self.sprint+min(10,self.pen[p].sum())
                if 'No Negative' in scores:
                    scores['No Negative']+=max(0,3-self.move)*10+8
                # Do not spend a normal chip in the strongest known recovery windows
                # if an affordable fast penalised driver is still outside this roster.
                active=[j for j in range(22) if self.pen[j]>=5 and j not in p and
                        self.price[j]<=money-int(self.price[p].sum())+max(self.price[p[:5]]) and
                        self.s[j]>=np.percentile(self.s[:22],65)]
                if active and 'Final Fix' not in state.used and left>2:
                    for k in scores:scores[k]-=10
                # If only enough dates remain to use the outstanding normal chips, take one.
                if left+1<=5-len(set(state.used)-{'Final Fix'}):
                    for k in scores:scores[k]+=100
                if r==max(NN_DATES) and 'No Negative' in scores:scores['No Negative']+=250
            chip=max(scores,key=scores.get) if scores and max(scores.values())>0 else ''
            if chip:selected=choices[chip]
        _,p,n,hits=selected
        rank=p[:5][np.argsort(-self.s[p[:5]],kind='stable')]
        captain=rank[1] if chip=='3x' else rank[0];triple=rank[0] if chip=='3x' else None
        cost=int(self.price[p].sum());team=tuple(self.ids[p]);temp=chip=='Limitless'
        free=2+int(bool(state.assets) and chip not in ('Wildcard','Limitless') and n<state.free)
        s=Manager(state.cash if temp else money-cost,state.assets if temp else team,free,state.used+((chip,) if chip else ()),state.total)
        assert s.cash>=0 and len(set(s.used))==len(s.used)
        row=dict(plan=plan,model=self.model,policy=policy,r=r,race=self.race,chip=chip,team=' '.join(team),
            budget=money/10,cost=cost/10,bank=s.cash/10,carried=' '.join(s.assets),changes=n,hits=hits,
            free_before=state.free,free_after=free,boost=self.ids[captain],triple=self.ids[triple] if triple is not None else '',
            upgrade_per_million=extra,planning_weight=weight,expected=weekly(self.s,p)-hits+(self.s[rank[:2]].sum() if triple is not None else 0),
            **{k+'_margin':scores.get(k,np.nan) for k in ['Wildcard','Limitless','No Negative','Autopilot','3x']})
        return s,row


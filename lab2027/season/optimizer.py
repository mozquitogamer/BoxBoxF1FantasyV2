"""Offline Phase 10 pre-lock API. Only caller-provided forecasts and settled history."""
import numpy as np
from .strategy import LABEL, RULE, COLUMNS, shortlist, continuations, plan, stable, follow
CHIPS=['','Autopilot','Limitless','No Negative','Wildcard','3x','Final Fix']
def advise(x,decision=None):
    ids=x['assets'];held_ids=x['held'];r=x['round'];timeline=x['calendar'][:5]
    def integers(a):
        vals=np.asarray(a,dtype=float)
        if not np.isfinite(vals).all() or not np.equal(vals,np.round(vals)).all():raise ValueError('Expected integer tenths or counts')
        return vals.astype(np.int64)
    if len(set(ids))!=33 or len(ids)!=33 or len(held_ids) not in (0,7) or len(set(held_ids))!=len(held_ids):
        raise ValueError('Expected 22 drivers, 11 constructors and a distinct current roster')
    if any(k in x for k in ('actual','race_results','next_prices','finish','future_scores')):raise ValueError('Result fields are forbidden')
    if len(timeline)!=min(5,1+x['remaining']) or timeline[0]['round']!=r:raise ValueError('Invalid calendar')
    free=int(x['free'])
    if free not in (2,3):raise ValueError('Invalid free transfers')
    opening=len(held_ids)==0
    if opening!=(r==1):raise ValueError('Empty roster only permitted in Australia')
    chips=np.array([CHIPS.index(t['chip']) for t in timeline],np.int64)
    sprint=integers([t['sprint'] for t in timeline])
    price=integers(x['price']);team=integers(x['team_index']);counts=integers(x['events'])
    s,delta,recent,older,last=[np.array(x[k],float) for k in ('forecast','growth','recent','older','latest')]
    if any(v.shape!=(33,) or not np.isfinite(v).all() for v in (price,team,counts,s,delta,recent,older,last)):
        raise ValueError('Incomplete, malformed or non-finite inputs')
    if min(price)<30 or max(price)>340 or team.min()<0 or team.max()>10 or min(counts)<0:raise ValueError('Invalid market')
    held=np.isin(ids,held_ids);budget=int(integers([x['bank']])[0])+price[held].sum()
    if opening and budget!=1000:raise ValueError('Expected $100m start')
    for k in set(held_ids)-set(ids):budget+=int(x['inactive'][k])
    if x['bank']<0:raise ValueError('Negative bank')
    # Match the historical reference when supplied. Otherwise use the Balanced proxy.
    left=x['remaining']
    wt=min(10.,left*1.25)*np.clip((155.-budget/10)/45,.25,1.) if chips[0]!=2 else 0.
    rs=2 if left and not opening and chips[0] not in (2,4) else 0
    options=shortlist(price,s,delta,held,budget,free,chips[0],opening,wt,rs,bool(left))
    if x.get('reference'):
        p=np.array([ids.index(k) for k in x['reference']])
        if len(p)!=7 or len(set(p))!=7 or max(p[:5])>=22 or min(p[5:])<22 or (chips[0]!=2 and price[p].sum()>budget):
            raise ValueError('Invalid reference')
        options[0]=p
    rng=np.random.default_rng(12172026+r)
    half=rng.standard_normal((6,5,55));shocks=np.concatenate([half,-half],axis=0)
    market,mu=continuations(price,s,recent,older,last,counts,sprint,shocks,team)
    picks,detail,valid=plan(options,price,s,delta,held,budget,free,opening,chips,market,mu)
    stable(price,s,delta,held,budget,free,opening,chips[0],left,market,recent*(1+.22*sprint[0]),r-1 if r<4 else r-3,options,picks)
    for j in range(len(picks)):
        if not valid[picks[j]]:
            picks[j]=next(k for k,p in enumerate(options) if valid[k] and np.array_equal(options[picks[j]],p))
    if decision is None:
        decision='Control'
    selected=int(picks[RULE.index(decision)])
    records=[]
    for j in np.where(valid)[0]:
        p=options[j]
        v=dict(zip(COLUMNS,map(float,detail[j])))
        if chips[0]==2:v['bank']=x['bank']/10;v['growth']=0.
        # Compare the same future markets with one more million or a third free transfer.
        points=[];routes=[]
        if len(chips)>1 and chips[0]!=2:
            for b in range(len(market)):
                scores=[]
                for change,allowance in [(0,int(v['free_after'])),(10,int(v['free_after'])),(0,2),(0,3)]:
                    q=p.copy();cash=int(budget-price[p].sum())+change
                    endcash,nfree,val=follow(q,cash,allowance,market[b,1],mu[b,1],chips[1])
                    if not scores:
                        drop=' '.join(ids[k] for k in p if k not in q)
                        add=' '.join(ids[k] for k in q if k not in p)
                        routes.append('Temporary' if chips[1]==2 else (drop+' > '+add if drop else 'Hold'))
                    scores.append(val)
                points.append([scores[1]-scores[0],scores[3]-scores[2]])
        v['extra_million']=float(np.mean(points,axis=0)[0]) if points else None
        v['third_transfer']=float(np.mean(points,axis=0)[1]) if points else None
        v['next_move']=max(routes,key=routes.count) if routes else ''
        v['frequency']=routes.count(v['next_move'])/len(routes) if routes else None
        v['sell']=' '.join(k for k in held_ids if ids.index(k) not in p) if all(k in ids for k in held_ids) else ' '.join(k for k in held_ids if k not in [ids[l] for l in p])
        v['buy']=' '.join(ids[k] for k in p if ids[k] not in held_ids)
        records.append(dict(candidate=LABEL[j],team=' '.join(ids[k] for k in p),
            supporters=', '.join(RULE[k] for k in range(len(RULE)) if picks[k]==j),**v))
    return dict(round=r,policy=decision,selection=LABEL[selected],lineup=[ids[k] for k in options[selected]],
                chip=timeline[0]['chip'],alternatives=records)

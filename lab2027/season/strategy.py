"""Decision core shared by the Phase 10 historical and independent season runners.
Prices are in tenths of millions. Assets 0..21 are drivers. Choices use no result arrays."""
import numpy as np
from numba import njit
from itertools import combinations
D=np.array(list(combinations(range(22),5)),np.int64)
C=np.array(list(combinations(range(22,33),2)),np.int64)
LABEL=['Reference','Immediate','Growth','Hold','Bank']
RULE=['Control','Three','Five','Protect','Threshold','Patience','Continuity']
@njit
def evaluate_team(p,v,triple):
    top=-1e8;second=top;gross=0.
    for j in range(7):
        x=v[p[j]];gross+=x
        if j<5:
            if x>top:second=top;top=x
            elif x>second:second=x
    return gross+top+(top+second if triple else 0.)
@njit
def shortlist(price,s,delta,held,budget,free,chip,opening,weight,bonus,has_future):
    """Exact driver cost frontier per transfer count and objective, then pair with constructors."""
    cap=7 if chip==2 or chip==4 else free
    if chip==2:budget=3000
    ncol=1701
    best=np.full((3,6,ncol),-1e12);idx=np.full((3,6,ncol),-1,np.int32)
    growth=14. if has_future and chip!=2 else 0.
    triple=chip==5
    for j in range(len(D)):
        p=D[j];cost=0;n=0;g=0.;v=0.;a=-1e6;b=-1e6
        for k in p:
            cost+=price[k];n+=int(not held[k]);g+=delta[k];v+=s[k]
            if s[k]>a:b=a;a=s[k]
            elif s[k]>b:b=s[k]
        if cost>budget:continue
        v+=a+(a+b if triple else 0.)
        if opening:n=0
        for h in range(3):
            u=v+g*(weight if h==0 else (0. if h==1 else growth))
            if u>best[h,n,cost]:best[h,n,cost]=u;idx[h,n,cost]=j
    for h in range(3):
        for n in range(6):
            for cost in range(1,ncol):
                if best[h,n,cost-1]>best[h,n,cost]:
                    best[h,n,cost]=best[h,n,cost-1];idx[h,n,cost]=idx[h,n,cost-1]
    out=np.full((5,7),-1,np.int64);peak=np.full(5,-1e10)
    for c in C:
        y,z=c
        available=min(1700,budget-price[y]-price[z])
        if available<0:continue
        cn=0 if opening else int(not held[y])+int(not held[z])
        for n in range(6):
            count=cn+n
            for h in range(3):
                j=idx[h,n,available]
                if j<0:continue
                weighted=weight if h==0 else (0. if h==1 else growth)
                adv=bonus if h==0 else (2. if h==2 and has_future else 0.)
                val=best[h,n,available]+s[y]+s[z]+weighted*(delta[y]+delta[z])-10*max(0,count-cap)+adv*(count<cap)
                if val>peak[h]:
                    peak[h]=val;out[h,:5]=D[j];out[h,5:]=c
                if h==1 and count<free and val>peak[4] and not opening and chip!=4:
                    peak[4]=val;out[4,:5]=D[j];out[4,5:]=c
    if held.sum()==7:out[3]=np.flatnonzero(held)
    return out
@njit
def reprice(p,pts,count):
    x=10*pts/(count*p)
    mv=3 if x>=1.195 else (1 if x>=.9 else (-1 if x>=.605 else -3))
    return min(340,max(30,p+mv*(2 if p<185 else 1)))
@njit
def continuations(price,s,recent,prior,latest,counts,sprints,shocks,team):
    # Shared practice changes are visible at each later decision. Outcome noise is hidden.
    n=shocks.shape[0];horizon=len(sprints)
    market=np.empty((n,horizon,33),np.int64);pred=np.empty((n,horizon,33))
    for b in range(n):
        for x in range(33):
            p=price[x];form=0.;a=prior[x];v=latest[x]
            for j in range(horizon):
                market[b,j,x]=p
                mult=1+.22*sprints[j]
                if j==0:mu=s[x]
                else:
                    form=.62*form+(1.8 if x<22 else 3.6)*shocks[b,j,33+team[x]]
                    decay=.65**j
                    mu=mult*(decay*s[x]/(1+.22*sprints[0])+(1-decay)*recent[x]+form)
                pred[b,j,x]=mu
                error=(8. if x<22 else 12.)*shocks[b,j,x]+(5. if x<22 else 10.)*shocks[b,j,44+team[x]]
                result=round(mu+mult*error)
                p=reprice(p,result+a+v,min(3,counts[x]+j+1))
                a=v;v=result
    return market,pred
@njit
def follow(p,cash,free,price,s,chip):
    if chip==2:
        # Same ceiling for every alternative. Restore team and reset free transfers.
        return cash,2,0.
    triple=chip==5
    left=7 if chip==4 else free
    active=np.zeros(33,np.bool_)
    for k in p:active[k]=True
    # Greedy free swaps. A slot can be replaced at most once within a weekend.
    moved=np.zeros(7,np.bool_);used=0
    for step in range(left):
        best=0.;sell=-1;buy=-1
        for j in range(7):
            if moved[j]:continue
            k=p[j];can=cash+price[k]
            top=-1e8;nexttop=-1e8
            if j<5:
                for l in range(5):
                    if l!=j:
                        v=s[p[l]]
                        if v>top:nexttop=top;top=v
                        elif v>nexttop:nexttop=v
            for z in range(0 if j<5 else 22,22 if j<5 else 33):
                if active[z] or price[z]>can:continue
                gain=s[z]-s[k]
                if j<5:
                    gain+=max(top,s[z])-max(top,s[k])
                    if triple:gain+=max(nexttop,s[z])-max(nexttop,s[k])
                if gain>best+1e-8:best=gain;sell=j;buy=z
        if sell<0:break
        cash+=price[p[sell]]-price[buy];p[sell]=buy
        # Sold assets stay excluded to prevent a same-week round trip.
        moved[sell]=True;active[buy]=True;used+=1
    return cash,2+int(chip!=4 and used<free),evaluate_team(p,s,triple)
@njit
def plan(candidates,price,s,delta,held,budget,free,opening,chips,market,pred):
    # Column order is documented in COLUMNS. Future scores use only each simulated forecast.
    count=len(candidates);n=len(market);horizon=len(chips)
    detail=np.zeros((count,12));short=np.zeros((count,n));long=np.zeros((count,n))
    valid=np.zeros(count,np.bool_);chip=chips[0]
    for j in range(count):
        p=candidates[j]
        if p[0]<0:continue
        duplicate=False
        for u in range(j):
            if valid[u] and np.array_equal(p,candidates[u]):duplicate=True
        if duplicate or (chip==2 and j!=0):continue
        valid[j]=True
        changes=0 if opening else 7-held[p].sum()
        fees=0 if chip==2 or chip==4 else 10*max(0,changes-free)
        bank=budget-price[p].sum()
        assert bank>=0 or chip==2
        nextfree=2+int(not opening and chip!=2 and chip!=4 and changes<free)
        now=evaluate_team(p,s,chip==5)-fees
        detail[j,0]=now;detail[j,1]=fees;detail[j,2]=nextfree;detail[j,3]=delta[p].sum()
        detail[j,4]=bank/10;detail[j,5]=changes
        for b in range(n):
            q=p.copy();cash=bank;avail=nextfree;v=now;short[j,b]=now
            if chip!=2:
                for h in range(1,horizon):
                    cash,avail,score=follow(q,cash,avail,market[b,h],pred[b,h],chips[h])
                    v+=.80**h*score
                    if h<=2:short[j,b]=v
            long[j,b]=v
    picks=np.zeros(7,np.int64);peak=np.zeros(7)
    for j in range(count):
        if not valid[j]:continue
        gap=long[j]-long[0];direct=detail[j,0]-detail[0,0]
        brief=(short[j]-short[0]).mean()
        mean=gap.mean();prob=(gap>1e-6).mean()
        paid=detail[j,1]>detail[0,1]
        # No additional fee in Protect. Threshold also tests sensitivity to practice and growth.
        protect=mean if not paid else 0.
        cost=max(0.,detail[0,3]-detail[j,3])*min(4.,max(0.,horizon-1.))
        reserve=max(0.,detail[0,2]-detail[j,2]) if horizon>1 else 0.
        threshold=mean-cost-reserve
        if paid or prob<.625 or brief<=0 or threshold<2.:threshold=0.
        detail[j,6]=brief;detail[j,7]=mean;detail[j,8]=prob;detail[j,9]=threshold
        detail[j,10]=gap.min();detail[j,11]=gap.max()
        for m,v in enumerate((0.,brief,mean,protect,threshold)):
            if v>peak[m]+1e-7:peak[m]=v;picks[m]=j
    return picks,detail,valid
COLUMNS=['now','hits','free_after','growth','bank','changes','three_edge','five_edge','win','threshold','low','high']

@njit
def stable(price,s,delta,held,budget,free,opening,chip,left,market,history,weeks,candidates,picks):
    """Two low-churn alternatives. Require a benefit to move away from the reference."""
    # Always preserve the reference on special weeks except Autopilot and No Negative.
    if opening or chip>=4 or chip==2 or held.sum()!=7:return
    damp=.22*min(1.,weeks/4)
    forecast=(1.-damp)*s+damp*history
    gain=delta.copy()
    if left>0:
        for x in range(33):
            gain[x]=.5*delta[x]+.5*(market[:,1,x].mean()-price[x])/10
    value=min(10.,1.25*left)*min(1.,max(.25,(155-budget/10)/45))
    best=np.full(2,-1e10)
    for j,p in enumerate(candidates):
        if p[0]<0:continue
        n=7-held[p].sum()
        fee=10*max(0,n-free)
        group=evaluate_team(p,s,False)
        patience=group+value*delta[p].sum()-1.65*fee+2.*int(left>0 and n<free)-1.5*n
        continuity=evaluate_team(p,forecast,False)+value*gain[p].sum()-1.35*fee+2.*int(left>0 and n<free)-.65*n
        for k,score in enumerate((patience,continuity)):
            if score>best[k]+1e-8:best[k]=score;picks[k+5]=j

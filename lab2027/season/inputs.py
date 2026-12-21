"""Load frozen forecasts and separate race outcomes. Correct the opening market."""
from pathlib import Path
import numpy as np
import pandas as pd

INPUTS = Path(__file__).resolve().parents[1] / 'inputs'


def table(name):
    return pd.read_csv(INPUTS / (name + '.csv'))


class Inputs:
    def __init__(self):
        self.calendar = table('calendar').set_index('r')
        p = table('predictions')
        self.chunks = [group.sort_values(['kind','asset'], ascending=[False,True]).reset_index(drop=True)
                       for _, group in p.groupby('r')]
        self.post = {r: {x.asset:x for x in g.itertuples()}
                     for r,g in table('post_quali').groupby('r')}
        self.safe = table('protection').set_index(['r','id']).protected.to_dict()
        self.race = table('settlements').set_index(['r','id']).race.to_dict()
        self.ff = {x.asset:(round(10*x.price),round(10*x.race_forecast))
                   for x in table('fix_forecasts').query('r==22').itertuples()}
        self.forecast = table('constructors').set_index(['r','team'])
        # China and Japan shared an erroneous snapshot. Only Australian results
        # enter the China prices. The upstream forecast columns stay frozen.
        a, b, c = self.chunks[:3]
        if not b.set_index('asset').price.equals(c.set_index('asset').price):
            raise ValueError('Expected the archived China/Japan market')
        a['price'] = a.asset.map(seed()) / 10
        inferred = reprice(a.asset.map(seed()).values, a.actual.values, 1)
        b['price'] = b.asset.map(dict(zip(a.asset, inferred))) / 10
        if a.price.isna().any() or b.price.isna().any():
            raise ValueError('Incomplete opening market')


def reprice(price,points,count):
    rate=points*10/(price*count)
    step=np.select([rate>=1.195,rate>=.90,rate>=.605],[3,1,-1],default=-3)
    return np.clip(price+np.where(price<185,2,1)*step,30,340)
def seed():
    m=table('opening')
    ids=[k.split('_')[-1][:3].upper() if t=='driver' else ('racing_bulls' if k=='rb' else k) for k,t in zip(m.id,m.type)]
    assert len(set(ids))==33
    return dict(zip(ids,np.rint(m.price_m*10).astype(int)))


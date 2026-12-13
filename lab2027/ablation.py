"""Matched random draws, one changed MC rule. This is not a historical production rerun."""
from contextlib import redirect_stdout
import importlib
import io
import sys
from unittest.mock import patch
import pandas as pd
import numpy as np
from forecast import HERE, ROOT, archive

sys.path.insert(0,str(ROOT))
mc=importlib.import_module("pipeline.08_monte_carlo_fantasy")


def legacy(order, retired):
    return np.where(retired,len(order),order)


def experiment(draws=2000):
    df,_=archive()
    scores=pd.read_csv(HERE/"scores.csv")
    drivers=df.query('kind=="driver"').merge(scores,on=["r","asset"],validate="1:1")
    assert len(drivers)==418
    records=[]
    for r,rows in drivers.groupby("r"):
        p=rows.rename(columns={"asset":"driver_abbrev","team":"constructor_id","quali":"predicted_quali_position",
                               "finish":"predicted_race_position","id":"driver_id","risk":"dnf_probability"}).reset_index(drop=True)
        # No live history readers. Disable both rather than leaking later results.
        def run(fn):
            with (patch.object(mc,"load_overtake_history",return_value={}),
                  patch.object(mc,"load_drivers_info",return_value={}),
                  patch.object(mc,"load_mechanical_shares",return_value=np.full(22,.5)),
                  patch.object(mc,"classified_positions",fn),redirect_stdout(io.StringIO())):
                return mc.run_simulations(p,p,n_sims=draws,seed=2700+int(r),is_sprint=bool(p.sprint.iloc[0]),
                    calibration={"noise_multiplier":p.noise_multiplier.iloc[0]})["_sim_arrays"]
        old=run(legacy)
        new=run(mc.classified_positions)
        assert np.array_equal(old["all_dnf"],new["all_dnf"])
        assert np.array_equal(old["all_quali_pos"],new["all_quali_pos"])
        for key in ["all_total_pts"]:
            before=old[key].mean(axis=0)
            after=new[key].mean(axis=0)
            for i,t in enumerate(p.itertuples()):
                records.append(dict(r=r,id=t.driver_id,score=t.actual,raw=t.raw,old=before[i],
                    new=after[i],delta=after[i]-before[i],available=t.raw_available))
    return pd.DataFrame(records)


if __name__=="__main__":
    out=experiment()
    out.to_csv(HERE/"repair.csv",index=False,float_format="%.6f")
    for sample in [out,out[out.available==1]]:
        print(len(sample),"driver rows")
        for name in ("old","new"):
            print(name,"MAE",round((sample[name]-sample.score).abs().mean(),4),
                  "bias",round((sample[name]-sample.score).mean(),4))
        print("mean change",sample.delta.mean())

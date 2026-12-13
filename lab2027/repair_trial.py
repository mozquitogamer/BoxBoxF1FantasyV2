"""Apply the paired simulation delta once to the raw mean and refit each prior-only model."""
import pandas as pd
from threadpoolctl import threadpool_limits
from forecast import HERE, archive, features, predict, evaluate
from replay import replay, summary


def trial():
    df,history=archive()
    delta=pd.read_csv(HERE/"repair.csv")[["r","id","delta"]]
    df=df.merge(delta,on=["r","id"],validate="1:1",how="left")
    assert df.loc[df.kind=="driver","delta"].notna().all()
    # Team correction uses driver movement only, without changing pit and qualifying bonuses.
    # Tiny DOTD redistribution effects and nonlinear form/interval updates are not resolved here.
    df["delta"]=df.delta.fillna(df.groupby(["r","team"]).delta.transform("sum"))
    df["raw"]+=df.delta
    with threadpool_limits(1):
        return predict(features(df,history))


if __name__=="__main__":
    results=trial()
    table=evaluate(results)
    print(table.round(3).to_string(index=False))
    table.to_csv(HERE/"corrected_accuracy.csv",index=False,float_format="%.5f")
    log=replay(results,models=["published","adaptive","split","trend","half"],policies=["points","reserve"])
    out=summary(log)
    print(out.groupby(["model","policy"]).points.mean().unstack())
    out.to_csv(HERE/"corrected_seasons.csv",index=False)

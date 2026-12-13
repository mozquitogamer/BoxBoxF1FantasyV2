"""Sensitivity to the starting weekend and the inherited squad. Optional private comparator."""
import argparse
from pathlib import Path
import pandas as pd
import numpy as np
from forecast import HERE
from replay import Weekend, State, BUDGETS


def compare(data,models):
    races = [Weekend(t) for r,t in data.groupby("r",sort=True)]
    results = []
    for budget in BUDGETS:
        for first in (7,9,12,16,19):
            for model in models:
                state = State(budget*10)
                total = 0
                for race in races:
                    if race.r < first:
                        continue
                    state, row = race.play(state,model,"points")
                    total += row["net"]
                results.append(dict(start=first,through=races[-1].r,initial=budget,model=model,points=total))
    # Give each model the same inherited squad, bank and transfer allowance every week.
    paired = []
    for budget in BUDGETS:
        state = State(budget*10)
        for race in races:
            anchor = None
            for model in models:
                new,row = race.play(state,model,"points")
                if model=="published":
                    anchor = new
                paired.append(dict(initial=budget, r=race.r,model=model,net=row["net"]))
            state = anchor
    return pd.DataFrame(results),pd.DataFrame(paired)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference",type=Path,help="Private CSV containing r,id,f,b,y. Read only.")
    args = parser.parse_args()
    df = pd.read_csv(HERE/"predictions.csv")
    names = ["published","adaptive","split","trend"]
    if args.reference:
        ref = pd.read_csv(args.reference)
        df = df[df.r<=23].merge(ref,on=["r","id"],how="left",validate="1:1")
        assert len(df)==561 and df.f.notna().all() and df.actual.eq(df.y).all() and df.published.eq(df.b).all()
        # Alias the raw slot locally. Only the points policy consumes these numbers.
        df["raw"] = df.f
        names.append("raw")
    resets,paired = compare(df,names)
    for table in (resets,paired):
        if args.reference:
            table["model"] = table.model.replace({"raw":"reference"})
    resets.to_csv(HERE/"restarts.csv",index=False)
    paired.to_csv(HERE/"shared.csv",index=False)
    print(resets.groupby(["start","model"]).points.mean().unstack().round(2))
    print(paired.groupby(["r","model"]).net.mean().unstack().round(2))
    print(paired.groupby("model").net.mean().round(2))

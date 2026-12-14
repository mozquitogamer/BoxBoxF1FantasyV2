"""Compare replay and archived means, then play the season with replay inputs."""
import argparse
from pathlib import Path
from time import perf_counter
import pandas as pd
import numpy as np
from threadpoolctl import threadpool_limits
from forecast import archive, features, predict, evaluate, ROOT, HERE
from replay import replay, summary
from field_replay import RESULTS


def refresh_inputs(df, stats):
    """Use simulation summaries for all inputs derived from the same draws."""
    fields = ["p05","p25","p75","p95","passes","pit"]
    if len(stats)!=len(df):
        raise ValueError("Incomplete scorecard")
    raw = stats[["r","asset","mean"]+fields].rename(columns={"mean":"raw"})
    aligned = df.drop(columns=["raw"]+fields).merge(raw,on=["r","asset"],validate="1:1",how="left")
    if aligned.raw.isna().any():
        raise ValueError("Missing asset")
    return aligned


def metrics(frame):
    e = frame.error
    return dict(n=len(frame),published_mae=(frame.published-frame.actual).abs().mean(),
                replay_mae=e.abs().mean(),bias=e.mean(),coverage50=frame.covered50.mean(),
                coverage90=frame.covered90.mean(),mean_width90=(frame.p95-frame.p05).mean(),
                rmse=np.sqrt(np.mean(e**2)))


def calibration(df, scores):
    data = df[["r","id","asset","risk"]].merge(scores,on=["r","asset"],validate="1:1")
    audit = pd.read_csv(ROOT/"web/public/2026-season-recap/2026-boxbox-forecast-audit.csv")
    audit = audit.rename(columns={"round":"r","asset_id":"id"})
    data = data.merge(audit[["r","id","race_dnf"]],on=["r","id"],validate="1:1")
    cards = []
    for r, subset in [(0,data),*data.groupby("r")]:
        for kind, x in subset.groupby("kind"):
            row = dict(r=r,kind=kind,**metrics(x))
            if kind=="driver":
                event = x.race_dnf.map({True:1,False:0,"True":1,"False":0})
                if event.isna().any():
                    raise ValueError("Missing race DNF labels")
                row.update(observed_dnf=event.mean(),input_risk=x.risk.mean(),simulated_dnf=x.dnf_rate.mean(),
                    input_brier=((x.risk-event)**2).mean(),replay_brier=((x.dnf_rate-event)**2).mean())
            cards.append(row)
    return pd.DataFrame(cards)


def risk(rows, draws):
    """Measure actual dependence in the simulated lineups, doubling the captain."""
    for t in rows.itertuples():
        picks = t.team.split()
        if len(set(picks))!=7 or t.captain not in picks:
            raise ValueError("Invalid manager record")
        x = draws[picks].copy()
        x[t.captain] *= 2
        net = x.sum(axis=1)-t.hits
        independent_sd = np.sqrt(x.var(ddof=0).sum())
        q = net.quantile([.05,.5,.95])
        yield dict(start=t.start,r=t.r,model=t.model,policy=t.policy,captain=t.captain,team=t.team,
                   hits=t.hits,realized=t.net,selection_mean=t.expected,simulation_mean=net.mean(),
                   p05=q[.05],median=q[.5],p95=q[.95],worst_5pct_mean=net.nsmallest(max(1,len(net)//20)).mean(),
                   joint_sd=net.std(ddof=0),independent_sd=independent_sd)


def report(out):
    start = perf_counter()
    df, history = archive()
    scores = pd.read_csv(out/"asset_replay.csv")
    table = calibration(df,scores)
    table.to_csv(out/"rounds.csv",index=False,float_format="%.6f")
    print(table.head(2).round(4).to_string(index=False),flush=True)
    with threadpool_limits(1):
        pred = predict(features(refresh_inputs(df,scores),history))
    evaluate(pred).to_csv(out/"accuracy.csv",index=False,float_format="%.6f")
    pred.to_csv(out/"predictions.csv",index=False,float_format="%.8f")
    forecast_time = perf_counter()-start
    moves = replay(pred)
    seasons = summary(moves)
    moves.to_csv(out/"moves.csv",index=False,float_format="%.5f")
    seasons.to_csv(out/"seasons.csv",index=False)
    print(seasons.groupby(["model","policy"]).points.mean().unstack().round(2).to_string(),flush=True)
    solver_time = perf_counter()-start-forecast_time
    # Risk is retrospective evaluation of choices. It never enters transfer selection.
    records = []
    for r, rows in moves[moves.model.isin(["published","adaptive","split","raw"])].groupby("r"):
        draws = pd.read_csv(out/"draws"/f"R{r:02}.csv",usecols=scores.loc[scores.r==r,"asset"].tolist())
        records.extend(risk(rows,draws))
    pd.DataFrame(records).to_csv(out/"portfolio.csv",index=False,float_format="%.5f")
    print(f"Forecast + diagnostics {forecast_time:.2f}s, solver {solver_time:.2f}s, total {perf_counter()-start:.2f}s")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=RESULTS)
    report(parser.parse_args().output)

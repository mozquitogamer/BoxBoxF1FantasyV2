"""Replay a complete field per draw. No network, current form file or future pit scores."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stdout
from hashlib import sha256
import importlib
import io
import json
from pathlib import Path
import sys
from time import perf_counter

import numpy as np
import pandas as pd
from forecast import HERE, ROOT, archive

sys.path.insert(0, str(ROOT))
mc = importlib.import_module("pipeline.08_monte_carlo_fantasy")
RESULTS = HERE / "results"
SEED = ROOT / "data/seed"
MODEL_FILES = [Path(__file__), Path(mc.__file__), SEED / "driver_ids.json"] + [
    ROOT / "config" / (name + ".py") for name in
    ("settings","fantasy_scoring","team_driver_ratings","track_classifications","grid_penalties")
]


def read_json(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def past_pits(pits, r, teams):
    """Sample an entire earlier weekend together to preserve pit point dependencies."""
    prior = {int(k): v for k, v in pits.items() if int(k) < r}
    if not prior or any(set(row) != set(teams) for row in prior.values()):
        raise ValueError(f"R{r}: missing or inconsistent prior pit scores")
    return pd.DataFrame(prior).T.sort_index()[teams]


def prepare(rows, scores, context, pits):
    r = int(rows.r.iloc[0])
    if (len(rows) != 33 or rows.asset.nunique() != 33 or rows.r.nunique() != 1
            or rows.sprint.nunique() != 1 or context["phase"] != "post_fp"
            or not rows.generated.eq(context["generated"]).all()
            or not (pd.to_datetime(rows.generated, utc=True) <
                    pd.to_datetime(rows.team_lock_utc, utc=True)).all()):
        raise ValueError(f"R{r}: incomplete field, mixed or late snapshot")
    wx = context["weather"]
    if wx and pd.Timestamp(wx["source"]) > pd.Timestamp(context["generated"]):
        raise ValueError("Weather snapshot from the future")
    teams = sorted(rows.loc[rows.kind=="constructor","asset"])
    columns = ["r","asset","team","quali","finish","risk","sprint","id"]
    p = rows.loc[rows.kind=="driver",columns].merge(scores,on=["r","asset"],validate="1:1")
    p = p.sort_values("asset").reset_index(drop=True)
    if (len(p)!=22 or len(teams)!=11 or p.team.value_counts().to_dict()!=dict.fromkeys(teams,2)
            or p.noise_multiplier.nunique()!=1 or p.isna().any().any()
            or not p.risk.between(0,1).all()):
        raise ValueError(f"R{r}: invalid driver inputs")
    mapping = {d["abbrev"]:d["jolpica"] for d in read_json(SEED/"driver_ids.json")["mappings"]}
    p["driver_id"] = [context["model_ids"].get(a, mapping.get(i,i)) for a,i in zip(p.asset,p.id)]
    p = p.rename(columns={"asset":"driver_abbrev","team":"constructor_id","quali":"predicted_quali_position",
                          "finish":"predicted_race_position","risk":"dnf_probability"})
    return p, past_pits(pits, r, teams)


def score_teams(arrays, past, seed):
    """One row per simulated weekend, with matching driver and constructor outcomes."""
    car = arrays["all_total_pts"]
    q = arrays["all_quali_pos"]
    teams = np.asarray(arrays["constructors"])
    lookup = np.array([[mc.calc_constructor_quali_bonus_from_positions(i,j)
                        for j in range(1,23)] for i in range(1,23)])
    donor = np.random.default_rng(seed+999).integers(len(past),size=len(car))
    frame = pd.DataFrame(car,columns=arrays["abbrevs"])
    frame.insert(0,"draw",np.arange(1,len(car)+1))
    frame["pit_round"] = past.index.to_numpy()[donor]
    winner = arrays["all_dotd_idx"]
    frame["dotd"] = np.where(winner<0,"none",np.asarray(arrays["abbrevs"])[winner])
    for cid in past:
        a,b = np.flatnonzero(teams==cid)
        vote = ((winner==a)|(winner==b))*mc.RACE_DRIVER_OF_THE_DAY_BONUS
        bonus = lookup[q[:,a]-1,q[:,b]-1]
        frame[cid] = car[:,a]+car[:,b]-vote+bonus+past[cid].to_numpy()[donor]
        frame["bonus_"+cid] = bonus
    for i,code in enumerate(arrays["abbrevs"]):
        frame["dnf_"+code] = arrays["all_dnf"][:,i].astype(int)
    return frame


def simulate(p, past, ctx, draws, seed):
    circuit = mc.get_circuit_id_from_race_name(ctx["race"])
    if circuit == "unknown":
        raise ValueError(ctx["race"])
    sprint = bool(p.sprint.iloc[0])
    weather = dict(ctx["weather"] or {})
    if weather:
        weather["race_air_temp"] = weather["race_air_temp_C"]
    with redirect_stdout(io.StringIO()):
        out = mc.run_simulations(p,p,n_sims=draws,seed=seed,is_sprint=sprint,
            calibration={"noise_multiplier":p.noise_multiplier.iloc[0]},
            weather=weather or None, frozen_history=True,
            overtake_mult=mc.overtake_multiplier(circuit),
            position_noise_mult=mc.position_noise_multiplier(circuit),
            chaos_mult=mc.compute_chaos_noise_mult(circuit,sprint))
    a = out["_sim_arrays"]
    if not np.allclose(a["all_total_pts"],a["all_quali_pts"]+a["all_race_pts"]+a["all_sprint_pts"]):
        raise ValueError("Driver score components do not add up")
    frame = score_teams(a,past,seed)
    for key,tag in [("all_overtakes","passes"),("all_quali_pos","q"),("all_grid_pos","grid")]:
        more = pd.DataFrame(a[key],columns=[tag+"_"+s for s in a["abbrevs"]])
        frame = pd.concat([frame,more],axis=1)
    return frame


def digest(p, past, context, n, seed):
    h = sha256(json.dumps([context,n,seed,np.__version__,pd.__version__],sort_keys=True).encode())
    for t in (p,past):
        h.update(t.to_csv(lineterminator="\n").encode())
    for path in MODEL_FILES:
        h.update(path.read_bytes().replace(b"\r\n",b"\n"))
    return h.hexdigest()


def weekend(job):
    rows, scores, ctx, pits, n, base, folder, refresh = job
    started = perf_counter()
    r = int(rows.r.iloc[0])
    seed = base+r
    p, past = prepare(rows,scores,ctx,pits)
    fingerprint = digest(p,past,ctx,n,seed)
    file = folder / f"R{r:02}.csv"
    stamp = file.with_suffix(".json")
    meta = read_json(stamp) if stamp.exists() else {}
    cached = (not refresh and file.exists() and meta.get("inputs")==fingerprint
              and meta.get("sha256")==sha256(file.read_bytes()).hexdigest())
    if cached:
        frame = pd.read_csv(file,float_precision="round_trip")
    else:
        frame = simulate(p,past,ctx,n,seed)
        temp = file.with_suffix(".tmp")
        frame.to_csv(temp,index=False,lineterminator="\n")
        temp.replace(file)
        meta = dict(round=r,draws=n,seed=seed,inputs=fingerprint,sha256=sha256(file.read_bytes()).hexdigest())
        stamp.write_text(json.dumps(meta,indent=2)+"\n",encoding="utf8")
    if len(frame)!=n or frame.pit_round.max()>=r:
        raise ValueError("Invalid cached draw file")
    assets = rows.asset.tolist()
    values = frame[assets]
    q = values.quantile([.05,.25,.5,.75,.95]).T
    q.columns = ["p05","p25","p50","p75","p95"]
    q["mean"] = values.mean()
    q["sd"] = values.std(ddof=0)
    q["r"] = r
    for a in p.driver_abbrev:
        q.loc[a,"dnf_rate"] = frame["dnf_"+a].mean()
        q.loc[a,"passes"] = frame["passes_"+a].mean()
    for team in past:
        q.loc[team,"pit"] = frame.pit_round.map(past[team]).mean()
    log = dict(r=r,race=ctx["race"],seed=seed,draws=n,cache_hit=cached,seconds=round(perf_counter()-started,4),
               generated=ctx["generated"],lock=rows.team_lock_utc.iloc[0],
               weather=(ctx["weather"] or {}).get("source","neutral"),last_pit_round=int(past.index.max()),
               penalties=int(((p.grid_penalty_places>0)|(p.grid_back_of_grid>0)).sum()),
               raw_scores=bool(p.raw_available.all()),inputs=fingerprint)
    return q.rename_axis("asset").reset_index(),log


def run(draws=10000, jobs=3, base=2700, refresh=False, target=RESULTS):
    if draws < 2 or jobs < 1 or base < 0:
        raise ValueError("Invalid run parameters")
    folder = target/"draws"
    folder.mkdir(exist_ok=True,parents=True)
    start = perf_counter()
    df,_ = archive()
    scores = pd.read_csv(HERE/"scores.csv")
    ctx = read_json(HERE/"weekends.json")
    pits = read_json(SEED/"pitstop_points.json")["rounds"]
    tasks = [(g,scores[scores.r==r],ctx[str(r)],pits,draws,base,folder,refresh)
             for r,g in df.groupby("r")]
    collected, timing = [],[]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for block,log in pool.map(weekend,tasks):
            collected.append(block)
            timing.append(log)
            print(f"R{log['r']:02}  {log['seconds']:.2f}s  cached={log['cache_hit']}",flush=True)
    pred = pd.concat(collected,ignore_index=True)
    if len(pred)!=627 or pred["mean"].isna().any():
        raise ValueError("Incomplete simulation results")
    score = df[["r","asset","kind","team","published","actual"]].merge(pred,on=["r","asset"],validate="1:1")
    score["error"] = score["mean"]-score.actual
    score["covered90"] = score.actual.between(score.p05,score.p95)
    score["covered50"] = score.actual.between(score.p25,score.p75)
    score.to_csv(target/"asset_replay.csv",index=False,float_format="%.8f")
    elapsed = perf_counter()-start
    label = "warm" if all(t["cache_hit"] for t in timing) else "mixed" if any(t["cache_hit"] for t in timing) else "cold"
    pd.DataFrame(timing).assign(wall_seconds=round(elapsed,4),workers=jobs).to_csv(
        target/f"profile_{label}.csv",index=False)
    print(f"{label}: {elapsed:.2f}s")
    print(score.assign(mae=score.error.abs()).groupby("kind")[["mae","error","covered50","covered90"]].mean())
    return score


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draws",type=int,default=10000)
    parser.add_argument("--jobs",type=int,default=3)
    parser.add_argument("--seed",type=int,default=2700)
    parser.add_argument("--refresh",action="store_true")
    parser.add_argument("--output",type=Path,default=RESULTS)
    opts=parser.parse_args()
    run(opts.draws,opts.jobs,opts.seed,opts.refresh,opts.output)

"""Independent checks on all saved draw files and all scored manager moves."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import numpy as np
import pandas as pd
from forecast import HERE, archive
from field_replay import read_json, SEED, RESULTS, prepare, digest, mc
from replay import seat


def require(flag, location):
    if not flag:
        raise ValueError(f"Mismatch in {location}")


def audit(out):
    rows,_ = archive()
    src = pd.read_csv(HERE/"scores.csv")
    pits = read_json(SEED/"pitstop_points.json")["rounds"]
    ctx = read_json(HERE/"weekends.json")
    scores = pd.read_csv(out/"asset_replay.csv")
    require(len(scores)==627 and not scores.duplicated(["r","asset"]).any(),"scores")
    positions = np.arange(1,23)
    bonuses = np.array([[mc.calc_constructor_quali_bonus_from_positions(i,j)
                         for j in positions] for i in positions])
    total = 0
    for r,group in rows.groupby("r"):
        p,prior = prepare(group,src[src.r==r],ctx[str(r)],pits)
        path = out/"draws"/f"R{r:02}.csv"
        meta = read_json(path.with_suffix(".json"))
        require(meta["sha256"]==sha256(path.read_bytes()).hexdigest(),path)
        require(meta["inputs"]==digest(p,prior,ctx[str(r)],meta["draws"],meta["seed"]),f"R{r} input hash")
        d = pd.read_csv(path,float_precision="round_trip")
        require(len(d)==meta["draws"] and d.pit_round.isin(prior.index).all(),path)
        total += len(d)
        for prefix in ("q_","grid_"):
            order = d[[prefix+a for a in p.driver_abbrev]].values
            require((np.sort(order,axis=1)==positions).all(),f"R{r} {prefix}")
        for team,drivers in p.groupby("constructor_id"):
            a,b = drivers.driver_abbrev
            teamwork = bonuses[d["q_"+a]-1,d["q_"+b]-1]
            expected = d[a]+d[b]-10*d.dotd.isin([a,b])+teamwork+d.pit_round.map(prior[team])
            require(np.allclose(d[team],expected,atol=1e-8,rtol=0),f"R{r} {team}")
        saved = scores[scores.r==r].set_index("asset")
        require(np.allclose(d[saved.index].mean(),saved["mean"],atol=1e-7,rtol=0),f"R{r} means")
    lookup = {r:t.set_index("asset").to_dict("index") for r,t in rows.groupby("r")}
    moves = pd.read_csv(out/"moves.csv")
    key = ["model","policy","start"]
    totals = pd.read_csv(out/"seasons.csv").set_index(key)
    require(len(moves)==7296 and len(totals)==384 and totals.index.is_unique,"run size")
    for variant,season in moves.groupby(key):
        require(list(season.r)==list(range(7,26)),variant)
        bank,free,held = variant[-1],2,set()
        for m in season.itertuples():
            w = lookup[m.r]
            picks = m.team.split()
            require(len(set(picks))==len(picks)==7 and m.captain in picks and
                    w[m.captain]["kind"]=="driver" and sum(w[a]["kind"]=="driver" for a in picks)==5,m)
            budget = bank+sum(v["price"] for a,v in w.items() if seat(a) in held)
            current = {seat(a) for a in picks}
            changes = len(current-held) if held else 0
            hits = 10*max(changes-free,0)
            bank = budget-sum(w[a]["price"] for a in picks)
            net = sum(w[a]["actual"] for a in picks)+w[m.captain]["actual"]-hits
            require(abs(m.budget-budget)<1e-6 and bank>=-1e-6 and abs(bank-m.bank)<1e-6 and
                    changes==m.transfers and m.hits==hits and free==m.free_before and m.net==net,m)
            free = 2+int(bool(held) and changes<free)
            require(free==m.free_after,m)
            held = current
        require(season.net.sum()==totals.loc[variant,"points"],variant)
    print(f"Verified {total:,} draws, {total*11:,} team scores, {len(moves):,} decisions and {len(totals)} seasons.")


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=RESULTS)
    audit(parser.parse_args().output)

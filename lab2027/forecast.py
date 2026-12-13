"""Pre-lock 2026 walk-forward benchmark. Only earlier rounds supply outcomes."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesRegressor, GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import mean_absolute_error
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
KEYS = {"LAW_RED_BULL": "LAW", "TSU_RACING_BULLS": "TSU"}
ML = ["ridge", "trees", "boost", "residual"]
BASE = ["published", "raw", "season", "recent", "half", "memory", "scale", "level", "trend"]
CANDIDATES = BASE + ML + ["committee", "adaptive", "split"]


def archive():
    df = pd.read_csv(HERE / "archive.csv")
    df["id"] = df.asset.replace(KEYS)
    audit = pd.read_csv(ROOT / "web/public/2026-season-recap/2026-boxbox-forecast-audit.csv")
    audit = audit.rename(columns={"round": "r", "asset_id": "id"})
    df = df.merge(audit[["r", "id", "boxbox_forecast", "official_fantasy_points",
                         "team_lock_utc", "forecast_generated_utc"]], on=["r", "id"], validate="1:1")
    assert len(df) == 627 and (df.published == df.boxbox_forecast).all()
    assert (df.generated == df.forecast_generated_utc).all()
    assert (pd.to_datetime(df.generated, utc=True, format="mixed") <
            pd.to_datetime(df.team_lock_utc, utc=True, format="mixed")).all()
    assert (df.groupby(["r","team"]).size() == 3).all()
    official = json.loads((ROOT / "data/seed/official_fantasy_points.json").read_text(encoding="utf-8-sig"))
    history = {int(i): v for i,v in official["rounds"].items()}
    df["actual"] = [history[t.r][t.kind+"s"][t.id] for t in df.itertuples()]
    assert df.actual.eq(df.official_fantasy_points).all()
    return df.drop(columns=["official_fantasy_points","boxbox_forecast"]), history


def features(rows, history):
    rows = rows.copy()
    prior = []
    for t in rows.itertuples():
        values = [history[i][t.kind+"s"][t.id] for i in sorted(history)
                  if i < t.r and t.id in history[i][t.kind+"s"]]
        a = np.array(values or [t.raw])
        weights = .5 ** (np.arange(len(a))[::-1] / 3)
        prior.append((a.mean(), np.average(a, weights=weights), len(values),
                      a[-3:].mean(), a.std(), a[-2:].sum()))
    rows[["season","recent","events","last3","volatility","prevsum"]] = prior
    group = rows.groupby(["r","kind"])
    rows["relative"] = rows.raw - group.raw.transform("mean")
    rows["price_signal"] = rows.price * group.season.transform("mean") / group.price.transform("mean")
    rows["width"] = rows.p95 - rows.p05
    rows["half"] = .5 * (rows.raw + rows.season)
    rows["memory"] = .5 * (rows.raw + rows.recent)
    rows["level"] = rows.relative + group.season.transform("mean")
    rows["scale"] = .5*rows.raw + .25*(rows.season + rows.price_signal)
    # Only accelerate when the recent results and the underlying forecast agree.
    change = rows.recent - rows.season
    rows["trend"] = rows.half + .35 * change.clip(-8,8).where(change*(rows.raw-rows.season)>0, 0)
    rows["pair"] = rows.raw.where(rows.kind=="driver",0).groupby([rows.r,rows.team]).transform("sum")
    return rows


def models():
    return {
        "ridge": make_pipeline(StandardScaler(), Ridge(alpha=75)),
        "trees": ExtraTreesRegressor(n_estimators=80, min_samples_leaf=8, random_state=27, n_jobs=1),
        "boost": GradientBoostingRegressor(loss="huber", n_estimators=45, learning_rate=.04,
                    max_depth=2, min_samples_leaf=8, random_state=27),
        "residual": make_pipeline(StandardScaler(), Ridge(alpha=180)),
    }


def predict(rows):
    outputs = []
    for kind, data in rows.groupby("kind"):
        fields = ["raw","season","recent","price","price_signal","risk","sprint",
                  "relative","pair","last3","width","volatility"]
        fields += ["quali","finish","passes"] if kind=="driver" else ["pit"]
        experts = ["half","memory","scale","level","trend"] + ML
        error = np.zeros(len(experts))
        for r, block in data.groupby("r",sort=True):
            old = data[data.r < r]
            result = block.copy()
            for name, estimator in models().items():
                if old.r.nunique() < 4:
                    result[name] = block.half
                    continue
                offset = name == "residual"
                target = old.actual - old.half if offset else old.actual
                estimator.fit(old[fields], target)
                estimate = estimator.predict(block[fields])
                result[name] = estimate + block.half if offset else estimate
            result["committee"] = result[["ridge","residual","trees","boost","half","scale"]].mean(axis=1)
            weights = np.exp(-error / 2)
            result["adaptive"] = result[experts] @ (weights / weights.sum())
            result["split"] = result.scale if kind=="driver" else result.level
            # Update only after forecasts are frozen. No later round can enter this fit.
            losses = result[experts].sub(block.actual,axis=0).abs().mean().to_numpy()
            error = .8 * error + .2 * (losses-losses.mean())
            outputs.append(result)
    return pd.concat(outputs).sort_values(["r","kind","asset"]).reset_index(drop=True)


def evaluate(predictions):
    out = []
    for name in CANDIDATES:
        row = {"model":name}
        for kind,t in predictions.groupby("kind"):
            loss = (t[name]-t.actual).abs()
            row[kind] = mean_absolute_error(t.actual,t[name])
            row[kind+"_late"] = loss[t.r>=19].mean()
            row[kind+"_wins"] = int((loss-(t.published-t.actual).abs()).groupby(t.r).mean().lt(-1e-8).sum())
        row["all"] = (predictions[name]-predictions.actual).abs().mean()
        out.append(row)
    return pd.DataFrame(out).sort_values("all")


if __name__ == "__main__":
    with threadpool_limits(1):
        predictions = predict(features(*archive()))
    summary = evaluate(predictions)
    print(summary.round(3).to_string(index=False))
    summary.to_csv(HERE/"accuracy.csv", index=False, float_format="%.5f")
    predictions.to_csv(HERE/"predictions.csv", index=False)

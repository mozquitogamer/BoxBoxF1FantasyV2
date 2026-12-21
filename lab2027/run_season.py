"""Recompute and audit every active 2026 lock from compact, frozen BoxBox inputs."""
import argparse
import csv
from collections import defaultdict
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
from time import perf_counter

LAB = Path(__file__).resolve().parent
FORMAT_7 = {"budget", "cost", "bank", "net", "total", "constructor_points"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_inputs(root=LAB):
    contract = json.loads((root / "season2026.json").read_text(encoding="utf8"))
    for name, expected in contract["files"].items():
        path = root / name
        require(path.is_file(), f"Missing replay input {name}")
        # Allow a Windows checkout to use CRLF without changing the fingerprint.
        data = path.read_text(encoding="utf-8-sig").encode()
        require(sha256(data).hexdigest() == expected, f"Changed replay input {name}")
    return contract


def fingerprint(rows):
    """Match the original seven-decimal CSV, independent of platform line endings."""
    records = [{k: format(v, ".7f") if k in FORMAT_7 else str(v)
                for k, v in row.items()} for row in rows]
    return sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def audit(sim, index, before, after, row, data):
    """Independently reconstruct the score and next state from the locked roster."""
    w = sim.weeks[index]
    r = w.r
    where = f"{row['model']} {row['policy']} R{r}"
    def check(ok, field):
        require(ok, f"{where} failed {field}")
    team = row["team"].split()
    drivers = set(team[:5])
    chip, cap, star = row["chip"], row["boost"], row["triple"]
    check(r == row["r"] and len(team) == len(set(team)) == 7, "round or roster")
    check(drivers <= set(w.ids[:22]) and set(team[5:]) <= set(w.ids[22:]), "slots")
    check(cap in drivers and (star in drivers - {cap} if chip == "3x" else not star), "boost")
    check(chip not in before.used and after.used == before.used + ((chip,) if chip else ()), "chip history")
    money = before.cash + sum(w.market[a] for a in before.assets)
    cost = sum(w.market[a] for a in team)
    swaps = len(set(before.assets) - set(team))
    temporary = chip == "Limitless"
    waived = temporary or chip == "Wildcard"
    free = 2 + int(bool(before.assets) and not waived and swaps < before.free)
    hits = 0 if waived else 10 * max(0, swaps - before.free)
    check((swaps, hits, before.free, free) == (row["changes"], row["hits"], row["free_before"],
                                               row["free_after"]) and free == after.free, "transfers")
    bank = before.cash if temporary else money - cost
    carried = before.assets if temporary else tuple(team)
    check(after.assets == carried == tuple(row["carried"].split()), "carry")
    check(bank >= 0 and bank == after.cash and
          (money, cost, bank) == tuple(round(row[k] * 10) for k in ("budget", "cost", "bank")), "cash")
    scores = sim.values[index]
    ids = sim.ids[index]
    points = {a: scores[a] for a in team}
    if chip == "No Negative":
        points = {a: data.safe[r, ids[a]] for a in team}
    if chip == "Autopilot":
        check(points[cap] == max(points[a] for a in drivers), "Autopilot")
    old, new = row["fix_out"], row["fix_in"]
    check((bool(old), bool(new)) == (chip == "Final Fix",) * 2, "Final Fix flags")
    race_cap = cap
    kept = incoming = ""
    if old:
        check(old in drivers and new in w.ids[:22] and new not in team, "Final Fix driver")
        check(w.market[new] <= bank + w.market[old], "Final Fix budget")
        kept = scores[old] - data.race[r, ids[old]]
        incoming = data.race[r, ids[new]]
        if old == cap:
            race_cap = new
        points[old] = kept + incoming
    net = sum(points.values()) + points[cap] + 2 * points.get(star, 0) - hits
    check(net == row["net"] and after.total == row["total"] == before.total + net, "score")
    return dict(race_boost=race_cap, retained_pre_race=kept, incoming_race=incoming)


def save_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(all_rules=False):
    start = perf_counter()
    cfg = verify_inputs()
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    from season import engine

    require(list(engine.ROUNDS) == cfg["rounds"], "Calendar mismatch")
    require(engine.Manager().cash == cfg["start_tenths"], "Opening budget mismatch")
    policies = engine.RULE if all_rules else ["Control"]
    require({f"{m}/{p}" for m in engine.CORE for p in engine.RULE} == set(cfg["baseline"]),
            "Reference manager or policy list changed")
    ledgers = defaultdict(list)
    states = {}
    detail, summary = [], []
    for sim, i, before, after, row in engine.replay(policies):
        key = row["model"] + "/" + row["policy"]
        require(before == states.get(key, engine.Manager()) and i == len(ledgers[key]),
                f"Broken continuity in {key}")
        extra = audit(sim, i, before, after, row, sim.inputs)
        states[key] = after
        ledgers[key].append(row)
        detail.append(dict(row, **extra))
        if i == len(engine.ROUNDS) - 1:
            print(f"{key:24} {after.total:6.0f} points", flush=True)

    for manager in engine.CORE:
        for policy in policies:
            key = manager + "/" + policy
            rows = ledgers[key]
            require([x["r"] for x in rows] == cfg["rounds"], f"Incomplete season for {key}")
            ref = cfg["baseline"][key]
            require(rows[-1]["total"] == ref["total"] and fingerprint(rows) == ref["ledger_sha256"],
                    f"{key} diverged from the Phase 10 record")
            summary.append(dict(manager=manager, policy=policy, rounds=len(rows),
                                points=rows[-1]["total"], fees=sum(x["hits"] for x in rows),
                                chips=len(states[key].used), bank=rows[-1]["bank"]))
    output = LAB / "runs" / ("all" if all_rules else "controls")
    output.mkdir(parents=True, exist_ok=True)
    save_csv(output / "rounds.csv", detail)
    save_csv(output / "standings.csv", summary)
    metadata = dict(python=sys.version.split()[0], packages={k: version(k) for k in
                    ("numpy", "pandas", "numba", "scipy", "scikit-learn")},
                    contract=sha256((LAB / "season2026.json").read_text(encoding="utf8").encode()).hexdigest(),
                    seasons=len(summary), decisions=len(detail), elapsed_seconds=round(perf_counter()-start, 2))
    (output / "run.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf8")
    print(f"Verified {len(detail)} decisions in {metadata['elapsed_seconds']}s. Reports in {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Also run all six challenger policies")
    run(parser.parse_args().all)

"""Build an offline navigator from selected public research files only."""
import csv
from html import escape as esc
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT/"lab2027"
OUT = LAB/"results"


def table(name):
    with (OUT/name).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def file_list():
    groups = {
        "Read first": ["lab2027/"+n for n in ("GUIDE.md","LOG.md","README.md","requirements-lab.txt")],
        "Current results": ["lab2027/results/"+n+".csv" for n in
            "seasons moves portfolio rounds asset_replay accuracy predictions profile_cold profile_warm profile_mixed".split()],
        "Inputs": ["lab2027/archive.csv","lab2027/scores.csv","lab2027/weekends.json",
            "web/public/2026-season-recap/2026-boxbox-forecast-audit.csv",
            "data/seed/official_fantasy_points.json","data/seed/pitstop_points.json","data/seed/driver_ids.json"],
        "Research code": ["lab2027/"+n+".py" for n in
            "field_replay field_report check_results forecast replay robustness ablation repair_trial test_field test_research build_guide".split()],
        "Engine & tests": ["pipeline/08_monte_carlo_fantasy.py","pipeline/08_export_website_json.py",
            "tests/test_lab27_scoring.py","tests/test_mc_reproducibility.py","tests/test_mc_weather.py"],
        "Earlier runs": ["lab2027/"+n+".csv" for n in
            "accuracy moves predictions seasons repair corrected_accuracy corrected_seasons restarts shared".split()],
        "Rules & adapters": ["config/"+n+".py" for n in
            "fantasy_scoring grid_penalties settings team_driver_ratings track_classifications driver_assets fantasy_prices official_results pitstop_priors post_quali seed_roster track_similarity circuit_coordinates circuit_priors tyre_deg adsense __init__".split()],
        "Reference inputs": ["data/seed/"+n+".json" for n in
            "constructors drivers races fantasy_prices grid_penalties dnf_causes_2026 dotd_overrides dotd_winners mc_calibration pace_overrides post_quali_results race_result_overrides team_upgrades".split()],
        "Individual draws": [f"lab2027/results/draws/R{r:02}.{ext}" for r in range(7,26) for ext in ["csv","json"]]
    }
    for group,paths in groups.items():
        for rel in paths:
            path = ROOT/rel
            if not path.exists():
                continue
            with path.open(encoding="utf-8-sig") as f:
                preview = "".join(line for _,line in zip(range(25),f)) if path.suffix==".csv" else f.read()
            label = "Header and first 24 rows at most" if path.suffix==".csv" else "Full text"
            yield (f'<details class="file" data-key="{esc(group+" "+rel)}"><summary><b>{esc(group)}</b>'
                   f'<span>{esc(rel)}</span></summary><section><a href="{esc(rel)}">Open original file</a> · {label}'
                   f'<pre>{esc(preview)}</pre></section></details>')


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BoxBox 2027 · Research desk</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f1f5f6;color:#122c40;font:16px/1.55 system-ui,sans-serif}
main,header div{max-width:1140px;margin:auto;padding:26px 5%}header{background:#0a2233;color:white;border-top:6px solid #37e2ba}
small,b,th{font-weight:700}small{color:#40ebc1;letter-spacing:.15em}h1{font-size:clamp(32px,5vw,50px);margin:6px 0;line-height:1.15}
header p{color:#cfdee7;margin:10px 0}h2{margin:28px 0 8px;letter-spacing:-.025em}p{max-width:82ch}
nav,.controls,.stats{display:flex;flex-wrap:wrap;gap:12px}header a{color:#75f5d7}a{color:#00635d;font-weight:650}
label{font-size:14px;font-weight:650}input,select{padding:10px 14px;border:1px solid #a9bcc6;border-radius:6px;font:inherit;color:inherit;background:white}
select{display:block;min-width:135px}input{width:100%;margin:8px 0 14px}
.stats{margin:16px 0}.stats div{flex:1;min-width:155px;background:white;padding:16px;border-left:4px solid #0d8b7a}.stats strong{font-size:29px;display:block;line-height:1.3}
.scroll,details{background:white;border-radius:6px;overflow:auto;margin:6px 0}
table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right;font-size:14px;font-variant-numeric:tabular-nums}
th{background:#123349;color:white}th,td{padding:9px 12px}tr:nth-child(even){background:#f1f9f7}td:first-child,th:first-child,td:nth-child(2){text-align:left}
summary{cursor:pointer;padding:12px 14px;overflow-wrap:anywhere}summary b{display:inline-block;width:158px;color:#006b60;font-size:14px}
section{padding:0 14px 10px}pre{white-space:pre;overflow:auto;max-height:66vh;padding:16px;background:#f3f7f8;font:14px/1.55 Consolas,monospace}
.note{padding:14px 18px;border-left:4px solid #ce842e;background:#fff7e8}footer{margin:24px 0;color:#556c7a}
</style><header><div><small>BOXBOX / 2027 RESEARCH</small><h1>Virtual season desk</h1>
<p>2026 · Rounds 7–25 · Shared race simulations · Offline research copy</p>
<nav><a href="#manager">Manager replay</a><a href="#accuracy">Accuracy</a><a href="#files">File index</a>__OLD__</nav></div></header>
<main><p>Start with a team below or <a href="#files" onclick="openManual()">read the manual</a>. Each path starts fresh in Canada. All six budgets share the same real race outcomes. Chips are excluded.</p>
<h2 id="manager">Follow one manager</h2><div class="controls">
<label>Opening budget<select id="budget"></select></label><label>Forecast<select id="model"></select></label>
<label>Transfer policy<select id="policy"></select></label></div>
<div class="stats" id="totals"></div>
<details open><summary>Round-by-round picks and official results</summary>
<div class="scroll"><table><thead><tr><th>Round</th><th>Drivers &amp; constructors</th><th>2×</th><th>Bank $m</th><th>Swaps</th><th>Penalty</th><th>Expected</th><th>Net</th></tr></thead><tbody id="picks"></tbody></table></div></details>
<p>Net includes the captain and penalties. The comparison uses published forecasts with the points policy at the same starting budget. The earlier dashboard uses different inputs.</p>
<h2 id="accuracy">Compare forecast errors</h2>
<p>Lower is better. The all-asset figure counts 22 drivers and 11 constructors per event. The manager table above uses actual points instead.</p>
<div class="scroll"><table><thead><tr><th>Model</th><th>Driver MAE</th><th>Team MAE</th><th>All assets</th><th>Driver wins / 19</th><th>Team wins / 19</th></tr></thead>
<tbody id="accuracyRows"></tbody></table></div>
<p class="note">These are retrospective experiments. The earlier champion remains a benchmark. The latest simulation still misses more outcomes than its 90% forecast ranges suggest. See LOG.md for release decisions.</p>
<h2 id="files">Inspect the files</h2><p>Expand a row to read it here. Use the original file link to open a full CSV in Excel. Search by folder, group or name. Keep this page with its folders for local links to work.</p>
<label>Search the file index<input type="search" id="filter" placeholder="Try portfolio, GUIDE, R22, scoring or forecast"></label>
<div id="index">__INDEX__</div><footer>Local snapshot · Rebuild with lab2027/build_guide.py after changing the results.</footer></main>
<script>
const rows=__ROWS__, accuracy=__ACC__, seasons=__SEASONS__;
const el=id=>document.getElementById(id);
function select(id,values,choice){
 const box=el(id);
 for(const v of [...new Set(values)])box.add(new Option(id==='budget'?'$'+v+'m':v,v));
 box.value=choice; box.onchange=update;
}
function render(id,arr){
 const target=el(id);target.replaceChildren();
 for(const row of arr){let tr=document.createElement('tr');
 for(const v of row){const td=document.createElement('td');td.textContent=v;tr.append(td)}target.append(tr)}
}
function update(){
 const key=[el('budget').value,el('model').value,el('policy').value].join('/');
 const s=seasons[key], path=rows[key];
 const total=path.reduce((n,t)=>n+Number(t[7]),0);
 if(total!==Number(s.points)||path.length!==19)throw Error(key);
 el('totals').replaceChildren();
 for(const [title,v] of [['Net points',total],['vs reference',(+s.vs_reference>0?'+':'')+s.vs_reference],['Penalty points',s.hits],['Final budget','$'+s.end_budget+'m']]){
  let div=document.createElement('div'),n=document.createElement('strong');div.textContent=title;n.textContent=v;div.append(n);el('totals').append(div);
 }
 render('picks',path);
}
function filterFiles(){for(const f of document.querySelectorAll('.file'))f.hidden=!f.dataset.key.toLowerCase().includes(el('filter').value.toLowerCase())}
function openManual(){el('filter').value='';filterFiles();document.querySelector('.file').open=true}
el('filter').oninput=filterFiles;
select('budget',Object.values(seasons).map(x=>x.start),'100');
select('model',accuracy.map(x=>x.model),'adaptive');
select('policy',['points','reserve','growth','balanced'],'growth');
render('accuracyRows',accuracy.map(a=>[a.model,...[a.driver,a.constructor,a.all].map(x=>(+x).toFixed(3)),a.driver_wins,a.constructor_wins]));
update();
</script></html>"""


def main():
    def key(t):
        return "/".join(t[k] for k in ("start","model","policy"))

    def js(obj):
        return json.dumps(obj,separators=(",",":")).replace("<",r"\u003c")

    paths = {}
    for t in table("moves.csv"):
        paths.setdefault(key(t),[]).append(["R"+t["r"],t["team"],t["captain"],
            round(float(t["bank"]),1),t["transfers"],t["hits"],round(float(t["expected"]),1),int(t["net"])])
    totals = {key(t):t for t in table("seasons.csv")}
    if len(totals)!=384 or set(paths)!=set(totals):
        raise ValueError("Incomplete season table")
    for k,series in paths.items():
        if len(series)!=19 or sum(s[-1] for s in series)!=int(totals[k]["points"]):
            raise ValueError(k)
    old = "BoxBox-2027-Virtual-Season.html"
    link = f'<a href="{old}">Earlier benchmark</a>' if (ROOT/old).is_file() else ""
    page = (PAGE.replace("__OLD__",link).replace("__ROWS__",js(paths))
            .replace("__SEASONS__",js(totals)).replace("__ACC__",js(table("accuracy.csv")))
            .replace("__INDEX__","\n".join(file_list())))
    target = ROOT/"START-HERE.html"
    if target.exists() and "<title>BoxBox 2027 · Research desk</title>" not in target.read_text(encoding="utf8"):
        raise FileExistsError("Unrelated START-HERE.html already exists")
    target.write_text(page,encoding="utf8")
    print(target)


if __name__=="__main__":
    main()

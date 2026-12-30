import sys, csv, json, subprocess, webbrowser, hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[2] / "data"
SOURCE = DATA / "Graph_data_neo4j"

def rows(name):
    with (SOURCE / f"neo4j_{name}.csv").open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)

def build():
    nodes = [[r[k] for k in ("exchange_ticker","company_name_raw","gics_sector","country")]
             for r in rows("nodes")]
    ids = {n[0]: i for i,n in enumerate(nodes)}
    edges = [[ids[r["source_id"]],ids[r["target_id"]],r["relation_type"],r["relation_minor"]]
             for r in rows("edges")]
    assert len(ids) == len(nodes)
    coords = DATA / "market_layout.json"
    payload = json.dumps([nodes,edges],separators=(',',':'))
    key = hashlib.sha256(payload.encode()+(HERE/"layout.mjs").read_bytes()).hexdigest()
    cached = json.loads(coords.read_text()) if coords.exists() else {}
    if cached.get("key") != key or "--refresh" in sys.argv:
        print("Calculating D3 forces...", flush=True)
        out = subprocess.run(["node", "layout.mjs"], cwd=HERE, input=payload, text=True,
                             stdout=subprocess.PIPE, check=True)
        cached = dict(key=key, xy=json.loads(out.stdout))
        coords.write_text(json.dumps(cached))
    for n,point in zip(nodes,cached["xy"],strict=True):
        n.extend(point)
    data = json.dumps([nodes,edges],separators=(',',':')).replace('<',r'\u003c')
    page = (HERE/"map.html").read_text(encoding="utf8")
    page = page.replace("/*D3FORCE*/",(HERE/"vendor"/"d3-force.js").read_text(encoding="utf8"))
    page = page.replace("/*GRAPH*/null",data)
    target = DATA / "MarketRipple.html"
    target.write_text(page,encoding="utf8")
    print(len(nodes),len(edges),target)
    if "--build" not in sys.argv:
        webbrowser.open(target.as_uri())

if __name__ == "__main__":
    build()

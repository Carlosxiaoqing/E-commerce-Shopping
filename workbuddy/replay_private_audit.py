"""Replay an existing private audit cache; no merchant or API requests.

The input is intentionally not distributed. It uses the December 16 four-platform audit
shape with cases[...], evidence[...] and timestamp. Keep actual quote rows out of Git.
"""
from itertools import permutations
from pathlib import Path
from datetime import datetime
import json,sys,subprocess

base=Path(__file__).resolve().parent
CALC=base/"skills/purchase-reorder-calculator/scripts/calculate.py"
if len(sys.argv)!=2:
    raise SystemExit("Usage: python3 replay_private_audit.py /path/to/private/audited.json")
doc=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
items=doc["cases"]
evidence=doc["evidence"]
assert len(items)==10
assert len(evidence)==42
ts=datetime.fromisoformat(doc["timestamp"]).isoformat()+"+08:00"
keys=("price","positive","dispatch")
orders=[(key,) for key in keys]+list(permutations(keys,2))
runs=0
for i in items:
    quotes=[]
    for offer in evidence:
        if offer["id"]!=i["id"] or offer["platform"]!="京东":continue
        # Preserve the verified listing ID, not a guessed product ID. A known
        # display price is deliberately kept distinct from a verified current unit price.
        good=offer["grade"]=="标题规格匹配"
        quotes.append(dict(platform="京东",seller="候选 "+offer["ref"],source=offer["url"],
          captured_at=ts,region=None,quoted_spec=i["spec"] if good else None,pack=None,
          quantity=None,min_quantity=None,match="verified" if good else "candidate",
          unit=(int(round(offer["price"]*100)) if offer["price"] is not None else None),
          freight=None,discount=None,price_basis="display_price",in_stock=None,
          positive_count=None,rating_bp=None,review_total=None,review_scope="unknown",
          dispatch_hours=None,dispatch_basis="unknown"))
    for mode in orders:
        req=dict(op="compare",product=i["name"],spec=i["spec"],pack="1销售单位",
                 region="北京市朝阳区",quantity=1,priorities=list(mode),checked_at=ts,quotes=quotes)
        res=subprocess.run([sys.executable,str(CALC)],input=json.dumps(req,ensure_ascii=False),
           text=True,capture_output=True,check=True,timeout=5)
        r=json.loads(res.stdout)
        assert r["conclusion"]=="insufficient_comparable_candidates" and not r["eligible"]
        assert [q["source"] for q in r["held"]]==[q["source"] for q in quotes]
        assert all(q["total"] is None for q in r["held"])
        assert all("收货地区未知" in q["reasons"] and "起订量未知" in q["reasons"] for q in r["held"])
        if mode[0]=="price":
            assert all("仅挂牌或会员/优惠资格未核验" in q["reasons"] for q in r["held"])
        runs+=1
print("{} real cases, {} archived source/attempt records, {} modes, {} CLI runs, 0 false rankings".format(len(items),len(evidence),len(orders),runs))


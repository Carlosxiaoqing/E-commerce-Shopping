"""Build exactly the published WorkBuddy ZIP from checked-in components."""
from pathlib import Path
import hashlib
import zipfile
p=Path(__file__).resolve().parent
files=(".codebuddy-plugin/plugin.json","README.md","avatars/expert.png",
       "agents/purchase-reorder.md","skills/purchase-reorder-calculator/SKILL.md",
       "skills/purchase-reorder-calculator/scripts/calculate.py",
       "skills/purchase-reorder-calculator/scripts/market_1688.py")
out=p/"purchase-reorder-workbuddy-0.4.0.zip"
with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=9) as dest:
    for name in sorted(files):
        member=zipfile.ZipInfo(name,(2026,12,16,0,0,0))
        member.compress_type=zipfile.ZIP_DEFLATED
        member.external_attr=0o100644 << 16
        dest.writestr(member,(p/name).read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
digest=hashlib.sha256(out.read_bytes()).hexdigest()
archives=sorted(p.glob("purchase-reorder-workbuddy-*.zip"))
(p/"SHA256SUMS").write_text("".join(hashlib.sha256(z.read_bytes()).hexdigest()+"  "+z.name+"\n" for z in archives),encoding="utf-8")
print(digest+"  "+out.name)


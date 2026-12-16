"""Produce the standalone photo-first Expert ZIP, not the 0.4 purchase bundle."""
from pathlib import Path
import hashlib
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
p=Path(__file__).resolve().parent
src=p/"photo-finder"
out=p/"1688-photo-finder-workbuddy-0.5.0.zip"
paths=(".codebuddy-plugin/plugin.json","README.md","agents/1688-photo-finder.md","avatars/expert.png",
       "skills/1688-photo-finder/SKILL.md","skills/1688-photo-finder/scripts/market_1688.py",
       "skills/1688-photo-finder/scripts/photo_entry.py","skills/1688-photo-finder/scripts/windows_local.py",
       "启用1688-Windows.cmd","启用1688.command")
with ZipFile(out,"w") as z:
    for name in sorted(paths):
        member=ZipInfo(name,(2026,12,16,0,0,0))
        member.create_system=3
        member.external_attr=(0o100755 if name.endswith(".command") else 0o100644)<<16
        z.writestr(member,(src/name).read_bytes(),compress_type=ZIP_DEFLATED,compresslevel=9)
digest=hashlib.sha256(out.read_bytes()).hexdigest()
(p/"1688-PHOTO-SHA256SUMS").write_text(f"{digest}  {out.name}\n",encoding="utf-8")
print(digest, out.name, out.stat().st_size)

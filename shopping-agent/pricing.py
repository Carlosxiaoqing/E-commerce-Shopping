"""All amounts are integer fen for the entire order."""
import re
from datetime import datetime, timezone, timedelta
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Money = Annotated[int, Field(strict=True, ge=0, le=10**11)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Count = Annotated[int, Field(strict=True, gt=0, le=1000000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


def product(url):
    u = urlsplit(url)
    if u.scheme != "https":
        raise ValueError("需要 HTTPS 商品链接")
    if u.netloc == "detail.1688.com" and re.fullmatch(r"/offer/[0-9]+\.html", u.path):
        return "1688", "https://detail.1688.com" + u.path
    if u.netloc in ("item.taobao.com", "detail.tmall.com") and u.path == "/item.htm":
        ids = parse_qs(u.query).get("id", [])
        if len(ids) == 1 and re.fullmatch("[0-9]+", ids[0]):
            name = "淘宝" if u.netloc.startswith("item") else "天猫"
            return name, f"https://{u.netloc}/item.htm?id={ids[0]}"
    raise ValueError("仅接受淘宝、天猫或 1688 商品详情链接")


class Target(Input):
    spec: Label
    quantity: Count
    district: Label


class Quote(Target):
    url: Annotated[str, Field(max_length=2048)]
    shop: Label
    match: Literal["精确同款", "同源", "疑似同源", "待确认"]
    evidence: Label
    goods: Money
    freight: Money | None = None
    fees: Money = 0
    discount: Money = 0
    checkout: Money | None = None
    source: Literal["结算页", "客服", "商品页"]
    checked_at: datetime

    @model_validator(mode="after")
    def validate_quote(self):
        product(self.url)
        if self.checked_at.tzinfo is None:
            raise ValueError("核价时间需要时区")
        return self


def safe(s):
    return re.sub(r"[|<>\[\]()\r\n\\!`*_]", " ", s)


def yuan(n):
    return "待查" if n is None else f"¥{n//100}.{n%100:02d}"


def report(target, quotes):
    groups = {}
    now = datetime.now(timezone.utc)
    for q in quotes:
        site, url = product(q.url)
        total = None if q.freight is None else q.goods + q.freight + q.fees - q.discount
        if any(getattr(q, k) != v for k, v in target.model_dump().items()):
            reason = "规格、数量或地区不符"
        elif q.match == "待确认":
            reason = "同款待确认"
        elif total is None:
            reason = "运费未知"
        elif total < 0 or (q.checkout is not None and q.checkout != total):
            reason = "金额不一致"
        elif q.source != "结算页" or q.checkout is None:
            reason = "待核实结算价"
        elif not timedelta() <= now - q.checked_at <= timedelta(minutes=30):
            reason = "需重新核价"
        else:
            reason = ""
        group = "待核实或排除" if reason else q.match
        cells = [site, safe(q.shop), safe(q.spec), str(q.quantity), safe(q.district),
                 *map(yuan, [q.goods, q.freight, q.fees, q.discount]),
                 "—" if reason else yuan(total), reason or "按提供的结算记录核算",
                 safe(q.evidence), q.source, q.checked_at.isoformat(), f"[购买]({url})"]
        groups.setdefault(group, []).append((total if not reason else 0, site, cells))
    lines = [f"### 本次样本 · {safe(target.spec)} × {target.quantity} · {safe(target.district)}"]
    for group in ("精确同款", "同源", "疑似同源", "待核实或排除"):
        rows = sorted(groups.get(group, []))
        if not rows:
            continue
        lines.append(f"\n#### {group}")
        if group != "待核实或排除":
            minima = {}
            for total, site, _ in rows:
                minima.setdefault(site, yuan(total))
            lines.append("各平台最低 " + "，".join(f"{s} {p}" for s, p in minima.items()) + "\n")
        lines += ["平台|店铺|规格|件数|地区|商品额|运费|附加费|优惠|实付|状态|依据|来源|核验时间|链接",
                  "|".join(["---"] * 15)]
        lines.extend("|".join(cells) for _, _, cells in rows)
    if not groups.get("精确同款"):
        lines.append("\n暂无可排名的精确同款结算记录。")
    return "\n".join(lines)


def promotion(amount: Money, threshold: Count, reduction: Money, extra: Money | None = None,
              freight_before: Money = 0, freight_after: Money = 0) -> dict:
    """试算一次满减。单位分，amount 为符合活动的未减金额，extra 为凑单额，默认刚好补足。"""
    if reduction > threshold:
        raise ValueError("减免不能超过门槛")
    gap = max(threshold - amount, 0)
    extra = gap if extra is None else extra
    before = amount + freight_before - (reduction if not gap else 0)
    eligible = amount + extra >= threshold
    after = amount + extra + freight_after - (reduction if eligible else 0)
    return dict(gap=gap, extra=extra, qualifies=eligible, before=before, after=after,
                saving=before-after, assumption="仅试算单次满减，需确认商品资格、运费及叠加规则")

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


class Selection(Target):
    url: Annotated[str, Field(max_length=2048)]
    shop: Label
    match: Literal["精确同款", "同源", "疑似同源", "待确认"]
    evidence: Label
    listing_price: Money | None = Field(default=None, description="搜索展示价，仅参考，分")

    @model_validator(mode="after")
    def validate_link(self):
        product(self.url)
        return self


class Quote(Selection):
    """手工核价记录。结算页字段必须全部来自同一次确认订单。"""
    goods: Money
    freight: Money | None = None
    fees: Money = 0
    discount: Money = 0
    checkout: Money | None = None
    source: Literal["结算页", "客服", "商品页"]
    checked_at: datetime

    @model_validator(mode="after")
    def validate_quote(self):
        if self.checked_at.tzinfo is None:
            raise ValueError("核价时间需要时区")
        return self


class CheckoutPage(Input):
    """checkout_reader 的返回值，金额均为整单分。"""
    platform: Literal["淘宝天猫", "1688"]
    item_id: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")] | None
    payable: Money
    total: Money | None
    goods: Money | None
    freight: Money | None
    discount: Money | None
    checked_at: datetime


class PageQuote(Selection):
    page: CheckoutPage
    selection_confirmed: bool = Field(strict=True, description="确认同一商家商品、单一SKU、件数和地区，不能用期望值代填")
    fees: Money = Field(default=0, description="确认订单中已选且计入总额的其他费用，分")


def checkout_issue(q, site, url):
    page = q.page
    if page.platform != ("1688" if site == "1688" else "淘宝天猫"):
        return "平台不符"
    expected = re.search(r"[0-9]+(?=\.html$|$)", url).group()
    if page.item_id is not None and page.item_id != expected:
        return "商品编号不符"
    if not q.selection_confirmed:
        return "未确认单一商品和选项"
    if page.total is not None and page.payable != page.total:
        return "合计与应付金额冲突"
    if page.freight is None and page.total is None:
        return "缺少运费及合计复核"
    if page.goods is not None and page.freight is not None:
        subtotal = page.goods + page.freight + q.fees
        if page.discount is not None and subtotal - page.discount != page.payable:
            return "结算明细与应付金额冲突"
        if page.discount is None and subtotal != page.payable and page.total is None:
            return "缺少优惠或附加费复核"
    return ""


def safe(s):
    return re.sub(r"[|<>\[\]()\r\n\\!`*_]", " ", s)


def yuan(n):
    return "待查" if n is None else f"¥{n//100}.{n%100:02d}"


def report(target, quotes, *, ranked=None):
    groups = {}
    now = datetime.now(timezone.utc)
    # A later checkout supersedes an earlier one, even when a coupon expired.
    latest = {}
    for q in quotes:
        if isinstance(q, PageQuote):
            stamp = q.page.checked_at
        elif q.source == "结算页":
            stamp = q.checked_at
        else:
            continue
        if stamp.tzinfo and stamp <= now:
            key = (product(q.url)[1], q.spec, q.quantity, q.district, q.match)
            latest[key] = max(stamp, latest.get(key, stamp))

    for q in quotes:
        site, url = product(q.url)
        if isinstance(q, PageQuote):
            page = q.page
            source = "确认订单页"
            payable = page.payable
            goods, freight, discount = page.goods, page.freight, page.discount
            checked_at = page.checked_at
            reason = checkout_issue(q, site, url)
        else:
            source = q.source
            payable = q.checkout
            goods, freight, discount = q.goods, q.freight, q.discount
            checked_at = q.checked_at
            reason = ""
            if source != "结算页" or payable is None:
                reason = "待核实结算价"
            elif freight is None:
                reason = "运费未知"
            elif goods + freight + q.fees - discount != payable:
                reason = "金额不一致"

        if any(getattr(q, k) != v for k, v in target.model_dump().items()):
            reason = "规格、数量或地区不符"
        elif q.match == "待确认":
            reason = "同款待确认"
        elif checked_at.tzinfo is None or not timedelta() <= now - checked_at <= timedelta(minutes=30):
            reason = "需重新核价"
        elif not reason and latest[(url, q.spec, q.quantity, q.district, q.match)] > checked_at:
            reason = "已有更新的结算记录"

        group = "待核实或排除" if reason else q.match
        cells = [site, safe(q.shop), safe(q.spec), str(q.quantity), safe(q.district),
                 yuan(q.listing_price) if q.listing_price is not None else "—",
                 *map(yuan, [goods, freight, q.fees, discount]),
                 "—" if reason else "**" + yuan(payable) + "**", reason or "按结算应付额排名",
                 safe(q.evidence), source, checked_at.isoformat(), f"[购买]({url})"]
        groups.setdefault(group, []).append((payable if not reason else 0, site, cells, q))
    lines = [f"### 本次样本 · {safe(target.spec)} × {target.quantity} · {safe(target.district)}"]
    for group in ("精确同款", "同源", "疑似同源", "待核实或排除"):
        rows = sorted(groups.get(group, []), key=lambda row: row[0])
        if not rows:
            continue
        lines.append(f"\n#### {group}")
        if group != "待核实或排除":
            if len(rows) > 1:
                winners = "、".join(row[2][1] for row in rows if row[0] == rows[0][0])
                lines.append(f"本组最低应付 **{yuan(rows[0][0])}**（{winners}）")
            else:
                lines.append("仅一条结算记录，暂无第二条可比较。")
            minima = {}
            for total, site, _, _ in rows:
                minima.setdefault(site, yuan(total))
            lines.append("各平台最低 " + "，".join(f"{s} {p}" for s, p in minima.items()) + "\n")
        lines += ["编号|平台|店铺|规格|件数|地区|展示价|商品额|运费|附加费|优惠|结算应付|状态|依据|来源|核验时间|链接",
                  "|".join(["---"] * 17)]
        for _, _, cells, quote in rows:
            number = "—"
            if ranked is not None and group != "待核实或排除":
                ranked.append(quote)
                number = str(len(ranked))
            lines.append("|".join([number, *cells]))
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

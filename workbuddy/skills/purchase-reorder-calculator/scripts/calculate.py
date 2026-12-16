"""WorkBuddy restock and auditable comparison. No network, checkout or file writes."""
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit, parse_qs, urlencode
import calendar
import json
import re
import sys
import unicodedata

PLATFORMS = ("淘宝", "京东", "拼多多", "1688")
URLS = {
    "淘宝": (("item.taobao.com", "detail.tmall.com"), r"/item\.htm", "id"),
    "京东": (("item.jd.com",), r"/(?:[0-9]+|product/[A-Za-z0-9_-]{8,100})\.html", None),
    "拼多多": (("mobile.yangkeduo.com",), r"/goods\.html", "goods_id"),
    "1688": (("detail.1688.com",), r"/offer/[0-9]+\.html", None),
}
METRICS = ("price", "positive", "dispatch")
LABELS = {"price": "到手价", "positive": "同规格好评数", "dispatch": "承诺发货小时"}
CST = timezone(timedelta(hours=8))
QUOTE_FIELDS = (
    "platform seller source captured_at region quoted_spec pack quantity min_quantity match "
    "unit freight discount price_basis in_stock positive_count rating_bp review_total "
    "review_scope dispatch_hours dispatch_basis"
)

def as_day(s):
    if not isinstance(s, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        raise ValueError("日期必须是 YYYY-MM-DD")
    d = date.fromisoformat(s)
    if not 1900 <= d.year <= 2198:
        raise ValueError("日期年份支持 1900–2198")
    return d

def as_time(s):
    if not isinstance(s, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})", s
    ):
        raise ValueError("时间需精确到秒并带时区")
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if not 1900 <= d.year <= 2198:
        raise ValueError("日期年份支持 1900–2198")
    return d

def integer(v, lo, hi):
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError("数值缺失、类型错误或超界")
    return v

def text(v, maxlen, name="文本"):
    if type(v) is not str or not 1 <= len(v) <= maxlen or any(
        ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in v
    ):
        raise ValueError(name + "缺失、过长或不是单行")
    if re.search(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])|(?i:token|cookie|password)\s*[:=]|[0-9]{18}", v):
        raise ValueError("不要输入凭证、电话或订单号")
    return v

def norm(v):
    return " ".join(unicodedata.normalize("NFKC", v).split()).casefold()

def fields(row, names):
    if type(row) is not dict or set(row) - set(names.split()):
        raise ValueError("不允许未声明的字段")

def choice(value, allowed):
    if value is not None and (type(value) is not str or value not in allowed):
        raise ValueError("口径代码不支持")
    return value

def safe_source(v, p):
    if type(v) is not str:
        raise ValueError("未提供候选来源")
    if re.fullmatch(r"(?:截图|候选|报价)-[1-9][0-9]{0,2}", v):
        return v
    if len(v) > 2000 or re.search(r"[\x00-\x20\x7f]", v):
        raise ValueError("来源 URL 无效")
    u = urlsplit(v)
    hosts, pattern, param = URLS[p]
    if u.scheme != "https" or u.netloc not in hosts or not re.fullmatch(pattern, u.path):
        raise ValueError("需要对应平台的 HTTPS 商品详情长链接或截图编号")
    q = ""
    if param:
        ids = parse_qs(u.query).get(param, [])
        if len(ids) != 1 or not re.fullmatch("[0-9]{1,20}", ids[0]):
            raise ValueError("缺少唯一商品 ID")
        q = "?" + urlencode({param: ids[0]})
    return "https://" + u.netloc + u.path + q

def schedule(doc):
    fields(doc, "op last_purchase today months lead_days")
    today = as_day(doc.get("today"))
    months = integer(doc.get("months"), 1, 24)
    lead = integer(doc.get("lead_days"), 0, 45)
    if doc.get("last_purchase") is None:
        return {"status": "missing_last_purchase", "due": None, "notify_on": None}
    origin = as_day(doc["last_purchase"])
    if origin > today:
        raise ValueError("购买日不能在未来")
    offset = origin.year * 12 + origin.month - 1 + months
    y, m = offset // 12, offset % 12 + 1
    due = date(y, m, min(origin.day, calendar.monthrange(y, m)[1]))
    planned = due - timedelta(days=lead)
    return {"status": "overdue" if due < today else "ready" if planned <= today else "planned",
            "due": due.isoformat(), "notify_on": max(planned, today).isoformat(),
            "planned_notify_on": planned.isoformat(), "action": "preview_only"}

def compare(doc):
    fields(doc, "op product spec pack region quantity priorities checked_at quotes")
    product, spec, pack, region = (text(doc.get(k), 90, k) for k in ("product", "spec", "pack", "region"))
    qty = integer(doc.get("quantity"), 1, 9999)
    priorities = doc.get("priorities")
    if (type(priorities) is not list or not 1 <= len(priorities) <= 2 or
        any(type(k) is not str or k not in METRICS for k in priorities) or
        len(priorities) != len(set(priorities))):
        raise ValueError("请选择一项，或明确顺序的两项：price、positive、dispatch")
    checked_at = as_time(doc.get("checked_at"))
    rows = doc.get("quotes")
    if type(rows) is not list or not 1 <= len(rows) <= 30:
        raise ValueError("需要 1–30 条明确的候选报价")
    eligible, held, seen = [], [], set()
    for index, row in enumerate(rows):
        try:
            r, key = normalize(row, spec, pack, region, qty, checked_at, priorities)
        except (TypeError, ValueError, OverflowError):
            # Invalid evidence does not silently get repaired or block valid independent sellers.
            held.append({"submission_index": index+1, "reasons": ["候选字段格式或来源无效"]})
            continue
        if any(k in seen for k in key):
            raise ValueError("重复平台来源或同店报价，请对照保留该来源的最新一条")
        seen.update(key)
        r["submission_index"] = index+1
        (held if r["reasons"] else eligible).append(r)
    def score(r,k):
        if k == "price":
            return r["total"]
        if k == "positive":
            return -r["positive_count"]
        return r["dispatch_hours"]
    eligible.sort(key=lambda r:score(r,priorities[0]))
    ties = []
    start = 0
    while start<len(eligible):
        end=start+1
        while end<len(eligible) and score(eligible[end],priorities[0])==score(eligible[start],priorities[0]):
            end+=1
        group=eligible[start:end]
        if len(group)>1 and len(priorities)==2:
            if any(row["secondary_evidence_missing"] for row in group):
                # Don't place a well-documented but pricier product above a cheaper one,
                # or infer the order inside an equal-primary group with incomplete evidence.
                for r in group:
                    r["tie_pending_evidence"]=True
                    r["rank"]=start+1
                ties.append({"rank":start+1,"submission_indices":[r["submission_index"] for r in group]})
            else:
                group.sort(key=lambda r:score(r,priorities[1]))
                for i,r in enumerate(group):
                    r["rank"]=group[i-1]["rank"] if i and score(r,priorities[1])==score(group[i-1],priorities[1]) else start+i+1
            eligible[start:end]=group
        else:
            for r in group:r["rank"]=start+1
        start=end
    return {
        "product":product, "spec":spec, "pack":pack, "region":region, "quantity":qty, "currency":"CNY",
        "priorities":priority_descriptions(priorities), "checked_at":checked_at.isoformat(),
        "eligible":eligible,"held":held,"scope":"provided_candidates_only","unresolved_secondary_groups":ties,
        "conclusion":("insufficient_comparable_candidates" if len(eligible)<2 else
                      "tie_pending_evidence" if ties and ties[0]["rank"]==1 else "comparable_candidates"),
        "action":"preview_only"
    }

def priority_descriptions(items):
    return [{"metric":k,"label":LABELS[k],"order":"desc" if k=="positive" else "asc"} for k in items]

def normalize(row, spec, pack, region, qty, checked_at, priorities):
    fields(row, QUOTE_FIELDS)
    p = row.get("platform")
    if type(p) is not str or p not in PLATFORMS:
        raise ValueError("未知平台")
    store = text(row.get("seller"), 70, "店铺")
    out = {"platform":p,"seller":store}
    common = []
    source = row.get("source")
    if source is None:
        common.append("来源缺失")
        out["source"] = None
    else:
        out["source"] = safe_source(source,p)
    # The same URLs can't represent multiple sellers; labels are per candidate.
    key = [(p,"seller",norm(store))]
    if out["source"] and out["source"].startswith("https://"):
        key.append((p,"url",out["source"]))
    captured_at = row.get("captured_at")
    if captured_at is None:
        common.append("核验时间缺失")
        out["captured_at"] = None
    else:
        tm = as_time(captured_at)
        out["captured_at"] = tm.isoformat()
        if tm > checked_at:
            common.append("证据时间晚于本次核验")
        elif tm.astimezone(CST).date() != checked_at.astimezone(CST).date():
            common.append("不是北京时间当日报价证据")
    match = choice(row.get("match"), ("verified", "candidate"))
    if match != "verified":
        common.append("同款待核")
    for k,want,reason in (("quoted_spec",spec,"规格"),("pack",pack,"包装/销售单位"),("region",region,"收货地区")):
        value = row.get(k)
        out[k] = None if value is None else text(value,90,reason)
        if value is None:
            common.append(reason+"未知")
        elif norm(value)!=norm(want):
            common.append(reason+"不一致")
    for keyname,lo,hi in (("quantity",1,9999),("min_quantity",1,9999),
                          ("unit",1,999999999),("freight",0,999999999),("discount",0,999999999),
                          ("positive_count",0,999999999),("review_total",0,999999999),
                          ("rating_bp",0,10000),("dispatch_hours",0,8760)):
        v = row.get(keyname)
        out[keyname] = None if v is None else integer(v,lo,hi)
    if out["quantity"]!=qty:
        common.append("报价件数未知" if out["quantity"] is None else "报价件数不符")
    if out["min_quantity"] is None:
        common.append("起订量未知")
    elif out["min_quantity"]>qty:
        common.append("不足起订量")
    v = row.get("in_stock")
    if v is not None and type(v) is not bool:
        raise ValueError("库存应为真假或 null")
    out["in_stock"] = v
    if v is False:
        common.append("明确无货")
    price_reasons,positive_reasons,dispatch_reasons = [],[],[]
    out["price_basis"] = choice(row.get("price_basis"),("standard","eligible_member","unconfirmed","display_price"))
    if out["price_basis"] not in ("standard","eligible_member"):
        price_reasons.append("仅挂牌或会员/优惠资格未核验")
    if v is None:
        price_reasons.append("可售库存未知")
    for k,msg in (("unit","现价未知"),("freight","运费未知"),("discount","适用优惠未知")):
        if out[k] is None: price_reasons.append(msg)
    out["total"] = None
    if not common and not price_reasons:
        total = out["unit"]*qty+out["freight"]-out["discount"]
        if total <= 0:
            price_reasons.append("优惠超额或价格异常")
        else:
            out["total"]=total
    out["review_scope"] = choice(row.get("review_scope"),("exact_sku","mixed_variants","shop","unknown"))
    if out["review_scope"] != "exact_sku":
        positive_reasons.append("好评统计未确认仅属同规格")
    if out["positive_count"] is None:
        positive_reasons.append("好评数未知；不使用好评率、总评替代")
    if (out["positive_count"] is not None and out["review_total"] is not None and
        out["positive_count"] > out["review_total"] and out["review_scope"] == "exact_sku"):
        positive_reasons.append("好评数大于同口径总评")
    out["dispatch_basis"] = choice(row.get("dispatch_basis"),("seller_dispatch_max","delivery_eta","review_estimate","unknown"))
    if out["dispatch_basis"] != "seller_dispatch_max":
        dispatch_reasons.append("发货承诺未证实；不使用送达预计或评论")
    if out["dispatch_hours"] is None:
        dispatch_reasons.append("发货小时未知")
    if v is None:
        dispatch_reasons.append("可售库存未知")
    by_metric={"price":price_reasons,"positive":positive_reasons,"dispatch":dispatch_reasons}
    out["reasons"] = common+by_metric[priorities[0]]
    out["secondary_evidence_missing"] = by_metric[priorities[1]] if len(priorities)==2 else []
    return out,key

def main():
    try:
        raw = sys.stdin.buffer.read(256001)
        if len(raw) > 256000:
            raise ValueError("输入超过允许大小")
        doc = json.loads(raw)
        if type(doc) is not dict:
            raise ValueError("需要 JSON 对象")
        op = doc.get("op")
        fn = schedule if op == "schedule" else compare if op == "compare" else None
        if fn is None:
            raise ValueError("只支持 schedule 或 compare 操作")
        print(json.dumps(fn(doc),ensure_ascii=False))
    except (TypeError, ValueError, UnicodeError, OverflowError, RecursionError) as e:
        error = str(e) if not isinstance(e,(json.JSONDecodeError,UnicodeError,RecursionError)) else "JSON 格式不合规"
        print(json.dumps({"error":error},ensure_ascii=False))
        raise SystemExit(2)

if __name__ == "__main__":
    main()


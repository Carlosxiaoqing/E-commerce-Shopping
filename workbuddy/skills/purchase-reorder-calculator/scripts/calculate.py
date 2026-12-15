"""Only arithmetic. No network, payment, scheduler or filesystem writes."""
import calendar
from datetime import date, timedelta
import json
import re
import sys
from urllib.parse import urlsplit, parse_qs, urlencode

PLATFORMS = {"淘宝", "京东", "拼多多", "1688"}
PAIR = {"price-rating": ("total", "rating_bp"), "price-dispatch": ("total", "dispatch_hours"), "rating-dispatch": ("rating_bp", "dispatch_hours")}
URLS = {
    "淘宝": ("item.taobao.com", r"/item\.htm", "id"),
    "京东": ("item.jd.com", r"/[0-9]+\.html", None),
    "拼多多": ("mobile.yangkeduo.com", r"/goods\.html", "goods_id"),
    "1688": ("detail.1688.com", r"/offer/[0-9]+\.html", None),
}

def as_day(s):
    if not isinstance(s, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        raise ValueError("日期必须是 YYYY-MM-DD")
    d = date.fromisoformat(s)
    if not 1900 <= d.year <= 2198:
        raise ValueError("日期年份支持 1900–2198")
    return d

def integer(v, lo, hi):
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError("数值缺失、类型错误或超界")
    return v

def text(v, maxlen):
    if type(v) is not str or not 1 <= len(v) <= maxlen or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in v):
        raise ValueError("文本缺失、过长或不是单行")
    if re.search(r"1[3-9][0-9]{9}|(?i:token|cookie|password)\s*[:=]|[0-9]{18}", v):
        raise ValueError("不要输入凭证、电话或订单号")
    return v

def fields(row, names):
    if type(row) is not dict or set(row) - set(names.split()):
        raise ValueError("不允许未声明的字段")

def safe_source(v, p):
    if type(v) is not str:
        raise ValueError("未提供候选来源")
    if re.fullmatch(r"(?:截图|候选|报价)-[1-9][0-9]{0,2}", v):
        return v
    if len(v) > 2000 or re.search(r"[\x00-\x20\x7f]", v):
        raise ValueError("来源 URL 无效")
    u = urlsplit(v)
    host, pattern, param = URLS[p]
    if u.scheme != "https" or u.netloc != host or not re.fullmatch(pattern, u.path):
        raise ValueError("需要对应平台的 HTTPS 商品详情长链接或截图编号")
    q = ""
    if param:
        ids = parse_qs(u.query).get(param, [])
        if len(ids) != 1 or not re.fullmatch("[0-9]{1,20}", ids[0]):
            raise ValueError("缺少唯一商品 ID")
        q = "?" + urlencode({param: ids[0]})
    return "https://" + host + u.path + q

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
    fields(doc, "op product spec quantity priorities today quotes")
    product, spec = (text(doc.get(k), 90) for k in ("product", "spec"))
    qty = integer(doc.get("quantity"), 1, 9999)
    pair = doc.get("priorities")
    if type(pair) is not str or pair not in PAIR:
        raise ValueError("请选择一个双维度偏好")
    today = as_day(doc.get("today"))
    rows = doc.get("quotes")
    if type(rows) is not list or not 1 <= len(rows) <= 30:
        raise ValueError("需要 1–30 条明确的候选报价")
    eligible, held, seen = [], [], set()
    for index, row in enumerate(rows):
        fields(row, "platform seller match quantity min_quantity unit freight discount rating_bp dispatch_hours as_of source")
        p = row.get("platform")
        if type(p) is not str or p not in PLATFORMS:
            raise ValueError("未知平台")
        store = text(row.get("seller"), 70)
        identity = (p, store)
        if identity in seen:
            raise ValueError("同一平台店铺重复，仅留该规格的最新报价")
        seen.add(identity)
        output = {"platform": p, "seller": store, "source": safe_source(row.get("source"), p)}
        reasons = []
        if row.get("match") not in ("verified", "candidate"):
            raise ValueError("match 仅接受 verified 或 candidate")
        if row["match"] == "candidate":
            reasons.append("规格未核实")
        if integer(row.get("quantity"), 1, 9999) != qty:
            reasons.append("报价数量不符")
        if row.get("min_quantity") is None:
            reasons.append("起订量未知")
        elif integer(row["min_quantity"], 1, 9999) > qty:
            reasons.append("不足起订量")
        if row.get("as_of") is None:
            reasons.append("报价日期未知")
            output["as_of"] = None
        else:
            as_of = as_day(row["as_of"])
            if as_of > today:
                reasons.append("报价日期晚于今天")
            elif as_of != today:
                reasons.append("不是当天报价")
            output["as_of"] = as_of.isoformat()
        limits = {"unit":(1,999999999), "freight":(0,999999999),
                  "discount":(0,999999999), "rating_bp":(0,10000), "dispatch_hours":(0,8760)}
        for k,(lo,hi) in limits.items():
            v = row.get(k)
            output[k] = None if v is None else integer(v,lo,hi)
        if any(output[k] is None for k in ("unit","freight","discount")):
            output["total"] = None
            reasons.append("单价、运费或本次可用优惠未知")
        elif row["quantity"] == qty:
            output["total"] = output["unit"] * qty + output["freight"] - output["discount"]
            if output["total"] <= 0:
                output["total"] = None
                reasons.append("优惠超额或价格异常")
        else:
            output["total"] = None
        if "rating_bp" in PAIR[pair] and output["rating_bp"] is None:
            reasons.append("好评率未知")
        if "dispatch_hours" in PAIR[pair] and output["dispatch_hours"] is None:
            reasons.append("发货时效未知")
        if reasons:
            output["reasons"] = reasons
            held.append(output)
        else:
            output["_index"] = index
            eligible.append(output)
    def direction(r,k):
        return -r[k] if k == "rating_bp" else r[k]
    for r in eligible:
        r["ranks"] = [1 + sum(direction(other,k)<direction(r,k) for other in eligible) for k in PAIR[pair]]
    eligible.sort(key=lambda p:(sum(p["ranks"]),p["ranks"][0],p["_index"]))
    for r in eligible:
        del r["_index"]
    return {"product":product,"spec":spec,"quantity":qty,"eligible":eligible,
            "held":held,"scope":"provided_candidates_only","action":"preview_only"}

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


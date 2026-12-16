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


# A deterministic boundary between host observations and the comparison engine.
# Do not accept raw image bytes, fetch URLs or infer missing facts.
SOURCE_KINDS=("attachment","user_text","authorized_page","unread_link")
FIELD_NAMES=("seller","quoted_spec","pack","region","quantity","min_quantity","match",
  "listing_price","unit","freight","discount","price_basis","in_stock",
  "positive_count","rating_bp","review_total","review_scope","dispatch_hours","dispatch_basis")
MONEY_FIELDS=("listing_price","unit","freight","discount")
LABEL_MAP={
    "店铺":"seller","商家":"seller","规格":"quoted_spec","包装":"pack","销售单位":"pack",
    "地区":"region","收货地区":"region","报价件数":"quantity","起订量":"min_quantity",
    "同款核验":"match","标价":"listing_price","挂牌价":"listing_price","展示价":"listing_price",
    "已确认单价":"unit","实际单价":"unit","运费":"freight","适用优惠":"discount",
    "价格口径":"price_basis","库存":"in_stock","同规格好评数":"positive_count","好评数":"positive_count",
    "好评率":"rating_bp","总评价数":"review_total","总评":"review_total","好评口径":"review_scope",
    "最迟出库":"dispatch_hours","发货口径":"dispatch_basis",
}
KNOWN_ANSWERS={
 "match":{"已核实":"verified","待核":"candidate"},
 "price_basis":{"普通账号":"standard","已确认适用会员":"eligible_member","会员待核":"unconfirmed","仅挂牌":"display_price"},
 "review_scope":{"同规格":"exact_sku","混合规格":"mixed_variants","店铺":"shop"},
 "dispatch_basis":{"商家最迟发货承诺":"seller_dispatch_max","预计送达":"delivery_eta","买家评论":"review_estimate"},
 "in_stock":{"有货":True,"无货":False}
}
OPTION_FIELDS={
 "match":("verified","candidate"),
 "price_basis":("standard","eligible_member","unconfirmed","display_price"),
 "review_scope":("exact_sku","mixed_variants","shop","unknown"),
 "dispatch_basis":("seller_dispatch_max","delivery_eta","review_estimate","unknown"),
}
SENSITIVE_LABEL=re.compile(r"(?:手机号|手机号吗|联系电话|买家电话|订单号|订单编号|收货地址|详细地址|收货人|(?:\b(?:token|cookie|password|authorization)\b))\s*[:：]",
                           re.I)
SENSITIVE_VALUE=re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])|(?:token|cookie|password|authorization)\s*[:=]|身份证\s*[:：]",re.I)

def quiet_sensitive(v, field=None):
    if type(v) is not str: return False
    if SENSITIVE_LABEL.search(v) or SENSITIVE_VALUE.search(v):
        return True
    # Region is only a municipality/two-level shipping area, never a postal address.
    if field=="region" and re.search(r"[0-9]|号|栋|单元|楼层|详细|邮编",v):
        return True
    return False

def interpret_field(field,v,parsed=False):
    if v is None or (type(v) is str and v.strip().casefold() in ("","未知","待核","待确认","不清楚","null","unknown","—","?","？")):
        return None
    if quiet_sensitive(v,field):
        raise ValueError("隐私字段不作为证据")
    if field in KNOWN_ANSWERS and type(v) is str:
        v=KNOWN_ANSWERS[field].get(v.strip(),v)
    if field in OPTION_FIELDS:
        return choice(v,OPTION_FIELDS[field])
    if field=="in_stock":
        if type(v) is not bool:raise ValueError("库存信息口径不明")
        return v
    if field in ("seller","quoted_spec","pack","region"):
        return text(v,90,field)
    if field in MONEY_FIELDS:
        if parsed:
            if type(v) is not str:raise ValueError("文本金额格式")
            a=v.strip()
            if field=="freight" and a in ("包邮","免运费","免邮"):return 0
            if field=="discount" and a in ("无","无优惠","无可用优惠"):return 0
            m=re.fullmatch(r"(?:¥|￥|CNY\s*)?([0-9]{1,7})(?:\.([0-9]{1,2}))?\s*(?:元)?",a,re.I)
            if not m:raise ValueError("只接受明确金额")
            v=int(m[1])*100+int((m[2] or "").ljust(2,"0"))
        return integer(v,1 if field in ("listing_price","unit") else 0,999999999)
    if field=="rating_bp" and parsed:
        m=re.fullmatch(r"([0-9]{1,3})(?:\.([0-9]{1,2}))?\s*%",v.strip())
        if not m:raise ValueError("好评率文本需要百分号")
        v=int(m[1])*100+int((m[2] or "").ljust(2,"0"))
    elif parsed:
        unit=r"\s*(?:小时|h)?" if field=="dispatch_hours" else r"\s*(?:件|盒|包|个|条|次)?"
        m=re.fullmatch(r"([0-9]{1,9})"+unit,v.strip(),re.I)
        if not m:raise ValueError("只接受明确整数")
        v=int(m[1])
    low=1 if field in ("quantity","min_quantity") else 0
    high={"quantity":9999,"min_quantity":9999,"rating_bp":10000,"dispatch_hours":8760}.get(field,999999999)
    return integer(v,low,high)

def parse_lines(raw):
    if type(raw) is not str or len(raw)>5000:raise ValueError("文本证据过长或不是文字")
    notice=[]
    out=[]
    for line in raw.splitlines():
        line=line.strip()
        if not line: continue
        if quiet_sensitive(line):
            notice.append("含隐私的一行已忽略")
            continue
        # Only an exact field label or a user's explicit report about a listing price.
        m=re.fullmatch(r"([^\s:：]{1,10})\s*[：:]\s*(.*)",line)
        if m and m[1] in LABEL_MAP:
            out.append((LABEL_MAP[m[1]],m[2]))
            continue
        m=re.fullmatch(r"我(?:只|仅)?知道\s*(?:的)?\s*(?:标价|挂牌价|展示价)\s*(?:是|为|[：:])?\s*(.+?)[。]?",line)
        if m:
            out.append(("listing_price",m[1]))
        elif re.match(r"^(?:标价|挂牌价|展示价)\s*[¥￥]?[0-9]",line):
            out.append(("listing_price",re.sub(r"^(?:标价|挂牌价|展示价)\s*","",line)))
        else:
            notice.append("有未识别文字，未自动填充")
    return out,notice

def prepare(doc):
    fields(doc,"op product spec pack region quantity priorities checked_at candidates")
    checked_at=as_time(doc.get("checked_at"))
    cands=doc.get("candidates")
    if type(cands) is not list or not 1<=len(cands)<=30:raise ValueError("需要 1–30 个候选")
    desired={}
    for k in ("product","spec","pack","region"):
        v=doc.get(k)
        if quiet_sensitive(v,k):
            raise ValueError("只填脱敏字段和配送市区")
        desired[k]=None if v is None else text(v,90,k)
    q=doc.get("quantity")
    desired["quantity"]=None if q is None else integer(q,1,9999)
    choices=doc.get("priorities")
    if choices is not None and (
       type(choices) is not list or not 1<=len(choices)<=2 or
       any(type(k) is not str or k not in METRICS for k in choices) or len(set(choices))!=len(choices)):
        raise ValueError("需要一项或明确先后的两项")
    prepared=[]
    quotes=[]
    ref_prices=[]
    for i,c in enumerate(cands,1):
        fields(c,"platform sources")
        platform=c.get("platform")
        if platform is not None and (type(platform) is not str or platform not in PLATFORMS):
            raise ValueError("未知平台")
        refs=c.get("sources",[])
        if type(refs) is not list or len(refs)>8:
            raise ValueError("每个候选最多八个来源")
        tally={k:[] for k in FIELD_NAMES}
        notices=[]
        urls=set()
        timestamps=[]
        seen_src=[]
        for s in refs:
            fields(s,"source kind captured_at fields text")
            kind=choice(s.get("kind"),SOURCE_KINDS)
            if kind is None:
                notices.append("来源类型未标记")
                continue
            src=s.get("source")
            if src is None or platform is None and not re.fullmatch(r"(?:截图|候选|报价)-[1-9][0-9]{0,2}",str(src)):
                notices.append("来源缺失或候选平台未确认")
                continue
            try:
                clean=safe_source(src,platform) if platform else src
            except (TypeError,ValueError):
                notices.append("非官方详情链接或来源编号不合法，未使用")
                continue
            if clean.startswith("https://"):urls.add(clean)
            dt=s.get("captured_at")
            try:
                dt=as_time(dt).isoformat() if dt is not None else None
            except (TypeError,ValueError,OverflowError):
                notices.append("核验时间格式无效，作为未知")
                dt=None
            label={"source":clean,"kind":kind,"captured_at":dt}
            seen_src.append(label)
            if kind=="unread_link":
                notices.append("链接未读取，此来源没有可验证字段")
                continue
            pairs=[]
            f=s.get("fields",{})
            if type(f) is not dict:
                notices.append("结构化字段不是对象，未使用")
                f={}
            if set(f)-set(FIELD_NAMES):
                notices.append("超出证据表的字段未使用")
            pairs.extend((k,v,False) for k,v in f.items() if k in FIELD_NAMES)
            if s.get("text") is not None:
                p,nts=parse_lines(s["text"])
                pairs.extend((k,v,True) for k,v in p)
                notices+=nts
            accepted=0
            for k,v,parsed in pairs:
                try:
                    cv=interpret_field(k,v,parsed)
                except (TypeError,ValueError,OverflowError):
                    notices.append("字段 "+k+" 格式、口径或隐私检查未通过")
                    continue
                if cv is not None:
                    tally[k].append({"value":cv,**label})
                    accepted+=1
            if accepted:
                timestamps.append(as_time(dt) if dt is not None else None)
        resolved={}
        conflict_keys=[]
        for k,vals in tally.items():
            distinct={norm(x["value"]) if type(x["value"]) is str else x["value"] for x in vals}
            if len(distinct)>1:
                conflict_keys.append(k)
                resolved[k]={"state":"conflict","value":None,"observations":vals}
            elif len(distinct)==1:
                resolved[k]={"state":"observed","value":vals[0]["value"],"observations":vals}
            else:
                resolved[k]={"state":"unknown","value":None,"observations":[]}
        n={k:v["value"] for k,v in resolved.items()}
        quote_src=next((z["source"] for z in seen_src if z["kind"]!="unread_link"),None)
        conflict_links=len(urls)>1
        if conflict_links:
            notices.append("同组有多个商品链接，请拆成独立候选；不将这些字段合成一条可排名报价")
        elif resolved["listing_price"]["state"]=="observed":
            ref_prices.append({"candidate":i,"label":"仅挂牌参考价（不是含运实付或最低价）",
                "amount_fen":n["listing_price"],"observations":resolved["listing_price"]["observations"],
                "sku_state":"verified" if (n["match"]=="verified" and n["quoted_spec"] and n["pack"]
                  and desired["spec"] and desired["pack"] and norm(n["quoted_spec"])==norm(desired["spec"])
                  and norm(n["pack"])==norm(desired["pack"])) else "unknown",
                "region":n["region"],"region_matches":(norm(n["region"])==norm(desired["region"])) if n["region"] and desired["region"] else None})
        allowed_base=bool(platform and n["seller"] and quote_src and not conflict_links)
        if not platform: notices.append("平台待确认")
        if not n["seller"]: notices.append("店铺待确认")
        if not timestamps or any(t is None for t in timestamps):
            base_time=None
        elif any(t>checked_at for t in timestamps):
            # Preserve a future capture for the strict engine, rather than hiding it in a minimum.
            base_time=max(timestamps).isoformat()
        else:
            base_time=min(timestamps).isoformat()
        row=None
        if allowed_base:
            row={k:v for k,v in n.items() if k!="listing_price"}
            row.update(platform=platform,seller=n["seller"],source=quote_src,captured_at=base_time)
            quotes.append({"candidate":i,"quote":row})
        prepared.append({"candidate":i,"platform":platform,"fields":resolved,"sources":seen_src,
           "conflicts":conflict_keys,"notices":list(dict.fromkeys(notices)),"comparison_quote":row})
    ranking=None
    need=[k for k,v in desired.items() if v is None]
    if choices is None:need.append("priorities")
    if not need and quotes:
        try:
            ranking=compare({"op":"compare",**desired,"priorities":choices,"checked_at":checked_at.isoformat(),
                            "quotes":[x["quote"] for x in quotes]})
            for row in ranking["eligible"]+ranking["held"]:
                row["candidate"]=quotes[row["submission_index"]-1]["candidate"]
        except (TypeError,ValueError,OverflowError):
            need.append("候选重复或证据输入异常，无法严格比较")
    next_step=None
    if ranking is None or ranking["conclusion"]!="comparable_candidates":
        if any(x["conflicts"] for x in prepared):
            next_step="先核对冲突字段的当前同款证据，不选边。"
        elif need:
            next_step="只确认还缺的比较口径（规格、销售单位、件数、配送市区或首选指标）；不要重复询问已给字段。"
        elif ref_prices or not ranking or (choices and choices[0]=="price"):
            next_step="如要严格比价，发同款同数量、显示配送市区、运费和可用优惠的脱敏页面或截图。"
        elif choices and choices[0]=="positive":
            next_step="如要比好评数，补同一规格明确的好评总数和起订量证据；好评率和总评不能代替。"
        else:
            next_step="如要比发货，补同款同地区的最迟出库承诺、库存和起订量证据；送达时间不算。"
    return {"action":"preview_only","comparison_context":desired,"unknown_context":need,
        "evidence_candidates":prepared,"reference_prices":ref_prices,"reference_scope":"unordered_display_prices_only",
        "strict_comparison":ranking,"suggested_followup":next_step}


def main():
    try:
        raw = sys.stdin.buffer.read(256001)
        if len(raw) > 256000:
            raise ValueError("输入超过允许大小")
        doc = json.loads(raw)
        if type(doc) is not dict:
            raise ValueError("需要 JSON 对象")
        op = doc.get("op")
        fn = schedule if op == "schedule" else compare if op == "compare" else prepare if op == "prepare" else None
        if fn is None:
            raise ValueError("只支持 schedule、prepare 或 compare 操作")
        print(json.dumps(fn(doc),ensure_ascii=False))
    except (TypeError, ValueError, UnicodeError, OverflowError, RecursionError) as e:
        error = str(e) if not isinstance(e,(json.JSONDecodeError,UnicodeError,RecursionError)) else "JSON 格式不合规"
        print(json.dumps({"error":error},ensure_ascii=False))
        raise SystemExit(2)

if __name__ == "__main__":
    main()


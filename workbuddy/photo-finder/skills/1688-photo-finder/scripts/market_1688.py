"""Opt-in read-only 1688 candidate discovery and local landed-price ranking."""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
import socket
import sys
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
import uuid
import warnings

SEARCH_URL = "https://gateway.1688.com/api/alibaba.1688.find.product/1.0.0/github"
DETAIL_URL = "https://ainext.1688.com/1688claw/skill/workflow"
POOL = "4306497"
IMAGE_MAX_BYTES = 5 * 1024 * 1024
MAX_REPLY = 2 * 1024 * 1024
MAX_FEN = 100_000_000
MAX_QTY = 100_000
MAX_QUOTES = 30
FRESH_AGE = timedelta(hours=1)
ERR = {
    "invalid_input": "输入不是支持的格式。",
    "not_enabled": "1688 未启用此项官方只读权限；请按 1688 官方授权范围配置。",
    "authorization_missing": "1688 官方授权凭据尚未通过安全机制配置。",
    "consent_required": "本次调用未取得对应的 1688 只读使用确认。",
    "attachment_unavailable": "无法读取本次获准的商品图，请从当前任务重新附加脱敏图片。",
    "image_invalid": "仅支持不超过 5 MiB 的合规 JPEG / PNG 商品图。",
    "image_support_unavailable": "当前环境未配置本地图片预处理依赖。",
    "authorization_rejected": "1688 拒绝权限或凭据已过期；未改走网页或其他服务。",
    "rate_limited": "1688 限流；没有自动重试，也没有改走网页。",
    "connection_failed": "1688 连接失败；没有自动重试，也没有改走网页。",
    "provider_error": "1688 接口未提供可用的本次响应；没有改走网页。",
    "invalid_reply": "1688 返回结构未知，未推断报价。",
}
ID = re.compile(r"^[0-9]{6,22}$")
SKU = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PLACE = re.compile(r"^[\u4e00-\u9fff]{2,16}$")
PII = re.compile(
    r"1[3-9][0-9]{9}|[0-9]{17}[0-9Xx]|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    r"|手机号|收件人|联系电话|身份证|详细地址|住址|账号凭证|访问令牌|cookie|bearer|api[_ -]?key"
    r"|(?:室|楼|栋|单元|号)[：:\s]*[0-9]+|[0-9]+\s*(?:室|楼|栋|单元)",
    re.IGNORECASE,
)
MARKUP = re.compile(r"[\x00-\x1f\x7f<>\[\]`{}]|https?://", re.IGNORECASE)
SCOPE_URL = {"image_search": SEARCH_URL, "detail_check": DETAIL_URL}

class Stop(Exception):
    """Structured failures safe to include in a conversation (never raw vendor errors)."""


def fail(code):
    raise Stop(code)


def _obj(q):
    return q if isinstance(q, dict) else {}


def _text(value, maxlen=96):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > maxlen or PII.search(value) or MARKUP.search(value):
        return None
    return value


def _digits(value, rule=ID):
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and rule.fullmatch(value) else None


def _int(value, lo=0, hi=MAX_FEN):
    return value if type(value) is int and lo <= value <= hi else None


def _vendor_int(value, lo=0, hi=MAX_FEN):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        value = int(value)
    return _int(value, lo, hi)


def _fen(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        return None
    try:
        text = str(value)
        if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", text):
            return None
        return _int(int(Decimal(text) * 100), 0, MAX_FEN)
    except (ValueError, InvalidOperation, OverflowError):
        return None


def _source_time(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})", value
    ):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _now_iso(now):
    return now.isoformat(timespec="seconds")


def offer_url(offer_id, value=None):
    canonical = f"https://detail.1688.com/offer/{offer_id}.html"
    if value is None:
        return canonical
    if not isinstance(value, str) or len(value) > 500:
        return None
    try:
        p = urlsplit(value)
        return canonical if (
            p.scheme == "https" and p.netloc == "detail.1688.com"
            and p.path == f"/offer/{offer_id}.html"
        ) else None
    except ValueError:
        return None


def _credentials(env):
    raw = env.get("ALI_1688_AK", "")
    if not isinstance(raw, str) or not re.fullmatch(r"[A-Za-z0-9_=-]{33,256}", raw):
        return None
    try:
        decoded = base64.b64decode(
            raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True
        ).decode("ascii")
        if re.fullmatch(r"[A-Za-z0-9_=-]{33,256}", decoded):
            return decoded[32:], decoded[:32]
    except (ValueError, UnicodeError):
        pass
    return raw[32:], raw[:32]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Transport(Protocol):
    def __call__(self, operation: str, payload: dict, identity: tuple[str, str]) -> dict: ...


def signed_request(operation, payload, identity, timestamp=None, nonce=None):
    # The AK signing convention is published by next-1688. No credential
    # acquisition or undocumented fallback, no use of cookies or buyer login.
    if operation not in SCOPE_URL:
        fail("invalid_input")
    url = SCOPE_URL[operation]
    ak_id, secret = identity
    version = "1.7.0"
    if operation == "detail_check":
        version = "1.0.1"  # Used only for the separately documented shopkeeper operation.
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    timestamp = timestamp if timestamp is not None else str(int(datetime.now(timezone.utc).timestamp()))
    nonce = nonce if nonce is not None else uuid.uuid4().hex[:8]
    content_md5 = base64.b64encode(hashlib.md5(body, usedforsecurity=False).digest()).decode()
    headers = {
        "x-csk-ak": ak_id, "x-csk-time": timestamp, "x-csk-nonce": nonce,
        "x-csk-content-md5": content_md5, "x-csk-version": version,
    }
    canonical = "".join(f"{key}:{headers[key]}\n" for key in sorted(headers))
    to_sign = f"POST\n{content_md5}\napplication/json\n{timestamp}\n{canonical}{urlsplit(url).path}"
    headers["x-csk-sign"] = base64.b64encode(
        hmac.new(secret.encode(), to_sign.encode(), hashlib.sha256).digest()
    ).decode()
    headers["Content-Type"] = "application/json"
    headers["Accept"] = "application/json"
    if operation == "image_search":
        headers["x-skill-code"] = "1688-product-find"
        headers["x-skill-version"] = version
        headers["x-request-id"] = uuid.uuid4().hex
    return Request(url, data=body, headers=headers, method="POST")


def direct_transport(operation, payload, identity):
    request = signed_request(operation, payload, identity)
    opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler())
    try:
        with opener.open(request, timeout=12) as response:
            data = response.read(MAX_REPLY + 1)
            if len(data) > MAX_REPLY:
                fail("invalid_reply")
    except HTTPError as exc:
        if exc.code in {401, 403}:
            fail("authorization_rejected")
        if exc.code == 429:
            fail("rate_limited")
        fail("provider_error")
    except (URLError, TimeoutError, socket.timeout, OSError):
        fail("connection_failed")
    try:
        return json.loads(data, parse_float=Decimal)
    except (ValueError, UnicodeError):
        fail("invalid_reply")


def _model(raw):
    if not isinstance(raw, dict):
        fail("invalid_reply")
    if raw.get("success") is False:
        codes = (str(raw.get("msgCode", "")), str(raw.get("code", "")))
        if any(x.startswith("1688_token_") or x in {
            "1688_invalid_token", "1688_invalid_scope", "1688_no_scope_specified",
            "SignatureInvalid", "401", "403",
        } for x in codes):
            fail("authorization_rejected")
        if any(x in {"429", "QosAppFrequencyLimit", "QosApiFrequencyLimit"} for x in codes):
            fail("rate_limited")
        fail("provider_error")
    for key in ("model", "data"):
        if isinstance(raw.get(key), dict):
            return raw[key]
    fail("invalid_reply")


def _image_identifier(value):
    # Only a file name in today's dedicated attachment folder, not arbitrary paths/URLs.
    # No raw name or path is sent to the provider.
    return _text(value, 100) if isinstance(value, str) and re.fullmatch(
        r"[\w .-]{1,96}\.(?:jpe?g|png)", value, re.IGNORECASE
    ) and not value.startswith(".") else None


def _image_bytes(filename, root_value, approved_hash):
    if not root_value:
        fail("attachment_unavailable")
    try:
        root = Path(root_value).resolve(strict=True)
        if not root.is_dir():
            fail("attachment_unavailable")
        path = root / filename
        if path.is_symlink() or not path.is_file():
            fail("attachment_unavailable")
        # Fixed basename and O_NOFOLLOW where supported, no directory traversal.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as handle:
            raw = handle.read(IMAGE_MAX_BYTES + 1)
    except (OSError, RuntimeError):
        fail("attachment_unavailable")
    if not raw or len(raw) > IMAGE_MAX_BYTES:
        fail("image_invalid")
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), approved_hash):
        fail("consent_required")
    try:
        from PIL import Image, ImageOps
    except ImportError:
        fail("image_support_unavailable")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as original:
                if original.format not in {"JPEG", "PNG"} or original.width * original.height > 16_000_000:
                    fail("image_invalid")
                if getattr(original, "n_frames", 1) != 1:
                    fail("image_invalid")
                clean = ImageOps.exif_transpose(original)
                clean.thumbnail((800, 800))
                # Fresh canvas; deliberately preserve no metadata, thumbnail, comments, or filename.
                if clean.mode in {"RGBA", "LA"} or "transparency" in clean.info:
                    rgba = clean.convert("RGBA")
                    out = Image.new("RGB", rgba.size, "white")
                    out.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    rgb = clean.convert("RGB")
                    out = Image.new("RGB", rgb.size, "white")
                    out.paste(rgb)
                stream = BytesIO()
                out.save(stream, format="JPEG", quality=90)
                return stream.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        fail("image_invalid")


def _candidate(item, now):
    q = _obj(item)
    oid = _digits(q.get("itemId"))
    if not oid or q.get("source") not in (None, "", "1688"):
        return None
    # If 1688 gives a non-matching link, reject rather than forwarding it or reusing the row.
    supplied = q.get("detailUrl")
    link = offer_url(oid, supplied or None)
    if not link:
        return None
    score = q.get("score")
    if type(score) not in {int, Decimal} or not Decimal(score).is_finite() or not Decimal(0) <= score <= Decimal(1):
        score = None
    return {
        "platform": "1688", "offer_id": oid, "sku_id": _digits(q.get("skuId"), SKU),
        "title": _text(q.get("title"), 160), "sku_label": _text(q.get("skuTitle")),
        "supplier": _text(q.get("company")), "url": link,
        "price_reference_fen": _fen(q.get("currentPrice")), "currency": "CNY",
        "minimum_quantity": _vendor_int(q.get("quantityBegin"), 1, MAX_QTY),
        "sale_unit": _text(q.get("unit"), 20), "stock_reported": _vendor_int(q.get("storeAmount")),
        "similarity": str(score) if score is not None else None, "seen_at": _now_iso(now),
        "classification": "visual_candidate_only", "shipping_fen": None,
        "payable_fen": None, "in_landed_rank": False,
    }


class Marketplace(Protocol):
    def discover(self, query: dict, now: datetime) -> dict: ...
    def check(self, query: dict, now: datetime) -> dict: ...


class Alibaba1688:
    def __init__(self, env=None, transport: Transport=direct_transport, image_loader=_image_bytes):
        self.env = os.environ if env is None else env
        self.transport = transport
        self.image_loader = image_loader
        self.used_grants = set()

    def _scopes(self):
        return set(self.env.get("ALI_1688_READ_ONLY_SCOPES", "").split(","))

    def status(self):
        scopes = self._scopes()
        return {"platform": "1688", "credential_configured": bool(_credentials(self.env)),
                "approved_scopes": sorted(set(SCOPE_URL) & scopes),
                "live_verified_by_status": False,
                "regional_freight": "no_approved_endpoint_configured"}

    def _gate(self, operation, consent, binding):
        if operation not in self._scopes():
            fail("not_enabled")
        identity = _credentials(self.env)
        if not identity:
            fail("authorization_missing")
        if consent != {"operation": operation, "recipient": "1688", "confirmed": True, "binding": binding}:
            fail("consent_required")
        if _obj(consent).get("confirmed") is not True:
            fail("consent_required")
        grant_value = self.env.get("ALI_1688_APPROVED_REQUEST", "")
        if not isinstance(grant_value, str) or not 0 < len(grant_value) <= 700:
            fail("consent_required")
        try:
            grant = json.loads(grant_value)
        except ValueError:
            fail("consent_required")
        grant = _obj(grant)
        expiry = _source_time(grant.get("expires_at"))
        now = datetime.now(timezone.utc)
        if grant.get("operation") != operation or grant.get("binding") != binding or not expiry or not (
            now < expiry <= now + timedelta(minutes=15)
        ):
            fail("consent_required")
        if grant_value in self.used_grants:
            fail("consent_required")
        return identity, grant, grant_value

    def discover(self, query, now):
        if not isinstance(query, dict) or set(query) - {"attachment", "quantity", "limit", "consent"}:
            fail("invalid_input")
        file = _image_identifier(query.get("attachment"))
        quantity = _int(query.get("quantity", 1), 1, MAX_QTY)
        limit = _int(query.get("limit", 10), 1, 10)
        if not file or not quantity or not limit:
            fail("invalid_input")
        identity, grant, token = self._gate("image_search", query.get("consent"), file)
        sha = grant.get("sha256")
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{64}", sha):
            fail("consent_required")
        data = self.image_loader(file, self.env.get("ALI_1688_ATTACHMENT_ROOT"), sha)
        self.used_grants.add(token)
        payload = {"imgBase64": base64.b64encode(data).decode(), "imageUrl": None, "pageSize": limit,
                   "purchaseAmount": quantity, "scoreLevel": "high", "tags": POOL}
        hits = _model(self.transport("image_search", payload, identity)).get("data")
        if not isinstance(hits, list):
            fail("invalid_reply")
        candidates, seen = [], set()
        for item in hits[:limit]:
            q = _candidate(item, now)
            if not q or (q["offer_id"], q["sku_id"]) in seen:
                continue
            seen.add((q["offer_id"], q["sku_id"]))
            candidates.append(q)
        return {"status": "found" if candidates else "no_candidates", "platform": "1688",
                "scope": {"pool": POOL, "limit": limit, "requested_quantity": quantity},
                "price_basis": "platform_reference_only",
                "candidates": candidates, "lowest_verified": []}

    def check(self, query, now):
        if not isinstance(query, dict) or set(query) - {"offer_id", "sku_id", "consent"}:
            fail("invalid_input")
        oid, sku = _digits(query.get("offer_id")), _digits(query.get("sku_id"), SKU)
        if not oid or not sku:
            fail("invalid_input")
        identity, _, token = self._gate("detail_check", query.get("consent"), f"{oid}/{sku}")
        self.used_grants.add(token)
        # Vendor publicly documents offer detail only; candidate sku is a local reference.
        payload = {"code": "offer_detail", "bizParams": {"item_id": [oid]}}
        reply = _model(self.transport("detail_check", payload, identity)).get("bizData")
        if not isinstance(reply, dict):
            fail("invalid_reply")
        detail = _obj(reply.get(oid))
        # Published contract only promises unstructured all_info. Never treat a text mention
        # of a SKU as authoritative, and do not forward this untrusted raw content.
        return {"status": "detail_record_found" if isinstance(detail.get("all_info"), str)
                and detail["all_info"].strip() else "no_detail",
                "offer_id": oid, "requested_sku_id": sku, "sku_verified": None,
                "region_shipping_verified": None, "payable_fen": None, "seen_at": _now_iso(now),
                "url": offer_url(oid) if detail else None}


def _region(city, district):
    if all(isinstance(v, str) and PLACE.fullmatch(v) and not PII.search(v)
           for v in (city, district)):
        # City/district labels only. No street, recipient, or delivery address.
        if city.endswith(("市", "州", "地区", "盟")) and district.endswith(("区", "县", "市", "旗")):
            return city, district
    return None


def _match(value):
    q = _obj(value)
    # Evidence of originating sku identity is separate from title/visual similarity.
    basis = q.get("basis")
    key = _text(q.get("key"), 60)
    spec = _text(q.get("spec"), 100)
    unit = _text(q.get("unit"), 16)
    pack = _int(q.get("pack_count"), 1, MAX_QTY)
    if basis not in ("gtin", "manufacturer_model", "explicit_same_specs") or not all((key, spec, unit, pack)):
        return None
    if basis == "gtin":
        if not key.isascii() or not key.isdigit() or len(key) not in (8, 12, 13, 14):
            return None
        check = sum((3 if i % 2 else 1) * int(c) for i, c in enumerate(reversed(key)))
        if check % 10:
            return None
    return {"basis": basis, "key": key, "spec": spec, "unit": unit, "pack_count": pack}


def _unit_price(value, quantity):
    q = _obj(value)
    if q.get("kind") == "exact":
        return _int(q.get("fen"))
    if q.get("kind") != "quantity_tiers":
        return None
    ranges = q.get("ranges")
    if not isinstance(ranges, list) or not 0 < len(ranges) <= 12:
        return None
    applicable = []
    previous_max = 0
    for index, row in enumerate(ranges):
        row = _obj(row)
        low = _int(row.get("minimum"), 1, MAX_QTY)
        raw_high = row.get("maximum")
        high = (_int(raw_high, 1, MAX_QTY) if raw_high is not None
                else MAX_QTY if "maximum" in row and index == len(ranges) - 1 else None)
        fen = _int(row.get("unit_fen"))
        if low is None or high is None or fen is None or low <= previous_max or low > high:
            return None
        previous_max = high
        if low <= quantity <= high:
            applicable.append(fen)
    return applicable[0] if len(applicable) == 1 else None


def _freight(value, quantity):
    q = _obj(value)
    mode, fen = q.get("mode"), _int(q.get("fen"))
    if q.get("evidence") != "official_quote_explicit":
        return None
    if mode == "free" and fen == 0:
        return 0
    if mode in ("per_order", "per_unit") and fen is not None:
        return fen if mode == "per_order" else fen * quantity
    return None


def _discount(value):
    q = _obj(value)
    mode, fen = q.get("mode"), _int(q.get("fen"))
    if mode == "none_confirmed" and fen == 0:
        return 0
    if mode == "applicable_confirmed" and fen is not None and fen > 0:
        return fen if q.get("eligibility_confirmed") is True else None
    return None


def _quote(raw, target, current):
    q = _obj(raw)
    oid, sku = _digits(q.get("offer_id")), _digits(q.get("sku_id"), SKU)
    label = _text(q.get("supplier"))
    ref = _int(q.get("reference_unit_fen"))
    source = _obj(q.get("evidence"))
    source_url = offer_url(oid, source.get("url")) if oid and isinstance(source.get("url"), str) else None
    seen, expiry = _source_time(source.get("seen_at")), _source_time(source.get("expires_at"))
    expiry_explicit = source.get("expires_at") is not None
    source_ref = _text(source.get("ref"), 48)
    scope = target["quantity"]
    faults = []
    match = _match(q.get("item"))
    if not oid or not sku:
        faults.append("unverified_listing_or_sku")
    if match != target["item"] or not _text(source.get("identity_ref"), 48):
        faults.append("different_or_unverified_variant")
    # Native provider freight not enabled; only explicitly submitted, redacted official quote
    # evidence enters this route. Candidate, pure product detail, self-reported estimate,
    # copied label and speculative price cannot masquerade as API-verified freight.
    if source.get("kind") != "user_supplied_official_quote" or not source_ref or not source_url:
        faults.append("official_quote_evidence_required")
    if not seen or not (current - FRESH_AGE <= seen <= current) or (expiry_explicit and (
        not expiry or current >= expiry
    )):
        faults.append("stale_or_unknown_time")
    if q.get("currency") != "CNY":
        faults.append("different_or_unknown_currency")
    if _region(q.get("city"), q.get("district")) != target["region"]:
        faults.append("different_or_unknown_region")
    if _int(q.get("quoted_quantity"), 1, MAX_QTY) != scope:
        faults.append("different_or_unknown_quantity")
    moq = _int(q.get("minimum_quantity"), 1, MAX_QTY)
    if moq is None or moq > scope:
        faults.append("minimum_not_met_or_unknown")
    if q.get("sellable") is not True:
        faults.append("not_confirmed_sellable")
    if q.get("shipping_available") is not True:
        faults.append("delivery_not_confirmed")
    price, freight, discount = _unit_price(q.get("price"), scope), _freight(q.get("freight"), scope), _discount(q.get("discount"))
    if price is None:
        faults.append("unit_price_for_quantity_unconfirmed")
    if freight is None:
        faults.append("shipping_unconfirmed")
    if discount is None:
        faults.append("discount_unconfirmed")
    if price is not None and freight is not None and discount is not None and discount > price * scope:
        faults.append("inconsistent_discount")
    return {
        "offer_id": oid, "sku_id": sku, "supplier": label, "url": source_url,
        "reference_unit_fen": ref, "minimum_quantity": moq,
        "evidence_kind": "user_supplied_official_quote" if not faults else None,
        "evidence_ref": source_ref, "identity_evidence_ref": _text(source.get("identity_ref"), 48),
        "seen_at": _now_iso(seen) if seen else None, "expires_at": _now_iso(expiry) if expiry else None,
        "unit_price_fen": price if not faults else None,
        "shipping_fen": freight if not faults else None,
        "discount_fen": discount if not faults else None,
        "payable_fen": price * scope + freight - discount if not faults else None,
        "reasons": faults,
    }


def landed_compare(value, current):
    if not isinstance(value, dict) or set(value) != {"target", "quotes"}:
        fail("invalid_input")
    target = _obj(value["target"])
    item = _match(target.get("item"))
    quantity = _int(target.get("quantity"), 1, MAX_QTY)
    region = _region(target.get("city"), target.get("district"))
    quotes = value["quotes"]
    if not item or not quantity or not region or target.get("currency") != "CNY" or (
        not isinstance(quotes, list) or len(quotes) > MAX_QUOTES
    ):
        fail("invalid_input")
    target = {"item": item, "quantity": quantity, "region": region}
    parsed = [_quote(q, target, current) for q in quotes]
    counts = {}
    for p in parsed:
        if p["offer_id"]:
            counts[p["offer_id"]] = counts.get(p["offer_id"], 0) + 1
    # Never double-count repeat offers or choose a lower duplicate quote from conflicting evidence.
    for p in parsed:
        if counts.get(p["offer_id"], 0) > 1:
            p["reasons"].append("duplicate_offer_requires_consolidation")
            for key in ("unit_price_fen", "shipping_fen", "discount_fen", "payable_fen"):
                p[key] = None
    ranked = sorted((p for p in parsed if not p["reasons"]), key=lambda row: row["payable_fen"])
    last, rank = None, None
    for i, p in enumerate(ranked, 1):
        if p["payable_fen"] != last:
            last, rank = p["payable_fen"], i
        p["rank"] = rank
    return {"platform": "1688", "currency": "CNY", "scope": "comparable_quotes_in_current_sample",
            "target": {"item": item, "quantity": quantity, "city": region[0], "district": region[1]},
            "status": "sample_ranked" if len(ranked) >= 2 else "not_enough_comparable",
            "deduplicated_offers": len(counts), "evaluated_at": _now_iso(current),
            "ranked": ranked, "reference_only_or_excluded": [p for p in parsed if p["reasons"]],
            "lowest_verified": [p["offer_id"] for p in ranked if p["rank"] == 1] if len(ranked) >= 2 else []}


def run(operation, payload, market=None, now=None):
    market = Alibaba1688() if market is None else market
    current = datetime.now(timezone.utc) if now is None else now
    try:
        if operation == "status":
            return market.status()
        if operation == "discover":
            return market.discover(payload, current)
        if operation == "check":
            return market.check(payload, current)
        if operation == "landed":
            return landed_compare(payload, current)
        fail("invalid_input")
    except Stop as exc:
        code = exc.args[0]
        return {"status": "blocked", "code": code, "message": ERR[code], "lowest_verified": []}


MCP_TOOLS = {
    "m1688_status": ("status", "Check local setup; never calls 1688."),
    "m1688_discover": ("discover", "Find 1688 visual candidates only after a host grants sending the exact approved attachment."),
    "m1688_offer_check": ("check", "Check a 1688 offer record only; does not verify SKU inventory or freight."),
    "m1688_landed": ("landed", "Rank verified freight-inclusive local comparison evidence; never calls 1688."),
}


def mcp_stdio(input_stream=None, output=None, market=None):
    input_stream = sys.stdin.buffer if input_stream is None else input_stream
    output = sys.stdout if output is None else output
    market = Alibaba1688() if market is None else market
    for raw in iter(lambda: input_stream.readline(MAX_REPLY + 2), b""):
        request_id = None
        try:
            if len(raw) > MAX_REPLY:
                # Drain an oversized line so its tail cannot become a second request.
                while raw and not raw.endswith(b"\n"):
                    raw = input_stream.readline(MAX_REPLY + 2)
                raise ValueError()
            msg = json.loads(raw)
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
                raise ValueError()
            if "id" not in msg:
                continue
            request_id, method, params = msg["id"], msg["method"], _obj(msg.get("params"))
            if type(request_id) not in (int, str) or (type(request_id) is str and (
                len(request_id) > 100 or PII.search(request_id)
            )):
                request_id = None
                raise ValueError()
            if method == "initialize":
                version = params.get("protocolVersion")
                result = {"protocolVersion": version if version in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
                          else "2025-06-18", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "purchase-reorder-1688", "version": "0.4.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [
                    {"name": name, "description": desc,
                     "inputSchema": {"type": "object", "properties": {"input": {"type": "object"}},
                                     "required": [] if operation == "status" else ["input"],
                                     "additionalProperties": False},
                     "annotations": {"readOnlyHint": True, "destructiveHint": False,
                                     "openWorldHint": operation in {"discover", "check"}}}
                    for name, (operation, desc) in MCP_TOOLS.items()]}
            elif method == "tools/call" and isinstance(params.get("name"), str) and params["name"] in MCP_TOOLS:
                operation = MCP_TOOLS[params["name"]][0]
                arguments = _obj(params.get("arguments"))
                answer = run(operation, arguments.get("input", {}), market=market)
                result = {"content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}],
                          "isError": answer.get("status") == "blocked"}
            else:
                response = {"jsonrpc": "2.0", "id": request_id,
                            "error": {"code": -32601, "message": "Method not available"}}
                print(json.dumps(response), file=output, flush=True)
                continue
            response = {"jsonrpc": "2.0", "id": request_id, "result": result}
        except (ValueError, UnicodeError, RecursionError):
            response = {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32600, "message": "Invalid request"}}
        print(json.dumps(response, ensure_ascii=False, allow_nan=False), file=output, flush=True)


def main():
    parser = argparse.ArgumentParser(description="1688 only: opt-in search and local, source-bounded landed price.")
    parser.add_argument("operation", choices=["status", "discover", "check", "landed", "mcp"])
    op = parser.parse_args().operation
    if op == "mcp":
        mcp_stdio()
        return
    try:
        if op == "status":
            payload = {}
        else:
            raw = sys.stdin.buffer.read(MAX_REPLY + 1)
            if len(raw) > MAX_REPLY:
                fail("invalid_input")
            payload = json.loads(raw)
        result = run(op, payload)
    except (Stop, ValueError, UnicodeError, RecursionError):
        result = {"status": "blocked", "code": "invalid_input", "message": ERR["invalid_input"],
                  "lowest_verified": []}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()

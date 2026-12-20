"""Short-lived, single-user cart instructions for WorkBuddy + rc-webmcp."""
import json
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pricing import PageQuote, Target, product, report, yuan


def amount(row):
    return row.page.payable if isinstance(row, PageQuote) else row.checkout


def stamp(row):
    return row.page.checked_at if isinstance(row, PageQuote) else row.checked_at


def identity(row):
    return (product(row.url)[1], row.shop, row.spec, row.quantity, row.district, row.match)


def selection(message, rows):
    # Only an affirmative, standalone instruction from the *next* user turn.
    # Never interpret product names, a generic acknowledgement or negated text.
    text = re.sub(r"\s+", "", message).rstrip("。！!")
    action = r"(?:加购|加入购物车|加到购物车|放入购物车|加入进货单)"
    match = re.fullmatch(rf"(?:请)?(?:帮我)?(?:把|将)?(?:{action}(.+)|(.+?){action})", text)
    if not match:
        raise ValueError("需用户明确指定，例如「加购第2个」。")
    choice = match[1] or match[2]
    if choice in ("最便宜的", "最便宜的那个", "最低价", "最低价的", "最便宜的同款"):
        exact = [i for i, q in enumerate(rows) if q.match == "精确同款"]
        if not exact:
            raise ValueError("没有可加购的精确同款，请按编号指定。")
        lowest = min(amount(rows[i]) for i in exact)
        winners = [i for i in exact if amount(rows[i]) == lowest]
        if len(winners) != 1:
            raise ValueError("精确同款最低价并列，请按编号指定。")
        return winners[0]
    num = re.fullmatch(r"(?:第|编号|#)?([1-9][0-9]{0,4}|[一二三四五六七八九十])(?:个|号|款|件|家|项)?", choice)
    if not num:
        raise ValueError("无法确定加购对象，请用户回复「加购 编号」。")
    digits = num[1]
    index = int(digits) if digits.isascii() else "零一二三四五六七八九十".index(digits)
    if index > len(rows):
        raise ValueError("该编号不在本次可选报价中。")
    return index - 1


class CartSession:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.report_id = None
            self.rows = []
            self.attempts = {}
            self.expires = None

    def expire(self):
        with self.lock:
            if self.expires and datetime.now(timezone.utc) >= self.expires:
                self.rows.clear()
                self.attempts.clear()
                self.report_id = None
                self.expires = None

    def compare(self, target, quotes):
        ranked = []
        output = report(target, quotes, ranked=ranked)
        with self.lock:
            self.rows = ranked
            self.attempts = {}
            self.expires = datetime.now(timezone.utc) + timedelta(minutes=30)
            self.report_id = secrets.token_hex(8) if ranked else None
            if ranked:
                output += (f"\n\n比价单 `{self.report_id}` · 尚未加购。"
                           "请保留编号。可另发「加购第1个」或「把最便宜的加入购物车」（仅精确同款）。")
        return output

    def _check(self, report_id):
        if (not self.report_id or report_id != self.report_id
                or datetime.now(timezone.utc) >= self.expires):
            raise ValueError("比价单已过期或已被替换，请重新比价并等待用户选择。")

    def add(self, report_id, user_request, current, cart_quantity_before):
        with self.lock:
            self._check(report_id)
            index = selection(user_request, self.rows)
            row = self.rows[index]
            if type(cart_quantity_before) is not int or cart_quantity_before != 0:
                raise ValueError("购物车已有该 SKU 或数量未知，停止加购。")
            if identity(current) != identity(row):
                raise ValueError("商品、店铺、规格、数量、地区或同款分组发生变化，停止加购。")
            if amount(current) != amount(row):
                raise ValueError("最终应付已变化，请重新比价并等待新的选择。")
            now = datetime.now(timezone.utc)
            if not timedelta() <= now - stamp(row) <= timedelta(minutes=30):
                raise ValueError("原报价过期，请重新比价。")
            # Reuse all payment consistency, SKU, product and timestamp checks.
            valid = []
            target = Target(spec=row.spec, quantity=row.quantity, district=row.district)
            report(target, [current], ranked=valid)
            if (not valid or current.page.checked_at <= stamp(row)
                    or now - current.page.checked_at > timedelta(minutes=3)):
                raise ValueError("请复核最近三分钟内的同一确认订单页。")
            site, url = product(row.url)
            key = (url, row.spec)
            if key in self.attempts:
                raise ValueError("本单已发出该商品的加购指令，禁止重试，请查看购物车。")
            expires = min(stamp(row) + timedelta(minutes=30), now + timedelta(seconds=90))
            data = dict(site=site, url=url, shop=row.shop, spec=row.spec, quantity=row.quantity,
                        attempt=secrets.token_hex(12), until=int(expires.timestamp()*1000))
            script = browser_script(data, "add")
            self.attempts[key] = data
            return dict(status="awaiting_browser", number=index+1, attempt=data["attempt"],
                        url=url, shop=row.shop, spec=row.spec, quantity=row.quantity,
                        checkout=yuan(amount(row)), function=script,
                        instructions="尚未加购。在原商品详情页调用 rc-webmcp.evaluate_script 一次。"
                        "args 按顺序传加购按钮、店名、购买数量输入框、各已选规格元素的 uid。"
                        "不确定或失败时停止。点击后只用 verify_cart 复查，不要重试或结算。")

    def verify(self, report_id, attempt):
        with self.lock:
            self._check(report_id)
            for data in self.attempts.values():
                if data["attempt"] == attempt:
                    return dict(function=browser_script(data, "verify"),
                                instructions="只读核对购物车。args 依次传同一购物车行的商品链接、"
                                "所属店名、数量输入框、规格元素的 uid。仅 verified 表示已核对，"
                                "否则告知未确认，禁止重复加购。")
            raise ValueError("未找到本次加购记录。")


def browser_script(data, mode):
    template = Path(__file__).with_name("cart.js").read_text(encoding="utf-8")
    return template.replace("null /*REQUEST*/", json.dumps(dict(data, mode=mode), ensure_ascii=True))

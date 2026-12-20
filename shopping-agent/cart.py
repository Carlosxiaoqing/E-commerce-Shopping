"""Single-user comparison and cart handoff to WorkBuddy + rc-webmcp."""
import json
import re
import secrets
import threading
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pricing import PageQuote, Target, product, report, yuan


CartMode = Literal["auto", "manual", "off"]
REPORT_LIFETIME = timedelta(hours=2)
PRICE_LIFETIME = timedelta(minutes=30)


def amount(row):
    return row.page.payable if isinstance(row, PageQuote) else row.checkout


def stamp(row):
    return row.page.checked_at if isinstance(row, PageQuote) else row.checked_at


def identity(row):
    return (product(row.url)[1], row.shop, row.spec, row.quantity, row.district, row.match)


def cheapest(rows):
    exact = [i for i, row in enumerate(rows) if row.match == "精确同款"]
    if not exact:
        raise ValueError("没有已核价的精确同款，不自动加购。")
    lowest = min(amount(rows[i]) for i in exact)
    winners = [i for i in exact if amount(rows[i]) == lowest]
    if len(winners) != 1:
        raise ValueError("精确同款最低价并列，请按编号指定。")
    return winners[0]


def selection(message, rows):
    """Parse a single affirmative choice. Repeated references must agree."""
    text = unicodedata.normalize("NFKC", message)
    if re.search(r"\d[\s,。!、]+\d", text):
        raise ValueError("编号不明确，请只指定一个。")
    text = re.sub(r"[\s,。!、]", "", text)
    if text == "+":
        return cheapest(rows)
    # Consume only known phrases, never strip negations or unknown conditions.
    text = re.sub(r"我说的就是|我说的是|就是|麻烦你|帮我|给我|请你|直接|一下|请|把|将", "", text)
    text = re.sub(r"(?:里面|里|进去|去|吧|啊|哈)+$", "", text)
    action = r"(?:加购|(?:加到|加入|放入|放到|放进)(?:购物车|进货单))"
    if re.fullmatch(r"\+[1-9][0-9]{0,4}", text):
        choice = text[1:]
    else:
        match = re.fullmatch(rf"(?:{action}(.+)|(.+?){action})", text)
        if not match:
            raise ValueError("未识别到明确加购对象，请用「+编号」。")
        choice = match[1] or match[2]
    if choice in ("最便宜的", "最便宜的那个", "最低价", "最低价的", "最便宜的同款"):
        return cheapest(rows)

    number = r"([1-9][0-9]{0,4}|[一二三四五六七八九十])"
    pattern = rf"(?:第|编号|#)?{number}(?:个|号|款|家|项)?"
    # Allow a single bare number, but require explicit markers when repeated.
    single = re.fullmatch(pattern, choice)
    if single:
        refs = [single[1]]
    else:
        repeated = rf"(?:第|编号|#){number}(?:个|号|款|家|项)?"
        if not re.fullmatch(rf"(?:{repeated})+", choice):
            raise ValueError("请只指定一件商品，例如「+2」。")
        refs = re.findall(repeated, choice)
    indices = {int(d) if d.isascii() else "零一二三四五六七八九十".index(d) for d in refs}
    if len(indices) != 1:
        raise ValueError("检测到不同编号，请只指定一个。")
    index = indices.pop()
    if index > len(rows):
        raise ValueError("该编号不在本次可选报价中。")
    return index - 1


class CartSession:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def _clear(self):
        self.report_id = None
        self.rows = []
        self.attempts = {}
        self.changed = set()
        self.expires = None
        self.pending = None
        self.mode = "off"

    def reset(self):
        with self.lock:
            self._clear()

    def expire(self):
        with self.lock:
            if self.expires and datetime.now(timezone.utc) >= self.expires:
                self._clear()

    def compare(self, target, quotes, cart_mode: CartMode = "auto"):
        ranked = []
        output = report(target, quotes, ranked=ranked)
        with self.lock:
            self._clear()
            if not ranked:
                return output
            self.rows = ranked
            self.mode = cart_mode
            self.expires = datetime.now(timezone.utc) + REPORT_LIFETIME
            self.report_id = secrets.token_hex(8)
            output += f"\n\n比价单 `{self.report_id}` · "
            if cart_mode == "off":
                return output + "仅比价，本单禁止加购。"
            if cart_mode == "manual":
                return output + "等用户选择，可回复 + 选唯一最低价精确同款，或 +编号。"
            try:
                self.pending = cheapest(ranked)
            except ValueError as e:
                return output + str(e)
            row = ranked[self.pending]
            return output + (
                f"自动加购目标为编号 {self.pending + 1}（{product(row.url)[0]}，{yuan(amount(row))}）。"
                "无需再次询问。同一账号核对该 SKU 是否已在车中，直接调用 add_to_cart，"
                "传 report_id、cart_quantity_before，省略 user_request 和 current。"
                "未收到 verified 前不要声称已加入。"
            )

    def _check(self, report_id):
        if (not self.report_id or report_id != self.report_id
                or datetime.now(timezone.utc) >= self.expires):
            raise ValueError("比价单已失效，请勿将旧编号套用到新比价单。")

    def add(self, report_id, user_request=None, current=None, cart_quantity_before=None):
        with self.lock:
            self._check(report_id)
            if self.mode == "off":
                raise ValueError("本单仅比价。")
            if user_request is None or user_request.strip() in ("继续", "验证好了", "已验证"):
                index = self.pending
                if index is None:
                    raise ValueError("没有待执行的加购，不能推断编号。")
            else:
                self.pending = None
                index = selection(user_request, self.rows)
                self.pending = index
            row = self.rows[index]
            site, url = product(row.url)
            key = (url, row.spec)
            info = dict(number=index+1, site=site, url=url, shop=row.shop, spec=row.spec,
                        quantity=row.quantity, checkout=yuan(amount(row)))
            if key in self.attempts:
                return dict(**info, status="verify_only", attempt=self.attempts[key]["attempt"],
                            instructions="本单已发出加购指令，仅调用 verify_cart 核对，禁止重复加购。")
            if type(cart_quantity_before) is not int or cart_quantity_before < 0:
                return dict(**info, status="check_cart",
                            instructions="只核实此商品同 SKU 的现有数量后继续，不能确认时停止。")
            if cart_quantity_before:
                return dict(**info, status="already_in_cart", existing=cart_quantity_before,
                            instructions="该规格已在购物车，告知现有数量，不再增加或修改。")

            now = datetime.now(timezone.utc)
            if key in self.changed:
                raise ValueError("该报价已变，旧比价单不可用于加购此商品。")
            if current is not None:
                if identity(current) != identity(row):
                    raise ValueError("商品、店铺、规格、数量、地区或同款分组发生变化，停止加购。")
                valid = []
                target = Target(spec=row.spec, quantity=row.quantity, district=row.district)
                report(target, [current], ranked=valid)
                if not valid or stamp(current) < stamp(row):
                    raise ValueError("该商品复核信息不一致或过期，请只核对此商品。")
                if amount(current) != amount(row):
                    self.pending = None
                    self.changed.add(key)
                    raise ValueError(f"最终应付已变化，{yuan(amount(row))} → {yuan(amount(current))}。暂停加购。")
                row = current
                self.rows[index] = row

            if now - stamp(row) >= PRICE_LIFETIME:
                return dict(**info, status="refresh_selected", district=row.district, match=row.match,
                            instructions="只用 checkout_reader 复核这个商品。带 current 和原比价单继续 "
                                         "add_to_cart，不调用 compare，不重查其他店，不再询问。")
            # Keep the original SKU and price bound to the action across a manual
            # verification pause. An uncertain click is always read back, never retried.
            expires = min(self.expires, now + timedelta(minutes=10))
            data = dict(site=site, url=url, shop=row.shop, spec=row.spec, quantity=row.quantity,
                        attempt=secrets.token_hex(12), until=int(expires.timestamp()*1000))
            script = browser_script(data, "add")
            self.attempts[key] = data
            return dict(**info, status="awaiting_browser", attempt=data["attempt"], function=script,
                        instructions="在已授权的商品页用 rc-webmcp.evaluate_script 执行。args 依次为"
                        "加购按钮、店名、数量框、已选规格的 uid。若返回 paused_before_click，原页等待本人验证，"
                        "恢复后更新 uid，沿用同一函数。点击后或结果不明时只用 verify_cart 复查，不重试。")

    def verify(self, report_id, attempt):
        with self.lock:
            self._check(report_id)
            for data in self.attempts.values():
                if data["attempt"] == attempt:
                    return dict(function=browser_script(data, "verify"),
                                instructions="只读核对购物车。args 依次传同一购物车行的商品链接、"
                                "所属店名、数量输入框、规格元素的 uid。仅 verified 表示已核对，"
                                "告诉用户平台、店铺、商品、规格、数量、核价金额，请用户自行去购物车付款。")
            raise ValueError("未找到本次加购记录。")


def browser_script(data, mode):
    template = Path(__file__).with_name("cart.js").read_text(encoding="utf-8")
    return template.replace("null /*REQUEST*/", json.dumps(dict(data, mode=mode), ensure_ascii=True))

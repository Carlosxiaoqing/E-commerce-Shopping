import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from cart import CartSession
from pricing import PageQuote, Target
from samples import TB, ALI


def row(url=TB, shop="茶具店", amount=1240, match="精确同款", when=None):
    return PageQuote(spec="黑色 M", quantity=1, district="测试区", url=url, shop=shop,
                     match=match, selection_confirmed=True, evidence="同一货号",
                     page=dict(platform="1688" if url == ALI else "淘宝天猫",
                               item_id=None, goods=amount, payable=amount, total=amount,
                               freight=0, discount=0, checked_at=when or datetime.now(timezone.utc)))


class CartTests(unittest.TestCase):
    def setUp(self):
        self.session = CartSession()
        self.target = Target(spec="黑色 M", quantity=1, district="测试区")
        self.first = row(ALI, "批发店", 880)
        self.second = row()
        self.output = self.session.compare(self.target, [self.second, self.first])

    def add(self, message, current=None, count=0):
        return self.session.add(self.session.report_id, message, current or row(ALI, "批发店", 880), count)

    def test_sorted_numbers_and_confirmation(self):
        self.assertIn("1|1688|批发店", self.output)
        self.assertIn("2|淘宝|茶具店", self.output)
        self.assertEqual(self.session.attempts, {})
        for text in ["好的", "没问题", "不加购第1个", "加入购物车", "加购第1个和第2个",
                     "加购第1个并付款", "加购第3个", "帮我加购", "最便宜的", "不要把第1个加入购物车"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.add(text)
        action = self.add("帮我把第二个加到购物车", row())
        self.assertEqual(action["url"], TB)
        self.assertEqual(action["status"], "awaiting_browser")
        repeat = self.add("加购2", row())
        self.assertEqual(repeat["status"], "verify_only")
        self.assertNotIn("function", repeat)
        with self.assertRaises(ValueError):
            self.session.verify(self.session.report_id, "unknown")
        receipt = self.session.verify(self.session.report_id, action["attempt"])
        self.assertIn("function", receipt)

    def test_cheapest_ignores_held_and_other_groups(self):
        self.session.compare(self.target, [row(amount=1, match="疑似同源"),
                                           row(amount=2, match="待确认"), self.first])
        self.assertEqual(self.add("把最便宜的加入购物车")["url"], ALI)

    def test_cheapest_tie_and_mismatch(self):
        self.session.compare(self.target, [row(amount=880), self.first])
        with self.assertRaisesRegex(ValueError, "并列"):
            self.add("加购最便宜的")
        with self.assertRaisesRegex(ValueError, "变化"):
            self.add("加购1")

    def test_decline_changed_or_unverified(self):
        for changes in [dict(shop="另一个店"), dict(spec="黑色 L"), dict(quantity=2),
                        dict(district="别处"), dict(url=TB), dict(selection_confirmed=False)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.add("加购1", self.first.model_copy(update=changes))
        for amount in (879, 890):
            self.session.compare(self.target, [self.first, self.second])
            with self.assertRaisesRegex(ValueError, "应付已变化"):
                self.add("加购1", row(ALI, "批发店", amount))
            with self.assertRaisesRegex(ValueError, "报价已变"):
                self.session.add(self.session.report_id, "+1", None, 0)
        for count in (None, False, -1):
            self.assertEqual(self.add("加购1", count=count)["status"], "check_cart")
        self.assertEqual(self.add("加购1", count=1)["status"], "already_in_cart")
        self.assertEqual(self.session.attempts, {})

    def test_replaced_expired_and_stale(self):
        old = self.session.report_id
        stale = row(when=datetime.now(timezone.utc)-timedelta(minutes=5))
        self.session.compare(self.target, [stale])
        with self.assertRaises(ValueError):
            self.session.add(old, "加购1", stale, 0)
        self.assertEqual(self.add("加购1", stale)["status"], "awaiting_browser")
        self.session.expires = datetime.now(timezone.utc)-timedelta(seconds=1)
        with self.assertRaises(ValueError):
            self.add("加购1", row())
        self.session.expire()
        self.assertFalse(self.session.rows)

    def test_parallel_calls_issue_once(self):
        def attempt(_):
            try:
                return int("function" in self.add("加购1"))
            except ValueError:
                return 0
        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual(sum(workers.map(attempt, range(8))), 1)

    def test_auto_without_second_request(self):
        action = self.session.add(self.session.report_id, cart_quantity_before=0)
        self.assertEqual((action["number"],action["site"],action["checkout"]), (1,"1688","¥8.80"))
        self.assertEqual(action["status"], "awaiting_browser")
        self.assertEqual(self.session.add(self.session.report_id, "继续")["status"], "verify_only")

    def test_modes_and_plus(self):
        rows = [self.first, self.second]
        self.session.compare(self.target, rows, "manual")
        with self.assertRaises(ValueError):
            self.session.add(self.session.report_id, cart_quantity_before=0)
        self.assertEqual(self.session.add(self.session.report_id, "＋2", None, 0)["url"], TB)
        self.session.compare(self.target, rows, "off")
        for command in (None, "加购1", "+2", "继续"):
            with self.assertRaises(ValueError):
                self.session.add(self.session.report_id, command, None, 0)

    def test_spoken_selection_preserved_through_pause(self):
        self.session.compare(self.target, [self.first, self.second], "manual")
        report_id = self.session.report_id
        command = "我说的就是编号一，编号一帮我加到购物车里面去。"
        preview = self.session.add(report_id, command)
        self.assertEqual(preview["status"], "check_cart")
        self.assertEqual(preview["number"], 1)
        action = self.session.add(report_id, "继续", cart_quantity_before=0)
        self.assertEqual(action["url"], ALI)

    def test_conflict_or_negative_does_not_resume(self):
        for command in ("不要把编号一加入购物车", "加购1和2", "编号一，编号二帮我加到购物车里面去。",
                        "加购一然后支付", "加购第一件吗？", "不用加购1"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.session.add(self.session.report_id, command, None, 0)
            with self.assertRaises(ValueError):
                self.session.add(self.session.report_id, "继续", None, 0)

    def test_only_selected_quote_needs_refresh(self):
        from unittest.mock import patch
        now = datetime.now(timezone.utc) + timedelta(minutes=45)
        report_id = self.session.report_id
        with patch("cart.datetime") as clock, patch("pricing.datetime") as pricing_clock:
            clock.now.return_value = pricing_clock.now.return_value = now
            action = self.session.add(report_id, cart_quantity_before=0)
            self.assertEqual(action["status"], "refresh_selected")
            self.assertEqual(action["url"], ALI)
            self.assertNotIn("function", action)
            action = self.session.add(report_id, "继续", row(ALI,"批发店",880,when=now), 0)
            self.assertEqual(action["status"], "awaiting_browser")
            self.assertEqual(self.session.report_id, report_id)
            self.assertEqual(self.session.rows[1], self.second)

    def test_no_auto_on_tie_or_non_exact(self):
        for quotes in ([row(amount=880),self.first], [row(match="同源")], [row(match="疑似同源")]):
            self.session.compare(self.target, quotes)
            with self.assertRaises(ValueError):
                self.session.add(self.session.report_id, cart_quantity_before=0)

    def test_cross_site_prices_and_repeat_number(self):
        quotes = [row(TB + str(i), f"店{i}", price) for i, price in enumerate([1150,1240,1097])]
        quotes += [row(ALI, "供货店", 1180)]
        self.session.compare(self.target, quotes)
        result = self.session.add(self.session.report_id, cart_quantity_before=0)
        self.assertEqual((result["url"], result["checkout"]), (TB+"2", "¥10.97"))
        self.session.compare(self.target, quotes, "manual")
        result = self.session.add(self.session.report_id, "＋", None, 0)
        self.assertEqual(result["url"], TB+"2")
        self.session.compare(self.target, quotes*3, "manual")
        with self.assertRaises(ValueError):
            self.session.add(self.session.report_id, "加购1、2", None, 0)

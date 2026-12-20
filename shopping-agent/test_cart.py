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
        with self.assertRaises(ValueError):
            self.add("加购2", row())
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
            with self.assertRaisesRegex(ValueError, "应付已变化"):
                self.add("加购1", row(ALI, "批发店", amount))
        with self.assertRaises(ValueError):
            self.add("加购1", self.first)
        for count in (None, False, 1, -1):
            with self.assertRaises(ValueError):
                self.add("加购1", count=count)
        self.assertEqual(self.session.attempts, {})

    def test_replaced_expired_and_stale(self):
        old = self.session.report_id
        stale = row(when=datetime.now(timezone.utc)-timedelta(minutes=5))
        self.session.compare(self.target, [stale])
        with self.assertRaises(ValueError):
            self.session.add(old, "加购1", stale, 0)
        with self.assertRaises(ValueError):
            self.add("加购1", stale)
        self.session.expires = datetime.now(timezone.utc)-timedelta(seconds=1)
        with self.assertRaises(ValueError):
            self.add("加购1", row())
        self.session.expire()
        self.assertFalse(self.session.rows)

    def test_parallel_calls_issue_once(self):
        def attempt(_):
            try:
                self.add("加购1")
                return 1
            except ValueError:
                return 0
        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual(sum(workers.map(attempt, range(8))), 1)

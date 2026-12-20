import unittest
from datetime import datetime, timezone, timedelta

from pricing import Target, PageQuote, Quote, report
from samples import TB, ALI


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        self.target = Target(spec="黑色 M", quantity=1, district="同一测试区")
        self.common = dict(**self.target.model_dump(), match="精确同款", evidence="同型号和包装")
        self.first = dict(**self.common, shop="甲", url=TB, listing_price=857, selection_confirmed=True)
        self.now = datetime.now(timezone.utc)
        self.page = dict(platform="淘宝天猫", item_id="123", payable=2043, total=2043,
                         goods=1858, freight=500, discount=315, checked_at=self.now)

    def test_price_inversion_and_freight_waiver(self):
        a = PageQuote(**self.first, page=self.page)
        b = PageQuote(**(self.first | dict(shop="乙", url=TB+"4", listing_price=980)),
                      page=self.page | dict(item_id="1234", payable=1240, total=1240,
                                            goods=1940, discount=700, freight=0))
        estimate = Quote(**self.common, shop="丙", url=ALI, goods=880, freight=300,
                         source="商品页", checked_at=self.now)
        r = report(self.target, [a, b, estimate])
        self.assertIn("本组最低应付 **¥12.40**（乙）", r)
        self.assertLess(r.index(TB+"4)"), r.index(TB+")"))
        self.assertIn("¥8.57|¥18.58|¥5.00|¥0.00|¥3.15|**¥20.43**", r)
        self.assertNotIn("1688 ¥", r)
        actual = PageQuote(**self.common, shop="丙", url=ALI, selection_confirmed=True,
                           page=self.page | dict(platform="1688", item_id="456", goods=880,
                                                 freight=0, discount=0, total=880, payable=880))
        r = report(self.target, [a, b, actual])
        self.assertIn("1688 ¥8.80，淘宝 ¥12.40", r)
        self.assertLess(r.index(ALI), r.index(TB))
        self.assertNotIn("¥11.80", r)

    def test_reject_inconsistent_data(self):
        for changes in [dict(item_id="999"), dict(platform="1688"), dict(total=1543),
                        dict(freight=0), dict(discount=630), dict(total=None,freight=None),
                        dict(checked_at=self.now-timedelta(minutes=31))]:
            with self.subTest(changes=changes):
                q = PageQuote(**self.first, page=self.page | changes)
                self.assertNotIn("各平台最低", report(self.target, [q]))

    def test_unconfirmed_selection(self):
        for change in [dict(selection_confirmed=False), dict(quantity=2), dict(spec="黑色 L"),
                       dict(district="不同测试区"), dict(match="待确认")]:
            with self.subTest(change=change):
                q = PageQuote(**(self.first | change), page=self.page)
                self.assertNotIn("各平台最低", report(self.target, [q]))

    def test_latest_checkout_supersedes_old_discount(self):
        older = PageQuote(**self.first, page=self.page | dict(
            payable=1000, total=1000, discount=1358, checked_at=self.now-timedelta(minutes=1)))
        current = PageQuote(**self.first, page=self.page)
        for quotes in ([older, current], [current, older]):
            output = report(self.target, quotes)
            self.assertIn("淘宝 ¥20.43", output)
            self.assertIn("已有更新的结算记录", output)
            self.assertNotIn("淘宝 ¥10.00", output)

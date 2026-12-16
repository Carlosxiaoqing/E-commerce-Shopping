"""Offline release tests. Sample numbers and businesses here are invented test values."""
from pathlib import Path
import hashlib
import json
import struct
import subprocess
import sys
import unittest
from zipfile import ZipFile

p=Path(__file__).resolve().parent
calc=p/'skills/purchase-reorder-calculator/scripts/calculate.py'
plugin=p/'.codebuddy-plugin/plugin.json'
T="2026-12-16T07:48:00+08:00"
M="合成测试型号"
S="M-1 白色单件"
P="单盒×1"
R="北京市朝阳区"

def candidate(name="甲商家", **fields):
    row=dict(platform="京东",seller=name,source="截图-1",captured_at=T,
      region=R,quoted_spec=S,pack=P,quantity=1,min_quantity=1,
      match="verified",unit=1000,freight=0,discount=0,price_basis="standard",in_stock=True,
      positive_count=100,rating_bp=9900,review_total=120,review_scope="exact_sku",
      dispatch_hours=8,dispatch_basis="seller_dispatch_max")
    row.update(fields)
    return row

class QA(unittest.TestCase):
    def call(self, data, code=0):
        x=subprocess.run([sys.executable,str(calc)],input=json.dumps(data,ensure_ascii=False),
            text=True,capture_output=True,timeout=3,cwd=p)
        self.assertEqual(x.returncode,code,x.stdout+x.stderr)
        self.assertEqual(x.stderr,"")
        return json.loads(x.stdout)

    def cmp(self,rows,priority=("price",), expected=0, **overrides):
        data=dict(op="compare",product=M,spec=S,pack=P,region=R,quantity=1,
                  priorities=list(priority),checked_at=T,quotes=list(rows))
        data.update(overrides)
        return self.call(data,expected)

    def names(self,r):return [x["seller"] for x in r["eligible"]]
    def rank(self,r):return [x["rank"] for x in r["eligible"]]

    def test_manifest_and_verifiable_package_layout(self):
        d=json.loads(plugin.read_text())
        self.assertEqual(d["version"],"0.4.0")
        self.assertEqual(d["name"],d["agentName"])
        self.assertEqual(d["plugin"],d["name"])
        self.assertEqual(d["defaultInitPrompt"],d["quickPrompts"][0])
        self.assertTrue(40<=len(d["displayDescription"]["zh"])<=50)
        self.assertEqual(len(d["tags"]),3)
        self.assertEqual(len(d["quickPrompts"]),3)
        self.assertNotIn("dependencies",d)
        self.assertTrue((p/d["agents"][0]).is_file())
        self.assertTrue((p/d["skills"][0]/"SKILL.md").is_file())
        img=(p/d["avatar"]).read_bytes()
        self.assertEqual(img[:8],b'\x89PNG\r\n\x1a\n')
        self.assertEqual(struct.unpack(">II",img[16:24]),(512,512))
        self.assertLess(len(img),500000)

    def test_packaged_binary_and_hash(self):
        path=p/"purchase-reorder-workbuddy-0.4.0.zip"
        if not path.exists():self.skipTest("build package first")
        expected={
          ".codebuddy-plugin/plugin.json","README.md","avatars/expert.png",
          "agents/purchase-reorder.md","skills/purchase-reorder-calculator/SKILL.md",
          "skills/purchase-reorder-calculator/scripts/calculate.py",
          "skills/purchase-reorder-calculator/scripts/market_1688.py"}
        with ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()),expected)
            for n in expected:self.assertEqual(z.read(n),(p/n).read_bytes())
        self.assertEqual(dict(reversed(line.split()) for line in (p/"SHA256SUMS").read_text().splitlines())[path.name],
                         hashlib.sha256(path.read_bytes()).hexdigest())

    def schedule(self,last,today="2026-12-16",months=3,lead_days=7,code=0):
        return self.call(dict(op="schedule",last_purchase=last,today=today,months=months,lead_days=lead_days),code)

    def test_schedule_short_month(self):
        self.assertEqual(self.schedule("2026-11-30")["due"],"2027-02-28")

    def test_schedule_leap_february(self):
        self.assertEqual(self.schedule("2024-01-31",today="2024-02-27",months=1)["due"],"2024-02-29")

    def test_schedule_overdue(self):
        self.assertEqual(self.schedule("2026-08-01")["notify_on"],"2026-12-16")

    def test_missing_schedule_is_not_scheduled(self):
        self.assertIsNone(self.schedule(None)["notify_on"])

    def test_bad_schedule_date(self):
        for d in ("2026-13-01","2026-12-17","2026-2-01"):
            with self.subTest(d=d):self.assertIn("error",self.schedule(d,code=2))

    def test_price_priority_not_replaced_by_better_secondary(self):
        rows=[candidate(unit=1000,positive_count=1,dispatch_hours=72),
              candidate("乙商家",unit=1100,positive_count=100,dispatch_hours=1),
              candidate("丙商家",unit=1200,positive_count=50,dispatch_hours=2)]
        # 0.1.0 ranked the middle offer ahead: (2 + 1) < (1 + 3).
        self.assertEqual(self.names(self.cmp(rows,("price","positive"))),["甲商家","乙商家","丙商家"])
        self.assertEqual(self.names(self.cmp(rows,("price","dispatch"))),["甲商家","乙商家","丙商家"])

    def test_same_delivered_price_breaks_tie_by_positive_count(self):
        r=self.cmp([candidate(freight=100),candidate("乙商家",unit=1100,positive_count=110)],("price","positive"))
        self.assertEqual(self.names(r),["乙商家","甲商家"])

    def test_same_delivered_price_breaks_tie_by_dispatch(self):
        self.assertEqual(self.names(self.cmp([candidate(),candidate("乙商家",dispatch_hours=1)],("price","dispatch"))),["乙商家","甲商家"])

    def test_secondary_unknown_does_not_displace_true_lowest(self):
        r=self.cmp([candidate(positive_count=None),candidate("乙商家",unit=1100)],("price","positive"))
        self.assertEqual(self.names(r),["甲商家","乙商家"])
        self.assertTrue(r["eligible"][0]["secondary_evidence_missing"])
        self.assertEqual(self.rank(r),[1,2])

    def test_secondary_unknown_holds_equal_primary_ranks(self):
        r=self.cmp([candidate(dispatch_hours=None),candidate("乙商家",dispatch_hours=24),
                    candidate("丙商家",unit=1200)],("price","dispatch"))
        self.assertEqual(self.rank(r),[1,1,3])
        self.assertEqual(r["conclusion"],"tie_pending_evidence")
        self.assertEqual(r["unresolved_secondary_groups"][0]["submission_indices"],[1,2])

    def test_secondary_unknown_does_not_break_other_groups(self):
        r=self.cmp([candidate(unit=900),candidate("乙商家",dispatch_hours=None),
                    candidate("丙商家",dispatch_hours=1)],("price","dispatch"))
        self.assertEqual(r["conclusion"],"comparable_candidates")
        self.assertEqual(self.rank(r),[1,2,2])

    def test_positive_is_count_not_rate_or_total(self):
        r=self.cmp([candidate(positive_count=None,rating_bp=10000,review_total=1000),
                    candidate("乙商家",positive_count=90,rating_bp=9999,review_total=900),
                    candidate("丙商家",positive_count=95,rating_bp=8000,review_total=100)],("positive",))
        self.assertEqual(self.names(r),["丙商家","乙商家"])
        self.assertEqual(r["held"][0]["rating_bp"],10000)
        self.assertEqual(r["held"][0]["review_total"],1000)

    def test_positive_then_dispatch_choice_is_not_price_first(self):
        r=self.cmp([candidate(positive_count=120,dispatch_hours=6,unit=1500),
                    candidate("乙商家",positive_count=99,unit=100),
                    candidate("丙商家",positive_count=120,dispatch_hours=1,unit=3000)],("positive","dispatch"))
        self.assertEqual(self.names(r),["丙商家","甲商家","乙商家"])

    def test_single_price_does_not_need_unselected_metrics(self):
        rows=[candidate(positive_count=None,dispatch_hours=None),candidate("乙商家",unit=1100)]
        self.assertEqual(self.names(self.cmp(rows)),["甲商家","乙商家"])

    def test_single_positive_does_not_need_pricing_fields(self):
        r=self.cmp([candidate(unit=None,freight=None,discount=None)],("positive",))
        self.assertEqual(len(r["eligible"]),1)
        self.assertIsNone(r["eligible"][0]["total"])
        self.assertEqual(r["conclusion"],"insufficient_comparable_candidates")

    def test_single_dispatch_excludes_unknown_or_delivery_estimate(self):
        rows=[candidate(dispatch_hours=None),candidate("乙商家",dispatch_hours=1,dispatch_basis="delivery_eta"),
              candidate("丙商家",dispatch_hours=48,unit=None)]
        r=self.cmp(rows,("dispatch",))
        self.assertEqual(self.names(r),["丙商家"])
        self.assertEqual(len(r["held"]),2)

    def test_totals_include_freight_and_verified_discount(self):
        r=self.cmp([candidate(unit=1000,freight=700),candidate("乙商家",unit=1400,discount=200)])
        self.assertEqual(self.names(r),["乙商家","甲商家"])
        self.assertEqual([x["total"] for x in r["eligible"]],[1200,1700])

    def test_unknown_freight_discount_or_public_display_never_buy_total(self):
        for missing in ({"freight":None},{"discount":None},{"price_basis":"display_price"},{"in_stock":None},{"discount":1000}):
            with self.subTest(missing=missing):
                r=self.cmp([candidate(**missing)])
                self.assertFalse(r["eligible"])
                self.assertIsNone(r["held"][0]["total"])

    def test_membership_terms_confirmed_only(self):
        r=self.cmp([candidate(price_basis="unconfirmed"),candidate("乙商家",price_basis="eligible_member")])
        self.assertEqual(self.names(r),["乙商家"])

    def test_mixed_sku_or_impossible_positive_count_do_not_rank(self):
        rows=[candidate(review_scope="mixed_variants"),
              candidate("乙商家",positive_count=110,review_total=100),candidate("丙商家",review_scope="shop")]
        self.assertEqual(len(self.cmp(rows,("positive",))["held"]),3)

    def test_common_matching_guards(self):
        for data in ({"pack":"套装×2"},{"quoted_spec":"M-2 白色单件"},{"match":"candidate"},
                     {"region":"北京市海淀区"},{"region":None},{"quantity":2},{"min_quantity":2},
                     {"min_quantity":None},{"source":None},{"in_stock":False}):
            with self.subTest(data=data):
                self.assertEqual(len(self.cmp([candidate(**data)])["held"]),1)

    def test_missing_freshness_or_future_capture(self):
        for ts in (None,"2026-12-15T12:41:00+08:00","2026-12-16T07:49:00+08:00"):
            with self.subTest(ts=ts):self.assertEqual(len(self.cmp([candidate(captured_at=ts)])["held"]),1)

    def test_timestamps_compare_using_beijing_day(self):
        self.assertTrue(self.cmp([candidate(captured_at="2026-12-15T23:47:59Z")])["eligible"])

    def test_stable_ties_share_rank(self):
        rows=[candidate("乙商家"),candidate("甲商家"),candidate("丙商家",unit=1234)]
        for order in (("price",),("price","positive")):
            r=self.cmp(rows,order)
            self.assertEqual(self.names(r),["乙商家","甲商家","丙商家"])
            self.assertEqual(self.rank(r),[1,1,3])

    def test_suppress_tracking_accept_jd_modern_links(self):
        for platform,src,clean in [
           ("京东","https://item.jd.com/product/abcDef98_a0.html?u=private","https://item.jd.com/product/abcDef98_a0.html"),
           ("淘宝","https://detail.tmall.com/item.htm?id=12&token=private","https://detail.tmall.com/item.htm?id=12"),
           ("1688","https://detail.1688.com/offer/22.html?ref=ignored","https://detail.1688.com/offer/22.html")]:
            self.assertEqual(self.cmp([candidate(platform=platform,source=src)])["eligible"][0]["source"],clean)

    def test_bad_candidate_does_not_poison_other_shops(self):
        for row in (candidate(source="https://item.jd.com.example/33.html"),
                    candidate(rating_bp=False),candidate(dispatch_hours=1.0),
                    candidate(address="private")):
            with self.subTest(row=row):
                r=self.cmp([row,candidate("乙商家")])
                self.assertEqual(self.names(r),["乙商家"])
                self.assertEqual(r["held"][0]["submission_index"],1)
                self.assertNotIn("source",r["held"][0])

    def test_two_modes_can_reverse_primary_order(self):
        rows=[candidate(unit=800,positive_count=20),candidate("乙商家",unit=1000,positive_count=40)]
        self.assertEqual(self.names(self.cmp(rows,("price","positive")))[0],"甲商家")
        self.assertEqual(self.names(self.cmp(rows,("positive","price")))[0],"乙商家")

    def test_duplicate_or_legacy_modes_not_silently_shifted(self):
        d=[candidate()]
        for priority in (["price","price"],["price-rating"],[],["price","positive","dispatch"]):
            with self.subTest(priority=priority):
                self.assertIn("error",self.cmp(d,priority,expected=2))
        self.assertIn("error",self.cmp(d+d,expected=2))
if __name__=="__main__":
    unittest.main(verbosity=2)


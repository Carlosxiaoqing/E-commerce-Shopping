"""Smoke the exact packaged files. All examples are synthetic test observations."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import re
import subprocess
import sys
import unittest

base=Path(__file__).resolve().parent
archive=base/"purchase-reorder-workbuddy-0.3.0.zip"
T="2026-12-16T07:50:00+08:00"
seen="2026-12-16T07:49:00+08:00"

class QA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=TemporaryDirectory()
        cls.root=Path(cls.tmp.name)
        with ZipFile(archive) as z:
            assert z.testzip() is None
            z.extractall(cls.root)
        cls.cli=cls.root/"skills/purchase-reorder-calculator/scripts/calculate.py"
        cls.addClassCleanup(cls.tmp.cleanup)

    def row(self,i=1,kind="attachment",txt=None,ts=seen,include=True,source=None,**override):
        f=dict(seller=f"测试店{i}",quoted_spec="M-1 白色",pack="单盒",
               region="北京市朝阳区",quantity=1,min_quantity=1,match="verified",
               unit=12000+i*100,freight=0,discount=0,price_basis="standard",
               in_stock=True,positive_count=250+i,rating_bp=9960,review_total=300,
               review_scope="exact_sku",dispatch_hours=24,dispatch_basis="seller_dispatch_max")
        f=f if include else {}
        f.update(override)
        s=dict(source=source or "截图-"+str(i),kind=kind,captured_at=ts,fields=f)
        if txt is not None:s["text"]=txt
        return dict(platform="京东",sources=[s])

    def payload(self,*rows,**overrides):
        d=dict(op="prepare",product="测试用品",spec="M-1 白色",pack="单盒",region="北京市朝阳区",
               quantity=1,priorities=["price"],checked_at=T,candidates=list(rows))
        d.update(overrides)
        return d

    def call(self,d,code=0):
        p=subprocess.run([sys.executable,str(self.cli)],cwd=self.root,
            input=json.dumps(d,ensure_ascii=False),text=True,encoding="utf-8",
            capture_output=True,timeout=4)
        self.assertEqual(p.returncode,code,p.stdout+p.stderr)
        self.assertFalse(p.stderr)
        return json.loads(p.stdout)

    def test_readme_example_is_copyable_from_unzipped_zip(self):
        readme=(self.root/"README.md").read_text()
        json_doc=re.search(r"^printf .*?'(\{.*?\})' \| python3 skills/",readme,re.M)[1]
        r=self.call(json.loads(json_doc))
        self.assertIsNone(r["strict_comparison"])
        self.assertEqual(r["reference_prices"][0]["amount_fen"],9900)
        self.assertEqual(r["reference_prices"][0]["observations"][0]["source"],"报价-1")
        self.assertIsNone(r["reference_prices"][0]["region_matches"])

    def test_a_three_display_prices_stay_unordered_and_hold_strict(self):
        rows=[self.row(i,kind="user_text",include=False,txt=f"标价：¥{price}\n店铺：测试店{i}")
              for i,price in enumerate((98,82,110),1)]
        r=self.call(self.payload(*rows))
        self.assertEqual([q["amount_fen"] for q in r["reference_prices"]],[9800,8200,11000])
        self.assertTrue(all(q["region_matches"] is None for q in r["reference_prices"]))
        self.assertEqual(r["strict_comparison"]["conclusion"],"insufficient_comparable_candidates")
        self.assertEqual(len(r["strict_comparison"]["held"]),3)
        self.assertTrue(all(q["total"] is None for q in r["strict_comparison"]["held"]))
        self.assertIsNone(r["evidence_candidates"][0]["fields"]["unit"]["value"])

    def test_a_only_price_no_seller_still_produces_a_reference(self):
        r=self.call(self.payload(self.row(1,kind="user_text",include=False,txt="我只知道标价 123.50 元。")))
        self.assertEqual(r["reference_prices"][0]["amount_fen"],12350)
        self.assertIsNone(r["strict_comparison"])
        self.assertIn("店铺待确认",r["evidence_candidates"][0]["notices"])

    def test_b_two_valid_one_unknown_freight(self):
        r=self.call(self.payload(self.row(1),self.row(2),self.row(3,freight=None)))
        strict=r["strict_comparison"]
        self.assertEqual([(x["candidate"],x["rank"]) for x in strict["eligible"]],[(1,1),(2,2)])
        self.assertEqual([x["candidate"] for x in strict["held"]],[3])
        self.assertIn("运费未知",strict["held"][0]["reasons"])

    def test_c_equal_total_and_missing_secondary_ties(self):
        r=self.call(self.payload(self.row(1,unit=12900),self.row(2,unit=12900,dispatch_hours=None),
                           priorities=["price","dispatch"]))
        strict=r["strict_comparison"]
        self.assertEqual(strict["conclusion"],"tie_pending_evidence")
        self.assertEqual([x["rank"] for x in strict["eligible"]],[1,1])

    def test_provenance_keeps_visible_field_and_time(self):
        r=self.call(self.payload(self.row(1,listing_price=12500)))
        e=r["evidence_candidates"][0]["fields"]
        self.assertEqual(e["quoted_spec"],{"state":"observed","value":"M-1 白色",
          "observations":[{"value":"M-1 白色","source":"截图-1","kind":"attachment","captured_at":seen}]})
        self.assertEqual(r["reference_prices"][0]["sku_state"],"verified")
        self.assertIs(r["reference_prices"][0]["region_matches"],True)

    def test_stated_sku_requires_actual_spec_and_pack(self):
        r=self.call(self.payload(self.row(1,listing_price=12500,quoted_spec=None)))
        self.assertEqual(r["reference_prices"][0]["sku_state"],"unknown")
        self.assertFalse(r["strict_comparison"]["eligible"])

    def test_unread_link_never_upgrades_even_if_marshalled_fields_present(self):
        y=self.row(1,kind="unread_link",source="https://item.jd.com/123.html?x=hi",listing_price=30000)
        r=self.call(self.payload(y))
        self.assertEqual(r["reference_prices"],[])
        self.assertIsNone(r["strict_comparison"])
        self.assertEqual(r["evidence_candidates"][0]["fields"]["unit"]["state"],"unknown")
        self.assertEqual(r["evidence_candidates"][0]["sources"][0]["source"],"https://item.jd.com/123.html")

    def test_conflicts_keep_sources_but_not_a_selected_price(self):
        y=self.row(1,listing_price=7000)
        y["sources"].append({"source":"截图-2","kind":"attachment","captured_at":seen,
             "fields":{"listing_price":6800,"unit":6800}})
        r=self.call(self.payload(y))
        self.assertEqual(r["reference_prices"],[])
        for name in ("listing_price","unit"):
            f=r["evidence_candidates"][0]["fields"][name]
            self.assertEqual(f["state"],"conflict")
            self.assertIsNone(f["value"])
            self.assertEqual([o["source"] for o in f["observations"]],["截图-1","截图-2"])
        self.assertFalse(r["strict_comparison"]["eligible"])
        self.assertIn("冲突",r["suggested_followup"])

    def test_conflicting_item_urls_are_not_fused(self):
        y=self.row(1,listing_price=7000,source="https://item.jd.com/123.html")
        y["sources"].append({"source":"https://item.jd.com/124.html","kind":"unread_link","captured_at":seen})
        r=self.call(self.payload(y))
        self.assertEqual(r["reference_prices"],[])
        self.assertIsNone(r["strict_comparison"])

    def test_unsupported_fields_and_private_inputs_not_echoed(self):
        y=self.row(1,txt="标价：¥88\n订单号：@private-opaque\n收货地址：八号远洋路\n联系电话：13800138000\nCookie: very-secret",
             evidence_hack="hidden-secret",region="北京市朝阳区八号远洋路",
             seller="13800138000")
        r=self.call(self.payload(y))
        s=json.dumps(r,ensure_ascii=False)
        for data in ("@private-opaque","八号远洋路","13800138000","very-secret","hidden-secret"):
            self.assertNotIn(data,s)
        self.assertEqual(r["reference_prices"][0]["amount_fen"],8800)
        self.assertIsNone(r["strict_comparison"])

    def test_privacy_explicit_context_address_refused(self):
        r=self.call(self.payload(self.row(),region="北京市朝阳区6号楼"),2)
        self.assertNotIn("6号楼",r["error"])

    def test_bad_amount_percent_and_unknown_do_not_block_other_evidence(self):
        r=self.call(self.payload(self.row(1,include=False,
            txt="标价：99～110元\n运费：待核\n好评率：98.5%\n总评价数：1200\n店铺：示例店"),self.row(2)))
        f=r["evidence_candidates"][0]["fields"]
        self.assertEqual(f["listing_price"]["state"],"unknown")
        self.assertIsNone(f["freight"]["value"])
        self.assertEqual(f["rating_bp"]["value"],9850)
        self.assertEqual(f["review_total"]["value"],1200)
        self.assertIsNone(f["positive_count"]["value"])
        self.assertEqual(len(r["strict_comparison"]["eligible"]),1)

    def test_invalid_or_old_capture_remains_visible_never_promoted(self):
        r=self.call(self.payload(self.row(1,listing_price=12900,ts="bad timestamp"),
                        self.row(2,listing_price=12200,ts="2026-12-15T07:49:00+08:00")))
        self.assertEqual(len(r["reference_prices"]),2)
        self.assertIsNone(r["reference_prices"][0]["observations"][0]["captured_at"])
        self.assertFalse(r["strict_comparison"]["eligible"])

    def test_explicit_free_shipping_not_unknown(self):
        row=self.row(1)
        row["sources"][0]["fields"]["freight"]=None
        row["sources"][0]["text"]="运费：包邮"
        r=self.call(self.payload(row))
        self.assertEqual(r["strict_comparison"]["eligible"][0]["freight"],0)

if __name__=="__main__":
    unittest.main(verbosity=2)

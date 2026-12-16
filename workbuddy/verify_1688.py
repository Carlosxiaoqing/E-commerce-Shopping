"""Run the final unpacked 0.4.0 CLI/MCP with synthetic quotes and fake 1688 transport."""
import base64
import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError, URLError
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
ZIP = ROOT / "purchase-reorder-workbuddy-0.4.0.zip"
NOW = datetime(2026, 12, 16, 8, tzinfo=timezone.utc)
SCRIPT = "skills/purchase-reorder-calculator/scripts/market_1688.py"


def make_target(quantity=1):
    return {"item": {"basis": "explicit_same_specs", "key": "测试床头靠背S",
                     "spec": "灰色｜50cm｜绒布｜海绵芯", "unit": "件", "pack_count": 1},
            "city": "北京市", "district": "朝阳区", "currency": "CNY", "quantity": quantity}


def quote(i, unit, ship, *, quantity=1):
    oid = str(987000000000 + i)
    return {
        "offer_id": oid, "sku_id": str(12345600+i), "supplier": f"测试商家{i}", "currency": "CNY",
        "city": "北京市", "district": "朝阳区", "quoted_quantity": quantity, "minimum_quantity": 1,
        "sellable": True, "shipping_available": True, "item": make_target()["item"],
        "reference_unit_fen": unit, "price": {"kind": "exact", "fen": unit},
        "freight": {"mode": "per_order", "fen": ship, "evidence": "official_quote_explicit"},
        "discount": {"mode": "none_confirmed", "fen": 0},
        "evidence": {"kind": "user_supplied_official_quote", "ref": f"测试证据{i}",
                     "identity_ref": f"测试规格{i}", "url": f"https://detail.1688.com/offer/{oid}.html?only=ignored",
                     "seen_at": (NOW-timedelta(minutes=7)).isoformat(), "expires_at": (NOW+timedelta(minutes=20)).isoformat()}
    }


def hit(i=1, **overrides):
    result = {"itemId": 987000000000+i, "skuId": 12345600+i, "source": "1688",
              "title": "测试靠背", "skuTitle": "测试50cm 灰", "currentPrice": Decimal("8.99"),
              "score": Decimal("0.997"), "quantityBegin": 2, "company": "测试商家", "unit": "件"}
    result.update(overrides)
    return result


class Suite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        with ZipFile(ZIP) as packed:
            assert packed.testzip() is None
            packed.extractall(cls.tmp.name)
        cls.script = Path(cls.tmp.name) / SCRIPT
        import importlib.util
        spec = importlib.util.spec_from_file_location("test_alibaba1688", cls.script)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def compare(self, *quotes, quantity=1, target=None):
        return self.module.run("landed", {"target": target or make_target(quantity), "quotes": quotes_as_list(quotes)}, now=NOW)

    def fixtures(self, operation="image_search", binding="test.png"):
        grant_expiry = datetime.now(timezone.utc) + timedelta(minutes=4)
        data = b"SYNTHETIC_BYTES"
        msg = {"operation": operation, "binding": binding, "expires_at": grant_expiry.isoformat(),
               "sha256": hashlib.sha256(data).hexdigest()}
        auth = {"ALI_1688_AK": base64.urlsafe_b64encode(b"x"*32+b"synthetic-key-id").decode(),
                "ALI_1688_READ_ONLY_SCOPES": operation, "ALI_1688_ATTACHMENT_ROOT": "/synthetic-not-used",
                "ALI_1688_APPROVED_REQUEST": json.dumps(msg)}
        user = {"operation": operation, "binding": binding, "recipient": "1688", "confirmed": True}
        return auth, user, data

    def test_freight_reverses_cheapest(self):
        low_list, low_final = quote(1, 899, 799), quote(2, 1000, 200)
        out = self.compare(low_list, low_final)
        self.assertEqual(out["lowest_verified"], [low_final["offer_id"]])
        self.assertEqual([p["payable_fen"] for p in out["ranked"]], [1200,1698])
        self.assertNotIn("?", out["ranked"][0]["url"])

    def test_same_total_stable_and_shared(self):
        a, b, c = quote(1, 900, 100), quote(2, 800, 200), quote(3, 950, 200)
        out = self.compare(b, a, c)
        self.assertEqual(out["lowest_verified"], [b["offer_id"], a["offer_id"]])
        self.assertEqual([p["rank"] for p in out["ranked"]], [1, 1, 3])

    def test_unknown_shipping_stays_reference_and_no_single_winner(self):
        a, b = quote(1, 100, 5), quote(2, 200, 200)
        a["freight"] = None
        out = self.compare(a, b)
        self.assertEqual(out["lowest_verified"], [])
        self.assertEqual(out["status"], "not_enough_comparable")
        self.assertIn("shipping_unconfirmed", out["reference_only_or_excluded"][0]["reasons"])
        self.assertEqual(out["reference_only_or_excluded"][0]["reference_unit_fen"], 100)

    def test_only_explicit_free_and_explicit_discount_zero(self):
        a, b = quote(1, 500, 0), quote(2, 1000, 20)
        a["freight"] = {"mode": "free", "fen": 0, "evidence": "official_quote_explicit"}
        self.assertEqual(self.compare(a, b)["ranked"][0]["shipping_fen"], 0)
        a["freight"]["evidence"] = "listing_badge"
        self.assertEqual(self.compare(a, b)["lowest_verified"], [])
        a["freight"]["evidence"] = "official_quote_explicit"
        a["discount"] = None
        self.assertIn("discount_unconfirmed", self.compare(a)["reference_only_or_excluded"][0]["reasons"])

    def test_minimum_and_quote_qty(self):
        a, b = quote(1, 500, 10), quote(2, 400, 30)
        a["minimum_quantity"], b["quoted_quantity"] = 3, 3
        out = self.compare(a,b)
        self.assertIn("minimum_not_met_or_unknown", out["reference_only_or_excluded"][0]["reasons"])
        self.assertIn("different_or_unknown_quantity", out["reference_only_or_excluded"][1]["reasons"])

    def test_verified_tiers_with_per_unit_shipping(self):
        a, b = quote(1, 400, 10, quantity=3), quote(2, 900, 100, quantity=3)
        a["price"] = {"kind": "quantity_tiers", "ranges": [{"minimum": 1,"maximum": 2,"unit_fen": 400},
            {"minimum": 3, "maximum": 5, "unit_fen": 270},{"minimum": 6, "maximum": None, "unit_fen": 260}]}
        a["freight"]["mode"] = "per_unit"
        out = self.compare(a,b,quantity=3)
        self.assertEqual(out["ranked"][0]["payable_fen"], 840)
        self.assertEqual(out["ranked"][0]["shipping_fen"], 30)
        self.assertEqual(out["ranked"][1]["payable_fen"], 2800)

    def test_tier_overlap_gap_unsorted_and_no_currency_conversion(self):
        a=quote(1, 400, 10, quantity=3)
        for ranges in (
            [{"minimum":1,"maximum":4,"unit_fen":10},{"minimum":3,"maximum":None,"unit_fen":20}],
            [{"minimum":1,"maximum":2,"unit_fen":10},{"minimum":4,"maximum":None,"unit_fen":20}],
            [{"minimum":4,"maximum":None,"unit_fen":10},{"minimum":1,"maximum":3,"unit_fen":20}],
            [{"minimum":1,"unit_fen":10}],
        ):
            with self.subTest(ranges=ranges):
                a["price"]={"kind":"quantity_tiers","ranges":ranges}
                self.assertIn("unit_price_for_quantity_unconfirmed",self.compare(a, quantity=3)["reference_only_or_excluded"][0]["reasons"])
        a["currency"]="USD"
        self.assertIn("different_or_unknown_currency",self.compare(a, quantity=3)["reference_only_or_excluded"][0]["reasons"])

    def test_destination_and_ship_to_exclusions(self):
        out_items=[]
        for field, value in (("district", "通州区"), ("city", "上海市"), ("shipping_available", False), ("sellable", None)):
            a=quote(len(out_items)+1, 400, 100); a[field]=value; out_items.append(a)
        out=self.compare(*out_items)
        self.assertEqual(out["ranked"],[])
        self.assertIn("delivery_not_confirmed",out["reference_only_or_excluded"][2]["reasons"])
        self.assertIn("not_confirmed_sellable",out["reference_only_or_excluded"][3]["reasons"])

    def test_time_future_old_expired_and_bad_timezone(self):
        for key, when in (
            ("seen_at", NOW+timedelta(seconds=1)), ("seen_at", NOW-timedelta(hours=2)),
            ("expires_at", NOW), ("seen_at", NOW.replace(tzinfo=None)),
        ):
            a=quote(1,400,100)
            a["evidence"][key]=when.isoformat()
            self.assertIn("stale_or_unknown_time",self.compare(a)["reference_only_or_excluded"][0]["reasons"])

    def test_missing_expiry_not_invented_but_recent_official_quote_eligible(self):
        a,b=quote(1,400,100),quote(2,500,100)
        a["evidence"].pop("expires_at")
        result=self.compare(a,b)
        self.assertEqual(result["lowest_verified"],[a["offer_id"]])
        self.assertIsNone(result["ranked"][0]["expires_at"])
        a["evidence"]["expires_at"]="2026-12-33T00:00:00Z"
        self.assertIn("stale_or_unknown_time",self.compare(a,b)["reference_only_or_excluded"][0]["reasons"])

    def test_coupon_unknown_eligibility_overdiscount(self):
        a, b=quote(1,500,100), quote(2,650,100)
        a["discount"]={"mode":"applicable_confirmed","fen":150,"eligibility_confirmed":False}
        self.assertIn("discount_unconfirmed",self.compare(a,b)["reference_only_or_excluded"][0]["reasons"])
        a["discount"]["eligibility_confirmed"]=True
        self.assertEqual(self.compare(a,b)["ranked"][0]["payable_fen"],450)
        a["discount"]["fen"]=900
        self.assertIn("inconsistent_discount",self.compare(a,b)["reference_only_or_excluded"][0]["reasons"])

    def test_exclude_visual_unknown_source_and_pack_diff(self):
        a,b,c=quote(1,500,100), quote(2,550,100), quote(3,600,100)
        a["item"]["basis"]="similarity"
        b["evidence"]["kind"]="platform_reference"
        c["item"]["pack_count"]=2
        out=self.compare(a,b,c)
        self.assertEqual(out["ranked"],[])
        self.assertEqual(len(out["reference_only_or_excluded"]),3)

    def test_duplicate_offers_no_conflict_selection(self):
        a,b=quote(1,500,100), quote(1,550,100)
        self.assertEqual(self.compare(a,b)["ranked"],[])
        self.assertIn("duplicate_offer_requires_consolidation",self.compare(a,b)["reference_only_or_excluded"][0]["reasons"])

    def test_drops_privacy_and_unverified_urls(self):
        a=quote(1,400,100)
        a["evidence"].update(url="https://detail.1688.com.invalid/offer/987000000001.html",
                             ref="联系电话13800138000")
        a["supplier"]="user@example.com"
        out=json.dumps(self.compare(a), ensure_ascii=False)
        self.assertNotIn("13800138000", out)
        self.assertNotIn(".com.invalid", out)
        self.assertNotIn("user@example.com", out)

    def test_gtin_check(self):
        a,b=quote(1,500,100),quote(2,600,100)
        t=make_target()
        t["item"].update(basis="gtin",key="4006381333931")
        a["item"], b["item"]=copy.deepcopy(t["item"]),copy.deepcopy(t["item"])
        self.assertEqual(len(self.compare(a,b,target=t)["ranked"]),2)
        t["item"]["key"]="4006381333937"
        self.assertEqual(self.compare(a,b,target=t)["code"],"invalid_input")

    def test_discover_zero_calls_without_scope_credential_or_consent(self):
        auth, user, _=self.fixtures()
        for env, confirm, code in (({},user,"not_enabled"),
            ({"ALI_1688_READ_ONLY_SCOPES":"image_search"},user,"authorization_missing"),
            (auth,None,"consent_required"),(auth,{**user,"confirmed":1},"consent_required"),
            ({**auth,"ALI_1688_APPROVED_REQUEST":""},user,"consent_required")):
            stub, img=MagicMock(),MagicMock()
            m=self.module.Alibaba1688(env,stub,img)
            out=self.module.run("discover",{"attachment":"test.png","consent":confirm},market=m,now=NOW)
            self.assertEqual(out["code"],code)
            img.assert_not_called(); stub.assert_not_called()

    def test_image_fake_transport_sends_only_whitelisted_query_and_cannot_rank(self):
        auth,user,data=self.fixtures()
        calls=[]
        raw={"success":True,"model":{"data":[hit(storeAmount="0",shippingPrice=0), hit(2), hit(3, source="JD"),
            hit(4, detailUrl="https://evil.invalid/"), hit(2)]}}
        def send(op,payload,identity):
            calls.append((op,payload))
            return raw
        m=self.module.Alibaba1688(auth,send,lambda name, root, digest: data)
        out=self.module.run("discover",{"attachment":"test.png","consent":user},market=m,now=NOW)
        self.assertEqual(len(out["candidates"]),2)
        self.assertEqual(len(calls),1)
        self.assertEqual(set(calls[0][1]),{"imgBase64","imageUrl","pageSize","purchaseAmount","scoreLevel","tags"})
        self.assertEqual(base64.b64decode(calls[0][1]["imgBase64"]),data)
        self.assertIsNone(calls[0][1]["imageUrl"])
        self.assertIsNone(out["candidates"][1]["stock_reported"])
        self.assertEqual(out["candidates"][0]["stock_reported"],0)
        self.assertEqual(out["candidates"][0]["price_reference_fen"],899)
        self.assertIsNone(out["candidates"][0]["shipping_fen"])
        self.assertEqual(out["lowest_verified"],[])
        self.assertEqual(self.module.run("discover", {"attachment":"test.png","consent":user}, market=m, now=NOW)["code"], "consent_required")
        self.assertEqual(len(calls),1)

    def test_1688_empty_catalog_and_invalid_schema(self):
        auth,user,data=self.fixtures()
        for raw, want in (({"model":{"data":[]}}, "no_candidates"),
                          ({"model":{"data":{}}}, "invalid_reply")):
            m=self.module.Alibaba1688(auth,lambda *x:raw,lambda *x:data)
            out=self.module.run("discover",{"attachment":"test.png","consent":user},market=m,now=NOW)
            self.assertEqual(out.get("code",out["status"]),want)

    def test_reject_paths_before_loading(self):
        auth,user,_=self.fixtures()
        for name in ("../test.png","https://example.invalid/a.png","sub/test.png","\\\\network\\test.png","no.png:forced"):
            img=MagicMock()
            m=self.module.Alibaba1688(auth,MagicMock(),img)
            d=self.module.run("discover",{"attachment":name,"consent":user},market=m,now=NOW)
            self.assertEqual(d["code"],"invalid_input")
            img.assert_not_called()

    def test_wrong_digest_no_network(self):
        with TemporaryDirectory() as root:
            (Path(root)/"test.png").write_bytes(b"not-approved")
            auth,user,_=self.fixtures(); auth["ALI_1688_ATTACHMENT_ROOT"]=root
            stub=MagicMock()
            m=self.module.Alibaba1688(auth,stub)
            self.assertEqual(self.module.run("discover",{"attachment":"test.png","consent":user},market=m,now=NOW)["code"],"consent_required")
            stub.assert_not_called()

    def test_image_strips_metadata_and_resizes(self):
        from PIL import Image, PngImagePlugin
        with TemporaryDirectory() as root:
            f=Path(root)/"test.png"
            info=PngImagePlugin.PngInfo(); info.add_text("test_sentinel", "synthetic_metadata")
            Image.new("RGBA",(1201,411), "red").save(f,pnginfo=info)
            raw=f.read_bytes()
            out=self.module._image_bytes(f.name,root,hashlib.sha256(raw).hexdigest())
            self.assertNotIn(b"test_sentinel",out)
            self.assertNotIn(b"synthetic_metadata",out)
            with Image.open(BytesIO(out)) as image:
                self.assertEqual(image.format,"JPEG")
                self.assertLessEqual(max(image.size),800)

    def test_actual_approved_folder_cannot_follow_symlinks(self):
        with TemporaryDirectory() as root, TemporaryDirectory() as outside:
            f=Path(outside)/"source.png"; f.write_bytes(b"private-data")
            (Path(root)/"test.png").symlink_to(f)
            with self.assertRaisesRegex(self.module.Stop, "attachment_unavailable"):
                self.module._image_bytes("test.png", root, hashlib.sha256(f.read_bytes()).hexdigest())

    def test_expired_grant_no_transport(self):
        auth,user,_=self.fixtures()
        grant=json.loads(auth["ALI_1688_APPROVED_REQUEST"])
        grant["expires_at"]=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        auth["ALI_1688_APPROVED_REQUEST"]=json.dumps(grant)
        stub, img=MagicMock(), MagicMock()
        m=self.module.Alibaba1688(auth,stub,img)
        self.assertEqual(self.module.run("discover",{"attachment":"test.png","consent":user},market=m,now=NOW)["code"],"consent_required")
        img.assert_not_called(); stub.assert_not_called()

    def test_detail_is_offer_level_not_checkout(self):
        oid,sku="987000000010","12345699"
        auth,user,_=self.fixtures("detail_check",f"{oid}/{sku}")
        calls=MagicMock(return_value={"model":{"bizData":{oid:{"all_info":"RAW UNTRUSTED SKU 12345699 | 包邮"}, "987000000011":{"all_info":"别家"}}}})
        m=self.module.Alibaba1688(auth,calls)
        result=self.module.run("check",{"offer_id":oid,"sku_id":sku,"consent":user},market=m,now=NOW)
        self.assertEqual(result["status"],"detail_record_found")
        self.assertIsNone(result["sku_verified"])
        self.assertIsNone(result["region_shipping_verified"])
        self.assertNotIn("UNTRUSTED",json.dumps(result))
        self.assertEqual(calls.call_args.args[:2],("detail_check",{"code":"offer_detail","bizParams":{"item_id":[oid]}}))

    def test_network_errors_no_retry_no_secrets(self):
        for err, code in ((HTTPError("https://example.invalid",401,"sensitive",{},None),"authorization_rejected"),
                          (HTTPError("https://example.invalid",429,"sensitive",{},None),"rate_limited"),
                          (HTTPError("https://example.invalid",301,"sensitive",{},None),"provider_error"),
                          (URLError("secret"),"connection_failed")):
            auth,user,data=self.fixtures()
            opener=MagicMock()
            opener.open.side_effect=err
            with patch.object(self.module,"build_opener",return_value=opener):
                m=self.module.Alibaba1688(auth,image_loader=lambda *x:data)
                out=self.module.run("discover",{"attachment":"test.png","consent":user},market=m,now=NOW)
            self.assertEqual(out["code"],code)
            self.assertNotRegex(json.dumps(out),"sensitive|secret|example")
            self.assertEqual(opener.open.call_count,1)

    def test_signed_request_fixed_gateway_fingerprint(self):
        q=self.module.signed_request("image_search",{"pageSize":1},("example123","x"*32),"1700000000","abbaabba")
        lower={k.lower():v for k,v in q.headers.items()}
        self.assertEqual(q.full_url,"https://gateway.1688.com/api/alibaba.1688.find.product/1.0.0/github")
        self.assertEqual(q.get_method(),"POST")
        self.assertEqual(lower["x-csk-sign"],"nau+M5ELtbVRVJSkS6+LCZUxHPYYwamiGDhc4MnxNh4=")
        self.assertEqual(lower["x-skill-code"],"1688-product-find")
        self.assertNotIn("x"*32,str(q.headers))

    def test_model_error_code_redaction(self):
        for message, code in (("1688_no_scope_specified","authorization_rejected"),("QosApiFrequencyLimit","rate_limited")):
            auth,user,data=self.fixtures()
            m=self.module.Alibaba1688(auth,lambda *x: {"success":False,"msgCode":message,"msgInfo":"RAW PRIVATE"}, lambda *x:data)
            out=self.module.run("discover",{"attachment":"test.png","consent":user},market=m,now=NOW)
            self.assertEqual(out["code"],code)
            self.assertNotIn("RAW PRIVATE",json.dumps(out))

    def test_mcp_messages_and_default_gate(self):
        data=[{"id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}},
              {"method":"notifications/initialized"},
              {"id":2,"method":"tools/list"},
              {"id":3,"method":"tools/call","params":{"name":"m1688_discover","arguments":{"input":{"attachment":"test.png"}}}},
              {"id":4,"method":"tools/call","params":{"name":"m1688_buy"}},
        ]
        stream=BytesIO("".join(json.dumps({"jsonrpc":"2.0",**row})+"\n" for row in data).encode())
        output=StringIO()
        self.module.mcp_stdio(stream,output,market=self.module.Alibaba1688({}))
        outputs=[json.loads(s) for s in output.getvalue().splitlines()]
        self.assertEqual(len(outputs),4)
        self.assertEqual(outputs[0]["result"]["protocolVersion"],"2025-06-18")
        self.assertEqual(len(outputs[1]["result"]["tools"]),4)
        self.assertEqual(outputs[2]["result"]["isError"],True)
        self.assertEqual(json.loads(outputs[2]["result"]["content"][0]["text"])["code"],"not_enabled")
        self.assertEqual(outputs[3]["error"]["code"],-32601)

    def test_final_zip_cli_status_no_network(self):
        env={k:v for k,v in os.environ.items() if not k.startswith("ALI_1688_")}
        output=subprocess.run([sys.executable,"-B",str(self.script),"status"],cwd=self.tmp.name,env=env,
            capture_output=True,encoding="utf-8",check=True,timeout=8)
        self.assertEqual(output.stderr,"")
        self.assertFalse(json.loads(output.stdout)["credential_configured"])

    def test_final_zip_cli_live_denied_without_credentials(self):
        env={k:v for k,v in os.environ.items() if not k.startswith("ALI_1688_")}
        p=subprocess.run([sys.executable,"-B",str(self.script),"discover"],text=True,cwd=self.tmp.name,env=env,
            input='{"attachment":"test.png"}',capture_output=True,check=True,timeout=8)
        self.assertEqual(json.loads(p.stdout)["code"],"not_enabled")

    def test_final_zip_cli_landed_honors_current_clock(self):
        now=datetime.now(timezone.utc)
        a,b=quote(1,700,200),quote(2,800,50)
        for q in (a,b):
            q["evidence"]["seen_at"]=(now-timedelta(seconds=2)).isoformat()
            q["evidence"]["expires_at"]=(now+timedelta(minutes=10)).isoformat()
        p=subprocess.run([sys.executable,"-B",str(self.script),"landed"],input=json.dumps({"target":make_target(),"quotes":[a,b]}),
            capture_output=True,encoding="utf-8",check=True,timeout=8)
        self.assertEqual(json.loads(p.stdout)["lowest_verified"],[b["offer_id"]])


def quotes_as_list(values):
    return list(values)


if __name__ == "__main__":
    unittest.main(verbosity=2)

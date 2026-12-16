"""Test the attached-image entry from the final unzipped expert. No remote requests."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib
from io import BytesIO
import json
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock
from zipfile import ZipFile

from PIL import Image, PngImagePlugin

ROOT=Path(__file__).resolve().parent
ZIP=ROOT/"1688-photo-finder-workbuddy-0.5.0.zip"
ENTRY="skills/1688-photo-finder/scripts/photo_entry.py"
WHEN=datetime(2026,12,16,10,tzinfo=timezone.utc)


class QA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.package=Path(cls.tmp.name).resolve()
        with ZipFile(ZIP) as z:
            assert z.testzip() is None
            z.extractall(cls.package)
        cls.script=cls.package/ENTRY
        sys.path.insert(0,str(cls.script.parent))
        cls.module=importlib.import_module("photo_entry")

    def setUp(self):
        self.root=self.package/"opt-in-files"
        self.root.mkdir(exist_ok=True)
        self.photo=self.root/"产品图.png"
        png=PngImagePlugin.PngInfo()
        png.add_text("private_sentinel","dont-transfer-this-metadata")
        Image.new("RGB",(1000,380),"#b14630").save(self.photo,pnginfo=png)
        self.vault=MagicMock()
        st=self.root.stat()
        self.vault.get.return_value={"credential":"s"*32+"dummy-synthetic-key", "scope":"user_submitted_photo_only",
                                     "directory":str(self.root),"device":st.st_dev,"inode":st.st_ino,"permission":True}
        self.fake=MagicMock(return_value={"success":True,"model":{"data":[
            {"itemId":981234567888,"skuId":780123456,"title":"合成候选 红靠枕","unit":"件","currentPrice":Decimal("23.50"),
             "skuTitle":"大号","quantityBegin":2,"source":"1688","score":Decimal("0.98"),"freight":0},
            {"itemId":981234567889,"skuId":780123457,"title":"合成候选 小靠枕","currentPrice":Decimal("18.00"),
             "quantityBegin":1,"source":"1688","score":Decimal("0.87")},
        ]}})
        self.addCleanup(self.safe_remove,self.photo)

    @staticmethod
    def safe_remove(path):
        path.unlink(missing_ok=True)

    def call(self, *paths):
        return self.module.find({"current_local_attachments":[str(p) for p in paths]},store=self.vault,transport=self.fake,now=WHEN)

    def test_exact_zip_manifest_default_single_attachment(self):
        manifest=json.loads((self.package/".codebuddy-plugin/plugin.json").read_text(encoding="utf8"))
        self.assertEqual(manifest["version"],"0.5.0")
        self.assertEqual(manifest["displayName"]["zh"],"1688 拍照找货")
        self.assertTrue(40<=len(manifest["displayDescription"]["zh"])<=50)
        self.assertEqual(manifest["defaultInitPrompt"],manifest["quickPrompts"][0])
        for path in manifest["agents"]+manifest["skills"]+[manifest["avatar"]]:
            self.assertTrue((self.package/path).exists())
        self.assertTrue((self.package/"启用1688-Windows.cmd").exists())
        self.assertTrue((self.package/"启用1688.command").exists())

    def test_only_image_no_text_no_link_no_city_yields_traceable_candidates(self):
        out=self.call(self.photo)
        self.assertEqual(out["status"],"found")
        self.assertEqual(out["candidates"][0]["url"],"https://detail.1688.com/offer/981234567888.html")
        self.assertEqual(out["candidates"][0]["price_reference_fen"],2350)
        self.assertEqual(out["candidates"][0]["minimum_quantity"],2)
        self.assertEqual(out["candidates"][0]["classification"],"visual_candidate_only")
        self.assertIsNone(out["candidates"][0]["shipping_fen"])
        self.assertEqual(out["lowest_verified"],[])
        self.assertEqual(out["defaults"],{"quantity":1,"city":None,"purpose":"initial_discovery_only"})
        self.fake.assert_called_once()
        op,payload,creds=self.fake.call_args.args
        self.assertEqual(op,"image_search")
        self.assertEqual(payload["purchaseAmount"],1)
        self.assertNotIn("city",payload)
        self.assertNotIn("query",payload)
        self.assertFalse("credential" in json.dumps(out) or "dummy-synthetic" in json.dumps(out))
        self.assertNotIn(str(self.photo),json.dumps(out))

    def test_photo_bytes_not_model_description_or_bystander_file(self):
        other=self.root/"未指定.png"
        Image.new("RGB",(190,190),"blue").save(other)
        self.addCleanup(self.safe_remove,other)
        self.assertEqual(self.call(self.photo)["status"],"found")
        import base64
        sent=base64.b64decode(self.fake.call_args.args[1]["imgBase64"])
        self.assertNotIn(b"dont-transfer-this-metadata",sent)
        with Image.open(BytesIO(sent)) as i:
            self.assertEqual(i.format,"JPEG")
            self.assertLessEqual(max(i.size),800)
            self.assertGreater(i.getpixel((10,10))[0],i.getpixel((10,10))[2])
        self.fake.assert_called_once()

    def test_no_preview_data_or_guessed_path(self):
        for ref in ("agent:///only-preview.png","https://test.invalid/test.png","产品图.png",""):
            self.assertEqual(self.call(ref)["code"],"attachment_not_exposed")
        self.fake.assert_not_called()

    def test_empty_and_multiple_attach_never_touch_vault_or_remote(self):
        self.assertEqual(self.call()["code"],"attachment_not_exposed")
        self.assertEqual(self.call(self.photo,self.photo)["code"],"multiple_attachments")
        self.fake.assert_not_called()
        self.vault.get.assert_not_called()

    def test_does_not_read_neighbor_authorized_root(self):
        external=self.package/"private.png"
        external.write_bytes(self.photo.read_bytes())
        self.addCleanup(self.safe_remove,external)
        self.assertEqual(self.call(external)["code"],"attachment_outside")
        trap=self.root/"trap.png"; trap.symlink_to(external)
        self.addCleanup(self.safe_remove,trap)
        self.assertEqual(self.call(trap)["code"],"attachment_outside")
        self.fake.assert_not_called()

    def test_hardlinks_are_also_rejected(self):
        alias=self.root/"linked.png"
        os.link(self.photo,alias)
        self.addCleanup(self.safe_remove,alias)
        self.assertEqual(self.call(alias)["code"],"attachment_outside")
        self.fake.assert_not_called()

    def test_modified_authorized_dir_identity_fails(self):
        self.vault.get.return_value["inode"]=-1
        self.assertEqual(self.call(self.photo)["code"],"attachment_outside")
        self.fake.assert_not_called()

    def test_unconfigured_or_missing_permission(self):
        prior=self.vault.get.return_value
        for value in (None,{**prior,"permission":False},{**prior,"credential":"invalid"}):
            self.vault.get.return_value=value
            out=self.call(self.photo)
            self.assertEqual(out["code"],"authorization_required")
            self.assertEqual(out["authorization_url"],"https://clawhub.1688.com/")
        self.fake.assert_not_called()

    def test_forged_file_suffix_rejected(self):
        malformed=self.root/"not-image.png"
        malformed.write_text("SYNTHETIC NOT IMAGE",encoding="utf8")
        self.addCleanup(self.safe_remove,malformed)
        self.assertEqual(self.call(malformed)["code"],"attachment_unsafe")
        self.fake.assert_not_called()

    def test_misbound_source_and_outside_heuristics_do_not_trigger_requests(self):
        out=self.module.find({"attachment_filename":str(self.photo)},store=self.vault,transport=self.fake)
        self.assertEqual(out["code"],"attachment_not_exposed")
        self.fake.assert_not_called()

    def test_gateway_failure_and_empty_result_no_retry(self):
        self.fake.return_value={"success":False,"msgCode":"QosApiFrequencyLimit","msgInfo":"raw-private-server-message"}
        out=self.call(self.photo)
        self.assertEqual(out["code"],"rate_limited")
        self.assertNotIn("raw-private",json.dumps(out))
        self.fake.assert_called_once()
        self.fake.reset_mock()
        self.fake.return_value={"model":{"data":[]}}
        out=self.call(self.photo)
        self.assertEqual(out["status"],"no_candidates")
        self.assertEqual(out["candidates"],[])
        self.fake.assert_called_once()

    def test_freight_path_never_ranks_listing_only(self):
        p=subprocess.run([sys.executable,"-B",str(self.script),"landed"],input='{"target":{"city":"北京市","district":"朝阳区","currency":"CNY","quantity":1,"item":{"basis":"explicit_same_specs","key":"合成","spec":"灰50厘米","unit":"件","pack_count":1}},"quotes":[{"offer_id":"981234567888","sku_id":"780123456","reference_unit_fen":2350}]}',
                         text=True,encoding="utf-8",capture_output=True,check=True,timeout=6)
        self.assertEqual(p.stderr,"")
        d=json.loads(p.stdout)
        self.assertEqual(d["lowest_verified"],[])
        self.assertIn("shipping_unconfirmed",d["reference_only_or_excluded"][0]["reasons"])

    def test_real_unzipped_cli_attachmentless_default_has_no_fake_candidate(self):
        p=subprocess.run([sys.executable,"-B",str(self.script),"find"],input='{"current_local_attachments":[]}',
                         text=True,encoding="utf-8",capture_output=True,check=True,timeout=6)
        self.assertEqual(p.stderr,"")
        d=json.loads(p.stdout)
        self.assertEqual(d["code"],"attachment_not_exposed")
        self.assertEqual(d["candidates"],[])

    def test_real_unzipped_setup_refuses_implicit_non_interactive_execution(self):
        p=subprocess.run([sys.executable,"-B",str(self.script),"setup"],input="",text=True,encoding="utf-8",
                         capture_output=True,check=True,timeout=6)
        self.assertEqual(json.loads(p.stdout)["code"],"operator_bypass")

if __name__=="__main__":
    unittest.main(verbosity=2)

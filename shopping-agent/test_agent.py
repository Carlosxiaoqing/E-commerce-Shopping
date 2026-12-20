import unittest
from datetime import datetime, timezone, timedelta

from starlette.testclient import TestClient

from pricing import Target, Quote, promotion, report, product
from server import app_for, search, results


from samples import photo, TB, ALI


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.target = Target(spec="白色", quantity=2, district="深圳南山")

    def quote(self, **changes):
        data = dict(**self.target.model_dump(),url=TB,shop="甲",match="精确同款",
                    evidence="型号和规格已核对",goods=8900,freight=0,checkout=8900,
                    source="结算页", checked_at=datetime.now(timezone.utc))
        return Quote(**(data | changes))

    def test_saving(self):
        p = promotion(8900,10000,2000)
        self.assertEqual((p["gap"],p["after"],p["saving"]), (1100,8000,900))
        self.assertEqual(promotion(8900,10000,2000,1100,0,1000)["saving"],-100)
        self.assertEqual(promotion(10000,10000,2000)["saving"],0)
        self.assertFalse(promotion(8900,10000,2000,1000)["qualifies"])

    def test_ranking(self):
        r = report(self.target,[self.quote(),self.quote(url=ALI,goods=7000,freight=500,checkout=7500),
                                self.quote(match="疑似同源",goods=1,checkout=1)])
        self.assertIn("1688 ¥75.00，淘宝 ¥89.00",r)
        self.assertLess(r.index(ALI),r.index(TB))
        self.assertIn("#### 疑似同源", r)

    def test_hold(self):
        for field in [dict(freight=None),dict(checkout=100),dict(source="客服"),
                      dict(spec="黑色"),dict(quantity=1),dict(district="北京"),
                      dict(checked_at=datetime.now(timezone.utc)-timedelta(hours=1))]:
            with self.subTest(field=field):
                self.assertNotIn("各平台最低",report(self.target,[self.quote(**field)]))

    def test_link(self):
        self.assertEqual(product(TB+"&tracking=secret")[1],TB)
        with self.assertRaises(ValueError):
            product("https://evil.com/item.htm?id=1")

    def test_inbox(self):
        with self.assertRaises(ValueError):
            search(image_name="../x.jpg")

    def test_bridge(self):
        job = search(image_base64=photo())["job"]
        with TestClient(app_for("test"),base_url="http://127.0.0.1:17868") as c:
            self.assertEqual(c.get("/job").status_code,401)
            c.headers["authorization"]="Bearer test"
            self.assertEqual(c.get("/job",headers={"Origin":"https://evil.com"}).status_code,401)
            image = c.get("/job").json()["image"]
            rows = [dict(url=TB,text="白色",thumb=image),dict(url=ALI,text="另一个")]
            self.assertEqual(c.post("/collect",json=dict(job=job,rows=rows)).json()["count"],2)
            self.assertEqual(results(job)["candidates"][0]["distance"],0)
            search(keywords="新任务")
            self.assertEqual(c.post("/collect",json=dict(job=job,rows=rows)).status_code,400)

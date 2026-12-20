"""Optional offline DOM smoke test with Playwright and Chromium."""
from pathlib import Path
from shutil import which

from playwright.sync_api import sync_playwright
from samples import photo, TB, ALI

source = Path("extension/popup.js").read_text()
action = source[source.index("function pageAction"):source.index("async function execute")]
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=which("chromium"))
    page = browser.new_page()
    page.route("**/*", lambda route: route.fulfill(content_type="text/html",body=f"""
      <input type=file accept="image/*" onchange="document.title=this.files[0].name">
      <a href="{TB}">商品1</a><a href="{ALI}">商品2</a>
      <a href="https://invalid.example/">其他</a>"""))
    for domain in ["www.taobao.com","www.1688.com"]:
        page.goto("https://" + domain)
        page.evaluate("("+action+")",photo())
        assert page.title()=="product.jpg"
        assert [r["url"] for r in page.evaluate("("+action+")", "")] == [TB,ALI]
    browser.close()
    print("Offline DOM OK")

# Synthetic single-product confirmations. No browser data from a real account.
reader = Path("checkout.js").read_text(encoding="utf-8")
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=which("chromium"))
    page = browser.new_page()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
    page.goto("https://buy.taobao.com/auction/buy_now.jhtml?x-itemid=123&token=private")
    def extract(text):
        page.set_content("<h1>确认订单</h1><div>private</div><section>" + text + "</section>")
        result = page.evaluate(reader)
        assert "private" not in str(result)
        return result

    a = extract("""付款详情 共1件商品 商品总价 ￥ 18.58 运费 ￥5
        店铺优惠 满16减3 ￥3 店铺优惠 ￥3 平台优惠 ￥0.15 红包 ￥0.15
        优惠共减 ￥3.15 合计 ￥20.43 补贴后 ￥15.43 运费险 ￥3.01
        <button onclick="document.title='bad'">立即支付 ￥20.43</button>""")
    assert a["goods"] == 1858 and a["freight"] == 500 and a["discount"] == 315
    assert a["payable"] == a["total"] == 2043 and a["item_id"] == "123"
    assert page.title() != "bad"
    b = extract("""商品总价 ¥19.40 店铺优惠 ¥7 优惠共减 ¥7.00 合计 ¥12.40
        立即支付 ¥12.40 快递 包邮 ¥0 运费险 ¥1.76""")
    assert b["payable"] == 1240 and b["freight"] == 0 and b["discount"] == 700
    for text in ["优惠后 ¥5.00 运费险 ¥1.76", "合计 ¥10 立即支付 ¥5",
                 "立即支付 ¥10 运费计算中", "预计应付金额 ¥5", "立即支付 ¥10 立即支付 ¥9"]:
        assert "error" in extract(text), text
    page.goto("https://trade.1688.com/order/confirm?offerId=456")
    c = extract("货品总价 ¥8.80 预估运费 ¥3.00 运费 ¥0.00 应付总额 ¥8.80")
    assert c["platform"] == "1688" and c["payable"] == 880 and c["freight"] == 0
    page.goto("https://item.taobao.com/item.htm?id=123")
    assert "error" in extract("立即支付 ¥10")
    browser.close()
    print("Offline checkout reader OK")

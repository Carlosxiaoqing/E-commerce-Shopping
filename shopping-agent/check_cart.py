"""Offline end-to-end exercise using the real MCP HTTP endpoint and fake stores.

Run with an otherwise idle server. No shopping sites or real accounts are used.
"""
import asyncio
import json
import re
from pathlib import Path
from shutil import which

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from playwright.async_api import async_playwright

CASES = [
    ("保温杯", "黑色 M", 1, "https://item.taobao.com/item.htm?id=123", "杯子店", 1240),
    ("收纳盒", "白色 60L", 2, "https://detail.1688.com/offer/456.html", "工厂店", 1690),
    ("笔记本", "绿色 A5", 3, "https://detail.tmall.com/item.htm?id=789", "文具店", 2700),
]


async def exercise(session, browser):
    async def call(name, **kwargs):
        result = await session.call_tool(name, kwargs)
        assert not result.isError, result.content
        text = result.content[0].text
        return text if name in ("compare", "checkout_reader") else json.loads(text)

    async def run(script, *selectors):
        handles = [await page.query_selector(s) for s in selectors]
        return await page.evaluate("args => (" + script + ")(...args)", handles)

    reader = await call("checkout_reader")
    page = await browser.new_page()
    await page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="<body></body>"))
    for title, spec, quantity, url, shop, price in CASES:
        wholesale = "1688.com" in url
        cart = "https://cart.1688.com/" if wholesale else "https://cart.taobao.com/"
        checkout = ("https://trade.1688.com/order/confirm?offerId=456" if wholesale else
                    "https://buy.taobao.com/auction/buy_now.jhtml?x-itemid=" + url.split("=")[-1])
        await page.goto(checkout)
        await page.set_content(f"确认订单 商品总价 ¥{price/100:.2f} 运费 ¥0 合计 ¥{price/100:.2f} "
                               f"立即支付 ¥{price/100:.2f}")
        target = dict(spec=spec, quantity=quantity, district="测试区")
        current = dict(**target, url=url, shop=shop, match="精确同款", evidence=title,
                       selection_confirmed=True, page=await page.evaluate(reader))
        other = dict(current, url="https://item.taobao.com/item.htm?id=222", shop="其他店",
                     page=dict(current["page"], platform="淘宝天猫", item_id="222",
                               payable=4000, total=4000, goods=4000))
        ranked = await call("compare", target=target, quotes=[other,current])
        assert "自动加购目标为编号 1" in ranked
        rid = re.search(r"比价单 `([a-f0-9]+)`", ranked)[1]
        action = await call("add_to_cart", report_id=rid, cart_quantity_before=0)
        assert action["url"] == url
        script = action["function"]
        color, size = spec.split()
        await page.goto(url)
        await page.set_content(f"""
            <h2 id=shop>{shop}</h2><span>{title}</span>
            <span id=color class="isSelected--abc">{color}</span>
            <section><div data-sku-id="sku">
              <span id=size aria-selected=true>{size}</span>
              <input id=count type=number value={quantity}>
            </div></section>
            <button id=add onclick="addProduct()">{'加入进货单' if wholesale else '加入购物车'}</button>
            <button id=pay onclick="window.paid++">立即支付</button>
            <script>
              window.added=0;window.paid=0;
              function addProduct() {{
                window.added++;
                window.cartItem = {{
                  url: location.href,
                  shop: document.getElementById("shop").innerText,
                  count: document.getElementById("count").value,
                  spec: document.getElementById("color").innerText+" "+document.getElementById("size").innerText
                }};
              }}
            </script>""")
        args = ["#add", "#shop", "#count", "#color", "#size"]
        await page.evaluate("document.title = '验证码拦截'")
        assert (await run(script, *args))["status"] == "paused_before_click"
        assert (await run(reader))["status"] == "paused_checkout"
        assert await page.evaluate("window.added") == 0
        await page.evaluate("document.title = '商品'")
        assert (await run(script, "#pay", *args[1:]))["status"] == "unconfirmed"
        await page.fill("#count", "12")
        assert (await run(script, *args))["status"] == "unconfirmed"
        await page.fill("#count", str(quantity))
        await page.evaluate("document.querySelector('#color').className='not-selected'")
        assert (await run(script, *args))["status"] == "unconfirmed"
        await page.evaluate("document.querySelector('#color').className='isSelected--abc'")
        assert await page.evaluate("window.added") == 0
        result = await run(script, *args)
        assert result["status"] == "clicked_unverified", result
        assert (await run(script, *args))["status"] == "unconfirmed"
        assert await page.evaluate("[window.added,window.paid]") == [1,0]
        verify = await call("verify_cart", report_id=rid, attempt=action["attempt"])
        added = await page.evaluate("window.cartItem")
        await page.goto(cart)
        await page.set_content(f"""
            <section><h2 id=shop>{added["shop"]}</h2>
            <div><a href="{added["url"]}" id=link>{title}</a>
            <input id=count value="99"><span id=spec>{added["spec"]}</span></div></section>""")
        v_args = ["#link", "#shop", "#count", "#spec"]
        await page.evaluate("document.title = '请完成验证'")
        assert (await run(verify["function"], *v_args))["status"] == "paused_verify"
        await page.evaluate("document.title = '购物车'")
        assert (await run(verify["function"], *v_args))["status"] == "unconfirmed"
        await page.fill("#count", added["count"])
        result = await run(verify["function"], *v_args)
        assert result["status"] == "verified", result
        assert result["quantity"] == quantity and result["url"] == url
        print(title, "offline compare, add once and cart verification OK")


async def main():
    token = Path(__file__).with_name(".local").joinpath("token").read_text().strip()
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=which("chromium"))
        async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token}, trust_env=False) as http:
            async with streamable_http_client("http://127.0.0.1:17868/mcp", http_client=http) as (rx,tx,_):
                async with ClientSession(rx,tx) as session:
                    await session.initialize()
                    await exercise(session, browser)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

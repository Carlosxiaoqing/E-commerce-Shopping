"""Run against a fresh local MCP server. Replaces the current task."""
import asyncio
import json
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from samples import photo, TB


async def main():
    token = Path(__file__).with_name(".local").joinpath("token").read_text().strip()
    url = "http://127.0.0.1:17868"
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False) as http:
        async with streamable_http_client(url+"/mcp",http_client=http) as (rx,tx,_):
            async with ClientSession(rx,tx) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {t.name for t in tools.tools} == {"search","compare","results","promotion","checkout_reader","add_to_cart","verify_cart"}
                async def call(name, **args):
                    r = await session.call_tool(name,args)
                    assert not r.isError, r.content
                    return r
                script = await call("checkout_reader")
                assert script.content[0].text.startswith("async () =>")
                from datetime import datetime, timezone
                target = dict(spec="黑色 M", district="测试区", quantity=1)
                page = dict(platform="淘宝天猫", item_id="123", payable=2043, total=2043,
                            goods=1858, freight=500, discount=315,
                            checked_at=datetime.now(timezone.utc).isoformat())
                row = dict(**target, url=TB, shop="甲", match="精确同款", evidence="确认单一款式",
                           listing_price=857, selection_confirmed=True, page=page)
                ranked = await call("compare", target=target, quotes=[row])
                assert "淘宝 ¥20.43" in ranked.content[0].text
                import re
                rid = re.search(r"比价单 `([a-f0-9]+)`", ranked.content[0].text)[1]
                current = dict(row, page=dict(page, checked_at=datetime.now(timezone.utc).isoformat()))
                args = dict(report_id=rid, current=current, cart_quantity_before=0)
                denied = await session.call_tool("add_to_cart", dict(**args, user_request="好的"))
                assert denied.isError
                action = await call("add_to_cart", **args, user_request="加购1")
                issued = json.loads(action.content[0].text)
                assert issued["status"] == "awaiting_browser"
                check = await call("verify_cart", report_id=rid, attempt=issued["attempt"])
                assert "function" in json.loads(check.content[0].text)
                view = await call("compare", target=target, quotes=[row], cart_mode="off")
                view_id = re.search(r"比价单 `([a-f0-9]+)`", view.content[0].text)[1]
                blocked = await session.call_tool("add_to_cart", dict(report_id=view_id, cart_quantity_before=0))
                assert blocked.isError
                p = await call("promotion",amount=8900,threshold=10000,reduction=2000)
                assert json.loads(p.content[0].text)["saving"] == 900
                s = await call("search",image_base64=photo())
                job = json.loads(s.content[0].text)["job"]
                assert (await http.get(url+"/job")).json()["job"] == job
                r = await http.post(url+"/collect",json=dict(job=job,rows=[dict(url=TB,text="样例")]))
                r.raise_for_status()
                assert json.loads((await call("results",job=job)).content[0].text)["candidates"][0]["url"] == TB
                report = await call("compare",target=dict(spec="白色",district="深圳",quantity=1),quotes=[])
                assert "暂无" in report.content[0].text
                print("MCP + browser bridge OK")


if __name__ == "__main__":
    asyncio.run(main())

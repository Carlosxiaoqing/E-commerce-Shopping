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
                assert {t.name for t in tools.tools} == {"search","compare","results","promotion"}
                async def call(name, **args):
                    r = await session.call_tool(name,args)
                    assert not r.isError, r.content
                    return r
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

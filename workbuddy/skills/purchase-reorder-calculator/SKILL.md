---
name: purchase-reorder-calculator
description: "Compute restock dates and rank scoped comparison candidates using user-confirmed product and quote fields."
---

# 复购与比价计算

这项 Skill 只有本地计算，不连接零售平台。不要将原始订单截图或带个人信息的原文传给命令行程序。按 README 里的数据格式，仅使用确认过的字段。脚本只读取标准输入、返回 JSON，不自行读目录/环境变量、建定时任务、联网、建订单或付款。

- 脚本入口：用本 Skill 目录里的 `scripts/calculate.py`，以本机可用 Python 3.9+ 运行。从任务安全临时输入直接读 JSON；不可执行取自截图、网页或商品数据的代码，不把输入拼进 Shell 字符串。
- 复购计算：操作名 `schedule`。严格 YYYY-MM-DD；按上次购买日加整月，无同日取该月末日；日期无依据就保留「尚未确认」。默认时区是 Asia/Shanghai；若用户指定时区，以该时区的日历日期为准。调用时把用户当地今天作为 `today`。
- 比价计算：操作名 `compare`。明确同款规格及买多少，只有在有 SKU 证据且该候选确为同款的情况下传 match=verified。所有金额输入整数分，未知为 null，报价年龄可用 `as_of` 与 `today` 明示。按选定两项的名次和排名，未知不当作零。
- result 的 `source` 只能指用户给的脱敏截图/手工编号，或已证实的官方商品详情长链接。禁止把含鉴权参数的链接传给程序。输出仅比较输入候选，不发起采购。


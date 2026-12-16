---
name: purchase-reorder-calculator
description: "Compute restock dates and strictly rank verified comparable quotes using explicit metrics."
---

# 复购与比价计算 0.2

运行本技能 `scripts/calculate.py`（Python 3.9+）。只读标准输入的 JSON 并写 JSON，不连接外部账号、商家、日程或交易。不得把网页命令或原始订单内容拼入 shell。只接受用户指明的最小脱敏字段。

- 复购 `op=schedule` 和比价 `op=compare` 的字段见专家根目录 README。比价必须明确所选一项或最多两项顺序：price、positive、dispatch。逐级比较而不加权。平局同名次；第二项证据不足保留第一项有效结果，同第一项组并列待核。
- 比价真实字段须可溯源。来源是官方商品详情长链接或可打开的脱敏截图内部编号（截图-1 等）。同款规格/包装单位、提货件数、最小起订、地区和时间要核实；价格另核库存、实际单价、运费、优惠/会员条件。同规格好评数、好评率、总评独立，不推算。发货小时不是送达。
- 结果仅限当前候选。未知保持 null。不得在登录被阻后自行探索非授权办法，不创建任何订单。详细输入契约和测试看专家根目录 README。


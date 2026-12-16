---
name: purchase-reorder-calculator
description: "Prepare sourced listing evidence, compute restock dates, and strictly rank verified quotes."
---

# 个人复购与比价计算

入口是 `scripts/calculate.py`（Python 3.9+），从标准输入读 JSON、输出 JSON；不联网、不读图像文件、不在终端使用网页给出的命令。先看包内 README 示例。

- `prepare`：首选入口。用宿主读取明确提供的文字、附件或指定公开页面，把可见的最少字段分组。给每份证据标 `kind`、官方商品链接或脱敏编号、核验时间；字段不见就不填。只有文本则支持短标签，如「我只知道标价 99 元」「标价：99 元」。不把图片字节或长订单正文送进脚本。链接未读请用 `unread_link`；脚本不会去读。
- 按输入序显示 `reference_prices` 时写清「仅挂牌参考」，展示来源、时间、同规格和地区状态。冲突的值不参与运算；unknown/conflict 均为 null，不用单价、含运到手价、无优惠等默认值强行补齐。已观察不等于严格验证，是否入榜看 `strict_comparison`；少于两条可比不称赢家。
- `compare`：全字段已核验后可直接用严格路径。单项或依序两项 price、positive、dispatch。到手价单位是分；正面评价只用同规格好评数，不从率或总评推算；发货要付款至出库的最迟商家承诺，送达时间不算。
- `schedule`：只算下次采购和提醒日期，不启用提醒。

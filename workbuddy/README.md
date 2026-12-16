# 复购与比价助手 0.3.0

面向个人补货。可从用户提供的文字、截图里的可见信息和可读的商品页整理挂牌；同口径证据齐了才做严格比价。待购清单不等于订单，最终下单与支付由用户在官方平台完成。

## 在 WorkBuddy 对话中使用

- 只知道标价可以直接说：「我只知道这条标价 99 元，先记下来」。可加其他截图或文字，不必先填二十个字段。若宿主支持看图，可直接发裁掉个人信息的商品报价图；用结果表核对系统是否误读，尤其是变体、包装和价格口径。
- 若只给链接、宿主当前读不到，专家只登记为「链接未读」并请提供截图或摘录，不声称已查网页或平台全网。
- 只说想买什么/发商品照片，可以先整理可见型号；本包没有自动匹配站外商品或电商连接器。仅在已有明确授权而且页面允许读取时使用 WorkBuddy 的宿主能力，不下载页面脚本、不上传图片到站外。
- 只要补货可给上次买的日期和商品，再说「每三个月买一次，提前 7 天」即可先计算日期；未设置实际提醒，不代下单。

## 解包自测：不需要仓库、联网或账户

在 ZIP 解压出来、包含本 README 与 `skills/` 的目录运行。以下数值是合成冒烟测试，不是任何商家报价：

```bash
printf '%s\n' '{"op":"prepare","checked_at":"2026-12-16T07:50:00+08:00","candidates":[{"platform":"京东","sources":[{"source":"报价-1","kind":"user_text","captured_at":"2026-12-16T07:49:00+08:00","text":"我只知道标价 99 元"}]}]}' | python3 skills/purchase-reorder-calculator/scripts/calculate.py
```

结果应有 `reference_prices[0].amount_fen = 9900`，来源「报价-1」和核验时间，`region_matches = null`，`strict_comparison = null`；没有「含运到手价」或「最低价」结论。此包未安装验证 WorkBuddy 的读图/网页读取入口；该冒烟只运行包内脚本。

## `prepare` 输入

顶层 `product/spec/pack/region/quantity/priorities` 不知道就留空；`checked_at` 用本次核验带时区的时间。`candidates` 每项写 `platform` 和按份拆分的 `sources`，同一商家同一商品同一规格放一组，不同商品应拆开。每份来源：

| 字段 | 写法 |
| --- | --- |
| source | 原始官方商品详情长链接或脱敏证据编号「截图-1 / 候选-1 / 报价-1」 |
| kind | `user_text` 口述／粘贴，`attachment` 是用户指定截图里可见，`authorized_page` 是已经获准且实际读取的单页，`unread_link` 是没有读到的链接 |
| captured_at | 此证据的实际核验时间（示例 `2026-12-16T07:49:00+08:00`），未知用 null；不能把截图年代或口述背景编成当前实价 |
| fields | 宿主从证据确认的已观察字段，如 `{"listing_price":9900,"seller":"甲商家"}`；金额以整数分传入。其余字段同下表。无法确认包装、运费、会员资格、发货等都不填 |
| text | 可选的少量脱敏短句，支持「标价：¥99」「包装：12支/盒」「运费：待核」「我只知道标价 99 元」等明示标签；不做通用自然语言 OCR，不接受区间或猜值 |

例如授权截图只见标价和明确规格，可传 `{"quoted_spec":"M185 黑灰","listing_price":4200}`，仍不会自动确认同款、该地区到手价、库存或优惠。同一字段来源冲突会在 `evidence_candidates[].fields` 标 conflict（值 null）；unknown 和冲突不升级为已核验。挂牌参考保持原候选顺序并列，不排名；严格比较另在 `strict_comparison`。输出 `suggested_followup` 提醒只补阻塞的几项，已给出的信息无需再写一遍。

## 核验完成后的 compare 契约

- 复购不变：`{"op":"schedule","today":"2026-12-16","last_purchase":"2026-11-30","months":3,"lead_days":7}`；若上次购买日不明填 null。结果是 2027-02-28 到期、2027-02-21 计划提醒。
- 比价顶层：`op=compare, product, spec, pack, region, quantity, priorities, checked_at, quotes`。`pack` 写销售单位（例如「12 支/盒」），`region` 只写市/区（例如「北京市朝阳区」，不要街道或人名），按用户给的同一口径。quote 的 `quantity` 对应这些销售单位。`checked_at` 和候选 `captured_at` 用带时区的时间（例 `2026-12-16T07:50:00+08:00`）；仅接受北京时间同日且不晚于本次核验的证据。
- `priorities` 例 `["price"]`、`["price","positive"]`、`["price","dispatch"]`、`["positive","dispatch"]`。顺序重要，可反过来选。不再接受 0.1 的字符串选项，否则会把好评率语义悄悄变成好评数。先比第一项，只在相同值时比较第二项；第二项缺失时，同一第一项小组并列待核，不影响其它组。完全并列保持输入顺序并共用名次。
- 每条候选字段如下。不知道就填 null，不编造值。

| 字段 | 取值 |
| --- | --- |
| platform / seller / source | 淘宝、京东、拼多多、1688；店铺；官方详情长链接或脱敏来源编号（截图-1 / 候选-1 / 报价-1） |
| match / quoted_spec / pack | verified 代表可证为指定品牌型号规格及相同包装；不确定用 candidate，不能入榜；后两者分别填证据中实际的规格和销售单位 |
| quantity / min_quantity / region / captured_at | 实际报价件数、起订量、收货市区、证据核验时间，不能沿用未证实的假定值 |
| unit / freight / discount | 全部为整数分，仅把同地同规格实际可用的单价、运费、优惠填入；0 是已证实没有该项，不是缺失 |
| price_basis / in_stock | standard 普通账号；eligible_member 明确由用户确认适用的会员价；unconfirmed 或 display_price 不做总价；库存为 true、false 或 null |
| positive_count / rating_bp / review_total / review_scope | 分别为好评数、好评率（98.5% 填 9850）、总评和口径（exact_sku；不明 unknown；还可 mixed_variants 或 shop）。好评数仅使用 exact_sku，不能以好评率/总评推算 |
| dispatch_hours / dispatch_basis | 以付款到发货的**最迟承诺**为准，填写已确定整数小时与 seller_dispatch_max；预计送达 delivery_eta、评论 review_estimate、未知 unknown 均不作发货排名 |

结果 `eligible` 是指定**第一指标**可比较的候选；`held` 的每行包含未纳入原因。同第一项且第二项不全会出现 `unresolved_secondary_groups`。少于两条可比候选不应说哪家胜出。公开标价不是实付，排名仅限输入候选，开发、验收和平台权限参见 [GitHub 工程文档](https://github.com/Carlosxiaoqing/E-commerce-Shopping/tree/main/workbuddy)。只报用户授权可见的供应商，不以任何名义执行交易。


格式参考 [WorkBuddy 官方专家文档](https://open.workbuddy.cn/docs/expert)。开发包使用无效维护地址作占位，运营上架前由维护者填公开的正确联系方式；不在包中保存私人联系方式。

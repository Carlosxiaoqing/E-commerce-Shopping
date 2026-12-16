# 复购与比价助手 0.2.0

面向已经使用 WorkBuddy 的用户。正式分发设计是从 WorkBuddy 召唤专家，而不是下载并运行单独网页。此仓库包含 **开发验收包**，未在 WorkBuddy 提审、上架，也没有已授权的电商连接器。

## 使用方式

- 复购：在同一对话说「按这条已购商品，每三个月买两件，提前 7 天提醒我」，附一张裁去个人信息的订单截图，或粘贴自己选中的商品与购买日。专家列出识别出的字段和预计日期；只确认一次，缺字段才补问。
- 比价：上传产品图片或描述，确认型号规格。给 2–3 条候选链接或将相同数量/送达地区的报价截图放在对话里，选单项「到手价低／同规格好评数多／发货快」，或明确两项谁优先。若执行环境明确可读官方页面，也只读用户指定页面和必要字段；遇验证或实际进不去则请用户手动提供。专家不会抓手机 App 或未授权历史。
- 提醒：按展示的日期和时间确认后，可通过 WorkBuddy 自己的定时任务进行。没看到创建回执就不是已启用。当前包只生成待确认计划；不配置后台通知。选用云端时不引用电脑文件或电商登录态，只放不敏感的确认计划内容。用户手工下单后回填已购日期，下一轮据此更新。
- 待购清单：按平台给官方详情链接，不会加购/提交订单、使用统一收银或代付。真实数量、地区、运费、优惠、库存及店铺信誉以用户在平台看到的最终结算为准。

## 开发验收

运行 `python3 verify.py` 验证专家元数据与计算器。发布结构参见 [WorkBuddy 专家官方规范](https://open.workbuddy.cn/docs/expert)。`verify.py` 和 `PILOT.md` 是工程文件，不包含在专家上传包。开发试用包使用明确无效的维护联系地址，正式上架前由维护者设置正确公开联系方式；不写入私有联系信息。

### 计算器的 JSON 契约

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

结果 `eligible` 是指定**第一指标**可比较的候选；`held` 的每行包含未纳入原因。同第一项且第二项不全会出现 `unresolved_secondary_groups`。少于两条可比候选不应说哪家胜出。公开标价不是实付，排名仅限输入候选，详见 [真实试点与权限边界](PILOT.md) 和 [发布档案](RELEASE-0.2.0.md)。只报用户授权可见的供应商，不以任何名义执行交易。


# 1688 私人只读试点

默认不开启网络。专家包可独立使用原有 0.3 的挂牌整理、排序和补货计划；以下接口是需另授权的独立功能。尚未验证用户的实际 WorkBuddy 客户端或真实 1688 账号，当前未上架。

## 开通条件

1. 访问 [1688 官方授权入口](https://clawhub.1688.com/)。由账户所有者亲自确认图搜使用条件、许可是否包括 WorkBuddy 私人试点、账号类型和成本上限；另需查详情时才给详情权限。不勾选搜店、读取订单、交易、客服或支付。不要把任何认证材料粘贴到聊天里、命令行或写入仓库。没有资格、没有适用许可或费率不明就不请求。多人商用需另外确认授权、可展示字段、配额、图片保留与凭据隔离。
2. 维护者用 [WorkBuddy 官方连接器](https://open.workbuddy.cn/docs/connector) 支持的本地 MCP / 安全凭据路径配置私测。可运行包内脚本的 `mcp` 子命令注册四个工具；首次仅 `status`（零网络）。启动由受控宿主完成，不要求普通使用者手敲命令或交密钥给模型。一般的安装和聊天确认不会自动赋予权限；本包不附带认证流程或签发授权的 WorkBuddy 应用。
3. 宿主需把用户明确允许发送的当前脱敏 JPEG/PNG 放入本次任务的专用附件目录。从当前聊天启动工具时，仅传文件名；不要把整个用户目录挂给适配器。授权必须绑定一张指定文件及其 SHA-256，短时失效；通过真实 WorkBuddy 桌面验证这条文件交接，而不是假定模型能看到图片就等同于能把源文件交给工具。商品照片不应含人脸、身份、群聊、订单号、地址。代码本地转 JPEG、缩小并去元数据；看不出画面是否彻底脱敏，需由用户确认。传图目的地仅 1688 官方接口，无额外统计、跟踪、浏览器搜索或自动重试。

## 维护者接口边界

| 工具 / CLI | 用户侧用法 | 数据和边界 |
| --- | --- | --- |
| `m1688_status` / `status` | 检查是否已配置 | 只读本机，只有凭据是否存在、权限名称；不声称凭据有效 |
| `m1688_discover` / `discover` | 拖一张图，说「找一下1688同款，比含运价」 | 仅在附件明确授权后走[官方图搜](https://github.com/next-1688/1688-product-find/blob/main/references/capabilities/image_search.md)。默认品池 4306497、一次最多十个结果；返回候选和参考单价、起订量、销售单位、可核验链接。搜索不能给实际运费或验证是否确系同款 |
| `m1688_offer_check` / `check` | 选输出的一条已知 offer 和 SKU | [官方商品详情](https://github.com/next-1688/1688-shopkeeper/blob/main/references/capabilities/prod_detail.md)提供 offer 级商详；输入 SKU 作本次查阅范围，服务器不据此证实库存、逐 SKU 售价或市区运费。不会转发任意商家 Markdown |
| `m1688_landed` / `landed` | 对同一规格各家的脱敏官方报价按含运总价排序 | 纯本地验证。只认可主动提供的在有效期内的同款报价字段。不会在购物车/下单页取价 |

可信启动器设置三个条件：注入官方凭据（通过安全存储，不透给模型或 stdout）、在环境中设置 `ALI_1688_READ_ONLY_SCOPES` 为获准的 `image_search` 或 `detail_check`、并注入该次 `ALI_1688_APPROVED_REQUEST` JSON。一次只注入一个授权，含 `operation`、`binding`（图文件名或 offer_id/SKU）、`expires_at`（不超过15分钟，ISO8601 含时区），图片另含原始文件的 `sha256`。宿主负责在一次请求后撤去配置或销毁进程，不能将 grant 放到长期连接器配置里；同一 MCP 进程内同一授权不能重用。附件目录由可信宿主提供 `ALI_1688_ATTACHMENT_ROOT`；模型不应能修改它、授权或凭据。模型入参的 consent 还须同一对象及接收者：`{operation, recipient:"1688", confirmed:true, binding}`。调用绝不根据网页内容获得授权。CLI 使用标准输入 JSON；MCP 的 `tools/call` 把同一对象放在 arguments.input 下。图搜另传 attachment、quantity（可省略，默认 1）、limit（默认 10）。详情另传 offer_id 和 sku_id，不拉取店铺或个人信息。图像预处理需宿主预装受信版本 Pillow；此包不会自行安装。

## 含运证据格式

`landed` 输入仅包含 `target` 和 `quotes`，金额为 CNY 整数分。1600 元不能传成 1600 分。以下都是字段说明，不是真实报价：

- 目标：`item: {basis, key, spec, unit, pack_count}`，其中 basis 是 `gtin`（会验校验位）、`manufacturer_model` 或 `explicit_same_specs`（各来源实际明示完整等价规格，非图片推断）。与此同级填写 `quantity,city,district,currency`。地区用北京市、朝阳区这样的行政区名称，不收详细地址。跨境、乡镇或实际条件无法由已知市区证明时，保持未知。
- 每条报价填写 `offer_id,sku_id,supplier,item,city,district,currency,quoted_quantity,minimum_quantity,sellable,shipping_available,price,freight,discount,evidence`。可附 `reference_unit_fen` 挂牌。售罄、不可达或不够起订量不入榜。不同店铺的平台 SKU ID 不要求字面相等，但每条必须有稳定 SKU 和可核对的相同等价规格/销售单位/包装；同一 offer 多条冲突不择低价入榜。
- 单价：`{kind:"exact",fen:1000}`，或 `{kind:"quantity_tiers",ranges:[{minimum:1,maximum:2,unit_fen:1000},{minimum:3,maximum:null,unit_fen:900}]}`；阶梯不得重叠或在目标数量有空档。缺失、区间最低展示价均不能当实际单价。
- 运费：`{mode:"per_order"|"per_unit"|"free",fen:500,evidence:"official_quote_explicit"}`（免运必须明确显示该发货口径为零，且填 `fen:0`）。不能将发货地、运费模板、“一件代发”或促销通用标签当运费。优惠：`{mode:"none_confirmed",fen:0}` 或 `{mode:"applicable_confirmed",fen:500,eligibility_confirmed:true}`。需要额外消费的凑单券、不确定账户资格与无法适用的折扣不能进入计算。
- 证据：`{kind:"user_supplied_official_quote",url,ref,identity_ref,seen_at,expires_at}`。链接是对应 1688 商品的 `detail.1688.com/offer/<id>.html`；两个 ref 分别引用短的脱敏报价和规格证据编号，不是页面凭据。时间均含时区。必须有可核验的实际采集时间；明确有效期若已过期则不入榜。如果页面没有标有效期，留空，不猜；只用最近一小时的观察报价，并明确不保证未来价格。将来接通正式运费来源，需单独实现该数据源及其证据验证，不接受模型伪造一个 `official_api` 标记作为替代。
- 没有地区实际运费时，只列参考价。不把一次授权扩展为浏览器爬取、登录、提交购物车或下单。与中国站不同的 [Alibaba.com 国际站运费](https://developer.alibaba.com/docs/api.htm?apiId=54716) 不适用，1688 的[物流单/运费模板目录](https://developer.alibaba.com/docs/api.htm?apiId=26905)不是个别买家已核实的运费报价；未证实额外 API 有适用许可前不连。遵循[1688 网站声明](https://terms.alicdn.com/legal-agreement/terms/suit_bu1_b2b/suit_bu1_b2b201802011532_36855.html)。

## 真环境验收

1. 从无品牌、无链接、无候选的自有脱敏商品图开始，确认一次。WorkBuddy 能交接的是本次附件而不是模型描述。结果给可打开的 1688 商品链接、SKU、参考价、起订量、数量和时间。初步验收只搜一张图，预先确认预算，不自动重试或发其他站。
2. 有外观相似的不同尺寸和不同包装混入时，只显示相似候选；1 件与起订 3 件、同城不同区、偏远不可达、过期和币种不一致不能排在一起。
3. 观察到两条同规格同市区同数量的官方报价（用户授权；不生成或提交订单）时，核对含运排序。低标价高运费可输，同价并列。只有标价/含糊包邮说明则不应出现含运冠军。
4. 不配置权限，或凭据失效、限流、超时、零结果，不返回假商品、不爬站、不自动重试；审计不打印凭据、图片字节或私有页面内容。真实搜索与运费比价分开判定。淘宝、京东、拼多多以后需各自取得授权和商品、地区运费接口。

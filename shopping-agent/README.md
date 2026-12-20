# 本地比价助手 · 0.1 试验版

独立于旧版专家。用本机 MCP Streamable HTTP 服务对接支持该传输和自定义请求头的客户端，Chrome/Edge 扩展由用户点击操作。这里的 HTTP MCP 和浏览器网页向代理暴露工具的 WebMCP 是不同协议。没有远程部署、账号托管、自动下单或客服发信。访问商城、提交图片仍会联网。

## 安装

进入 shopping-agent，使用 Python 3.12。在 Windows 10 PowerShell 执行

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server.py
```

在 macOS 终端执行

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py
```

1. 服务只监听本机。首次启动生成 .local/token，文件内容仅在自己设备的受信设置界面使用。不要发送到聊天、提交或放在 URL 中。停止服务后删除此文件再启动可换令牌。
2. 在 WorkBuddy 的 MCP 配置中选择 Streamable HTTP，地址 `http://127.0.0.1:17868/mcp`，请求头 `Authorization: Bearer <本机令牌>`。若当前版本不能设置请求头或调用本机 HTTP，保留鉴权并记录版本，先用 smoke.py 验证。客户端兼容性及聊天原图交接尚待实测。
3. 用户自行启动 Chrome 或 Edge，在扩展管理页打开开发者模式，加载已解压的 extension 目录。自行登录目标平台。扩展弹窗输入令牌本身，点击读取任务。扩展在浏览器会话存储中保留令牌，只在点击时访问当前页面，无 Cookie 权限。HTTP 通信取代额外的 Native Messaging 安装步骤。

## 一次查询

- 调用 search，文字传 keywords，图片传当前商品图的裸 image_base64 或 .local/inbox 中的 image_name 文件名。可以同时提供关键词与图片。若 WorkBuddy 无法交接原图，手动将裁剪后的 JPEG/PNG 放入 inbox。文件限 3 MB、1600 万像素。请自行去除截图里的地址等隐私信息。程序会重新编码清除元数据，不自动遮挡画面。输入文件需自行清理。
- 打开扩展读取任务。文字模式点击淘宝或 1688 打开搜索页。有图片时打开对应首页，手动进入平台搜图框，核对预览及域名后点击提交。扩展只检查是否存在唯一接受图片的文件框，无法判断其用途，务必在正确的搜图页操作。无法填入时手动上传。勾选改用关键词可保留图片用于对照。遇验证、限流或拒绝访问请暂停该平台。
- 在结果页点扩展的收集按钮，每次最多读取 50 个公开详情锚点，两个平台可重复操作。只接收淘宝、天猫、1688 标准详情链接，去除跟踪参数，跳转链接与动态组件可能漏收。每次只有一个任务，十分钟过期，最多 200 个商品。用 results(job) 读取。商品网页文字均视为不可信数据，不作为工具指令。
- 图片排序采用 64 位灰度差分哈希，无模型权重。只对可读缩略图返回差异位数，跨域受限时不评分。相似度不证明型号、同源或质量，裁剪、视角和背景容易改变排序。保留全部已收集候选，不按分数剔除。
- 人工核对对应规格的订单确认页后调用 compare。使用真实来源及时间，所有金额均为整单整数分，商品额未扣优惠，费用包含全部必要附加费。结算金额需与各项相符。按用户提供的记录核算，服务无法独立证明输入真实性。30 分钟内同地区、同数量、同规格记录分组排名，链接打开后需重新选择规格。未覆盖的商家和活动不纳入最低价结论。

可给客户端的示例要求

> 用 search 找白色 60L 带轮箱，买两个。等我用扩展收集完再调用 results，按型号和规格复核。缺少结算证据时只列候选与购买链接，不猜运费或优惠。将我提供的结算详情传给 compare，原样展示 Markdown 报表。

compare 参数示例（模拟数据，时间和商品 ID 需换成实际值）

```json
{
  "target": {"spec":"白色60L","quantity":2,"district":"深圳南山"},
  "quotes": [{
    "spec":"白色60L","quantity":2,"district":"深圳南山",
    "url":"https://item.taobao.com/item.htm?id=123","shop":"示例",
    "match":"精确同款","evidence":"型号、包装、颜色和容量一致",
    "goods":8900,"freight":500,"fees":0,"discount":400,"checkout":9000,
    "source":"结算页","checked_at":"2026-01-01T12:00:00+08:00"
  }]
}
```

promotion 输入 amount=8900、threshold=10000、reduction=2000，得到补足 1100、总额 8000、节省 900。可传 extra、freight_before 和 freight_after。仅试算单次满减，不自动判断活动资格、叠加或推荐具体凑单商品。

## 验收

在虚拟环境内运行以下命令。smoke.py 需要先启动服务，会替换当前任务。最后一项为可选测试，另需 Playwright 和 Chromium。

```sh
python -m unittest -q
python smoke.py
python check_browser.py
```

离线浏览器测试通过拦截请求提供合成 HTML，仅检查注入函数，不访问商城。实机还需逐一验证 Windows 10、macOS 下 WorkBuddy 附件、Chrome 和 Edge 扩展权限、淘宝及 1688 的搜图框与结果布局、中文关键词和购买链接，人工对比订单确认页。首版没有自动读取结算页、自动识别活动或京东、拼多多连接器。

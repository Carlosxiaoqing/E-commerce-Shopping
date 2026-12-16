# WorkBuddy 试点：先在淘宝验收一条，再接平台

## 首次真实可用验证

前提：用户已能在 WorkBuddy 创建或召唤该专家、使用支持附件的任务对话。先跑脱敏截图路线，不强求商家开放后台。

1. 用户自选同款消耗品及淘宝一条已收货、未退的订单。在平台前台仅裁剪商品、规格、件数和交付/购买日期，遮住收货人、电话、地址、订单号和支付信息。在 WorkBuddy 对话添加截图；同一句话指定采购周期与提前天数。
2. 验收 OCR 与人工回看一致、不制造缺失项；计划日期按完整公历月推算，候选信息和确认按钮或明确确认文案足够。
3. 用另一张当前商品的同规格、同数量结算报价或用户明确提供的合法商品详情链接验证。未知运费写未知且暂不排名，另一规格仅候选。确认点击只打开官方详情，不逾越加购、下单、付款。
4. 用户确实希望启用后，使用 WorkBuddy 原生〔定时任务〕新建单个测试项。手动〔立即运行〕看运行记录与首个回执，不触发买卖。确认云端配置没有电脑路径/电商登录态；本地离线时不承诺按时。手机是否收到以实测的 WorkBuddy 模式和绑定为准，不能把一般手机通知说成云端一定推微信。验收后关掉临时任务；若需要继续真实提醒另设本人确认的任务。此开发包尚未做这一步，也没有触发真实通知、订单或扣款。

## 真正自动查订单，是下一阶段

- [淘宝开放平台买家订单 API](https://developer.alibaba.com/doc2/apiDetail.htm?apiId=45) 文档存在，需授权，文档范围最多近三个月。先在官方控制台确认**目标应用与主体确实获准调用**且数据用途允许；未证明新个人应用能直接申请。OAuth 由本人在官方页面完成，凭证不输入聊天，后续仅构建只读连接器。任何真实账号必须另行征得本人明确同意。
- 获准后做最小读一次：固定一个结完单的测试商品与短时间窗，从返回只取需要的商品/规格/件数/日期，在用户可控环境比对其官方前台；不保存完整响应和凭证；撤销授权后再次读取应失败并退回手工分享。测试不通过就不宣传“自动导历史”。
- 若个人淘宝接口拿不到权限，保留截图及用户主动复制路线，不找未授权逆向 API，不把登录后的页面自动化当通用后台权限。若业务是企业采购，可单独评估 [京东工采通](https://static-iop.jd.com/) 或官方 [1688 特定采购方案](https://aop.alibaba.com/) 的主体、商品池及权限；不要拿企业能力套个人账户。

## 官方边界

- [WorkBuddy 专家](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Expert-Center)：专家本身不会额外取得系统权限。
- [WorkBuddy 内置浏览器](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Right-Sidebar)：支持在该浏览器本人登录后保持会话；不能用本机其他 App 的会话。必须遵循网站访问和自动化限制。
- [WorkBuddy 连接器](https://open.workbuddy.cn/docs/connector)：授权是现有服务的权限组合，平台要先有合规接口；此版本无宣称存在的零售连接器。
- [WorkBuddy 定时任务](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Automation-Guide)：本地与云端不同，云沙箱不访问本机文件，原生云定时任务不支持企业微信推送。
- [iOS 文件系统](https://developer.apple.com/library/content/documentation/FileManagement/Conceptual/FileSystemProgrammingGuide/FileSystemOverview/FileSystemOverview.html) · [Android 应用沙盒](https://developer.android.com/guide/components/fundamentals)：互相隔离。手机 App 也需要网站授权 API、其他 App 显式分享或用户自己选素材。App 可以改善拍照体验，不能解决权限。



## 0.2 的验收口径

独立比较到手价、好评数、出库承诺，或者先比第一项再破同值；旧的两项总名次不再采用。评价截图须能证明同规格好评数，不能从总评、好评率或历史发货评论推算。复核同地区、实付优惠/会员条件及起订量，不能补零。已有 10 个真实案例的私人审计只作为回归输入：维持当时截面，不重复登录或对外发询价。



## 0.3 首次现场验证

先让宿主读 1 张裁去个人信息的商品报价图，核对每个字段的出处。只看见标价，则输出挂牌参考和证据时间，严格榜保持空；再补按同一规格及配送市区的脱敏结算截图，检查明确的零运费不会误当未知。以获准用户能看到的实际内容为准，不以脚本 mock 冒充宿主视觉验证。链接读不到时不探测接口，不登录代搜，用用户主动提供的截面。

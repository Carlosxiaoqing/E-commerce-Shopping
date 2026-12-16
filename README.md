# E-commerce Shopping

优先提供 WorkBuddy「复购与比价助手」：用户通过聊天提交裁剪过的订单截图、商品图或候选链接，核对复购日期与有限范围的同款报价。付款去各官方平台自行完成，不提供无限制平台爬取、跨 App 读单或统一付款。

版本 0.3 是符合公开专家结构的开发验收包，尚未在 WorkBuddy 上架，尚未接真实电商 API。已用合成独立用例验证排序与证据规则，并复跑此前真实样本；缓存资料仍不足以判断跨平台赢家。

- [专家开发与验收](workbuddy/README.md)
- [最小在线试点与四方权限边界](workbuddy/PILOT.md)
- [开发验收 ZIP](workbuddy/purchase-reorder-workbuddy-0.3.0.zip)

- [0.3.0 验收与发布档案](workbuddy/RELEASE-0.3.0.md)
- [ZIP 校验值](workbuddy/SHA256SUMS)

新版本可从截图中的可见字段、短标签文本或已经获准且实际读取的页面先整理挂牌参考价，未知和冲突不进严格榜。只有链路真实可用时才称已读取，未接 WorkBuddy 原生实测或电商连接器。

不要向本仓库提交实际订单、账单截图、个人数据或密钥。


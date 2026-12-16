---
name: 1688-photo-finder
description: Use when the current message in the 1688 Photo Finder Expert contains a product photo or when the user asks to search 1688 by image. Find candidates before asking for quantity or region.
---

# 1688 单图入口

- 当前消息有且仅有一张用户上传的图片：立刻运行 `scripts/photo_entry.py find`。这一条消息不需要文字、候选 URL、标题、规格、数量或地区。
- 参数用 JSON 标准输入：`{"current_local_attachments":["<当前附件的真实绝对文件路径>"]}`。不要把尖括号样例原样传入。必须是 WorkBuddy 从当前这条消息确认的附件路径；不要用 Bash 搜目录，不要把模型看到图、截屏、文件名或用户历史文件当作这个路径。若宿主只给图像预览，传空列表。使用工作区中已授权的本地 Python 3 + Pillow。无可信路径、无本机凭据或无权限，只报告代码返回的阻塞，不能替换为旧的挂牌比较、更不能补写虚假候选。
- 输出平台、当前 1688 样本、参考单价和起订、商品链接；规格证据欠缺只列相似。未问含运，不询问地区。有明确含运需求且候选已列出后，才按需确认目标 SKU/规格、市区、购买件数与可见官方报价，再用 `scripts/photo_entry.py landed`；契约见工程文档。
- 初始默认 1 仅用于搜候选，绝不是起订条件已满足。程序从系统凭据库取本项目授权，不从聊天读取或输出；仅对当前已授权图使用只读接口，无自动登录、下单、发消息或网页兜底。

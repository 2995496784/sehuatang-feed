# 98堂[原色花堂]「新作预告」RSS

sehuatang.net 论坛搜索「新作预告」的 RSS 2.0 订阅源，剔除标题包含
「动态」的帖子，共 30 条。

订阅地址：https://2995496784.github.io/sehuatang-feed/feed.xml

## 更新方式

站点对数据中心 IP（包括 GitHub Actions 服务器）有机器人验证，
无法由 GitHub 直接抓取。因此改为由 Muse 每周三上午 9 点（北京时间）
用浏览器抓取搜索结果、生成 `feed.xml` 并提交到本仓库，
GitHub Pages 从 main 分支静态发布。抓取失败时隔 5 分钟重试一次。

`generate_feed.py` 是等价的本地生成脚本（Python 3.10+，无第三方依赖），
在能正常访问站点的网络环境下可直接运行：

```bash
python3 generate_feed.py --output feed.xml
```

默认剔除标题含「动态」的帖子并翻页凑满 30 条；
`--exclude-title ''` 可关闭过滤。

> GitHub Pages 是公开地址，知道链接的人都能看到 feed 的标题列表。

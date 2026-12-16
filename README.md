# 98堂[原色花堂]「新作预告」RSS

把 sehuatang.net 论坛搜索「新作预告」（按最后回复排序）的结果页做成
RSS 2.0 订阅源，每小时自动更新一次，可订阅到任意 RSS 阅读器。

## 为什么不用原始搜索链接直接抓

原始链接里带 `searchid`，那是 Discuz 服务端的搜索缓存 ID，会过期。
脚本每次都从稳定的入口重新搜索：

```
https://sehuatang.net/search.php?mod=forum&srchtxt=新作预告&searchsubmit=yes
```

站点会重定向到带新 `searchid` 的结果页，脚本解析结果生成 `feed.xml`
（标题、帖子链接、作者、版块、发布时间、摘要、回复/查看数；
用帖子 tid 做 guid 去重）。

**标题过滤**：默认剔除标题包含「动态」的帖子（例如「女优动态」类帖子）。
为了不让过滤把 feed 变短，脚本会继续翻后面的结果页（最多 3 页），
凑满 30 条为止。调整过滤词：

```bash
# 剔除标题含「动态」或「合集」的帖子
python3 generate_feed.py --exclude-title 动态 --exclude-title 合集
# 不过滤
python3 generate_feed.py --exclude-title ''
```

## 部署到 GitHub Pages（推荐，免费、地址固定）

1. 在 GitHub 新建一个仓库（公开或私有均可，Pages 对私有仓库需要付费计划，
   免费账号请用公开仓库），把本目录所有文件推上去（包括 `.github/`）。
2. 仓库 **Settings → Pages → Build and deployment → Source** 选择
   **GitHub Actions**。
3. 打开 **Actions** 标签页，手动运行一次 **Update RSS feed**
   （或等它整点自动跑）。
4. 订阅地址就是：

   ```
   https://<你的GitHub用户名>.github.io/<仓库名>/feed.xml
   ```

之后每小时自动重新抓取并发布，阅读器里订阅上面这个地址即可。

> 注意：GitHub Pages 是公开地址，知道链接的人都能看到这份 feed 的标题列表。
> 介意的话可以改用下面的自托管方式，或给仓库起一个不显眼的名字。

## 本地 / 服务器 / NAS 运行

只需要 Python 3.10+，无第三方依赖：

```bash
python3 generate_feed.py --output /var/www/html/feed.xml
```

用 cron 每小时跑一次，再用任意静态文件服务器把 `feed.xml` 暴露出去即可。

可选环境变量：

- `SEHUATANG_COOKIE`：如果将来论坛搜索需要登录，把登录后的 Cookie 放在
  这里（GitHub 上用 Actions Secret，不要写进代码或仓库）。
- `FEED_URL`：feed 自身的公开地址，写进 `atom:link rel="self"`。

## 换关键词

```bash
python3 generate_feed.py --keyword 配信预告 --output public/feed.xml
```

在 GitHub Actions 里改 `.github/workflows/update-feed.yml` 中
`generate_feed.py` 那一行的参数即可。

## 故障排查

- 脚本解析不到任何条目时会以非零状态退出，并且**不会覆盖**上一份
  `feed.xml`；在 Actions 里表现为该次运行失败、线上 feed 保持旧版本。
  常见原因是站点改版或加强了访问校验，先手动打开搜索入口确认页面正常。
- 页面显示的日期是发帖时间（搜索页不单独显示最后回复时间），老帖被
  回复顶到前面时 `pubDate` 不变，阅读器靠 guid 判断新旧。
- 搜索是全文匹配，结果里可能混有标题不含「新作预告」但正文提及的帖子，
  这与网页搜索结果一致。

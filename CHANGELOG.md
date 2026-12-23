# 更新日志


## v1.1.0 (2026-12-23 助手四D组)
- 新增独立模块 crawlcore/extract_plus.py：站点地图 map（sitemap发现+路径过滤+robots允许/拒绝标注，不抓正文）、结构化抽取模板 template（article/product/list/table/links，价格正则诚实标注）、失败重试退避（429/5xx/网络重试，robots/401/403/404永不重试）、爬取报告（成功率/状态码/深度/词数/错误分类 Markdown）。
- crawl/batch/extract 加 --retries/--report；GUI「站点地图」「爬取报告」按钮。尊重 robots 与限速不变。测试 21→25 全过。

## v1.0.0
- 新建小狗抓取：单页/批量/整站 BFS 爬取，sitemap 发现解析。
- HTML→干净 Markdown（标题/链接/图片/表格/代码块/列表/引用），结构化 JSON 抽取。
- 礼貌与安全：遵守 robots.txt（拒绝则不抓）、限速、深度/页数/同域限制、
  只允许 http/https、默认拒绝内网地址防 SSRF（--allow-local 仅自检）。
- 本地缓存与增量：ETag/Last-Modified 条件请求 + 内容哈希，未变跳过。
- CLI（crawl/batch/sitemap/extract/demo）+ tkinter GUI，深浅色。
- 纯标准库，无广告、无捆绑、无会员；不绕付费墙/登录。

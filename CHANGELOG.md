# 更新日志

## 未升版优化（2026-12-23 助手四 feed 轮，小优化不升版，仍 v1.1.0）
- 新增独立模块 crawlcore/feed_plus.py：feed 命令（页面声明的 RSS/Atom/RDF/JSON Feed 发现+归一化解析，日期转 UTC、XXE 拒绝、守 robots/限速、不猜路径；--urls-only/--file）、extract --citations 编号引用、crawl/batch --dedup 精确+近重复去重（丢弃明说）、--format jsonl/csv 导出。
- 调研见 RESEARCH.md 本轮节（trafilatura/feedscout/feedparser/Crawl4AI/Scrapy/Firecrawl 等，只学优点自写）。测试 33→43 全过，CLI 真跑 feed/citations/dedup/jsonl/csv/demo。仍无 JS 渲染、不绕反爬/付费墙/登录；GUI 未加本轮按钮（CLI 先行）。

## 未升版优化（2026-12-23 晚，小优化不升版，仍 v1.1.0）
- 新增独立模块 crawlcore/rag_plus.py：标题感知 RAG 分块 chunk（标题路径/token 估算/代码块不切断）、BM25-lite 聚焦 extract --query、llms.txt 发现解析 llms 命令（守 robots）、JSON-LD 抽取 jsonld、YAML frontmatter 导出 extract --frontmatter；GUI 加「llms.txt」「RAG分块」。
- 礼貌协商：请求带 Accept: text/markdown，站点自愿返回 Markdown 时直接成页（链接照常抽）；429/503 遵守服务器 Retry-After 退避（上限 120s）；crawl 加 --include/--exclude 路径过滤；URL 规范化去掉 utm_*/fbclid/gclid 等跟踪参数防重复抓；无 <title> 时用首个 H1 兜底。
- 调研见 RESEARCH.md 本轮节（Firecrawl/Crawl4AI/Jina/Crawlee/Defuddle/llms.txt 等 30+，只学优点自写）。测试 25→33 全过。仍无 JS 渲染、不绕反爬/付费墙/登录。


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

# 调研：网页转 AI 数据同类软件（2026-12-22 联网 + GitHub 搜索）

原则：只学优点、全部自写代码；不复制源码。Firecrawl 核心为 AGPL-3.0、
Crawl4AI/Jina Reader 为 Apache-2.0、trafilatura 为 Apache-2.0、Scrapy 为 BSD、
Mozilla Readability 为 Apache-2.0——本项目均未引入其代码，只借鉴公开的功能思路，
因此无许可证传染问题；出处保留在本文件。

## 1. Firecrawl（重点，github.com/firecrawl/firecrawl，云 API + 开源核心）
- 搜了什么：官网/GitHub README、API 文档介绍，scrape/crawl/map/search/extract 五端点。
- 抽什么优点：① 四个动词的产品形态（单页 scrape、整站 crawl、URL 发现 map、结构化 extract）
  非常清晰；② 输出 LLM-ready Markdown + 结构化 JSON + 元数据/链接，一次给全；
  ③ crawl 不依赖 sitemap、靠链接发现，带深度上限；④ 变更追踪/缓存思路。
- 落地什么：CLI 的 crawl/batch/sitemap(=map)/extract 四个动词；单页一次返回
  markdown+title+links+images+metadata；BFS 链接发现爬取 + 深度/页数上限；
  ETag/哈希增量对应其 change tracking 的本地版。
- 没做什么：JS 渲染、代理/反反爬、截图、PDF 解析、LLM 语义抽取、云端托管——
  要么违背纯标准库，要么涉及绕过访问限制，明确不做（见 README 短板）。

## 2. Crawl4AI（github.com/unclecode/crawl4ai，Apache-2.0）
- 搜了什么：GitHub README、PyPI 页，Markdown 生成与抽取策略。
- 抽什么优点：① Clean/Fit Markdown——去掉菜单页脚样板再给 AI；② 表格/代码块/标题
  结构保真；③ 无需 LLM 的结构化抽取（CSS/XPath schema）；④ 本地自托管、无 Key。
- 落地什么：去噪后 Markdown（导航/侧栏/页脚剔除）、表格/代码块/嵌套列表保真转换、
  无 LLM 的规则式结构化 JSON、无 Key 纯本地。
- 没做什么：Playwright 浏览器渲染、BM25/LLM 内容过滤、引用编号、chunking 分块——
  v1 先把确定性抽取做稳，分块可后续加。

## 3. trafilatura（trafilatura.readthedocs.io，Apache-2.0）
- 搜了什么：官方文档功能页、PyPI，抽取级联与输出格式。
- 抽什么优点：① 正文+元数据（标题/作者/日期/站点/语言）一起抽；② sitemap/feed 发现；
  ③ 礼貌下载队列（默认请求间隔）；④ TXT/Markdown/JSON 多格式；⑤ 规则抽取失败有兜底。
- 落地什么：元数据抽取（author/date/og:*/lang/canonical）、sitemap 发现、
  默认 0.5s 限速、md/json 双格式；正文候选不达标时退回整页 body 的兜底。
- 没做什么：语言检测、评论抽取、XML-TEI 输出、并行下载——非核心，后续再说。

## 4. Mozilla Readability（Firefox 阅读模式算法，Apache-2.0）
- 搜了什么：算法讲解（unlikely 候选剔除、class/id 权重、链接密度、父节点传播）。
- 抽什么优点：① 先删 sidebar/comment/footer/share 等 unlikely 节点；② 段落按
  长度/标点打分并向父容器传播；③ 链接密度高的块降权（导航不是正文）。
- 落地什么：_prune() 按标签+class/id 关键词去噪；_choose_main() 用
  「文本量 - 2×链接文本量」给 article/main/section/div 打分选正文容器。
  （按公开算法思路自写简化版，未移植其 JS 代码。）
- 没做什么：完整的兄弟节点合并、多轮放宽重试、JSON-LD 优先元数据——简化版够用，
  复杂版式短板已在 README 明说。

## 5. Scrapy（doc.scrapy.org，BSD）
- 搜了什么：官方 settings 文档（ROBOTSTXT_OBEY、DOWNLOAD_DELAY、DEPTH_LIMIT、
  AutoThrottle、去重、HTTP 缓存）。
- 抽什么优点：① 礼貌爬取是默认项而非可选项；② 深度/页数双上限保证终止；
  ③ URL 去重；④ 诚实 User-Agent；⑤ HTTP 缓存。
- 落地什么：robots 默认遵守且不可关（CLI 不提供关闭开关）、delay 限速、
  max_depth/max_pages、同域限制、visited 去重、标识性 UA、本地缓存。
- 没做什么：异步高并发、中间件/管道体系、重试中间件——单线程顺序抓取更礼貌，
  速度短板明说。

## 6. Jina Reader（r.jina.ai / github.com/jina-ai/reader，Apache-2.0）
- 搜了什么：产品页与评测，URL 前缀转 Markdown、JSON 模式、缓存。
- 抽什么优点：① 零学习成本的单页转 Markdown；② 同一内容可切换 Markdown/JSON；
  ③ 重复 URL 走缓存。
- 落地什么：extract 单页一条命令出 Markdown、--format json 切换、缓存增量。
- 没做什么：云端服务、搜索端点、图片 caption、选择器定制——本地工具不需要。

## 结论
小狗抓取 = Firecrawl 的动词形态 + Crawl4AI 的干净 Markdown + trafilatura 的
元数据/sitemap + Readability 的去噪打分 + Scrapy 的礼貌约束 + Jina 的单页易用，
全部纯标准库自写；JS 渲染与反爬绕过明确不做并写进短板。

## v1.1 轮换调研（2026-12-23 助手四D组，网络+GitHub，只学优点自写）
- Firecrawl（AGPL/云）：map 先发现 URL 再定范围、crawl 限深限页、extract 结构化 schema、重试退避、robotsBlocked 明示 → 落地 map+模板+重试+报告；没做 JS渲染/代理/反爬绕过（故意不做）。
- Crawl4AI（Apache-2.0）：fit Markdown 去噪、CSS/XPath/LLM schema 抽取 → 学模板字段裁剪；没做 Playwright 渲染与 LLM 抽取。
- Scrapy（BSD）：ROBOTSTXT_OBEY、限速、重试中间件、统计 → 学重试分类与报告；没做异步并发（礼貌优先）。
- trafilatura（Apache-2.0）：正文/元数据/sitemap → 已有抽取之上补 table/list 模板。
- Readability/Jina Reader：去噪打分、单页 Markdown/JSON 切换 → 已有，模板复用。
许可证：只学公开功能概念自写，未复制源码；不绕付费墙/登录/robots。

## 本轮调研（2026-12-23 晚，browser.search 真实搜索 7 组，只学优点自写）
搜了谁（网络热门+GitHub）：Firecrawl、Crawl4AI、Jina Reader、Browser Use、Tavily、Apify/Crawlee（JS+Python）、Scrapy、trafilatura、newspaper4k、goose3、readability-lxml、Mozilla Readability、Defuddle、Obsidian Web Clipper、MarkDownload/MarkSnip、Turndown/html2text/markdownify、pandoc、ScrapeGraphAI、llm-scraper、Spider(spider-rs)、Scrapling、Katana、Colly、StormCrawler、Maxun、Anakin、Exa/Tavily Extract、MarkItDown/Docling、website2md、llms.txt 提案与 Cloudflare Markdown for Agents。
- Firecrawl（AGPL-3.0 核心）：scrape/crawl/map/extract、onlyMainContent、include/exclude 路径、缓存新鲜度 → 本轮学 crawl 路径过滤（--include/--exclude）；JS渲染/代理/反反爬故意不做。
- Crawl4AI（Apache-2.0）：fit Markdown、BM25 内容过滤、按主题/句子分块 chunking、CSS/XPath/LLM schema、引用编号、deep crawl BFS/DFS/best-first → 本轮学 BM25-lite 聚焦（--query）+ 标题感知 RAG 分块（chunk）；不做 Playwright/LLM 抽取/stealth。
- Jina Reader（Apache-2.0）：URL 前缀转 Markdown、frontmatter、token 预算 → 学 YAML frontmatter 导出（--frontmatter）与 token 估算标注；不做云服务/搜索端点。
- Crawlee/Apify（Apache-2.0）：respectRobotsTxtFile、Crawl-delay、429+Retry-After 节流、maxRequestsPerCrawl、sitemap loader、持久队列 → 学 Retry-After 退避（此前只指数退避）；不做代理池/会话轮换绕封。
- trafilatura/newspaper4k/goose3（Apache/MIT）：正文+元数据、语言/作者/日期 → 已有，补 JSON-LD 结构化数据抽取（Readability 路线此前明确没做）。
- Defuddle/Obsidian Web Clipper（MIT）：本地抽取、元数据 frontmatter 存笔记 → 学 frontmatter；MarkDownload 的链接样式可配 → 暂不做。
- llms.txt 提案 + Cloudflare Markdown for Agents：站点 /llms.txt 索引、Accept: text/markdown 内容协商、.md 双生页 → 学 llms 命令发现解析 + 请求时礼貌协商 Markdown（服务器自愿返回才用，仍守 robots/限速）；不把协商当绕过手段。
- ScrapeGraphAI/llm-scraper（MIT）：自然语言/schema 抽 JSON → 需 LLM/Key，与纯标准库无 Key 定位冲突，不做；已有确定性模板。
- Scrapy（BSD）：ROBOTSTXT_OBEY/限速/去重 → 补跟踪参数（utm_*/fbclid/gclid 等）规范化去重，同一页不重复抓。
许可证：以上只借鉴公开功能概念，全部自写，未复制源码；无广告/会员；不绕 robots/付费墙/登录/反爬。

## 本轮调研（2026-12-23 助手四 feed/引用/去重/导出轮，browser.search 真实搜索 7 组，只学优点自写）
搜了谁（网络+GitHub）：trafilatura（feeds 模块）、feedparser、feedscout、rss-tools/rssfind、feedtrail、RSS Finder/pol、ForgeRSS、Apify RSS Feed Reader、scrape.ly RSS Feed Scraper、Crawl4AI（编号引用）、searxNcrawl（Markdown 去重）、Scrapy（feed exports/item pipeline 去重）、Firecrawl（change tracking/monitor）、MeshArc、web_extract/cute-web-scraper（CSS 选择器抽取）、langdetect/langid、RAG 数据集管线（SHA-256+shingle Jaccard/MinHash 去重、JSONL 导出）。
- trafilatura（Apache-2.0）/feedscout：sitemap 之外还有 feed 一条发现路——页面 <link rel=alternate> 声明 RSS/Atom/JSON Feed，feed 是站方主动给的更新流，比爬链接更礼貌更准 → 本轮落地 feed 命令（发现+解析，--urls-only 喂 batch）；feedscout 的「猜常见路径」故意不学（对站方多打无谓请求），只读已声明链接+feed 样式锚点。
- feedparser/feedtrail/pol：RSS/Atom/RDF/JSON Feed 归一化成 title/link/date/author/summary/categories，日期转 UTC ISO → 自写标准库解析（ElementTree+JSON），含 XXE 防护（ENTITY 声明拒绝）、跟踪参数去重；不学 pol 的全文抓取代理/ForgeRSS 的反爬突破（违背定位）。
- Crawl4AI（Apache-2.0）：链接转编号引用+文末参考列表，LLM 更易溯源 → extract --citations（同 URL 同号、代码块/图片不动）。
- Scrapy（BSD）：feed exports 一键 JSON/JSONL/CSV、pipeline 去重丢弃并留痕 → --format jsonl/csv（CSV 只放元数据，正文不进单元格）+ crawl/batch --dedup。
- RAG 管线/searxNcrawl：精确哈希+近重复（shingle Jaccard≥0.85）两级去重、丢弃要明说不静默 → dedup_pages（exact/near 标注 dup_of 与相似度）；MinHash LSH 大规模版不做（本地小批量两两比够用，短板明说）。
- Firecrawl change tracking/MeshArc：快照 diff 报 same/changed/new → 已有 ETag/哈希增量覆盖大半，完整 diff 报告留待后续大更新，本轮不做。
- CSS 选择器抽取（web_extract/cute-web-scraper）：字段映射抽表很强，但已有 template 模板部分覆盖；自写完整 CSS 引擎成本高，留待后续，本轮不做；其 stealth/反检测层明确不学。
许可证：只借鉴公开功能概念，全部自写，未复制源码；无广告/会员；不绕 robots/付费墙/登录/反爬。

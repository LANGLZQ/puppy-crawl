# 小狗抓取 puppy-crawl v1.1.0

把网页转成 AI 能直接用的干净数据：Markdown 或结构化 JSON。
纯 Python 标准库 + tkinter，无广告、无 360 式捆绑、无会员，不需要 API Key。

## 快速开始

```bash
python puppy_crawl.py            # 打开图形界面
python puppy_crawl.py demo       # 本地演示站自检（不联网）
python puppy_crawl.py extract https://example.com/          # 单页 -> Markdown
python puppy_crawl.py extract https://example.com/ --format json
python puppy_crawl.py crawl https://example.com/ --depth 2 --max-pages 50 -o out/
python puppy_crawl.py batch https://a.com/ https://b.com/   # 或 --file urls.txt
python puppy_crawl.py sitemap https://example.com/          # 发现 sitemap 列 URL
```

常用选项：`--delay 1.0`（同域间隔秒，默认 0.5）、`--depth`、`--max-pages`、
`--cache .cache`（启用缓存增量）、`--no-same-domain`、`-o 输出文件/目录`、
`--allow-local`（仅自检本地站时允许 127.0.0.1 等地址）。

## 功能

- 单页 / 批量 / 整站 BFS 爬取；sitemap.xml（含索引、robots 里声明的、纯文本列表）发现解析
- HTML→Markdown：标题、链接、图片、表格、代码块（含语言）、嵌套列表、引用、加粗/斜体；
  自动去掉导航、侧栏、页脚、脚本、表单等噪音（正文容器按文本量-链接密度打分）
- 结构化抽取 JSON：标题、描述、作者、发布时间、lang、canonical、og:* 元数据、
  正文 Markdown/纯文本、词数、链接（标内/外站）、图片
- 礼貌爬取：遵守 robots.txt（被拒绝的页面不抓并明说）、限速（含 robots 的 Crawl-delay）、
  深度/页数上限、同域限制、URL 去重
- 缓存增量：ETag / Last-Modified 条件请求（304 用缓存）+ 内容哈希，未变跳过重写
- 安全：只允许 http/https，拒绝带账号密码的 URL，默认拒绝内网/本机地址防 SSRF
  （含重定向跳转检查、域名解析到内网的检查）

## 诚实短板

- **不支持 JS 渲染**：单页应用（SPA）或靠脚本加载的内容抓不到，只抓服务端返回的 HTML。
- 不绕付费墙/登录/反爬：需登录页（401/403）会如实报错，不会偷偷想办法进去。
- 不解析 PDF/Word/图片内容；非 HTML 响应直接跳过并说明。
- 正文抽取是启发式打分，复杂版式可能多留或少留；链接密度极高的目录页效果一般。
- 单线程顺序抓取（为礼貌限速），大站慢；没有代理池、没有验证码处理，也不打算加。
- robots.txt 拿不到（网络错误）时按无规则处理；401/403 的 robots 按全站禁止处理。

## 开发

```bash
python -m unittest discover -s tests -v   # 本地测试站真跑：单页/批量/robots/sitemap/缓存
python build.py                           # PyInstaller 打包（需 pip install pyinstaller）
```

同类调研见 RESEARCH.md。只学优点自写代码，未复制任何第三方源码。

## v1.1 新增
- `python puppy_crawl.py map https://example.com/ --include '^/blog/'`：站点地图发现+robots 标注（不抓正文）。
- `python puppy_crawl.py template --html page.html --template table`（article/product/list/table/links）。
- crawl/batch 默认 `--retries 2` 瞬时失败退避重试（robots/401/403 不重试），`--report report.md` 写爬取报告。
- GUI 新增「站点地图」「爬取报告」。短板：product 价格为正文正则需人工核对；仍无 JS 渲染。

"""CLI：crawl / batch / sitemap / extract / demo。无参数进 GUI。"""
import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .core import CrawlConfig, CrawlError, Crawler, VERSION, extract
from . import extract_plus


def _add_common(p):
    p.add_argument("--delay", type=float, default=0.5, help="同域请求间隔秒（默认0.5）")
    p.add_argument("--depth", type=int, default=2, help="爬取深度（默认2）")
    p.add_argument("--max-pages", type=int, default=50, help="最多页数（默认50）")
    p.add_argument("--cache", default="", help="缓存目录（启用 ETag/增量）")
    p.add_argument("--allow-local", action="store_true", help="允许本机/内网地址（仅自检）")
    p.add_argument("--no-same-domain", action="store_true", help="允许跟随外站链接")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("-o", "--out", default="", help="输出到文件/目录")
    p.add_argument("--retries", type=int, default=2, help="瞬时失败重试次数（429/5xx/网络，默认2；robots/401/403不重试）")
    p.add_argument("--report", default="", help="爬取报告 Markdown 输出路径")


def _crawler(args):
    return Crawler(CrawlConfig(
        delay=args.delay, max_depth=args.depth, max_pages=args.max_pages,
        same_domain_only=not args.no_same_domain, allow_local=args.allow_local,
        cache_dir=args.cache))


def _emit_pages(pages, errors, blocked, args):
    if args.format == "json":
        text = json.dumps({"pages": pages, "errors": errors,
                           "blocked_by_robots": blocked}, ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"已写 {args.out}（{len(pages)} 页，{len(errors)} 个错误）")
        else:
            print(text)
        return
    chunks = []
    for pg in pages:
        head = f"<!-- {pg['url']} | {pg.get('title','')} -->\n"
        if pg.get("unchanged"):
            head += "<!-- 内容未变化（缓存/增量跳过） -->\n"
        chunks.append(head + pg["markdown"])
    text = "\n---\n\n".join(chunks)
    if args.out:
        out = Path(args.out)
        if out.suffix == ".md" or len(pages) <= 1:
            out.write_text(text, encoding="utf-8")
            print(f"已写 {out}（{len(pages)} 页）")
        else:
            out.mkdir(parents=True, exist_ok=True)
            for i, pg in enumerate(pages, 1):
                name = f"{i:03d}-{(pg.get('title') or 'page')[:40]}.md"
                name = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name)
                (out / name).write_text(f"<!-- {pg['url']} -->\n" + pg["markdown"], encoding="utf-8")
            print(f"已写 {len(pages)} 个 Markdown 到 {out}/")
    else:
        print(text)
    for e in errors:
        print(f"[错误] {e['url']}: {e['error']}", file=sys.stderr)
    for b in blocked:
        print(f"[robots 拒绝] {b['url']}", file=sys.stderr)


DEMO_PAGES = {
    "/": """<html><head><title>小狗演示站</title><meta name="description" content="演示">
    </head><body><nav><a href="/private">私密</a></nav><main><h1>欢迎来到演示站</h1>
    <p>这是<strong>小狗抓取</strong>的本地演示页，包含<a href="/guide">指南</a>链接。</p>
    <ul><li>单页抓取</li><li>整站爬取</li></ul></main></body></html>""",
    "/guide": """<html><head><title>指南</title></head><body><article><h1>使用指南</h1>
    <p>先遵守 robots.txt，再限速抓取，最后转成干净 Markdown 给 AI 用。</p>
    <pre><code class="language-python">print("hello")</code></pre>
    <table><tr><th>功能</th><th>说明</th></tr><tr><td>crawl</td><td>整站</td></tr></table>
    </article></body></html>""",
    "/private": "<html><body><h1>不该被抓</h1></body></html>",
    "/robots.txt": "User-agent: *\nDisallow: /private\n",
    "/sitemap.xml": None,  # 运行时拼
}


def run_demo():
    """本地起演示站，真跑 crawl + sitemap + robots 拒绝。"""
    holder = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            base = holder["base"]
            body = DEMO_PAGES.get(self.path)
            if self.path == "/sitemap.xml":
                body = (f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                        f"<url><loc>{base}/</loc></url><url><loc>{base}/guide</loc></url></urlset>")
                ctype = "application/xml"
            elif self.path == "/robots.txt":
                ctype = "text/plain"
            else:
                ctype = "text/html; charset=utf-8"
            if body is None:
                self.send_response(404); self.end_headers(); return
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    holder["base"] = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        crawler = Crawler(CrawlConfig(delay=0, max_depth=2, allow_local=True))
        result = crawler.crawl(holder["base"] + "/")
        print(f"演示站 {holder['base']}：抓到 {len(result['pages'])} 页，"
              f"robots 拒绝 {len(result['blocked_by_robots'])} 页（/private 应被拒绝）")
        for pg in result["pages"]:
            print(f"\n===== {pg['url']} =====\n{pg['markdown']}")
        sm = crawler.discover_sitemap(holder["base"])
        print("sitemap 发现：", sm["urls"])
    finally:
        srv.shutdown()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="puppy-crawl", description="小狗抓取：网页转 AI 数据")
    parser.add_argument("--version", action="version", version=f"puppy-crawl {VERSION}")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("crawl", help="整站爬取（BFS，深度/同域/限速）")
    p.add_argument("url"); _add_common(p)

    p = sub.add_parser("batch", help="批量抓取多个 URL（或 --file 一行一个）")
    p.add_argument("urls", nargs="*"); p.add_argument("--file", default=""); _add_common(p)

    p = sub.add_parser("sitemap", help="发现并解析 sitemap，列出 URL")
    p.add_argument("url"); p.add_argument("--limit", type=int, default=500); _add_common(p)

    p = sub.add_parser("extract", help="单页结构化抽取（或 --html 本地文件）")
    p.add_argument("url", nargs="?"); p.add_argument("--html", default=""); _add_common(p)

    p = sub.add_parser("map", help="站点地图：sitemap发现+路径过滤+robots标注（不抓正文）")
    p.add_argument("url"); p.add_argument("--limit", type=int, default=500)
    p.add_argument("--include", default="", help="路径包含正则"); p.add_argument("--exclude", default="", help="路径排除正则")
    _add_common(p)
    p = sub.add_parser("template", help="结构化抽取模板 article/product/list/table/links")
    p.add_argument("url", nargs="?"); p.add_argument("--html", default="")
    p.add_argument("--template", default="article", choices=list(extract_plus.TEMPLATES))
    _add_common(p)
    sub.add_parser("demo", help="本地演示站自检")
    sub.add_parser("gui", help="打开图形界面")

    args = parser.parse_args(argv)
    if not args.cmd or args.cmd == "gui":
        from .gui import run_gui
        run_gui()
        return 0
    try:
        if args.cmd == "demo":
            run_demo()
        elif args.cmd == "crawl":
            r = extract_plus.crawl_with_retry(_crawler(args), args.url, retries=args.retries)
            _emit_pages(r["pages"], r["errors"], r["blocked_by_robots"], args)
            print(extract_plus.report_markdown(r["report"]), file=sys.stderr)
            if args.report:
                Path(args.report).write_text(extract_plus.report_markdown(r["report"]), encoding="utf-8")
                print(f"报告已写 {args.report}", file=sys.stderr)
        elif args.cmd == "batch":
            urls = list(args.urls)
            if args.file:
                urls += Path(args.file).read_text(encoding="utf-8").splitlines()
            if not urls:
                parser.error("batch 需要至少一个 URL 或 --file")
            crawler = _crawler(args); pages, errors = [], []
            for u in urls[:args.max_pages]:
                u = u.strip()
                if not u or u.startswith("#"):
                    continue
                try:
                    pg, _n = extract_plus.fetch_with_retry(crawler, u, retries=args.retries)
                    pages.append(pg)
                except CrawlError as e:
                    errors.append({"url": u, "error": str(e)})
            _emit_pages(pages, errors, [], args)
            if args.report:
                rep = extract_plus.crawl_report({"pages": pages, "errors": errors})
                Path(args.report).write_text(extract_plus.report_markdown(rep), encoding="utf-8")
        elif args.cmd == "sitemap":
            r = _crawler(args).discover_sitemap(args.url, limit=args.limit)
            text = json.dumps(r, ensure_ascii=False, indent=2) if args.format == "json" \
                else "\n".join(r["urls"])
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
                print(f"发现 {len(r['urls'])} 个 URL，已写 {args.out}")
            else:
                print(text)
            for e in r["errors"]:
                print(f"[sitemap 尝试失败] {e['url']}: {e['error']}", file=sys.stderr)
        elif args.cmd == "extract":
            if args.html:
                data = extract(Path(args.html).read_text(encoding="utf-8"), args.url or "")
                pages, errors = [data], []
            elif args.url:
                pg, _n = extract_plus.fetch_with_retry(_crawler(args), args.url, retries=args.retries)
                pages, errors = [pg], []
            else:
                parser.error("extract 需要 URL 或 --html 文件")
            _emit_pages(pages, errors, [], args)
        elif args.cmd == "map":
            r = extract_plus.site_map(_crawler(args), args.url, limit=args.limit,
                                      include=args.include, exclude=args.exclude)
            print(json.dumps(r, ensure_ascii=False, indent=2) if args.format == "json"
                  else "\n".join(r["allowed"]))
            print(f"发现 {r['discovered']}，过滤 {r['filtered_out']}，允许 {len(r['allowed'])}，"
                  f"robots拒绝 {len(r['blocked_by_robots'])}", file=sys.stderr)
        elif args.cmd == "template":
            if args.html:
                html = Path(args.html).read_text(encoding="utf-8"); url = args.url or ""
            elif args.url:
                html, url = extract_plus.fetch_html(_crawler(args), args.url)
            else:
                parser.error("template 需要 URL 或 --html 文件")
            print(json.dumps(extract_plus.apply_template(html, url, args.template),
                             ensure_ascii=False, indent=2))
    except CrawlError as e:
        print(f"失败：{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

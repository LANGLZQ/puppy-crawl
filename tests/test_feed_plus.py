"""feed_plus 独立测试：feed 解析/发现/引用/去重/导出 + 本地站真跑（守 robots）。"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from crawlcore import feed_plus
from crawlcore.core import CrawlConfig, CrawlError, Crawler, RobotsDisallowed

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>小狗博客</title>
<item><title>第一篇</title><link>https://example.com/a?utm_source=x</link>
<pubDate>Wed, 23 Dec 2026 10:00:00 +0800</pubDate><author>主人</author>
<description>&lt;p&gt;摘要&lt;/p&gt;</description><category>软件</category>
<guid>a1</guid></item>
<item><title>第二篇</title><link>/b</link></item></channel></rss>"""

ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<title>Atom站</title><entry><title>条目</title>
<link rel="self" href="https://example.com/feed"/>
<link rel="alternate" href="https://example.com/post"/>
<published>2026-12-23T02:00:00Z</published>
<author><name>作者甲</name></author><summary>概要</summary>
<category term="技术"/><id>urn:1</id></entry></feed>"""


class FeedParseTest(unittest.TestCase):
    def test_rss_normalized(self):
        r = feed_plus.parse_feed(RSS, "https://example.com/")
        self.assertEqual((r["format"], r["title"], r["entry_count"]),
                         ("rss", "小狗博客", 2))
        e = r["entries"][0]
        self.assertEqual(e["link"], "https://example.com/a")  # 跟踪参数去掉
        self.assertEqual(e["published"], "2026-12-23T02:00:00Z")
        self.assertEqual((e["author"], e["summary"], e["categories"]),
                         ("主人", "摘要", ["软件"]))
        self.assertEqual(r["entries"][1]["link"], "https://example.com/b")

    def test_atom_alternate_link_and_author(self):
        r = feed_plus.parse_feed(ATOM)
        e = r["entries"][0]
        self.assertEqual(r["format"], "atom")
        self.assertEqual(e["link"], "https://example.com/post")
        self.assertEqual((e["author"], e["categories"]), ("作者甲", ["技术"]))

    def test_json_feed(self):
        raw = json.dumps({"title": "JF", "items": [
            {"id": "1", "url": "https://example.com/x", "title": "X",
             "date_published": "2026-12-23T00:00:00+08:00",
             "authors": [{"name": "乙"}], "tags": ["t"]}]})
        r = feed_plus.parse_feed(raw)
        self.assertEqual(r["format"], "json")
        self.assertEqual(r["entries"][0]["published"], "2026-12-22T16:00:00Z")
        self.assertEqual(r["entries"][0]["author"], "乙")

    def test_rejects_non_feed_and_xxe(self):
        with self.assertRaises(CrawlError):
            feed_plus.parse_feed("<html><body>hi</body></html>")
        with self.assertRaises(CrawlError):
            feed_plus.parse_feed('<!DOCTYPE rss [<!ENTITY x "y">]>'
                                 "<rss><channel/></rss>")

    def test_discover_declared_only(self):
        html = """<html><head>
        <link rel="alternate" type="application/rss+xml" title="RSS" href="/feed.xml">
        <link rel="alternate" type="text/html" href="/en/">
        </head><body><a href="/atom.xml">订阅</a><a href="/about">关于</a>
        <a href="https://other.com/feed">外站</a></body></html>"""
        found = feed_plus.discover_feeds(html, "https://example.com/")
        self.assertEqual([f["url"] for f in found],
                         ["https://example.com/feed.xml",
                          "https://example.com/atom.xml",
                          "https://other.com/feed"])
        self.assertEqual(found[0]["via"], "link")


class CitationsDedupExportTest(unittest.TestCase):
    def test_citations_numbered_dedup_code_untouched(self):
        md = ("看[甲](https://a.com/)和[乙](https://b.com/)，再看[甲二](https://a.com/)。\n"
              "![图](https://a.com/i.png)\n```\n[代码](https://c.com/)\n```")
        r = feed_plus.citations(md)
        self.assertEqual(r["reference_count"], 2)
        self.assertIn("甲 [1]", r["markdown"])
        self.assertIn("甲二 [1]", r["markdown"])
        self.assertIn("[代码](https://c.com/)", r["markdown"])
        self.assertIn("## References", r["markdown"])

    def test_dedup_exact_and_near(self):
        base = " ".join(f"word{i}" for i in range(60))
        pages = [{"url": "https://a.com/1", "markdown": base},
                 {"url": "https://a.com/2", "markdown": base},
                 {"url": "https://a.com/3", "markdown": base + " extra"},
                 {"url": "https://a.com/4", "markdown": "完全不同的内容讲烹饪和旅行"}]
        kept, dropped = feed_plus.dedup_pages(pages)
        self.assertEqual([p["url"] for p in kept],
                         ["https://a.com/1", "https://a.com/4"])
        self.assertEqual([d["kind"] for d in dropped], ["exact", "near"])
        self.assertGreaterEqual(dropped[1]["similarity"], 0.85)

    def test_jsonl_and_csv_export(self):
        pages = [{"url": "https://a.com/", "title": "标题,带逗号",
                  "markdown": "# T", "word_count": 3, "links": [1],
                  "images": [], "metadata": {"lang": "zh"}}]
        lines = feed_plus.pages_to_jsonl(pages).strip().splitlines()
        self.assertEqual(json.loads(lines[0])["title"], "标题,带逗号")
        csv_text = feed_plus.pages_to_csv(pages)
        self.assertIn('"标题,带逗号"', csv_text)
        self.assertIn("zh", csv_text)
        self.assertNotIn("# T", csv_text)  # 正文不进 CSV


class FeedFetchLocalSiteTest(unittest.TestCase):
    """本地站真跑：首页发现 feed 并解析；robots 禁止的 feed 不抓。"""

    def setUp(self):
        holder = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                base = holder["base"]
                pages = {
                    "/": ('<html><head><link rel="alternate" '
                          'type="application/rss+xml" href="/feed.xml">'
                          "</head><body>首页</body></html>", "text/html"),
                    "/feed.xml": (RSS.replace("https://example.com", base),
                                  "application/rss+xml"),
                    "/secret-feed.xml": (RSS, "application/rss+xml"),
                    "/robots.txt": ("User-agent: *\nDisallow: /secret-feed.xml\n",
                                    "text/plain"),
                }
                body, ctype = pages.get(self.path, (None, ""))
                if body is None:
                    self.send_response(404); self.end_headers(); return
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        holder["base"] = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.base = holder["base"]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.crawler = Crawler(CrawlConfig(delay=0, allow_local=True))

    def tearDown(self):
        self.srv.shutdown()

    def test_homepage_discovers_and_parses_feed(self):
        r = feed_plus.fetch_feed(self.crawler, self.base + "/")
        self.assertEqual(r["entry_count"], 2)
        self.assertEqual(r["discovered"][0]["via"], "link")

    def test_robots_blocked_feed_not_fetched(self):
        with self.assertRaises(RobotsDisallowed):
            feed_plus.fetch_feed(self.crawler, self.base + "/secret-feed.xml")


if __name__ == "__main__":
    unittest.main()

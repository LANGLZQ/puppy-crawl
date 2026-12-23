import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crawlcore.core import (Cache, CrawlConfig, Crawler, RobotsDisallowed,
                            UnsafeURL, extract, html_to_markdown, normalize_url,
                            parse_sitemap, validate_url)

HTML = """<html lang="zh"><head><title>测试文章</title>
<meta name="description" content="一篇测试文"><meta name="author" content="小狗">
<meta property="og:title" content="OG标题"></head><body>
<nav class="main-nav"><a href="/">首页导航</a></nav>
<article><h1>大标题</h1><p>第一段有<strong>加粗</strong>和<a href="/a">链接A</a>，
还有足够长的文字来构成正文内容，让抽取器认定这里是主体区域而不是导航。</p>
<h2>小节</h2><ul><li>苹果</li><li>香蕉<ul><li>小香蕉</li></ul></li></ul>
<ol><li>第一</li><li>第二</li></ol>
<blockquote><p>引用一句</p></blockquote>
<pre><code class="language-python">print("hi")</code></pre>
<table><tr><th>名</th><th>值</th></tr><tr><td>x</td><td>1</td></tr></table>
<p><img src="/img.png" alt="配图"></p></article>
<footer>页脚版权</footer><script>alert(1)</script></body></html>"""


class TestMarkdown(unittest.TestCase):
    def test_headings_bold_link(self):
        md = html_to_markdown(HTML, "http://ex.com/post")
        self.assertIn("# 大标题", md)
        self.assertIn("## 小节", md)
        self.assertIn("**加粗**", md)
        self.assertIn("[链接A](http://ex.com/a)", md)

    def test_lists_nested_and_ordered(self):
        md = html_to_markdown(HTML, "http://ex.com/")
        self.assertIn("- 苹果", md)
        self.assertIn("  - 小香蕉", md)
        self.assertIn("1. 第一", md)
        self.assertIn("2. 第二", md)

    def test_table_code_quote_image(self):
        md = html_to_markdown(HTML, "http://ex.com/")
        self.assertIn("| 名 | 值 |", md)
        self.assertIn("| --- | --- |", md)
        self.assertIn("```python", md)
        self.assertIn("> 引用一句", md)
        self.assertIn("![配图](http://ex.com/img.png)", md)

    def test_noise_removed(self):
        md = html_to_markdown(HTML, "http://ex.com/")
        self.assertNotIn("首页导航", md)
        self.assertNotIn("页脚版权", md)
        self.assertNotIn("alert", md)

    def test_extract_metadata_links(self):
        d = extract(HTML, "http://ex.com/post")
        self.assertEqual(d["title"], "测试文章")
        self.assertEqual(d["author"], "小狗")
        self.assertEqual(d["description"], "一篇测试文")
        self.assertEqual(d["metadata"]["lang"], "zh")
        self.assertTrue(any(l["url"] == "http://ex.com/a" and l["internal"] for l in d["links"]))
        self.assertEqual(d["images"][0]["alt"], "配图")
        json.dumps(d)  # 必须可序列化


class TestUrlSafety(unittest.TestCase):
    def test_reject_schemes(self):
        for u in ("file:///etc/passwd", "ftp://ex.com/", "javascript:alert(1)", "ex.com"):
            with self.assertRaises(UnsafeURL):
                validate_url(u)

    def test_reject_private(self):
        for u in ("http://127.0.0.1/", "http://192.168.1.1/", "http://10.0.0.5/",
                  "http://[::1]/", "http://localhost:8000/", "http://169.254.169.254/"):
            with self.assertRaises(UnsafeURL):
                validate_url(u)

    def test_allow_local_explicit(self):
        self.assertEqual(validate_url("http://127.0.0.1:8000/a#x", allow_local=True),
                         "http://127.0.0.1:8000/a")

    def test_reject_credentials(self):
        with self.assertRaises(UnsafeURL):
            validate_url("https://user:pass@ex.com/")

    def test_normalize(self):
        self.assertEqual(normalize_url("HTTP://EX.com:80/A#frag"), "http://ex.com/A")


class TestSitemapParse(unittest.TestCase):
    def test_urlset(self):
        xml = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
               "<url><loc>http://ex.com/a</loc></url><url><loc>http://ex.com/b</loc></url></urlset>")
        self.assertEqual(parse_sitemap(xml)["urls"], ["http://ex.com/a", "http://ex.com/b"])

    def test_index_and_txt(self):
        xml = ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
               "<sitemap><loc>http://ex.com/s1.xml</loc></sitemap></sitemapindex>")
        self.assertEqual(parse_sitemap(xml)["sitemaps"], ["http://ex.com/s1.xml"])
        self.assertEqual(parse_sitemap("http://ex.com/a\nhttp://ex.com/b\n")["urls"],
                         ["http://ex.com/a", "http://ex.com/b"])


class Site:
    """本地测试站：robots 拒绝 /private，/etag 支持条件请求。"""

    def __init__(self):
        self.hits = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.hits.append(self.path)
                base = outer.base
                routes = {
                    "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /private\n"
                                    f"Sitemap: {base}/sitemap.xml\n"),
                    "/": ("text/html", "<html><head><title>首页</title></head><body><main>"
                           "<h1>首页</h1><p>首页正文足够长足够长足够长足够长足够长足够长。</p>"
                           '<a href="/a">A页</a> <a href="/private">私密</a> '
                           '<a href="https://example.org/out">外站</a></main></body></html>'),
                    "/a": ("text/html", "<html><head><title>A页</title></head><body><main>"
                           "<h1>A页</h1><p>A页正文足够长足够长足够长足够长足够长足够长。</p>"
                           '<a href="/b">B页</a></main></body></html>'),
                    "/b": ("text/html", "<html><head><title>B页</title></head><body><main>"
                           "<h1>B页</h1><p>B页正文足够长足够长足够长足够长足够长足够长。</p>"
                           "</main></body></html>"),
                    "/private": ("text/html", "<html><body><h1>秘密</h1></body></html>"),
                    "/sitemap.xml": ("application/xml",
                                     '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                     f"<url><loc>{base}/</loc></url>"
                                     f"<url><loc>{base}/a</loc></url></urlset>"),
                    "/login": None,
                }
                if self.path == "/etag":
                    if self.headers.get("If-None-Match") == '"v1"':
                        self.send_response(304); self.end_headers(); return
                    body = ("<html><head><title>ETag页</title></head><body><main>"
                            "<h1>ETag页</h1><p>不变的内容不变的内容不变的内容不变的内容。</p>"
                            "</main></body></html>").encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("ETag", '"v1"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers(); self.wfile.write(body); return
                if self.path == "/login":
                    self.send_response(401); self.end_headers(); return
                if self.path not in routes:
                    self.send_response(404); self.end_headers(); return
                ctype, text = routes[self.path]
                body = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def crawler(self, **kw):
        kw.setdefault("delay", 0)
        kw.setdefault("allow_local", True)
        return Crawler(CrawlConfig(**kw))

    def close(self):
        self.srv.shutdown()


class TestLiveSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = Site()

    @classmethod
    def tearDownClass(cls):
        cls.site.close()

    def test_single_page(self):
        pg = self.site.crawler().fetch_page(self.site.base + "/a")
        self.assertEqual(pg["title"], "A页")
        self.assertIn("# A页", pg["markdown"])

    def test_robots_refused_not_fetched(self):
        before = self.site.hits.count("/private")
        with self.assertRaises(RobotsDisallowed):
            self.site.crawler().fetch_page(self.site.base + "/private")
        self.assertEqual(self.site.hits.count("/private"), before)  # 真没抓

    def test_crawl_depth_same_domain(self):
        r = self.site.crawler(max_depth=1).crawl(self.site.base + "/")
        urls = [p["url"] for p in r["pages"]]
        self.assertIn(self.site.base + "/a", urls)
        self.assertNotIn(self.site.base + "/b", urls)          # 深度1到不了
        self.assertTrue(all("example.org" not in u for u in urls))  # 同域
        self.assertEqual(len(r["blocked_by_robots"]), 1)        # /private 被拒

    def test_crawl_deeper(self):
        r = self.site.crawler(max_depth=2).crawl(self.site.base + "/")
        self.assertIn(self.site.base + "/b", [p["url"] for p in r["pages"]])

    def test_batch_with_error(self):
        r = self.site.crawler().batch([self.site.base + "/a", self.site.base + "/nope",
                                       self.site.base + "/b"])
        self.assertEqual(len(r["pages"]), 2)
        self.assertEqual(len(r["errors"]), 1)

    def test_sitemap_discovery(self):
        r = self.site.crawler().discover_sitemap(self.site.base)
        self.assertIn(self.site.base + "/a", r["urls"])

    def test_login_page_honest_error(self):
        with self.assertRaises(Exception) as cm:
            self.site.crawler().fetch_page(self.site.base + "/login")
        self.assertIn("不绕付费墙", str(cm.exception))

    def test_cache_incremental_etag(self):
        with tempfile.TemporaryDirectory() as d:
            c1 = self.site.crawler(cache_dir=d)
            first = c1.fetch_page(self.site.base + "/etag")
            self.assertFalse(first["unchanged"])
            c2 = self.site.crawler(cache_dir=d)  # 新实例，读磁盘缓存
            second = c2.fetch_page(self.site.base + "/etag")
            self.assertTrue(second["unchanged"])       # 304 -> 用缓存
            self.assertEqual(second["title"], "ETag页")
            self.assertTrue((Path(d) / "index.json").exists())

    def test_cache_hash_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Cache(d)
            data = {"title": "t", "markdown": "same"}
            self.assertTrue(cache.put("http://ex.com/", data))
            self.assertFalse(cache.put("http://ex.com/", data))  # 哈希未变跳过


if __name__ == "__main__":
    unittest.main()

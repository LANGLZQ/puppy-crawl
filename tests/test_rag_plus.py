"""本轮增强测试：分块/BM25聚焦/llms.txt/JSON-LD/frontmatter/跟踪参数/
Markdown协商/Retry-After/crawl路径过滤。本地演示站真跑，不联网。"""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from crawlcore import extract_plus, rag_plus
from crawlcore.core import CrawlConfig, Crawler, normalize_url

MD = """# 指南

## 安装

先安装小狗抓取，纯标准库不需要装依赖。安装步骤很简单。

## 使用

抓取时遵守 robots.txt 并限速。礼貌爬取是默认行为。

烹饪段落：红烧肉要小火慢炖，加冰糖上色。

```python
print("code block stays whole")
```
"""


class TestRagPlus(unittest.TestCase):
    def test_chunk_heading_path_and_code(self):
        chunks = rag_plus.chunk_markdown(MD, max_chars=200)
        self.assertTrue(chunks)
        self.assertTrue(any(c["heading_path"] == ["指南", "安装"] for c in chunks))
        self.assertTrue(any("code block stays whole" in c["text"] for c in chunks))
        self.assertTrue(all(c["tokens_est"] > 0 for c in chunks))

    def test_focus_bm25(self):
        r = rag_plus.focus_markdown(MD, "robots 限速 礼貌爬取")
        self.assertIn("robots", r["focused"])
        self.assertNotIn("红烧肉", r["focused"])
        miss = rag_plus.focus_markdown(MD, "量子计算不存在词xyz")
        self.assertEqual(miss["focused"], "")

    def test_parse_llms_and_jsonld_and_frontmatter(self):
        r = rag_plus.parse_llms_txt(
            "# 站点\n> 摘要\n## 文档\n- [指南](/guide): 入门\n- [外站](https://x.example/a)\n",
            "https://example.com/llms.txt")
        self.assertEqual(r["title"], "站点")
        self.assertEqual(r["link_count"], 2)
        self.assertEqual(r["sections"][0]["links"][0]["url"], "https://example.com/guide")
        html = ('<script type="application/ld+json">'
                '{"@type":"Article","headline":"标题"}</script>'
                '<script type="application/ld+json">{bad</script>')
        j = rag_plus.json_ld(html)
        self.assertEqual(j["count"], 1)
        self.assertEqual(j["unparsable"], 1)
        self.assertEqual(j["types"], ["Article"])
        fm = rag_plus.frontmatter({"title": 'a"b', "url": "https://e.com/",
                                   "markdown": "# hi\n", "word_count": 2})
        self.assertIn('title: "a\\"b"', fm)
        self.assertIn("tokens_est:", fm)

    def test_tracking_params_stripped(self):
        self.assertEqual(
            normalize_url("https://Example.com/a?utm_source=x&id=3&fbclid=y#frag"),
            "https://example.com/a?id=3")


PAGES = {
    "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /private\n"),
    "/llms.txt": ("text/plain", "# 演示\n> 摘要\n## 页\n- [指南](/guide)\n"),
    "/": ("text/html", '<html><body><main><h1>首页标题足够长足够长</h1>'
          '<p>正文内容足够长用于通过抽取阈值检查继续填充文字。</p>'
          '<a href="/guide">指南</a><a href="/blog/post">博客</a>'
          '<a href="/private">私密</a></main></body></html>'),
    "/guide": ("text/html", "<html><body><article><h1>指南</h1><p>"
               + "指南正文填充。" * 20 + "</p></article></body></html>"),
    "/blog/post": ("text/html", "<html><body><article><h1>博客</h1><p>"
                   + "博客正文填充。" * 20 + "</p></article></body></html>"),
    "/private": ("text/html", "<html><body>不该抓</body></html>"),
    "/md-page": ("text/markdown", "# Markdown 页\n\n站点自愿给的 Markdown，"
                 "含[指南](/guide)链接。\n"),
}
hits = []
flaky = {"n": 0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        hits.append(self.path)
        if self.path == "/flaky":
            flaky["n"] += 1
            if flaky["n"] == 1:
                self.send_response(429)
                self.send_header("Retry-After", "7")
                self.end_headers()
                return
            body = ("<html><body><article><h1>恢复</h1><p>"
                    + "恢复正文填充。" * 20 + "</p></article></body></html>")
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        item = PAGES.get(self.path)
        if item is None:
            self.send_response(404); self.end_headers(); return
        ctype, body = item
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def crawler(self):
        return Crawler(CrawlConfig(delay=0, max_depth=2, allow_local=True))

    def test_llms_discover(self):
        r = rag_plus.discover_llms(self.crawler(), self.base)
        self.assertEqual(r["link_count"], 1)
        self.assertEqual(r["internal_links"], 1)

    def test_markdown_negotiation_page(self):
        pg = self.crawler().fetch_page(self.base + "/md-page")
        self.assertEqual(pg["title"], "Markdown 页")
        self.assertEqual(pg["metadata"]["served_as"], "text/markdown")
        self.assertTrue(any(l["url"].endswith("/guide") for l in pg["links"]))

    def test_retry_after_honored(self):
        flaky["n"] = 0
        waits = []
        pg, attempts = extract_plus.fetch_with_retry(
            self.crawler(), self.base + "/flaky", retries=2, sleep=waits.append)
        self.assertEqual(attempts, 2)
        self.assertEqual(waits, [7.0])  # 遵守服务器 Retry-After，不是默认退避
        self.assertEqual(pg["title"], "恢复")

    def test_crawl_include_exclude_and_robots(self):
        hits.clear()
        r = extract_plus.crawl_with_retry(
            self.crawler(), self.base + "/", retries=0,
            exclude=r"^/blog/")
        urls = [p["url"] for p in r["pages"]]
        self.assertTrue(any(u.endswith("/guide") for u in urls))
        self.assertFalse(any("/blog/" in u for u in urls))
        self.assertNotIn("/private", hits)  # robots 拒绝页从未被请求


if __name__ == "__main__":
    unittest.main()

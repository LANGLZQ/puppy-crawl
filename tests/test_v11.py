"""v1.1: 抽取模板/重试退避/site_map/爬取报告。本地站真跑。"""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from crawlcore import extract_plus
from crawlcore.cli import main
from crawlcore.core import CrawlConfig, Crawler, RobotsDisallowed

HTML = """<html><head><title>小狗商店</title>
<meta name="description" content="卖小狗用品"></head><body>
<nav><a href="/nav">导航</a></nav><main><h1>小狗商店</h1><h2>热卖</h2>
<p>优质狗粮只要 ¥99.50，原价 129 元。</p>
<ul><li>狗粮</li><li>玩具</li><li>狗粮</li></ul>
<table><tr><th>商品</th><th>价格</th></tr>
<tr><td>狗粮</td><td>99.50</td></tr><tr><td>玩具</td><td>29</td></tr></table>
<a href="/about">关于</a><a href="https://other.example/x">外站</a>
</main></body></html>"""


class TestTemplates(unittest.TestCase):
    def test_article_product_list_table_links(self):
        a = extract_plus.apply_template(HTML, "http://x.example/", "article")
        self.assertEqual(a["title"], "小狗商店")
        self.assertTrue(any(h["text"] == "热卖" for h in a["headings"]))
        p = extract_plus.apply_template(HTML, "http://x.example/", "product")
        self.assertTrue(any("99.50" in x for x in p["prices_found"]))
        self.assertIn("人工核对", p["note"])
        lst = extract_plus.apply_template(HTML, "http://x.example/", "list")
        self.assertIn("玩具", lst["items"])
        t = extract_plus.apply_template(HTML, "http://x.example/", "table")
        self.assertEqual(t["tables"][0]["header"], ["商品", "价格"])
        self.assertEqual(t["tables"][0]["rows"][0], ["狗粮", "99.50"])
        links = extract_plus.apply_template(HTML, "http://x.example/", "links")
        self.assertGreaterEqual(links["external_count"], 1)
        with self.assertRaises(Exception):
            extract_plus.apply_template(HTML, "", "nope")


class FlakySite(unittest.TestCase):
    def setUp(self):
        self.hits = {"flaky": 0}
        holder = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                base = f"http://127.0.0.1:{self.server.server_address[1]}"
                if self.path == "/robots.txt":
                    body, code, ctype = "User-agent: *\nDisallow: /private\n", 200, "text/plain"
                elif self.path == "/sitemap.xml":
                    body = (f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                            f"<url><loc>{base}/</loc></url><url><loc>{base}/private</loc></url>"
                            f"<url><loc>{base}/blog/a</loc></url></urlset>")
                    code, ctype = 200, "application/xml"
                elif self.path == "/flaky":
                    holder.hits["flaky"] += 1
                    if holder.hits["flaky"] < 3:
                        body, code, ctype = "busy", 503, "text/plain"
                    else:
                        body = "<html><head><title>好了</title></head><body><main><p>重试成功正文</p></main></body></html>"
                        code, ctype = 200, "text/html"
                elif self.path == "/private":
                    body, code, ctype = "<html><body>私密</body></html>", 200, "text/html"
                else:
                    body = (f"<html><head><title>首页</title></head><body><main>"
                            f"<p>首页正文</p><a href=\"/flaky\">flaky</a>"
                            f"<a href=\"/private\">私密</a></main></body></html>")
                    code, ctype = 200, "text/html"
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.crawler = Crawler(CrawlConfig(delay=0, max_depth=1, allow_local=True))

    def tearDown(self):
        self.srv.shutdown()

    def test_retry_recovers_and_robots_never_retried(self):
        page, attempts = extract_plus.fetch_with_retry(
            self.crawler, self.base + "/flaky", retries=3, sleep=lambda s: None)
        self.assertEqual(attempts, 3)
        self.assertIn("重试成功", page["markdown"])
        with self.assertRaises(RobotsDisallowed):
            extract_plus.fetch_with_retry(self.crawler, self.base + "/private",
                                          retries=3, sleep=lambda s: None)

    def test_crawl_with_retry_report_and_map(self):
        r = extract_plus.crawl_with_retry(self.crawler, self.base + "/",
                                          retries=3, sleep=lambda s: None)
        rep = r["report"]
        self.assertEqual(rep["pages_ok"], 2)
        self.assertEqual(rep["blocked_by_robots"], 1)
        self.assertEqual(rep["retried_pages"], 1)
        self.assertIn("robots 拒绝", extract_plus.report_markdown(rep))
        m = extract_plus.site_map(self.crawler, self.base)
        self.assertTrue(any(u.endswith("/private") for u in m["blocked_by_robots"]))
        self.assertFalse(any(u.endswith("/private") for u in m["allowed"]))
        m2 = extract_plus.site_map(self.crawler, self.base, include=r"^/blog/")
        self.assertEqual(len(m2["allowed"]), 1)

    def test_cli_map_and_template_html(self):
        import tempfile, os
        self.assertEqual(main(["map", self.base, "--allow-local", "--delay", "0"]), 0)
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "p.html")
            open(f, "w", encoding="utf-8").write(HTML)
            self.assertEqual(main(["template", "--html", f, "--template", "table"]), 0)


if __name__ == "__main__":
    unittest.main()

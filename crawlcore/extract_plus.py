"""抓取增强（v1.1 新增，独立模块）：站点地图 map / 结构化抽取模板 /
失败重试（退避）/ 爬取报告。

学 Firecrawl 的 map（先发现 URL 再决定抓取范围）、extract 结构化
输出与重试退避，Crawl4AI 的 schema 抽取，Scrapy 的重试/统计报告
公开功能概念，全部自写。尊重 robots 与限速：重试只针对 429/5xx/
网络瞬时错误，robots 拒绝、401/403、不安全 URL 永不重试、不绕过。
"""
from __future__ import annotations

import re
import time
from collections import Counter, deque
from urllib.parse import urlparse
from urllib.request import Request

from .core import (CrawlError, RobotsDisallowed, UnsafeURL, extract,
                   normalize_url, parse_html, same_domain, validate_url)

TEMPLATES = ("article", "product", "list", "table", "links")


def _clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _tables(root):
    out = []
    for table in root.find_all("table"):
        rows = []
        for tr in table.find_all("tr"):
            cells = [_clean(c.text()) for c in tr.children
                     if getattr(c, "tag", "") in ("th", "td")]
            if cells:
                rows.append(cells)
        if rows:
            out.append({"header": rows[0], "rows": rows[1:],
                        "row_count": len(rows) - 1})
    return out


def _headings(root):
    out = []
    for level in range(1, 7):
        for h in root.find_all(f"h{level}"):
            text = _clean(h.text())
            if text:
                out.append({"level": level, "text": text})
    return out


_PRICE = re.compile(r"(?:¥|￥|\$|€|£)\s*\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s*(?:元|美元|USD|CNY)")


def apply_template(html, url="", template="article"):
    """结构化抽取模板：article/product/list/table/links。

    在 core.extract（标题/正文/链接/图片/元数据）之上按模板裁剪字段；
    product 的价格是正文正则命中（诚实标注，非站点专属解析）。
    """
    if template not in TEMPLATES:
        raise CrawlError(f"未知抽取模板 {template!r}，可选：{', '.join(TEMPLATES)}")
    data = extract(html, url)
    root = parse_html(html)
    base = {"template": template, "url": url, "title": data["title"]}
    if template == "article":
        return {**base, "description": data["description"],
                "author": data["author"], "published": data["published"],
                "headings": _headings(root), "markdown": data["markdown"],
                "word_count": data["word_count"], "metadata": data["metadata"]}
    if template == "product":
        prices = list(dict.fromkeys(_PRICE.findall(data["text"])))[:20]
        return {**base, "description": data["description"],
                "prices_found": prices, "images": data["images"],
                "markdown": data["markdown"],
                "note": "价格为正文正则命中，需人工核对；非站点专属解析。"}
    if template == "list":
        items = []
        for li in root.find_all("li"):
            text = _clean(li.text())
            if text and len(text) <= 300:
                items.append(text)
        return {**base, "items": list(dict.fromkeys(items))[:500],
                "item_count": len(set(items)),
                "links": [l for l in data["links"] if l["internal"]]}
    if template == "table":
        tables = _tables(root)
        return {**base, "tables": tables, "table_count": len(tables)}
    return {**base, "links": data["links"], "images": data["images"],
            "internal_count": sum(1 for l in data["links"] if l["internal"]),
            "external_count": sum(1 for l in data["links"] if not l["internal"])}


def fetch_html(crawler, url):
    """取原始 HTML（模板抽取用）：同样 validate+robots+限速，不绕任何规则。"""
    cfg = crawler.cfg
    url = validate_url(url, allow_local=cfg.allow_local,
                       resolve=not cfg.allow_local)
    if not crawler.robots_allows(url):
        raise RobotsDisallowed(f"robots.txt 禁止抓取 {url}，已遵守、未抓取")
    _p, robots_delay, _s = crawler._robots_for(url) if cfg.respect_robots else (None, 0, [])
    crawler._throttle(url, robots_delay)
    req = Request(url, headers={"User-Agent": cfg.user_agent,
                                "Accept": "text/html,application/xhtml+xml"})
    with crawler._opener.open(req, timeout=cfg.timeout) as resp:
        final = resp.geturl()
        validate_url(final, allow_local=cfg.allow_local)
        raw = resp.read(5 * 1024 * 1024 + 1)
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, "replace"), final


def _retryable(exc):
    if isinstance(exc, (RobotsDisallowed, UnsafeURL)):
        return False
    msg = str(exc)
    if re.search(r"返回 (?:HTTP )?(401|403|404|410)\b", msg):
        return False
    return bool(re.search(r"返回 (?:HTTP )?(429|5\d\d)\b|抓取失败|timed out|timeout|"
                          r"Connection|连接|暂时", msg, re.I))


def fetch_with_retry(crawler, url, retries=2, backoff=1.0, sleep=time.sleep):
    """失败重试+指数退避。返回 (page, attempts)；最终失败抛原异常。

    退避等待叠加在 crawler 自身限速之上（更礼貌，不更激进）。
    """
    retries = max(0, min(int(retries), 5))
    attempt = 0
    while True:
        attempt += 1
        try:
            return crawler.fetch_page(url), attempt
        except CrawlError as exc:
            if attempt > retries or not _retryable(exc):
                raise
            # 服务器给了 Retry-After 就遵守它（Crawlee 式节流），上限 120s 防挂死
            wait = getattr(exc, "retry_after", None)
            sleep(min(float(wait), 120.0) if wait else
                  min(float(backoff) * (2 ** (attempt - 1)), 30.0))


def crawl_with_retry(crawler, seed, retries=2, backoff=1.0, sleep=time.sleep,
                     include="", exclude=""):
    """整站 BFS（限深/限页/同域/robots/限速同 core）+ 每页重试 + 报告数据。"""
    cfg = crawler.cfg
    seed = validate_url(seed, allow_local=cfg.allow_local)
    inc = re.compile(include) if include else None
    exc_re = re.compile(exclude) if exclude else None
    queue, visited = deque([(seed, 0)]), set()
    pages, errors, blocked, attempts = [], [], [], {}
    while queue and len(pages) + len(errors) < cfg.max_pages:
        url, depth = queue.popleft()
        url = normalize_url(url)
        if url in visited:
            continue
        visited.add(url)
        try:
            page, n = fetch_with_retry(crawler, url, retries, backoff, sleep)
            attempts[url] = n
        except RobotsDisallowed as exc:
            blocked.append({"url": url, "error": str(exc)})
            continue
        except CrawlError as exc:
            errors.append({"url": url, "error": str(exc),
                           "retryable": _retryable(exc)})
            continue
        page["depth"] = depth
        pages.append(page)
        if depth >= cfg.max_depth:
            continue
        for link in page["links"]:
            nxt = link["url"]
            if nxt in visited:
                continue
            if cfg.same_domain_only and not same_domain(seed, nxt):
                continue
            if urlparse(nxt).scheme not in ("http", "https"):
                continue
            path = urlparse(nxt).path
            if (inc and not inc.search(path)) or (exc_re and exc_re.search(path)):
                continue  # Firecrawl include/exclude 式路径过滤（种子页本身不受限）
            queue.append((nxt, depth + 1))
    result = {"seed": seed, "pages": pages, "errors": errors,
              "blocked_by_robots": blocked, "attempts": attempts}
    result["report"] = crawl_report(result)
    return result


def site_map(crawler, site, limit=500, include="", exclude=""):
    """Firecrawl map 式：sitemap 发现 URL + 路径过滤 + robots 允许标注。

    只发现与标注，不抓正文；robots 被拒的 URL 单独列出，绝不去抓。
    """
    found = crawler.discover_sitemap(site, limit=limit)
    inc = re.compile(include) if include else None
    exc = re.compile(exclude) if exclude else None
    allowed, blocked, filtered = [], [], 0
    for url in found["urls"]:
        path = urlparse(url).path
        if (inc and not inc.search(path)) or (exc and exc.search(path)):
            filtered += 1
            continue
        (allowed if crawler.robots_allows(url) else blocked).append(url)
    return {"site": site, "sitemaps_tried": found["sitemaps_tried"],
            "discovered": len(found["urls"]), "filtered_out": filtered,
            "allowed": allowed, "blocked_by_robots": blocked,
            "errors": found["errors"],
            "note": "仅发现+robots 标注，未抓正文；blocked 的 URL 不应抓取。"}


def crawl_report(result):
    """爬取报告：成功/失败/robots 拒绝/状态码/深度/词数/错误分类。"""
    pages = result.get("pages", [])
    errors = result.get("errors", [])
    blocked = result.get("blocked_by_robots", [])
    attempts = result.get("attempts", {})
    kinds = Counter()
    for e in errors:
        m = re.search(r"返回 (?:HTTP )?(\d{3})", e.get("error", ""))
        kinds[f"HTTP {m.group(1)}" if m else "网络/其他"] += 1
    total_words = sum(p.get("word_count", 0) for p in pages)
    return {
        "seed": result.get("seed", ""),
        "pages_ok": len(pages), "pages_failed": len(errors),
        "blocked_by_robots": len(blocked),
        "success_rate": round(len(pages) / max(1, len(pages) + len(errors)), 3),
        "status_codes": dict(Counter(str(p.get("status", "?")) for p in pages)),
        "depths": dict(Counter(str(p.get("depth", 0)) for p in pages)),
        "domains": dict(Counter(urlparse(p.get("url", "")).hostname or "?"
                                 for p in pages)),
        "total_words": total_words,
        "avg_words_per_page": round(total_words / len(pages), 1) if pages else 0,
        "unchanged_cached": sum(1 for p in pages if p.get("unchanged")),
        "retried_pages": sum(1 for n in attempts.values() if n > 1),
        "error_kinds": dict(kinds),
        "errors": errors, "blocked_urls": [b["url"] for b in blocked],
    }


def report_markdown(report):
    lines = ["# 爬取报告", "",
             f"- 种子：{report.get('seed', '')}",
             f"- 成功 {report['pages_ok']} 页 / 失败 {report['pages_failed']} 页"
             f" / robots 拒绝 {report['blocked_by_robots']} 页"
             f"（成功率 {report['success_rate']}）",
             f"- 状态码：{report['status_codes']}；深度分布：{report['depths']}",
             f"- 总词数 {report['total_words']}，平均每页 {report['avg_words_per_page']}",
             f"- 缓存未变 {report['unchanged_cached']} 页；重试后成功 {report['retried_pages']} 页",
             f"- 错误分类：{report['error_kinds'] or '无'}"]
    if report["errors"]:
        lines += ["", "## 失败明细"] + [f"- {e['url']}: {e['error']}"
                                        for e in report["errors"]]
    if report["blocked_urls"]:
        lines += ["", "## robots 拒绝（已遵守，未抓）"] + \
                 [f"- {u}" for u in report["blocked_urls"]]
    return "\n".join(lines) + "\n"

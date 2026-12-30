"""小狗抓取 core：网页 -> AI 可用的干净 Markdown / 结构化 JSON。

纯标准库自写实现（只学同类优点，不复制任何第三方代码）：
- Firecrawl / Crawl4AI 式 scrape/batch/crawl/map(sitemap) 四个动词；
- Readability 式去噪：丢弃导航/侧栏/页脚等 unlikely 节点，正文容器按
  文本量 - 链接密度打分挑选；
- trafilatura 式元数据抽取（title/author/date/og:*）与多格式输出；
- Scrapy 式礼貌爬取：robots.txt、限速、深度/页数上限、同域、去重。
不绕付费墙/登录，不执行 JS；URL 只允许 http/https，默认拒绝内网地址（防 SSRF）。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
import time
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

VERSION = "1.1.0"
USER_AGENT = f"PuppyCrawl/{VERSION} (+https://github.com/LANGLZQ; polite crawler, respects robots.txt)"
MAX_BYTES = 5 * 1024 * 1024


class CrawlError(Exception):
    def __init__(self, message="", retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after  # 服务器 Retry-After 秒数（429/503），重试时遵守


class RobotsDisallowed(CrawlError):
    pass


class UnsafeURL(CrawlError):
    pass


# ---------------------------------------------------------------- URL 安全
def _is_private_host(host: str) -> bool:
    host = host.strip("[]").lower()
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def validate_url(url: str, allow_local: bool = False, resolve: bool = False) -> str:
    """只允许 http/https；默认拒绝内网/本机地址（防 SSRF）。返回规范化 URL。"""
    if not url or not isinstance(url, str):
        raise UnsafeURL("URL 为空")
    url = url.strip()
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise UnsafeURL(f"只允许 http/https，拒绝：{p.scheme or '(无协议)'}://")
    if not p.hostname:
        raise UnsafeURL("URL 缺少主机名")
    if p.username or p.password:
        raise UnsafeURL("URL 里不允许带账号密码（不抓需登录的页面）")
    if not allow_local:
        if _is_private_host(p.hostname):
            raise UnsafeURL(f"拒绝内网/本机地址 {p.hostname}（自检本地站请加 --allow-local）")
        if resolve:
            try:
                infos = socket.getaddrinfo(p.hostname, None)
            except OSError:
                infos = []
            for info in infos:
                ip = info[4][0]
                if _is_private_host(ip):
                    raise UnsafeURL(f"{p.hostname} 解析到内网地址 {ip}，拒绝（防 SSRF/DNS rebinding）")
    return normalize_url(url)


def normalize_url(url: str) -> str:
    url, _frag = urldefrag(url.strip())
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = p.port
    if port and not ((p.scheme == "http" and port == 80) or (p.scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = p.path or "/"
    # 去掉跟踪参数再去重：同一页带不同 utm_* 不重复抓（其余参数原序保留）
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                       if not k.lower().startswith("utm_")
                       and k.lower() not in ("fbclid", "gclid", "dclid", "msclkid",
                                             "mc_cid", "mc_eid", "igshid", "spm")])
    return urlunparse((p.scheme.lower(), host, path, "", query, ""))


def same_domain(a: str, b: str) -> bool:
    return (urlparse(a).hostname or "").lower() == (urlparse(b).hostname or "").lower()


# ---------------------------------------------------------------- HTML DOM
VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "col"}
SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "form", "button",
             "select", "textarea", "input", "canvas", "video", "audio", "object", "embed"}
UNLIKELY = re.compile(
    r"(sidebar|side-bar|cookie|popup|modal|advert|adsbygoogle|share|social|"
    r"newsletter|subscribe|breadcrumb|pagination|site-footer|site-header|"
    r"main-nav|top-nav|navbar|menu-bar|related-posts|comment-form)", re.I)


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []          # Node 或 str
        self.parent = parent

    def text(self) -> str:
        parts = []
        for c in self.children:
            parts.append(c if isinstance(c, str) else c.text())
        return "".join(parts)

    def find_all(self, tag):
        out = []
        for c in self.children:
            if isinstance(c, Node):
                if c.tag == tag:
                    out.append(c)
                out.extend(c.find_all(tag))
        return out

    def first(self, tag):
        for c in self.children:
            if isinstance(c, Node):
                if c.tag == tag:
                    return c
                r = c.first(tag)
                if r is not None:
                    return r
        return None


class _DomParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("[root]", [])
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        # 隐式闭合：<p> 里再来块级、<li>/<tr>/<td> 连续出现时自动关旧的
        if tag in ("p", "div", "section", "article", "ul", "ol", "table", "blockquote",
                   "h1", "h2", "h3", "h4", "h5", "h6", "pre") and self.stack[-1].tag == "p":
            self.stack.pop()
        if tag in ("li", "tr") and self.stack[-1].tag == tag:
            self.stack.pop()
        if tag in ("td", "th") and self.stack[-1].tag in ("td", "th"):
            self.stack.pop()
        node = Node(tag, [(k.lower(), v or "") for k, v in attrs], self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and len(self.stack) > 1:
            self.stack.pop()

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


def parse_html(html: str) -> Node:
    parser = _DomParser()
    parser.feed(html or "")
    parser.close()
    return parser.root


def _clean_ws(s: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", s).strip()


def _prune(node: Node):
    """Readability 式去噪：删脚本/表单/导航类 unlikely 节点（原地）。"""
    kept = []
    for c in node.children:
        if isinstance(c, Node):
            ident = f"{c.attrs.get('class','')} {c.attrs.get('id','')}"
            if c.tag in SKIP_TAGS or c.tag in ("nav", "footer", "aside"):
                continue
            if c.tag not in ("body", "main", "article") and UNLIKELY.search(ident):
                continue
            if c.attrs.get("hidden") is not None and "hidden" in c.attrs:
                continue
            if "display:none" in c.attrs.get("style", "").replace(" ", ""):
                continue
            _prune(c)
        kept.append(c)
    node.children = kept


def _link_text_len(node: Node) -> int:
    total = 0
    for a in node.find_all("a"):
        total += len(_clean_ws(a.text()))
    return total


def _choose_main(root: Node) -> Node:
    body = root.first("body") or root
    candidates = []
    for tag in ("article", "main", "section", "div"):
        for n in body.find_all(tag):
            txt = _clean_ws(n.text())
            if len(txt) < 80:
                continue
            # 文本量打分，链接密度高（导航型）重罚 —— Readability 的核心思路
            score = len(txt) - 2 * _link_text_len(n)
            if tag in ("article", "main"):
                score = int(score * 1.3)
            candidates.append((score, len(txt), n))
    if not candidates:
        return body
    candidates.sort(key=lambda t: t[0], reverse=True)
    best_score, best_len, best = candidates[0]
    body_len = len(_clean_ws(body.text()))
    # 正文候选至少覆盖全页三成文本才采用，否则用整个 body，免得丢内容
    if best_len >= 0.3 * max(body_len, 1) and best_score > 0:
        return best
    return body


# ---------------------------------------------------------------- Markdown
def _inline(node, base_url: str) -> str:
    parts = []
    for c in node.children:
        if isinstance(c, str):
            parts.append(re.sub(r"\s+", " ", c))
            continue
        t = c.tag
        if t in SKIP_TAGS:
            continue
        inner = _inline(c, base_url)
        if t == "a":
            href = urljoin(base_url, c.attrs.get("href", "").strip())
            label = inner.strip() or href
            parts.append(f"[{label}]({href})" if href and not href.startswith("javascript:") else label)
        elif t == "img":
            src = urljoin(base_url, c.attrs.get("src") or c.attrs.get("data-src", ""))
            if src:
                parts.append(f"![{c.attrs.get('alt','').strip()}]({src})")
        elif t in ("strong", "b"):
            parts.append(f"**{inner.strip()}**" if inner.strip() else "")
        elif t in ("em", "i"):
            parts.append(f"*{inner.strip()}*" if inner.strip() else "")
        elif t == "code":
            parts.append(f"`{inner.strip()}`" if inner.strip() else "")
        elif t == "br":
            parts.append("\n")
        elif t in ("del", "s"):
            parts.append(f"~~{inner.strip()}~~" if inner.strip() else "")
        else:
            parts.append(inner)
    return "".join(parts)


def _table_md(node, base_url) -> str:
    rows = []
    for tr in node.find_all("tr"):
        cells = [_clean_ws(_inline(c, base_url)).replace("|", "\\|")
                 for c in tr.children if isinstance(c, Node) and c.tag in ("td", "th")]
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |",
           "| " + " | ".join(["---"] * width) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


def _list_md(node, base_url, depth=0) -> list:
    lines = []
    ordered = node.tag == "ol"
    idx = 0
    for c in node.children:
        if not (isinstance(c, Node) and c.tag == "li"):
            continue
        idx += 1
        marker = f"{idx}." if ordered else "-"
        # li 的直接内容（不含嵌套列表）
        holder = Node("li", [])
        nested = []
        for sub in c.children:
            if isinstance(sub, Node) and sub.tag in ("ul", "ol"):
                nested.append(sub)
            else:
                holder.children.append(sub)
        text = _clean_ws(_inline(holder, base_url))
        lines.append("  " * depth + f"{marker} {text}")
        for n in nested:
            lines.extend(_list_md(n, base_url, depth + 1))
    return lines


def _blocks(node, base_url) -> list:
    blocks = []
    inline_buf = []

    def flush():
        if inline_buf:
            text = _clean_ws("".join(inline_buf))
            inline_buf.clear()
            if text:
                blocks.append(text)

    for c in node.children:
        if isinstance(c, str):
            if c.strip():
                inline_buf.append(re.sub(r"\s+", " ", c))
            continue
        t = c.tag
        if t in SKIP_TAGS or t in ("head", "title", "meta", "link"):
            continue
        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            flush()
            text = _clean_ws(_inline(c, base_url))
            if text:
                blocks.append("#" * int(t[1]) + " " + text)
        elif t == "p":
            flush()
            text = _clean_ws(_inline(c, base_url))
            if text:
                blocks.append(text)
        elif t in ("ul", "ol"):
            flush()
            lines = _list_md(c, base_url)
            if lines:
                blocks.append("\n".join(lines))
        elif t == "table":
            flush()
            md = _table_md(c, base_url)
            if md:
                blocks.append(md)
        elif t == "pre":
            flush()
            code = c.text().strip("\n")
            lang = ""
            code_el = c.first("code")
            if code_el is not None:
                m = re.search(r"language-([\w+-]+)", code_el.attrs.get("class", ""))
                lang = m.group(1) if m else ""
            if code.strip():
                blocks.append(f"```{lang}\n{code.rstrip()}\n```")
        elif t == "blockquote":
            flush()
            inner = "\n\n".join(_blocks(c, base_url)) or _clean_ws(_inline(c, base_url))
            if inner:
                blocks.append("\n".join("> " + ln if ln else ">" for ln in inner.split("\n")))
        elif t == "hr":
            flush()
            blocks.append("---")
        elif t == "img":
            flush()
            src = urljoin(base_url, c.attrs.get("src") or c.attrs.get("data-src", ""))
            if src:
                blocks.append(f"![{c.attrs.get('alt','').strip()}]({src})")
        elif t in ("div", "section", "article", "main", "header", "figure",
                   "figcaption", "body", "html", "details", "summary", "dl", "dt", "dd"):
            flush()
            blocks.extend(_blocks(c, base_url))
        else:
            inline_buf.append(_inline(Node("x", []), base_url))  # 占位，保持顺序
            holder = Node("span", [])
            holder.children = [c]
            inline_buf[-1] = _inline(holder, base_url)
    flush()
    return [b for b in blocks if b.strip()]


def html_to_markdown(html: str, base_url: str = "") -> str:
    root = parse_html(html)
    full_root = parse_html(html)  # 链接/图片从完整页面抽（导航链接也要能发现/被 robots 拦）
    _prune(root)
    main = _choose_main(root)
    md = "\n\n".join(_blocks(main, base_url))
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return md + ("\n" if md else "")


# ---------------------------------------------------------------- 结构化抽取
def extract(html: str, url: str = "") -> dict:
    """标题/正文 Markdown/纯文本/链接/图片/元数据 -> dict（可直接 json.dumps）。"""
    root = parse_html(html)
    meta = {}
    title_el = root.first("title")
    title = _clean_ws(title_el.text()) if title_el is not None else ""
    for m in root.find_all("meta"):
        key = (m.attrs.get("property") or m.attrs.get("name") or "").strip().lower()
        val = (m.attrs.get("content") or "").strip()
        if key and val:
            meta[key] = val
    html_el = root.first("html")
    if html_el is not None and html_el.attrs.get("lang"):
        meta.setdefault("lang", html_el.attrs["lang"])
    for link in root.find_all("link"):
        if link.attrs.get("rel") == "canonical" and link.attrs.get("href"):
            meta["canonical"] = urljoin(url, link.attrs["href"])
    title = title or meta.get("og:title", "")
    if not title:  # 无 <title> 时用首个 H1 兜底（很多文档页只有 H1）
        h1 = root.first("h1")
        title = _clean_ws(h1.text()) if h1 is not None else ""
    description = meta.get("description") or meta.get("og:description", "")
    author = meta.get("author") or meta.get("article:author", "")
    published = (meta.get("article:published_time") or meta.get("date")
                 or meta.get("publishdate") or "")
    full_root = parse_html(html)  # 链接/图片从完整页面抽（导航链接也要能发现/被 robots 拦）
    _prune(root)
    main = _choose_main(root)
    markdown = "\n\n".join(_blocks(main, url))
    markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip()
    if markdown:
        markdown += "\n"
    text = _clean_ws(re.sub(r"[#>*`|\[\]()!-]", " ", markdown))
    links, seen = [], set()
    for a in full_root.find_all("a"):
        href = (a.attrs.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = normalize_url(urljoin(url, href)) if url else href
        if abs_url in seen:
            continue
        seen.add(abs_url)
        links.append({"url": abs_url, "text": _clean_ws(a.text()),
                      "internal": same_domain(url, abs_url) if url else False})
    images, seen_img = [], set()
    for img in full_root.find_all("img"):
        src = (img.attrs.get("src") or img.attrs.get("data-src") or "").strip()
        if not src or src.startswith("data:"):
            continue
        abs_src = urljoin(url, src) if url else src
        if abs_src in seen_img:
            continue
        seen_img.add(abs_src)
        images.append({"url": abs_src, "alt": (img.attrs.get("alt") or "").strip()})
    return {
        "url": url, "title": title, "description": description,
        "author": author, "published": published,
        "markdown": markdown, "text": text,
        "word_count": len(text.split()) + len(re.findall(r"[一-鿿]", text)),
        "links": links, "images": images, "metadata": meta,
    }


# ---------------------------------------------------------------- sitemap
def parse_sitemap(content: str, base_url: str = "") -> dict:
    """解析 sitemap.xml / sitemap 索引 / 纯文本 URL 列表。"""
    content = (content or "").strip()
    if not content.startswith("<"):
        urls = [normalize_url(urljoin(base_url, ln.strip()))
                for ln in content.splitlines() if ln.strip() and not ln.startswith("#")]
        return {"urls": urls, "sitemaps": []}
    try:
        root = ET.fromstring(content)
    except ET.ParseError as e:
        raise CrawlError(f"sitemap XML 解析失败：{e}") from e
    urls, sitemaps = [], []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower()
        if tag == "loc" and el.text and el.text.strip():
            loc = urljoin(base_url, el.text.strip())
            parent_is_index = root.tag.rsplit("}", 1)[-1].lower() == "sitemapindex"
            (sitemaps if parent_is_index else urls).append(normalize_url(loc))
    return {"urls": list(dict.fromkeys(urls)), "sitemaps": list(dict.fromkeys(sitemaps))}


def _parse_retry_after(value):
    """解析 Retry-After（秒数或 HTTP 日期），返回秒数或 None。"""
    if not value:
        return None
    value = str(value).strip()
    if value.isdigit():
        return float(value)
    try:
        from email.utils import parsedate_to_datetime
        import datetime
        dt = parsedate_to_datetime(value)
        if dt is not None:
            return max(0.0, (dt - datetime.datetime.now(dt.tzinfo)).total_seconds())
    except (TypeError, ValueError):
        pass
    return None


def _page_from_markdown(md: str, url: str) -> dict:
    """站点自愿返回的 Markdown 直接成页：标题取首个 H1，链接从 md 里抽。"""
    md = md.strip() + "\n"
    m = re.search(r"^#\s+(.+)$", md, re.M)
    title = _clean_ws(m.group(1)) if m else ""
    text = _clean_ws(re.sub(r"[#>*`|\[\]()!-]", " ", md))
    links, seen = [], set()
    for label, href in re.findall(r"(?<!!)\[([^\]]*)\]\(([^)\s]+)\)", md):
        if href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = normalize_url(urljoin(url, href))
        if abs_url not in seen:
            seen.add(abs_url)
            links.append({"url": abs_url, "text": label.strip(),
                          "internal": same_domain(url, abs_url)})
    images = [{"url": urljoin(url, src), "alt": alt.strip()}
              for alt, src in re.findall(r"!\[([^\]]*)\]\(([^)\s]+)\)", md)]
    return {"url": url, "title": title, "description": "", "author": "",
            "published": "", "markdown": md, "text": text,
            "word_count": len(text.split()) + len(re.findall(r"[一-鿿]", text)),
            "links": links, "images": images,
            "metadata": {"served_as": "text/markdown"}}


# ---------------------------------------------------------------- 缓存
class Cache:
    """本地缓存 + 增量：ETag/Last-Modified 条件请求 + 内容哈希，未变跳过重写。"""

    def __init__(self, directory):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "index.json"
        self.index = {}
        if self.index_path.exists():
            try:
                self.index = json.loads(self.index_path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                self.index = {}

    def _key(self, url):
        return hashlib.sha256(url.encode()).hexdigest()[:24]

    def get(self, url):
        entry = self.index.get(url)
        if not entry:
            return None
        f = self.dir / entry["file"]
        if not f.exists():
            return None
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return None
        data.update({"cached": True, "unchanged": True})
        return data

    def validators(self, url):
        e = self.index.get(url) or {}
        return e.get("etag", ""), e.get("last_modified", "")

    def put(self, url, data, etag="", last_modified="") -> bool:
        """写入缓存；内容哈希未变返回 False（增量跳过）。"""
        digest = hashlib.sha256((data.get("markdown") or "").encode()).hexdigest()
        old = self.index.get(url) or {}
        unchanged = old.get("hash") == digest
        fname = f"{self._key(url)}.json"
        if not unchanged:
            payload = {k: v for k, v in data.items() if k not in ("cached", "unchanged")}
            (self.dir / fname).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.index[url] = {"file": fname, "hash": digest, "etag": etag or old.get("etag", ""),
                           "last_modified": last_modified or old.get("last_modified", ""),
                           "title": data.get("title", ""), "fetched_at": int(time.time())}
        self.index_path.write_text(json.dumps(self.index, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        return not unchanged


# ---------------------------------------------------------------- 爬虫
@dataclass
class CrawlConfig:
    delay: float = 0.5            # 同域两次请求最小间隔（秒）
    max_depth: int = 2
    max_pages: int = 50
    same_domain_only: bool = True
    allow_local: bool = False
    respect_robots: bool = True
    timeout: float = 15.0
    cache_dir: str = ""
    user_agent: str = USER_AGENT


class _RedirectGuard(HTTPRedirectHandler):
    def __init__(self, allow_local):
        self.allow_local = allow_local

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl, allow_local=self.allow_local)  # 重定向也不许跳进内网
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Crawler:
    def __init__(self, config: CrawlConfig | None = None):
        self.cfg = config or CrawlConfig()
        self.cache = Cache(self.cfg.cache_dir) if self.cfg.cache_dir else None
        self._robots = {}         # origin -> (RobotFileParser|None, crawl_delay)
        self._last_fetch = {}     # host -> monotonic
        self._opener = build_opener(_RedirectGuard(self.cfg.allow_local))

    # ---- 礼貌限速
    def _throttle(self, url, extra_delay=0.0):
        host = (urlparse(url).hostname or "").lower()
        wait = max(self.cfg.delay, extra_delay)
        last = self._last_fetch.get(host)
        if last is not None and wait > 0:
            remain = wait - (time.monotonic() - last)
            if remain > 0:
                time.sleep(remain)
        self._last_fetch[host] = time.monotonic()

    # ---- robots.txt
    def _robots_for(self, url):
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        parser, delay, sitemaps = None, 0.0, []
        robots_url = origin + "/robots.txt"
        try:
            validate_url(robots_url, allow_local=self.cfg.allow_local)
            req = Request(robots_url, headers={"User-Agent": self.cfg.user_agent})
            with self._opener.open(req, timeout=self.cfg.timeout) as resp:
                raw = resp.read(MAX_BYTES).decode("utf-8", "replace")
            parser = RobotFileParser()
            parser.parse(raw.splitlines())
            delay = parser.crawl_delay(self.cfg.user_agent) or parser.crawl_delay("*") or 0.0
            sitemaps = list(parser.site_maps() or [])
        except HTTPError as e:
            if e.code in (401, 403):
                parser = RobotFileParser(); parser.parse(["User-agent: *", "Disallow: /"])
            # 404 等：无 robots 规则，允许抓取
        except (URLError, OSError, UnsafeURL):
            parser = None  # 拿不到 robots：按无规则处理（已在结果里无法确认，诚实标注靠调用方）
        self._robots[origin] = (parser, float(delay or 0), sitemaps)
        return self._robots[origin]

    def robots_allows(self, url) -> bool:
        if not self.cfg.respect_robots:
            return True
        parser, _d, _s = self._robots_for(url)
        if parser is None:
            return True
        return parser.can_fetch(self.cfg.user_agent, url)

    # ---- 单页
    def fetch_page(self, url: str) -> dict:
        url = validate_url(url, allow_local=self.cfg.allow_local, resolve=not self.cfg.allow_local)
        if not self.robots_allows(url):
            raise RobotsDisallowed(f"robots.txt 禁止抓取 {url}，已遵守、未抓取")
        _p, robots_delay, _s = self._robots_for(url) if self.cfg.respect_robots else (None, 0, [])
        self._throttle(url, robots_delay)
        headers = {"User-Agent": self.cfg.user_agent,
                   # 礼貌内容协商：站点自愿提供 Markdown（llms.txt/.md/Markdown for
                   # Agents）就用它，否则回 HTML；不是绕过手段，robots/限速不变
                   "Accept": "text/markdown, text/html;q=0.9, application/xhtml+xml;q=0.8"}
        if self.cache:
            etag, last_mod = self.cache.validators(url)
            if etag:
                headers["If-None-Match"] = etag
            if last_mod:
                headers["If-Modified-Since"] = last_mod
        req = Request(url, headers=headers)
        try:
            with self._opener.open(req, timeout=self.cfg.timeout) as resp:
                status = resp.status
                final_url = resp.geturl()
                validate_url(final_url, allow_local=self.cfg.allow_local)
                ctype = resp.headers.get_content_type()
                if ctype not in ("text/html", "application/xhtml+xml", "text/plain",
                                 "text/markdown", "text/x-markdown"):
                    raise CrawlError(f"{url} 不是 HTML（{ctype}），跳过；PDF/图片等暂不支持")
                raw = resp.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise CrawlError(f"{url} 超过 {MAX_BYTES // 1024 // 1024}MB 上限，跳过")
                charset = resp.headers.get_content_charset() or "utf-8"
                html = raw.decode(charset, "replace")
                etag = resp.headers.get("ETag", "")
                last_mod = resp.headers.get("Last-Modified", "")
        except HTTPError as e:
            if e.code == 304 and self.cache:
                cached = self.cache.get(url)
                if cached:
                    cached["status"] = 304
                    return cached
                raise CrawlError(f"{url} 返回 304 但本地无缓存") from e
            if e.code in (401, 403):
                raise CrawlError(
                    f"{url} 返回 {e.code}：可能需要登录或有访问限制。"
                    "小狗抓取不绕付费墙/登录，请在浏览器里正常打开确认。") from e
            retry_after = _parse_retry_after(e.headers.get("Retry-After") if e.headers else None)
            if e.code == 429:
                raise CrawlError(f"{url} 返回 429 限流：请加大 --delay 后再试",
                                 retry_after=retry_after) from e
            raise CrawlError(f"{url} 返回 HTTP {e.code}", retry_after=retry_after) from e
        except URLError as e:
            raise CrawlError(f"抓取失败 {url}：{e.reason}") from e
        if ctype in ("text/markdown", "text/x-markdown") or (
                ctype == "text/plain" and html.lstrip().startswith("#")):
            data = _page_from_markdown(html, final_url)
        else:
            data = extract(html, final_url)
        data.update({"status": status, "cached": False, "unchanged": False})
        if self.cache:
            changed = self.cache.put(url, data, etag, last_mod)
            data["unchanged"] = not changed
        return data

    # ---- 批量
    def batch(self, urls) -> dict:
        pages, errors = [], []
        for u in urls:
            u = (u or "").strip()
            if not u or u.startswith("#"):
                continue
            try:
                pages.append(self.fetch_page(u))
            except CrawlError as e:
                errors.append({"url": u, "error": str(e)})
        return {"pages": pages, "errors": errors}

    # ---- 整站 BFS
    def crawl(self, seed: str) -> dict:
        seed = validate_url(seed, allow_local=self.cfg.allow_local)
        queue = deque([(seed, 0)])
        visited, pages, errors, blocked = set(), [], [], []
        while queue and len(pages) + len(errors) < self.cfg.max_pages:
            url, depth = queue.popleft()
            url = normalize_url(url)
            if url in visited:
                continue
            visited.add(url)
            try:
                page = self.fetch_page(url)
            except RobotsDisallowed as e:
                blocked.append({"url": url, "error": str(e)})
                continue
            except CrawlError as e:
                errors.append({"url": url, "error": str(e)})
                continue
            page["depth"] = depth
            pages.append(page)
            if depth >= self.cfg.max_depth:
                continue
            for link in page["links"]:
                nxt = link["url"]
                if nxt in visited:
                    continue
                if self.cfg.same_domain_only and not same_domain(seed, nxt):
                    continue
                if urlparse(nxt).scheme not in ("http", "https"):
                    continue
                queue.append((nxt, depth + 1))
        return {"seed": seed, "pages": pages, "errors": errors, "blocked_by_robots": blocked}

    # ---- sitemap 发现（Firecrawl 的 map 思路）
    def discover_sitemap(self, site: str, limit: int = 500) -> dict:
        site = validate_url(site, allow_local=self.cfg.allow_local)
        p = urlparse(site)
        origin = f"{p.scheme}://{p.netloc}"
        _parser, _d, from_robots = self._robots_for(site)
        candidates = list(from_robots)
        if site.lower().endswith((".xml", ".txt")):
            candidates.insert(0, site)
        candidates.append(origin + "/sitemap.xml")
        urls, tried, errors = [], [], []
        queue = deque(dict.fromkeys(candidates))
        seen_maps = set()
        while queue and len(urls) < limit:
            sm = queue.popleft()
            if sm in seen_maps:
                continue
            seen_maps.add(sm)
            tried.append(sm)
            try:
                validate_url(sm, allow_local=self.cfg.allow_local)
                self._throttle(sm)
                req = Request(sm, headers={"User-Agent": self.cfg.user_agent})
                with self._opener.open(req, timeout=self.cfg.timeout) as resp:
                    content = resp.read(MAX_BYTES).decode("utf-8", "replace")
                parsed = parse_sitemap(content, sm)
                for u in parsed["urls"]:
                    if u not in urls:
                        urls.append(u)
                queue.extend(parsed["sitemaps"])
            except (HTTPError, URLError, OSError, CrawlError) as e:
                errors.append({"url": sm, "error": str(e)})
        return {"site": site, "sitemaps_tried": tried, "urls": urls[:limit], "errors": errors}

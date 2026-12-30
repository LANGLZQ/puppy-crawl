"""feed/引用/去重/导出（2026-12-23 助手四本轮，独立模块防覆盖）。

学优点自写（见 RESEARCH.md 本轮节）：trafilatura/feedscout 的 feed 自动发现、
feedparser 的 RSS/Atom 归一化、Crawl4AI 的编号引用、Scrapy 的 JSONL/CSV 导出、
RAG 管线的精确+近重复去重。只借鉴公开功能概念，未复制任何第三方源码。
礼貌：发现只读页面已声明的 <link rel=alternate> 与锚点，不猜路径轰站；
抓取一律走 extract_plus.fetch_html（robots/限速/SSRF 检查不变）。
"""
import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .core import CrawlError, normalize_url

FEED_TYPES = ("application/rss+xml", "application/atom+xml",
              "application/feed+json", "application/json",
              "application/rdf+xml", "text/xml", "application/xml")
_FEED_HREF = re.compile(r"(?:^|/)(?:feed|rss|atom)(?:\.xml|\.json|/)?$|"
                        r"\.(?:rss|atom)$", re.I)
_TAG = re.compile(r"<[^>]+>")


def _strip_html(s, limit=500):
    text = re.sub(r"\s+", " ", _TAG.sub(" ", s or "")).strip()
    return text[:limit]


def _iso_date(raw):
    """RFC822 / ISO8601 -> ISO8601 UTC；解析不了原样返回（不编造）。"""
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return raw
    if dt is None:
        return raw
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(elem, names):
    for child in elem:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def _entry_link(elem, base):
    # Atom: <link href rel=alternate>; RSS: <link>text</link>
    fallback = ""
    for child in elem:
        if _local(child.tag) != "link":
            continue
        href = (child.get("href") or "").strip()
        if href:
            if (child.get("rel") or "alternate") == "alternate":
                return urljoin(base, href)
            fallback = fallback or urljoin(base, href)
        elif (child.text or "").strip():
            return urljoin(base, child.text.strip())
    return fallback


def parse_feed(text, base_url=""):
    """解析 RSS 2.0 / RSS 1.0(RDF) / Atom / JSON Feed -> 归一化条目。

    XXE 防护：含 <!ENTITY 的文档直接拒绝；ElementTree 不解析外部实体。
    不是 feed 时抛 CrawlError（诚实报错，不猜）。
    """
    raw = (text or "").strip()
    if not raw:
        raise CrawlError("feed 内容为空")
    if "<!ENTITY" in raw[:4096].upper():
        raise CrawlError("feed 含 ENTITY 声明，出于 XXE 安全拒绝解析")
    if raw.startswith("{"):
        return _parse_json_feed(raw, base_url)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise CrawlError(f"不是可解析的 feed（XML 错误：{e}）") from e
    kind = _local(root.tag)
    if kind not in ("rss", "feed", "rdf"):
        raise CrawlError(f"不是 feed：根元素 <{kind}>（期望 rss/feed/RDF）")
    channel = root
    for child in root:
        if _local(child.tag) == "channel":
            channel = child
            break
    feed_title = _child_text(channel, ("title",))
    entries = []
    for elem in root.iter():
        if _local(elem.tag) not in ("item", "entry"):
            continue
        author = _child_text(elem, ("author", "creator"))
        if not author:  # Atom <author><name>
            for child in elem:
                if _local(child.tag) == "author":
                    author = _child_text(child, ("name",))
        link = _entry_link(elem, base_url)
        entries.append({
            "title": _strip_html(_child_text(elem, ("title",)), 300),
            "link": normalize_url(link) if urlparse(link).scheme in
                    ("http", "https") else link,
            "published": _iso_date(_child_text(
                elem, ("pubdate", "published", "updated", "date"))),
            "author": _strip_html(author, 120),
            "summary": _strip_html(_child_text(
                elem, ("description", "summary", "content", "encoded"))),
            # RSS category 文本 / Atom category term 属性
            "categories": [v for c in elem
                           if _local(c.tag) in ("category", "subject")
                           for v in [_strip_html(c.text or "", 60)
                                     or (c.get("term") or "")]
                           if v],
            "guid": _child_text(elem, ("guid", "id")),
        })
    fmt = {"rss": "rss", "feed": "atom", "rdf": "rdf"}[kind]
    return {"format": fmt, "title": _strip_html(feed_title, 300),
            "entries": entries, "entry_count": len(entries)}


def _parse_json_feed(raw, base_url):
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise CrawlError(f"不是可解析的 JSON Feed：{e}") from e
    if not isinstance(data, dict) or "items" not in data:
        raise CrawlError("不是 JSON Feed：缺少 items")
    entries = []
    for it in data.get("items") or []:
        if not isinstance(it, dict):
            continue
        link = urljoin(base_url, str(it.get("url") or it.get("external_url") or ""))
        authors = it.get("authors") or ([it["author"]] if it.get("author") else [])
        entries.append({
            "title": _strip_html(str(it.get("title") or ""), 300),
            "link": normalize_url(link) if urlparse(link).scheme in
                    ("http", "https") else link,
            "published": _iso_date(str(it.get("date_published") or
                                       it.get("date_modified") or "")),
            "author": _strip_html(str(authors[0].get("name", ""))
                                  if authors and isinstance(authors[0], dict)
                                  else "", 120),
            "summary": _strip_html(str(it.get("summary") or
                                       it.get("content_text") or "")),
            "categories": [str(t) for t in (it.get("tags") or [])],
            "guid": str(it.get("id") or ""),
        })
    return {"format": "json", "title": _strip_html(str(data.get("title") or ""), 300),
            "entries": entries, "entry_count": len(entries)}


class _FeedLinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = []  # (href, type, title, via)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        href = (a.get("href") or "").strip()
        if not href:
            return
        if tag == "link" and "alternate" in (a.get("rel") or "").lower():
            ftype = (a.get("type") or "").lower().split(";")[0].strip()
            if ftype in FEED_TYPES:
                self.found.append((href, ftype, a.get("title") or "", "link"))
        elif tag == "a" and _FEED_HREF.search(urlparse(href).path):
            self.found.append((href, "", "", "anchor"))


def discover_feeds(html, base_url=""):
    """从页面已声明的 alternate 链接 + feed 样式锚点发现 feed（不猜路径）。"""
    parser = _FeedLinkParser()
    parser.feed(html or "")
    seen, out = set(), []
    for href, ftype, title, via in parser.found:
        url = urljoin(base_url, href)
        if urlparse(url).scheme not in ("http", "https"):
            continue
        url = normalize_url(url)
        if url in seen:
            continue
        seen.add(url)
        out.append({"url": url, "type": ftype, "title": title, "via": via})
    # link 声明优先于锚点猜测
    out.sort(key=lambda f: 0 if f["via"] == "link" else 1)
    return out


def fetch_feed(crawler, url, limit=50, max_feeds=3):
    """url 是 feed 直接解析；是网页则发现其 feed 并逐个解析（守 robots/限速）。"""
    from .extract_plus import fetch_html
    body, final = fetch_html(crawler, url)
    try:
        result = parse_feed(body, final)
        result.update({"url": final, "discovered": []})
    except CrawlError:
        found = discover_feeds(body, final)
        if not found:
            raise CrawlError(f"{final} 不是 feed，页面也未声明任何 "
                             "RSS/Atom/JSON feed（不猜路径轰站）")
        feeds, errors = [], []
        for f in found[:max(1, max_feeds)]:
            try:
                fbody, ffinal = fetch_html(crawler, f["url"])
                parsed = parse_feed(fbody, ffinal)
                parsed.update({"url": ffinal, "via": f["via"]})
                feeds.append(parsed)
            except CrawlError as e:
                errors.append({"url": f["url"], "error": str(e)})
        if not feeds:
            raise CrawlError(f"发现 {len(found)} 个 feed 但都解析失败："
                             + "；".join(e["error"] for e in errors))
        result = {"format": feeds[0]["format"], "title": feeds[0]["title"],
                  "url": final, "discovered": found, "feeds": feeds,
                  "errors": errors,
                  "entries": [e for fd in feeds for e in fd["entries"]]}
        result["entry_count"] = len(result["entries"])
    # 按链接去重（跟踪参数已在 normalize 时去掉），保序
    seen, uniq = set(), []
    for e in result["entries"]:
        key = e["link"] or e["guid"] or e["title"]
        if key and key in seen:
            continue
        seen.add(key)
        uniq.append(e)
    result["entries"] = uniq[:max(1, limit)]
    result["entry_count"] = len(result["entries"])
    return result


# ---------------------------------------------------------------- 引用编号
_LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\((https?://[^)\s]+)\)")


def citations(markdown):
    """Markdown 链接 -> 正文 [n] 编号 + 文末 References（同 URL 同号）。

    代码块内的链接不动（那是代码不是引用）；图片不动。
    """
    refs, order = {}, []

    def repl(m):
        url = m.group(2)
        if url not in refs:
            refs[url] = len(order) + 1
            order.append((m.group(1).strip(), url))
        return f"{m.group(1)} [{refs[url]}]"

    out, in_fence = [], False
    for line in (markdown or "").splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(line)
        elif in_fence:
            out.append(line)
        else:
            out.append(_LINK.sub(repl, line))
    text = "\n".join(out)
    if order:
        text += "\n\n## References\n\n" + "\n".join(
            f"[{i}] {title} — {url}"
            for i, (title, url) in enumerate(order, 1)) + "\n"
    return {"markdown": text, "reference_count": len(order),
            "references": [{"n": i, "title": t, "url": u}
                           for i, (t, u) in enumerate(order, 1)]}


# ---------------------------------------------------------------- 去重
def _shingles(text, k=5):
    words = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", (text or "").lower())
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i:i + k]) for i in range(len(words) - k + 1)}


def dedup_pages(pages, threshold=0.85):
    """精确（正文哈希）+ 近重复（词 shingle Jaccard）去重，保留首篇。

    返回 (kept, dropped)；dropped 标注 dup_of/similarity/kind，不静默丢。
    小批量直接两两比（大批量请先分片，诚实标注）。
    """
    kept, dropped, seen_hash, kept_shingles = [], [], {}, []
    for pg in pages:
        text = pg.get("markdown") or pg.get("text") or ""
        digest = hashlib.sha256(
            re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()
        if text.strip() and digest in seen_hash:
            dropped.append({"url": pg.get("url", ""), "kind": "exact",
                            "dup_of": seen_hash[digest], "similarity": 1.0})
            continue
        shingles = _shingles(text)
        dup = None
        for other, other_shingles in zip(kept, kept_shingles):
            if not shingles or not other_shingles:
                continue
            sim = len(shingles & other_shingles) / len(shingles | other_shingles)
            if sim >= threshold:
                dup = {"url": pg.get("url", ""), "kind": "near",
                       "dup_of": other.get("url", ""),
                       "similarity": round(sim, 3)}
                break
        if dup:
            dropped.append(dup)
            continue
        seen_hash[digest] = pg.get("url", "")
        kept.append(pg)
        kept_shingles.append(shingles)
    return kept, dropped


# ---------------------------------------------------------------- 导出
_CSV_FIELDS = ["url", "title", "description", "author", "published",
               "lang", "word_count", "link_count", "image_count"]


def pages_to_jsonl(pages):
    """一行一页 JSON（Scrapy jsonlines 式，适合管道/增量追加）。"""
    return "".join(json.dumps(pg, ensure_ascii=False) + "\n" for pg in pages)


def pages_to_csv(pages):
    """元数据 CSV（正文不进 CSV，避免单元格爆炸；正文用 md/jsonl）。"""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for pg in pages:
        meta = pg.get("metadata") or {}
        writer.writerow({
            "url": pg.get("url", ""), "title": pg.get("title", ""),
            "description": pg.get("description") or meta.get("description", ""),
            "author": pg.get("author") or meta.get("author", ""),
            "published": pg.get("published") or meta.get("published", ""),
            "lang": pg.get("lang") or meta.get("lang", ""),
            "word_count": pg.get("word_count", ""),
            "link_count": len(pg.get("links") or []),
            "image_count": len(pg.get("images") or []),
        })
    return buf.getvalue()

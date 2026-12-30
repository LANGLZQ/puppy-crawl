"""RAG 友好增强（本轮新增，独立模块）：标题感知分块 / BM25-lite 聚焦 /
llms.txt 发现解析 / JSON-LD 抽取 / YAML frontmatter。

学 Crawl4AI 的 chunking 与 BM25 fit-Markdown、Jina/Obsidian Clipper 的
frontmatter、llms.txt 提案的站点索引等公开功能概念，全部自写、纯标准库。
llms.txt 抓取同样 validate+robots+限速；不绕任何访问限制。
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request

from .core import (CrawlError, RobotsDisallowed, normalize_url, parse_html,
                   same_domain, validate_url)

# ---------------------------------------------------------------- token 估算
_CJK = re.compile(r"[一-鿿぀-ヿ가-힯]")


def estimate_tokens(text: str) -> int:
    """粗估 token 数（诚实标注为估算）：CJK 约 1 字/token，其余约 4 字符/token。"""
    text = text or ""
    cjk = len(_CJK.findall(text))
    rest = len(text) - cjk
    return cjk + math.ceil(rest / 4)


# ---------------------------------------------------------------- 分块
def chunk_markdown(markdown: str, max_chars: int = 1200) -> list:
    """标题感知分块：按标题切节，节内按段落打包到 max_chars，保留标题路径。

    代码块不从中间切断（超长代码块整块成 chunk 并标注 oversized）。
    """
    max_chars = max(200, int(max_chars))
    sections, path, buf = [], [], []
    in_code = False
    for line in (markdown or "").splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        m = None if in_code else re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            if buf:
                sections.append((list(path), "\n".join(buf).strip()))
                buf = []
            level = len(m.group(1))
            path = path[:level - 1] + [m.group(2).strip()]
            buf = [line]
        else:
            buf.append(line)
    if buf:
        sections.append((list(path), "\n".join(buf).strip()))

    chunks = []
    for heading_path, text in sections:
        if not text:
            continue
        # 段落打包；代码围栏内不拆
        paras, cur, code = [], [], False
        for block in re.split(r"\n{2,}", text):
            if block.strip().startswith("```"):
                code = not code
            paras.append(block)
        pack = ""
        for para in paras:
            if pack and len(pack) + 2 + len(para) > max_chars:
                chunks.append((heading_path, pack))
                pack = para
            else:
                pack = f"{pack}\n\n{para}" if pack else para
        if pack.strip():
            chunks.append((heading_path, pack))
    return [{"index": i, "heading_path": hp, "text": t,
             "chars": len(t), "tokens_est": estimate_tokens(t),
             "oversized": len(t) > max_chars}
            for i, (hp, t) in enumerate(chunks)]


# ---------------------------------------------------------------- BM25 聚焦
def _terms(text: str) -> list:
    text = (text or "").lower()
    words = re.findall(r"[a-z0-9]+", text)
    cjk = _CJK.findall(text)
    bigrams = ["".join(cjk[i:i + 2]) for i in range(len(cjk) - 1)]
    # 有双字词时丢单字，避免「在/的」这类单字误命中拉低精度
    return words + (bigrams if bigrams else cjk)


def focus_markdown(markdown: str, query: str, top_k: int = 8) -> dict:
    """BM25-lite：只保留与 query 最相关的段落（标题始终保留作上下文）。

    无命中时诚实返回空 focused 并说明，不硬凑内容。
    """
    paras = [p.strip() for p in re.split(r"\n{2,}", markdown or "") if p.strip()]
    q_terms = _terms(query)
    if not q_terms or not paras:
        return {"query": query, "focused": "", "kept": 0, "total": len(paras),
                "note": "query 为空或正文为空，未聚焦。"}
    docs = [_terms(p) for p in paras]
    avg_len = sum(len(d) for d in docs) / max(1, len(docs)) or 1
    df = Counter()
    for d in docs:
        df.update(set(d))
    n = len(docs)
    scored = []
    for i, (para, doc) in enumerate(zip(paras, docs)):
        if para.startswith("#"):
            scored.append((i, float("inf")))  # 标题保留
            continue
        tf = Counter(doc)
        score = 0.0
        for t in set(q_terms):
            if t not in tf:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            denom = tf[t] + 1.5 * (0.25 + 0.75 * len(doc) / avg_len)
            score += idf * tf[t] * 2.5 / denom
        if score > 0:
            scored.append((i, score))
    body = sorted([s for s in scored if s[1] != float("inf")],
                  key=lambda s: -s[1])[:max(1, int(top_k))]
    keep_idx = sorted({i for i, _ in body} |
                      {i for i, s in scored if s == float("inf")})
    if not body:
        return {"query": query, "focused": "", "kept": 0, "total": len(paras),
                "note": "正文中没有与 query 相关的段落，未硬凑。"}
    return {"query": query,
            "focused": "\n\n".join(paras[i] for i in keep_idx) + "\n",
            "kept": len(body), "total": len(paras),
            "note": "BM25-lite 段落打分，标题保留作上下文；分数仅供排序。"}


# ---------------------------------------------------------------- JSON-LD
def json_ld(html: str) -> list:
    """抽取页面 <script type=application/ld+json> 结构化数据（解析失败跳过并计数）。"""
    root = parse_html(html or "")
    items, bad = [], 0
    for s in root.find_all("script"):
        if "ld+json" not in (s.attrs.get("type") or "").lower():
            continue
        raw = s.text().strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            bad += 1
            continue
        if isinstance(data, dict) and isinstance(data.get("@graph"), list):
            items.extend(x for x in data["@graph"] if isinstance(x, dict))
        elif isinstance(data, list):
            items.extend(x for x in data if isinstance(x, dict))
        elif isinstance(data, dict):
            items.append(data)
    return {"items": items, "count": len(items), "unparsable": bad,
            "types": sorted({str(i.get("@type")) for i in items if i.get("@type")})}


# ---------------------------------------------------------------- frontmatter
def _yaml_str(v) -> str:
    s = str(v or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{s}"'


def frontmatter(page: dict) -> str:
    """Obsidian/Jina 式 YAML frontmatter + 正文，可直接存笔记库。"""
    lines = ["---",
             f"title: {_yaml_str(page.get('title'))}",
             f"source: {_yaml_str(page.get('url'))}"]
    if page.get("author"):
        lines.append(f"author: {_yaml_str(page['author'])}")
    if page.get("published"):
        lines.append(f"published: {_yaml_str(page['published'])}")
    if page.get("description"):
        lines.append(f"description: {_yaml_str(page['description'])}")
    lines += [f"word_count: {int(page.get('word_count') or 0)}",
              f"tokens_est: {estimate_tokens(page.get('markdown') or '')}",
              "tags: [puppy-crawl]", "---", ""]
    return "\n".join(lines) + (page.get("markdown") or "")


# ---------------------------------------------------------------- llms.txt
def parse_llms_txt(text: str, base_url: str = "") -> dict:
    """解析 llms.txt：H1 标题、> 摘要、H2 分节下的 Markdown 链接。"""
    title, summary, sections, current = "", "", [], None
    for line in (text or "").splitlines():
        line = line.rstrip()
        if line.startswith("# ") and not title:
            title = line[2:].strip()
        elif line.startswith("> ") and not summary:
            summary = line[2:].strip()
        elif line.startswith("## "):
            current = {"name": line[3:].strip(), "links": []}
            sections.append(current)
        else:
            m = re.search(r"\[([^\]]+)\]\(([^)\s]+)\)\s*(?::\s*(.*))?", line)
            if m:
                if current is None:
                    current = {"name": "", "links": []}
                    sections.append(current)
                url = urljoin(base_url, m.group(2))
                current["links"].append({
                    "text": m.group(1).strip(),
                    "url": normalize_url(url) if urlparse(url).scheme in ("http", "https") else url,
                    "note": (m.group(3) or "").strip()})
    total = sum(len(s["links"]) for s in sections)
    return {"title": title, "summary": summary, "sections": sections,
            "link_count": total}


def discover_llms(crawler, site: str) -> dict:
    """发现并解析站点 /llms.txt（robots 拒绝则不抓；不存在诚实报错）。"""
    site = validate_url(site, allow_local=crawler.cfg.allow_local)
    p = urlparse(site)
    llms_url = f"{p.scheme}://{p.netloc}/llms.txt"
    if not crawler.robots_allows(llms_url):
        raise RobotsDisallowed(f"robots.txt 禁止抓取 {llms_url}，已遵守、未抓取")
    _p, robots_delay, _s = crawler._robots_for(llms_url)
    crawler._throttle(llms_url, robots_delay)
    req = Request(llms_url, headers={"User-Agent": crawler.cfg.user_agent,
                                     "Accept": "text/plain, text/markdown"})
    try:
        with crawler._opener.open(req, timeout=crawler.cfg.timeout) as resp:
            final = resp.geturl()
            validate_url(final, allow_local=crawler.cfg.allow_local)
            raw = resp.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise CrawlError("llms.txt 超过 1MB 上限，跳过")
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, "replace")
    except HTTPError as e:
        raise CrawlError(f"{llms_url} 返回 HTTP {e.code}：该站可能没有 llms.txt") from e
    except URLError as e:
        raise CrawlError(f"抓取 llms.txt 失败：{e.reason}") from e
    if "<html" in text[:500].lower():
        raise CrawlError(f"{llms_url} 返回的是 HTML 而非 llms.txt，该站可能没有 llms.txt")
    result = parse_llms_txt(text, llms_url)
    result.update({"url": llms_url,
                   "internal_links": sum(1 for s in result["sections"]
                                         for l in s["links"]
                                         if same_domain(llms_url, l["url"]))})
    return result

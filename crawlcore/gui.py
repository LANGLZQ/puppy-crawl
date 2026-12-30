"""tkinter GUI：单页/整站/批量/sitemap 分组按钮，深浅色一致。"""
import json
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .core import CrawlConfig, Crawler
from . import extract_plus, rag_plus

LIGHT = {"bg": "#ffffff", "fg": "#1a1a1a", "panel": "#f3f4f6"}
DARK = {"bg": "#1e1e1e", "fg": "#eeeeee", "panel": "#2a2a2a"}


def run_gui():
    root = tk.Tk()
    root.title("小狗抓取 puppy-crawl")
    root.geometry("980x640")
    theme = {"dark": False}

    top = ttk.LabelFrame(root, text="目标网址（批量时每行一个）")
    top.pack(fill="x", padx=8, pady=6)
    url_box = tk.Text(top, height=3, wrap="word")
    url_box.pack(fill="x", padx=6, pady=6)
    url_box.insert("1.0", "https://example.com/")

    opts = ttk.LabelFrame(root, text="礼貌爬取设置")
    opts.pack(fill="x", padx=8, pady=2)
    depth = tk.StringVar(value="2")
    max_pages = tk.StringVar(value="50")
    delay = tk.StringVar(value="0.5")
    same_domain = tk.BooleanVar(value=True)
    allow_local = tk.BooleanVar(value=False)
    for label, var, w in [("深度", depth, 5), ("最多页数", max_pages, 6), ("间隔秒", delay, 6)]:
        ttk.Label(opts, text=label).pack(side="left", padx=(8, 2), pady=6)
        ttk.Entry(opts, textvariable=var, width=w).pack(side="left")
    ttk.Checkbutton(opts, text="只抓同域", variable=same_domain).pack(side="left", padx=8)
    ttk.Checkbutton(opts, text="允许本机（自检）", variable=allow_local).pack(side="left")

    actions = ttk.LabelFrame(root, text="抓取动作（遵守 robots.txt，不绕登录/付费墙）")
    actions.pack(fill="x", padx=8, pady=4)
    status = tk.StringVar(value="就绪")

    out_frame = ttk.LabelFrame(root, text="结果（Markdown / JSON）")
    out_frame.pack(fill="both", expand=True, padx=8, pady=4)
    out = tk.Text(out_frame, wrap="word")
    scroll = ttk.Scrollbar(out_frame, command=out.yview)
    out.configure(yscrollcommand=scroll.set)
    out.pack(side="left", fill="both", expand=True, padx=6, pady=6)
    scroll.pack(side="right", fill="y")

    ttk.Label(root, textvariable=status).pack(fill="x", padx=8, pady=(0, 6))

    def urls():
        return [ln.strip() for ln in url_box.get("1.0", "end").splitlines() if ln.strip()]

    def make_crawler():
        return Crawler(CrawlConfig(
            delay=float(delay.get() or 0.5), max_depth=int(depth.get() or 2),
            max_pages=int(max_pages.get() or 50),
            same_domain_only=same_domain.get(), allow_local=allow_local.get()))

    def show(text, msg):
        def apply():
            out.delete("1.0", "end")
            out.insert("1.0", text)
            status.set(msg)
        root.after(0, apply)

    def run_async(fn, label):
        if not urls():
            messagebox.showwarning("小狗抓取", "先填网址")
            return
        status.set(f"{label}中…（限速抓取，请稍等）")

        def work():
            try:
                fn()
            except Exception as e:  # GUI 里如实报错，不装成功
                show("", f"失败：{e}")
        threading.Thread(target=work, daemon=True).start()

    def do_single():
        pg = make_crawler().fetch_page(urls()[0])
        show(pg["markdown"], f"单页完成：{pg.get('title','')}（{pg['word_count']} 词，"
                              f"{len(pg['links'])} 个链接）")

    def do_crawl():
        r = make_crawler().crawl(urls()[0])
        text = "\n\n---\n\n".join(f"<!-- {p['url']} -->\n{p['markdown']}" for p in r["pages"])
        show(text, f"整站完成：{len(r['pages'])} 页，错误 {len(r['errors'])}，"
                   f"robots 拒绝 {len(r['blocked_by_robots'])}")

    def do_batch():
        r = make_crawler().batch(urls())
        text = "\n\n---\n\n".join(f"<!-- {p['url']} -->\n{p['markdown']}" for p in r["pages"])
        errs = "\n".join(f"{e['url']}: {e['error']}" for e in r["errors"])
        show(text + ("\n\n[错误]\n" + errs if errs else ""),
             f"批量完成：成功 {len(r['pages'])}，失败 {len(r['errors'])}")

    def do_sitemap():
        r = make_crawler().discover_sitemap(urls()[0])
        show("\n".join(r["urls"]), f"sitemap 发现 {len(r['urls'])} 个 URL")

    def do_map():
        r = extract_plus.site_map(make_crawler(), urls()[0])
        text = "\n".join(r["allowed"])
        if r["blocked_by_robots"]:
            text += "\n\n[robots 拒绝，未抓]\n" + "\n".join(r["blocked_by_robots"])
        show(text, f"站点地图：发现 {r['discovered']}，允许 {len(r['allowed'])}，拒绝 {len(r['blocked_by_robots'])}")

    def do_report():
        r = extract_plus.crawl_with_retry(make_crawler(), urls()[0], retries=2)
        show(extract_plus.report_markdown(r["report"]),
             f"爬取报告：成功 {r['report']['pages_ok']}，失败 {r['report']['pages_failed']}")

    def do_llms():
        r = rag_plus.discover_llms(make_crawler(), urls()[0])
        text = "\n".join(l["url"] for sec in r["sections"] for l in sec["links"])
        show(text or "（llms.txt 里没有链接）",
             f"llms.txt：{r['title']}，{r['link_count']} 个链接")

    def do_chunk():
        pg = make_crawler().fetch_page(urls()[0])
        chunks = rag_plus.chunk_markdown(pg["markdown"])
        show(json.dumps(chunks, ensure_ascii=False, indent=2),
             f"RAG 分块 {len(chunks)} 块，token 估算 {sum(c['tokens_est'] for c in chunks)}")

    def do_json():
        pg = make_crawler().fetch_page(urls()[0])
        show(json.dumps(pg, ensure_ascii=False, indent=2), "结构化 JSON 已生成")

    def save():
        path = filedialog.asksaveasfilename(defaultextension=".md",
                                            filetypes=[("Markdown", "*.md"), ("JSON", "*.json"),
                                                       ("文本", "*.txt")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(out.get("1.0", "end"))
            status.set(f"已保存到 {path}")

    def toggle_theme():
        theme["dark"] = not theme["dark"]
        c = DARK if theme["dark"] else LIGHT
        for w in (url_box, out):
            w.configure(bg=c["bg"], fg=c["fg"], insertbackground=c["fg"])
        root.configure(bg=c["panel"])

    for label, fn in [("单页抓取", lambda: run_async(do_single, "单页抓取")),
                      ("整站爬取", lambda: run_async(do_crawl, "整站爬取")),
                      ("批量抓取", lambda: run_async(do_batch, "批量抓取")),
                      ("Sitemap 发现", lambda: run_async(do_sitemap, "Sitemap 发现")),
                      ("结构化 JSON", lambda: run_async(do_json, "抽取")),
                      ("站点地图", lambda: run_async(do_map, "站点地图")),
                      ("爬取报告", lambda: run_async(do_report, "爬取报告")),
                      ("llms.txt", lambda: run_async(do_llms, "llms.txt 发现")),
                      ("RAG分块", lambda: run_async(do_chunk, "RAG分块")),
                      ("保存结果", save), ("深/浅色", toggle_theme)]:
        ttk.Button(actions, text=label, command=fn).pack(side="left", padx=4, pady=6)

    toggle_theme(); toggle_theme()  # 初始化为浅色一致配色
    root.mainloop()


if __name__ == "__main__":
    run_gui()

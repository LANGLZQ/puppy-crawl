"""小狗抓取：网页转 AI 数据。"""
from .core import VERSION, Crawler, CrawlConfig, extract, html_to_markdown
__version__ = VERSION
__all__ = ["VERSION","Crawler","CrawlConfig","extract","html_to_markdown"]

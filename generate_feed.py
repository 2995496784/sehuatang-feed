#!/usr/bin/env python3
"""Generate an RSS 2.0 feed from a Discuz! forum keyword search.

Default target: sehuatang.net search for "新作预告", ordered by last post.
Only the Python standard library is used, so it runs anywhere Python 3.10+
is available (including a plain GitHub Actions runner).

The search is always started from the stable entry URL *without* a
``searchid`` (that id is a server-side search-cache key and can expire);
the site redirects to a fresh result page and we parse that.
"""

from __future__ import annotations

import argparse
import html
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.cookiejar import CookieJar
from pathlib import Path
from xml.etree import ElementTree as ET

BASE = "https://sehuatang.net/"
# Hosts serving the same forum, tried in order when fetching. The main
# domain sits behind a Cloudflare bot check that datacenter IPs (e.g.
# GitHub Actions runners) cannot pass, so mirror domains are fallbacks.
# Item links in the feed always use BASE regardless of the fetch host.
# Override with SEHUATANG_HOSTS="https://a.example/,https://b.example/".
DEFAULT_HOSTS = [
    "https://sehuatang.net/",
    "https://sehuatang.org/",
    "https://dmn12.vip/",
    "https://30fjp.com/",
    "https://jq2t4.com/",
    "https://kpqq4.com/",
    "https://xo6c5.com/",
]
DEFAULT_KEYWORD = "新作预告"
# Titles containing any of these terms are excluded from the feed.
DEFAULT_EXCLUDE_TITLE_TERMS = ["动态"]
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TZ_SHANGHAI = timezone(timedelta(hours=8))

# A result title link. This site renders it as
# forum.php?mod=viewthread&tid=3987195&highlight=... ; other Discuz!
# installs use the pseudo-static thread-{tid}-1-1.html form. Accept both.
THREAD_LINK_RE = re.compile(
    r'<a[^>]+href=["\']([^"\']*(?:mod=viewthread(?:&amp;|&)tid=(\d+)|thread-(\d+)-1-1\.html)[^"\']*)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})")
# Author link: space-uid-{uid}.html (pseudo-static) or home.php?mod=space&uid=
AUTHOR_RE = re.compile(
    r'<a[^>]+href=["\'][^"\']*(?:space-uid-\d+\.html|home\.php\?mod=space(?:&amp;|&)uid=\d+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
# Forum link: forum-{fid}-1.html (pseudo-static) or forum.php?mod=forumdisplay&fid=
FORUM_RE = re.compile(
    r'<a[^>]+href=["\'][^"\']*(?:forum-\d+-1\.html|forum\.php\?mod=forumdisplay(?:&amp;|&)fid=\d+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
REPLIES_VIEWS_RE = re.compile(r"([\d,]+)\s*个回复\s*[-–—]\s*([\d,]+)\s*次查看")
# Pagination links on a result page, e.g. search.php?...&page=2
PAGE_LINK_RE = re.compile(
    r'<a[^>]+href=["\']([^"\']*search\.php\?[^"\']*(?:&amp;|&)page=(\d+)[^"\']*)["\']',
    re.IGNORECASE,
)
SAFEID_RE = re.compile(r"safeid\s*=\s*'([^']+)'")
TAG_RE = re.compile(r"<[^>]+>")


def strip_tags(fragment: str) -> str:
    # Remove tags without inserting spaces, so a highlighted keyword inside
    # a title (e.g. 本周<font color=red>新作预告</font>！) stays intact.
    text = TAG_RE.sub("", fragment or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


class Fetcher:
    """Small cookie-aware fetcher that copes with the site's entry check.

    The site may first show a "confirm access" interstitial whose script
    carries a ``safeid`` value; sending it back as a cookie (the same trick
    RSSHub's sehuatang route uses) lets the real page through.
    """

    def __init__(self, base: str = BASE) -> None:
        self.base = base if base.endswith("/") else base + "/"
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.safeid: str | None = None
        # Optional login cookie, supplied via environment / CI secret only.
        self.extra_cookie = os.environ.get("SEHUATANG_COOKIE", "").strip()
        # Diagnostics from the most recent search fetch (no secrets).
        self.last_final_url = ""
        self.last_page_len = 0
        self.last_title = ""

    def _headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": self.base,
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-User": "?1",
        }
        cookies = []
        if self.safeid:
            cookies.append(f"safeid={self.safeid}")
        if self.extra_cookie:
            cookies.append(self.extra_cookie)
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        return headers

    def get(self, url: str) -> str:
        return self.get_with_url(url)[1]

    def get_with_url(self, url: str) -> tuple[str, str]:
        request = urllib.request.Request(url, headers=self._headers())
        with self.opener.open(request, timeout=30) as response:
            raw = response.read()
            final_url = response.geturl()
            charset = response.headers.get_content_charset() or "utf-8"
        try:
            return final_url, raw.decode(charset, errors="replace")
        except LookupError:
            return final_url, raw.decode("utf-8", errors="replace")

    def get_search_page(self, keyword: str) -> str:
        # Prime the safeid cookie from the homepage if one is offered.
        try:
            home = self.get(self.base)
            match = SAFEID_RE.search(home)
            if match:
                self.safeid = match.group(1)
        except Exception:
            pass  # The search request below may still work without it.

        query = urllib.parse.urlencode(
            {"mod": "forum", "srchtxt": keyword, "searchsubmit": "yes"}
        )
        url = f"{self.base}search.php?{query}"
        final_url, page = self.get_with_url(url)

        # Interstitial instead of results: pick up its safeid and retry once.
        if "viewthread" not in page and "thread-" not in page:
            match = SAFEID_RE.search(page)
            if match and match.group(1) != self.safeid:
                self.safeid = match.group(1)
                final_url, page = self.get_with_url(url)

        self.last_final_url = final_url
        self.last_page_len = len(page)
        title_match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        self.last_title = strip_tags(title_match.group(1)) if title_match else ""
        return page

    def describe_last(self) -> str:
        """One-line, secret-free summary of the last search fetch."""
        # Drop the query string: challenge redirects carry tokens there.
        url = self.last_final_url.split("?", 1)[0]
        return (
            f"host={self.base} final={url} bytes={self.last_page_len} "
            f"title={self.last_title[:80]!r}"
        )

    def get_search_pages(self, keyword: str, max_pages: int = 3) -> list[str]:
        """Fetch consecutive result pages, following the pagination links.

        Extra pages let the feed stay full after title filtering removes
        some items from the first page.
        """
        pages = [self.get_search_page(keyword)]
        visited = {1}
        while len(pages) < max_pages:
            candidates = [
                (int(page_no), href)
                for href, page_no in PAGE_LINK_RE.findall(pages[-1])
                if int(page_no) not in visited
            ]
            next_url = None
            if candidates:
                page_no, href = min(candidates)
                next_url = urllib.parse.urljoin(self.base, html.unescape(href))
                visited.add(page_no)
            if not next_url:
                break
            pages.append(self.get(next_url))
        return pages


def parse_items(
    page: str,
    limit: int = 30,
    exclude_title_terms: list[str] | None = None,
) -> list[dict]:
    """Extract result items from a Discuz! search-result page.

    Items whose title contains any of ``exclude_title_terms`` are skipped
    (by default titles containing "动态").
    """
    if exclude_title_terms is None:
        exclude_title_terms = DEFAULT_EXCLUDE_TITLE_TERMS
    matches = list(THREAD_LINK_RE.finditer(page))
    items: list[dict] = []
    seen: set[str] = set()

    for index, match in enumerate(matches):
        tid = match.group(2) or match.group(3)
        title_html = match.group(4)
        if tid in seen:
            continue
        title = strip_tags(title_html)
        if not title:
            continue
        seen.add(tid)
        if any(term and term in title for term in exclude_title_terms):
            continue

        # Everything belonging to this result sits between its title link
        # and the next result's title link.
        end = matches[index + 1].start() if index + 1 < len(matches) else len(page)
        block = page[match.end() : end]

        date_match = DATE_RE.search(block)
        pub_date = None
        if date_match:
            naive = datetime.strptime(
                f"{date_match.group(1)} {date_match.group(2)}", "%Y-%m-%d %H:%M"
            )
            pub_date = naive.replace(tzinfo=TZ_SHANGHAI)

        author_match = AUTHOR_RE.search(block)
        forum_match = FORUM_RE.search(block)
        stats_match = REPLIES_VIEWS_RE.search(strip_tags(block))

        # Summary: the longest plain-text chunk in the block that is not
        # the title / author / forum line.
        summary = ""
        for para in re.findall(r"<p[^>]*>(.*?)</p>", block, re.DOTALL | re.IGNORECASE):
            text = strip_tags(para)
            if (
                "个回复" in text
                or DATE_RE.search(text)
                or "home.php" in para
                or "space-uid-" in para
            ):
                continue  # stats line or the date/author/forum meta line
            if len(text) > len(summary):
                summary = text

        items.append(
            {
                "tid": tid,
                "title": title,
                # Canonical thread URL, without the highlight parameter.
                "link": f"{BASE}forum.php?mod=viewthread&tid={tid}",
                "pub_date": pub_date,
                "author": strip_tags(author_match.group(1)) if author_match else "",
                "forum": strip_tags(forum_match.group(1)) if forum_match else "",
                "replies": stats_match.group(1) if stats_match else "",
                "views": stats_match.group(2) if stats_match else "",
                "summary": summary,
            }
        )
        if len(items) >= limit:
            break
    return items


def build_rss(items: list[dict], keyword: str, feed_url: str = "") -> bytes:
    ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    ET.register_namespace("dc", "http://purl.org/dc/elements/1.1/")
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    def add(parent, tag, text):
        element = ET.SubElement(parent, tag)
        element.text = text
        return element

    search_url = (
        f"{BASE}search.php?mod=forum&srchtxt="
        f"{urllib.parse.quote(keyword)}&searchsubmit=yes"
    )
    add(channel, "title", f"98堂[原色花堂] - {keyword}")
    add(channel, "link", search_url)
    add(channel, "description", f"sehuatang.net 论坛搜索「{keyword}」的最新帖子")
    add(channel, "language", "zh-CN")
    add(channel, "lastBuildDate", format_datetime(datetime.now(timezone.utc)))
    add(channel, "ttl", "60")
    if feed_url:
        ET.SubElement(
            channel,
            "{http://www.w3.org/2005/Atom}link",
            {"href": feed_url, "rel": "self", "type": "application/rss+xml"},
        )

    for item in items:
        node = ET.SubElement(channel, "item")
        add(node, "title", item["title"])
        add(node, "link", item["link"])
        guid = add(node, "guid", f"sehuatang-thread-{item['tid']}")
        guid.set("isPermaLink", "false")
        if item["pub_date"]:
            add(node, "pubDate", format_datetime(item["pub_date"]))
        if item["author"]:
            add(node, "{http://purl.org/dc/elements/1.1/}creator", item["author"])
        if item["forum"]:
            add(node, "category", item["forum"])
        description_parts = []
        if item["summary"]:
            description_parts.append(item["summary"])
        if item["replies"] or item["views"]:
            description_parts.append(
                f"{item['replies']} 个回复 - {item['views']} 次查看"
            )
        if description_parts:
            add(node, "description", "\n".join(description_parts))

    ET.indent(rss, space="  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyword", default=DEFAULT_KEYWORD)
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument(
        "--exclude-title",
        action="append",
        default=None,
        metavar="TERM",
        help=(
            "Exclude items whose title contains TERM. Repeatable. "
            "Defaults to excluding 动态; pass --exclude-title '' to disable."
        ),
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=3,
        help="Result pages to scan so filtering does not shrink the feed.",
    )
    parser.add_argument("--output", default="public/feed.xml")
    parser.add_argument(
        "--feed-url",
        default=os.environ.get("FEED_URL", ""),
        help="Public URL of the feed itself (for atom:link rel=self).",
    )
    parser.add_argument(
        "--html-file",
        help="Parse a saved search-result page instead of fetching (for tests).",
    )
    args = parser.parse_args(argv)

    exclude_terms = (
        DEFAULT_EXCLUDE_TITLE_TERMS
        if args.exclude_title is None
        else [term for term in args.exclude_title if term]
    )

    def collect(pages: list[str]) -> list[dict]:
        found: list[dict] = []
        seen_tids: set[str] = set()
        for page in pages:
            for item in parse_items(
                page, limit=args.limit, exclude_title_terms=exclude_terms
            ):
                if item["tid"] in seen_tids:
                    continue
                seen_tids.add(item["tid"])
                found.append(item)
                if len(found) >= args.limit:
                    return found
        return found

    items: list[dict] = []
    if args.html_file:
        pages = [Path(args.html_file).read_text(encoding="utf-8", errors="replace")]
        items = collect(pages)
    else:
        hosts = [
            h.strip()
            for h in os.environ.get("SEHUATANG_HOSTS", "").split(",")
            if h.strip()
        ] or DEFAULT_HOSTS
        for host in hosts:
            fetcher = Fetcher(host)
            try:
                pages = fetcher.get_search_pages(
                    args.keyword, max_pages=args.max_pages
                )
            except Exception as exc:  # DNS / TLS / HTTP error: try next host.
                print(f"WARN: fetch failed for {host}: {exc}", file=sys.stderr)
                continue
            items = collect(pages)
            print(
                f"Fetched via {fetcher.describe_last()} -> {len(items)} items",
                file=sys.stderr,
            )
            if items:
                break
    if not items:
        # Fail loudly and leave any previously published feed untouched.
        print(
            "ERROR: no result items parsed from any host; the site layout "
            "or access check (e.g. Cloudflare bot verification) may have "
            "changed. Existing feed was not overwritten.",
            file=sys.stderr,
        )
        return 1

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(build_rss(items, args.keyword, args.feed_url))
    print(f"Wrote {len(items)} items to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

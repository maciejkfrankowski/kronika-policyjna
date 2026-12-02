"""Pobieranie i parsowanie komunikatów z serwisów *.policja.gov.pl."""
from __future__ import annotations

import hashlib
import logging
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Iterator
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .models import Article
from .sources import Source

log = logging.getLogger(__name__)

USER_AGENT = "kronika-policyjna/0.1 (prototyp; kontakt w README)"
ARTICLE_ID_RE = re.compile(r"/(\d+),[^/]+\.html$")
DATE_RE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")


class Fetcher:
    """HTTP z limitem tempa i cache na dysku (ponowne uruchomienia nie obciążają serwisu)."""

    def __init__(self, cache_dir: Path | None = None, delay: float = 1.5, timeout: int = 30):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.cache_dir = cache_dir
        self.delay = delay
        self.timeout = timeout
        self._last = 0.0
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    def get(self, url: str, use_cache: bool = True) -> str:
        cache_file = None
        if self.cache_dir:
            cache_file = self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".html")
            if use_cache and cache_file.exists():
                return cache_file.read_text(encoding="utf-8")
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        log.info("GET %s", url)
        resp = self.session.get(url, timeout=self.timeout)
        self._last = time.monotonic()
        resp.raise_for_status()
        resp.encoding = resp.encoding or "utf-8"
        html = resp.text
        if cache_file:
            cache_file.write_text(html, encoding="utf-8")
        return html


def parse_list(html: str, source: Source) -> list[dict]:
    """Zwraca wpisy z listy: url, article_id, title, lead, published."""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    # Dwa warianty szablonu CMS: kafelki `li.nnews` (z datą) i lista `li.strzRight` (bez daty).
    for li in soup.select("li.nnews, li.strzRight"):
        a = li.find("a", href=True)
        if not a:
            continue
        url = urljoin(source.base_url, a["href"])
        m = ARTICLE_ID_RE.search(a["href"])
        t = li.find("time")
        published = None
        if t and t.get("datetime"):
            published = date.fromisoformat(t["datetime"][:10])
        if not m:
            continue  # link poza CMS (np. gov.pl)
        head = li.find("h3") or li.find("strong")
        title = head.get_text(" ", strip=True) if head else a.get_text(" ", strip=True)
        p = li.find("p")
        if p:
            lead = p.get_text(" ", strip=True)
        else:
            lead = a.get_text(" ", strip=True)
            lead = lead[len(title):].strip() if lead.startswith(title) else lead
        items.append({
            "url": url,
            "article_id": m.group(1),
            "title": title,
            "lead": lead,
            "published": published,
        })
    return items


def parse_article(html: str, source: Source, meta: dict) -> Article:
    soup = BeautifulSoup(html, "html.parser")
    art = soup.select_one("article.txt") or soup
    h2 = art.select_one(".head-title h2")
    title = h2.get_text(" ", strip=True) if h2 else meta["title"]

    published = meta.get("published")
    data = art.select_one(".data")
    if data and (m := DATE_RE.search(data.get_text())):
        published = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    if published is None:
        published = datetime.now().date()

    intro = art.select_one("p.intro")
    lead = intro.get_text(" ", strip=True) if intro else meta.get("lead", "")

    paragraphs = []
    for p in art.find_all("p", recursive=False):
        if "intro" in (p.get("class") or []):
            continue
        txt = p.get_text(" ", strip=True)
        if txt:
            paragraphs.append(txt)
    images = [urljoin(source.base_url, a["href"]) for a in art.select(".zdjecia a[href]")]
    videos = parse_videos(art, source.base_url)

    return Article(
        source_id=source.id,
        article_id=meta["article_id"],
        url=meta["url"],
        title=title,
        published=published,
        lead=lead,
        body="\n\n".join(paragraphs),
        images=images,
        videos=videos,
    )


_YT_ID = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=)|youtu\.be/)([\w-]{11})")


def parse_videos(art, base_url: str) -> list[str]:
    """Filmy w komunikacie: <lite-youtube videoid>, iframe YouTube, <video>/<a> do .mp4."""
    out: list[str] = []
    for el in art.select("lite-youtube[videoid]"):
        out.append(f"https://www.youtube.com/watch?v={el['videoid']}")
    for el in art.select("iframe[src], a[href]"):
        if m := _YT_ID.search(el.get("src") or el.get("href") or ""):
            out.append(f"https://www.youtube.com/watch?v={m.group(1)}")
    for el in art.select("video[src], video source[src], a[href$='.mp4']"):
        out.append(urljoin(base_url, el.get("src") or el.get("href")))
    return list(dict.fromkeys(out))


def iter_list_pages(fetcher: Fetcher, source: Source, max_pages: int) -> Iterator[dict]:
    for page in range(1, max_pages + 1):
        url = source.base_url + source.list_path + (f"?page={page}" if page > 1 else "")
        # Listy zawsze świeże (nowe komunikaty), artykuły z cache.
        items = parse_list(fetcher.get(url, use_cache=False), source)
        if not items:
            return
        yield from items


def scrape(
    fetcher: Fetcher,
    source: Source,
    since: date | None = None,
    max_pages: int = 5,
    known_ids: set[str] | None = None,
) -> Iterator[Article]:
    """Pobiera komunikaty od najnowszych; kończy po dojściu do daty `since`."""
    known_ids = known_ids or set()
    host = urlparse(source.base_url).netloc
    older = 0  # licznik kolejnych wpisów starszych niż `since`

    def too_old(d: date | None) -> bool:
        nonlocal older
        if since and d and d < since:
            older += 1
            return True
        older = 0
        return False

    for meta in iter_list_pages(fetcher, source, max_pages):
        # 3 kolejne starsze wpisy = koniec (odporne na „przypięte” stare wpisy na górze listy).
        if older >= 3:
            log.info("Osiągnięto datę graniczną %s", since)
            return
        # Lista zawiera też przedruki z KWP/KGP – kronika bierze tylko komunikaty własne komendy.
        if urlparse(meta["url"]).netloc != host:
            log.info("Pominięto przedruk z innej jednostki: %s", meta["url"])
            continue
        if too_old(meta["published"]):
            continue
        if meta["article_id"] in known_ids:
            continue
        try:
            art = parse_article(fetcher.get(meta["url"]), source, meta)
        except requests.RequestException as exc:
            log.warning("Pominięto %s: %s", meta["url"], exc)
            continue
        # Szablon bez dat na liście: granicę sprawdzamy po dacie artykułu.
        if meta["published"] is None and too_old(art.published):
            continue
        yield art

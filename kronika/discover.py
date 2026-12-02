"""Budowa rejestru jednostek województwa.

1. Strona „Jednostki → Komendy Miejskie i Powiatowe” KWP → nazwy + hosty KMP/KPP.
2. Dla każdego hosta: strona główna → link „pokaż więcej informacji z działu …”
   (pierwszy, który nie jest blokiem wideo/galerii) = lista aktualności.
   Fallback: najczęstsza ścieżka sekcji wśród linków do artykułów.
"""
from __future__ import annotations

import collections
import json
import logging
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .scraper import Fetcher
from .sources import REGISTRY_DIR, Source

log = logging.getLogger(__name__)

# Znane KWP: region -> URL strony z listą KMP/KPP.
KWP_UNITS_PAGES = {
    "zachodniopomorskie": "https://zachodniopomorska.policja.gov.pl/sz/o-policji/jednostki",
}

UNIT_NAME_RE = re.compile(r"^Komenda (?:Powiatowa|Miejska) Policji w .+")
ARTICLE_PATH_RE = re.compile(r"^(/[^/]+/.+)/\d+,[^/]+\.html$")


def parse_units(html: str) -> list[tuple[str, str]]:
    """Zwraca [(nazwa jednostki, host)] z listy KWP (bez serwisów BIP)."""
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one("article.txt") or soup
    out, seen = [], set()
    for a in root.select("a[href]"):
        name = a.get_text(" ", strip=True)
        host = urlparse(a["href"]).netloc
        if UNIT_NAME_RE.match(name) and host.endswith(".policja.gov.pl") \
                and not host.startswith("bip.") and host not in seen:
            seen.add(host)
            out.append((name, host))
    return out


def find_news_path(html: str, host: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.select("a[href]"):
        if "pokaż więcej informacji z działu" in a.get_text(" ", strip=True).lower():
            path = urlparse(a["href"]).path
            if "/block/" not in path:
                return path
    counter: collections.Counter[str] = collections.Counter()
    for a in soup.select("a[href]"):
        u = urlparse(a["href"])
        if u.netloc in ("", host) and (m := ARTICLE_PATH_RE.match(u.path)):
            if "/batony" not in m.group(1) and "/block" not in m.group(1):
                counter[m.group(1)] += 1
    return counter.most_common(1)[0][0] if counter else None


def unit_id(name: str, host: str) -> str:
    kind = "kmp" if "Miejska" in name else "kpp"
    return f"{kind}-{host.split('.')[0]}"


def discover_region(region: str, fetcher: Fetcher) -> list[Source]:
    page = KWP_UNITS_PAGES[region]
    units = parse_units(fetcher.get(page, use_cache=False))
    log.info("KWP %s: %d jednostek", region, len(units))
    sources = []
    for name, host in units:
        base = f"https://{host}"
        try:
            path = find_news_path(fetcher.get(base + "/", use_cache=False), host)
        except Exception as exc:  # noqa: BLE001 – jednostka niedostępna nie psuje reszty
            log.warning("%s: błąd pobierania (%s)", host, exc)
            path = None
        if not path:
            log.warning("%s: nie znaleziono sekcji aktualności – pominięto", host)
            continue
        sources.append(Source(unit_id(name, host), name, base, path, region))
    return sources


def save_registry(region: str, sources: list[Source], directory: Path = REGISTRY_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{region}.json"
    path.write_text(json.dumps({
        "region": region,
        "generated": date.today().isoformat(),
        "source_page": KWP_UNITS_PAGES[region],
        "units": [s.to_dict() for s in sorted(sources, key=lambda s: s.id)],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


__all__ = ["discover_region", "save_registry", "parse_units", "find_news_path"]

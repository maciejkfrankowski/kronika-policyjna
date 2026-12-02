"""Generator statycznej strony WWW kroniki (Jinja2).

Wejście: komunikaty z SQLite (kategorie z reguł regex lub LLM) + rejestr jednostek.
Wyjście: katalog z gotowymi plikami HTML/CSS/JS/JSON – do wrzucenia na dowolny
serwer statyczny (nginx, Caddy, GitHub Pages, Netlify).

Struktura wyjścia:
    index.html                    strona główna (ostatnie 7 dni, sekcje kategorii)
    tydzien/2026-W48.html         archiwum tygodni
    jednostka/<source_id>.html    wszystkie komunikaty jednostki
    kategoria/<key>.html          wszystkie komunikaty kategorii
    wpis/<source_id>-<id>.html    pojedynczy komunikat (lead + link do źródła)
    archiwum.html, jednostki.html, szukaj.html, zrodla.html, reguly.html
    data/search.json              indeks wyszukiwarki (klient)
    static/style.css, static/app.js
"""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape

from .categorize import BY_KEY, CATEGORIES, MIN_SCORE, OTHER, WEIGHTS
from .chronicle import (COMPACT_DEFAULT, MONTHS_GEN, SECTION_ORDER, WEEKDAYS, fmt_long,
                        fmt_range, plural, summarize, week_bounds)
from .models import Article
from .sources import Source

STATIC_DIR = Path(__file__).parent / "static"
# Kategorie, z których wybieramy „Najważniejsze” na górę tygodnia (kolejność = waga).
HEADLINE_CATS = ("wypadki", "przemoc", "poszukiwania", "narkotyki", "oszustwa", "kradzieze",
                 "nietrzezwi", "interwencje", "drogowe")
HEADLINES = 3
HOME_DAYS = 7          # okno „Najważniejsze” i aktywności na stronie głównej
HOME_PER_SECTION = 4   # kart na kategorię na stronie głównej (jak w grodzisk news)
HOME_LATEST = 8        # pozycji w „Ostatnie zdarzenia”
STALE_DAYS = 14        # jednostka bez komunikatu dłużej = ostrzeżenie na stronie źródeł


# ---------------------------------------------------------------- model widoku

@dataclass
class Entry:
    """Komunikat przygotowany do szablonu."""

    a: Article
    unit: Source | None
    slug: str
    summary: str

    @property
    def cat(self):
        return BY_KEY.get(self.a.category or OTHER.key, OTHER)

    @property
    def date_short(self) -> str:
        return f"{WEEKDAYS[self.a.published.weekday()]} {self.a.published:%d.%m}"

    @property
    def date_long(self) -> str:
        return fmt_long(self.a.published)

    @property
    def place(self) -> str:
        return self.a.event_place or ", ".join(self.a.locations)

    @property
    def unit_name(self) -> str:
        return self.unit.short_name if self.unit else self.a.source_id

    @property
    def photos(self) -> list[str]:
        return [u for u in self.a.images if PHOTO_RE.search(u)]

    @property
    def photo(self) -> str | None:
        return self.photos[0] if self.photos else None

    @property
    def thumb(self) -> str | None:
        return thumb_url(self.photo) if self.photo else None

    @property
    def credit(self) -> str:
        """Podpis zdjęcia, np. „fot. KPP w Policach”."""
        return f"fot. {self.unit_name}"


@dataclass
class Week:
    start: date
    end: date
    entries: list[Entry] = field(default_factory=list)

    @property
    def key(self) -> str:
        y, w, _ = self.start.isocalendar()
        return f"{y}-W{w:02d}"

    @property
    def label(self) -> str:
        y, w, _ = self.start.isocalendar()
        return f"Tydzień {w}/{y}"

    @property
    def range(self) -> str:
        return fmt_range(self.start, self.end)

    @property
    def month_label(self) -> str:
        return f"{MONTHS_NOM[self.start.month - 1]} {self.start.year}"


MONTHS_NOM = ("styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec", "lipiec",
              "sierpień", "wrzesień", "październik", "listopad", "grudzień")


# ---------------------------------------------------------------- pomocnicze

PHOTO_RE = re.compile(r"\.(?:jpe?g|png|webp)(?:\?.*)?$", re.IGNORECASE)
_FULL_IMG = re.compile(r"^(?P<dir>.*/dokumenty/zalaczniki/\d+)/(?P<name>[\w-]+)\.(?P<ext>jpe?g|png)(?:\?.*)?$",
                       re.IGNORECASE)


def thumb_url(url: str) -> str:
    """Miniatura z CMS Policji (300×225): .../zalaczniki/211/211-248903.jpg -> .../211/mini/211-248903_m1.jpg.

    Dla innych adresów zwraca oryginał. Szablon i tak ma fallback (onerror) na pełne zdjęcie.
    """
    m = _FULL_IMG.match(url)
    return f"{m['dir']}/mini/{m['name']}_m1.{m['ext']}" if m else url


def entry_slug(a: Article) -> str:
    return f"{a.source_id}-{a.article_id}"


def make_entries(articles: list[Article], sources: dict[str, Source]) -> list[Entry]:
    out = [Entry(a, sources.get(a.source_id), entry_slug(a), summarize(a)) for a in articles]
    out.sort(key=lambda e: (e.a.published, int(e.a.article_id) if e.a.article_id.isdigit() else 0),
             reverse=True)
    return out


def group_weeks(entries: list[Entry]) -> list[Week]:
    """Tygodnie ISO z co najmniej jednym komunikatem, od najnowszego."""
    weeks: dict[date, Week] = {}
    for e in entries:
        start, end = week_bounds(e.a.published)
        weeks.setdefault(start, Week(start, end)).entries.append(e)
    return [weeks[k] for k in sorted(weeks, reverse=True)]


def headline_score(e: Entry) -> tuple:
    """Wyższe = ważniejsze: waga kategorii, potem siła dopasowania reguł, potem świeżość.

    Komunikat z wyraźnym wątkiem profilaktycznym (wynik „profilaktyka” >= połowy wyniku
    zwycięskiej kategorii) nie trafia do „Najważniejszych” – to zwykle prelekcje o danym zjawisku.
    """
    scores = e.a.category_scores
    if scores.get("profilaktyka", 0) * 2 >= scores.get(e.a.category or "", 0) > 0:
        return (-1,)
    try:
        rank = len(HEADLINE_CATS) - HEADLINE_CATS.index(e.a.category or "")
    except ValueError:
        return (-1,)
    return (rank, e.a.category_scores.get(e.a.category or "", 0), e.a.published)


def week_context(week: Week, all_sources: list[Source], today: date) -> dict:
    by_cat: dict[str, list[Entry]] = defaultdict(list)
    for e in week.entries:
        by_cat[e.cat.key].append(e)
    for items in by_cat.values():
        items.sort(key=lambda e: e.a.published, reverse=True)
    headlines = sorted((e for e in week.entries if headline_score(e)[0] > 0),
                       key=headline_score, reverse=True)[:HEADLINES]
    head_ids = {e.slug for e in headlines}
    sections = [(BY_KEY[k], [e for e in by_cat[k] if e.slug not in head_ids])
                for k in SECTION_ORDER if k not in COMPACT_DEFAULT and by_cat.get(k)]
    sections = [(c, items) for c, items in sections if items]
    compact = [(BY_KEY[k], by_cat[k]) for k in COMPACT_DEFAULT if by_cat.get(k)]
    units = Counter(e.a.source_id for e in week.entries)
    activity = sorted(((s, units.get(s.id, 0)) for s in all_sources),
                      key=lambda x: (-x[1], x[0].short_name))
    n = len(week.entries)
    return {
        "week": week,
        "headlines": headlines,
        "sections": sections,
        "compact": compact,
        "cat_counts": [(BY_KEY[k], len(by_cat[k])) for k in SECTION_ORDER if by_cat.get(k)],
        "activity": activity,
        "activity_max": max([c for _, c in activity] + [1]),
        "units_active": len(units),
        "n": n,
        "n_noun": plural(n, "komunikat", "komunikaty", "komunikatów"),
        "partial": week.end >= today,
    }


def home_context(entries: list[Entry], sources: list[Source], today: date) -> dict:
    """Strona główna: kroczące okno (nie tydzień kalendarzowy), sekcje kategorii po N kart."""
    if not entries:
        return {}
    newest = entries[0].a.published
    window_start = min(today, newest) - timedelta(days=HOME_DAYS - 1)
    recent = [e for e in entries if e.a.published >= window_start]
    by_cat: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        by_cat[e.cat.key].append(e)
    headlines = sorted((e for e in recent if headline_score(e)[0] > 0),
                       key=headline_score, reverse=True)[:HEADLINES]
    head_ids = {e.slug for e in headlines}
    sections, compact = [], []
    for k in SECTION_ORDER:
        items = [e for e in by_cat.get(k, []) if e.slug not in head_ids]
        if not items:
            continue
        target = compact if k in COMPACT_DEFAULT else sections
        n = HOME_PER_SECTION * (2 if k in COMPACT_DEFAULT else 1)
        target.append((BY_KEY[k], items[:n], len(by_cat[k])))
    units = Counter(e.a.source_id for e in recent)
    activity = sorted(((s, units.get(s.id, 0)) for s in sources), key=lambda x: (-x[1], x[0].short_name))
    return {
        "latest": [e for e in entries if e.cat.key not in COMPACT_DEFAULT][:HOME_LATEST],
        "headlines": headlines,
        "headline_days": HOME_DAYS,
        "sections": sections,
        "compact": compact,
        "activity": activity,
        "activity_max": max([c for _, c in activity] + [1]),
    }


def sources_context(entries: list[Entry], sources: list[Source], today: date) -> dict:
    stats: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        stats[e.a.source_id].append(e)
    rows = []
    for s in sorted(sources, key=lambda s: s.name):
        items = stats.get(s.id, [])
        last = max((e.a.published for e in items), default=None)
        rows.append((s, len(items), last, last is None or (today - last).days > STALE_DAYS))
    return {"rows": rows, "stale_days": STALE_DAYS}


def rules_explain(a: Article) -> list[dict]:
    """Wyniki reguł do podglądu „dlaczego ta kategoria” (posortowane malejąco)."""
    rows = [{"cat": BY_KEY.get(k, OTHER), "score": v} for k, v in a.category_scores.items()]
    return sorted(rows, key=lambda r: -r["score"])


# ---------------------------------------------------------------- budowa

class SiteBuilder:
    def __init__(self, out_dir: Path, region_label: str, last_scraped: str | None = None):
        self.out = out_dir
        self.last_scraped = last_scraped
        self.region_label = region_label
        self.env = Environment(
            loader=PackageLoader("kronika", "templates"),
            autoescape=select_autoescape(["html"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.globals.update(categories=[*CATEGORIES, OTHER], region_label=region_label, thumb_url=thumb_url,
                                generated=datetime.now().strftime("%d.%m.%Y %H:%M"))
        self.pages = 0

    def render(self, rel: str, template: str, **ctx) -> None:
        depth = rel.count("/")
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        html = self.env.get_template(template).render(root="../" * depth, page=rel, **ctx)
        path.write_text(html, encoding="utf-8")
        self.pages += 1

    def build(self, articles: list[Article], sources: list[Source], today: date | None = None) -> int:
        today = today or date.today()
        by_id = {s.id: s for s in sources}
        if self.out.exists():
            shutil.rmtree(self.out)
        self.out.mkdir(parents=True)
        shutil.copytree(STATIC_DIR, self.out / "static")

        entries = make_entries(articles, by_id)
        weeks = group_weeks(entries)
        n_llm = sum(1 for e in entries if e.a.classified_by == "llm")
        self.env.globals.update(weeks=weeks, classifier_mode="llm" if n_llm else "rules",
                                n_total=len(entries))

        # Strona główna (kroczące okno) + kroniki tygodni.
        if entries:
            self.render("index.html", "home.html", **home_context(entries, sources, today))
        else:
            self.render("index.html", "empty.html")
        for i, w in enumerate(weeks):
            nav = {"newer": weeks[i - 1] if i > 0 else None,
                   "older": weeks[i + 1] if i + 1 < len(weeks) else None}
            self.render(f"tydzien/{w.key}.html", "week.html", **week_context(w, sources, today), **nav)
        self.render("zrodla.html", "sources.html", last_scraped=self.last_scraped,
                    **sources_context(entries, sources, today))

        # Archiwum: tygodnie pogrupowane miesiącami.
        months: dict[str, list[Week]] = defaultdict(list)
        for w in weeks:
            months[w.month_label].append(w)
        self.render("archiwum.html", "archive.html", months=list(months.items()))

        # Jednostki.
        by_unit: dict[str, list[Entry]] = defaultdict(list)
        for e in entries:
            by_unit[e.a.source_id].append(e)
        units_sorted = sorted(sources, key=lambda s: s.short_name)
        self.render("jednostki.html", "units.html",
                    units=[(s, len(by_unit.get(s.id, []))) for s in units_sorted])
        for s in sources:
            items = by_unit.get(s.id, [])
            self.render(f"jednostka/{s.id}.html", "list.html", items=items, unit=s,
                        heading=s.name, cat_counts=Counter(e.cat.key for e in items))

        # Kategorie.
        by_cat: dict[str, list[Entry]] = defaultdict(list)
        for e in entries:
            by_cat[e.cat.key].append(e)
        for c in (*CATEGORIES, OTHER):
            self.render(f"kategoria/{c.key}.html", "list.html", items=by_cat.get(c.key, []),
                        category=c, heading=f"{c.emoji} {c.label}")

        # Wpisy.
        for e in entries:
            same_unit = [x for x in by_unit[e.a.source_id] if x.slug != e.slug][:5]
            self.render(f"wpis/{e.slug}.html", "article.html", e=e, related=same_unit,
                        rules=rules_explain(e.a), min_score=MIN_SCORE, weights=WEIGHTS)

        # Wyszukiwarka + podgląd reguł.
        self.render("szukaj.html", "search.html")
        self.render("reguly.html", "rules.html", items=entries, min_score=MIN_SCORE)
        (self.out / "data").mkdir(exist_ok=True)
        index = [{"s": e.slug, "t": e.a.title, "l": e.summary, "d": e.a.published.isoformat(),
                  "u": e.unit_name, "c": e.cat.key, "i": e.thumb or ""} for e in entries]
        cats = {c.key: f"{c.emoji} {c.label}" for c in (*CATEGORIES, OTHER)}
        (self.out / "data" / "search.json").write_text(
            json.dumps({"cats": cats, "items": index}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return self.pages


def build_site(articles: list[Article], sources: list[Source], out_dir: Path,
               region_label: str, today: date | None = None, last_scraped: str | None = None) -> int:
    return SiteBuilder(out_dir, region_label, last_scraped).build(articles, sources, today=today)

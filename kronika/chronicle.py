"""Generator tygodniowej kroniki w Markdown."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from .categorize import BY_KEY, CATEGORIES, OTHER
from .models import Article
from .sources import Source

WEEKDAYS = ("pon.", "wt.", "śr.", "czw.", "pt.", "sob.", "niedz.")
MONTHS_GEN = ("stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca",
              "sierpnia", "września", "października", "listopada", "grudnia")
# Kolejność sekcji w kronice (najpierw zdarzenia kryminalne/drogowe).
SECTION_ORDER = ("wypadki", "nietrzezwi", "drogowe", "kradzieze", "oszustwa", "przemoc",
                 "narkotyki", "poszukiwania", "interwencje", "inne", "profilaktyka")
# Kategorie renderowane skrótowo (tytuł + link) na końcu kroniki.
COMPACT_DEFAULT = ("profilaktyka",)


def plural(n: int, one: str, few: str, many: str) -> str:
    """Polska odmiana liczebników: 1 komunikat, 2 komunikaty, 5 komunikatów."""
    if n == 1:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def week_bounds(any_day: date) -> tuple[date, date]:
    """Poniedziałek–niedziela tygodnia ISO zawierającego `any_day`."""
    start = any_day - timedelta(days=any_day.weekday())
    return start, start + timedelta(days=6)


def last_full_week(today: date | None = None) -> tuple[date, date]:
    today = today or date.today()
    return week_bounds(today - timedelta(days=7))


def fmt_long(d: date) -> str:
    return f"{d.day} {MONTHS_GEN[d.month - 1]} {d.year}"


def fmt_range(start: date, end: date) -> str:
    if start.month == end.month and start.year == end.year:
        return f"{start.day}–{end.day} {MONTHS_GEN[end.month - 1]} {end.year}"
    return f"{start.day} {MONTHS_GEN[start.month - 1]} – {fmt_long(end)}"


def summarize(article: Article, max_chars: int = 320) -> str:
    """Skrót: lead (lub pierwszy akapit) przycięty do pełnych zdań."""
    text = article.lead or (article.body.split("\n\n")[0] if article.body else "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    out = ""
    for s in sentences:
        if len(out) + len(s) + 1 > max_chars:
            break
        out = f"{out} {s}".strip()
    return out or text[: max_chars - 1].rsplit(" ", 1)[0] + "…"


def _period_label(start: date, end: date) -> str:
    iso_year, iso_week, _ = start.isocalendar()
    is_week = start.weekday() == 0 and (end - start).days == 6
    return (f"Tydzień {iso_week}/{iso_year}: " if is_week else "Okres: ") + fmt_range(start, end)


def _item(a: Article, source: Source | None, show_unit: bool) -> list[str]:
    meta = [f"{WEEKDAYS[a.published.weekday()]} {a.published:%d.%m}"]
    if show_unit and source:
        meta.append(f"🏢 {source.short_name}")
    if a.event_place:
        meta.append(f"📍 {a.event_place}")
    elif a.locations:
        meta.append(f"📍 {', '.join(a.locations)}")
    return [f"### {a.title}", f"*{' · '.join(meta)}*", "", summarize(a), "",
            f"[Pełny komunikat]({a.url})", ""]


def _compact(a: Article, source: Source | None, show_unit: bool) -> str:
    meta = f"{a.published:%d.%m}"
    if show_unit and source:
        meta += f" · {source.short_name}"
    return f"- *{meta}* – [{a.title}]({a.url})"


def _classifier_note(arts: list[Article]) -> str:
    n_llm = sum(1 for a in arts if a.classified_by == "llm")
    if n_llm and n_llm == len(arts):
        return "kategorie przypisane przez model językowy (Claude) i mogą zawierać błędy."
    if n_llm:
        return (f"kategorie: {n_llm} przez model językowy (Claude), {len(arts) - n_llm} regułami "
                "słownikowymi; mogą zawierać błędy.")
    return "kategorie przypisane regułami słownikowymi i mogą zawierać błędy."


def render_chronicle(
    articles: list[Article],
    sources: list[Source],
    start: date,
    end: date,
    title: str | None = None,
    group_by: str = "category",
    compact: tuple[str, ...] = COMPACT_DEFAULT,
) -> str:
    """Kronika dla jednej lub wielu jednostek.

    group_by="category": sekcje wg kategorii, przy wpisie nazwa jednostki;
    group_by="unit": sekcje wg jednostek, w środku wpisy chronologicznie z kategorią.
    """
    by_id = {s.id: s for s in sources}
    multi = len(sources) > 1
    if title is None:
        title = sources[0].name if not multi else f"województwo {sources[0].region}"
    arts = sorted(articles, key=lambda a: (a.published, a.source_id, a.article_id))
    by_cat: dict[str, list[Article]] = defaultdict(list)
    by_unit: dict[str, list[Article]] = defaultdict(list)
    for a in arts:
        by_cat[a.category or OTHER.key].append(a)
        by_unit[a.source_id].append(a)

    who = "jednostki" if multi else "komenda"
    lines = [f"# Kronika policyjna – {title}", "", f"**{_period_label(start, end)}**", ""]
    if not arts:
        lines += [f"_W tym okresie {who} nie opublikowały komunikatów._" if multi
                  else "_W tym okresie komenda nie opublikowała komunikatów._", ""]
    else:
        n = len(arts)
        noun = plural(n, "komunikat", "komunikaty", "komunikatów")
        if multi:
            lines += [f"W tym okresie {len(by_unit)} z {len(sources)} jednostek opublikowało "
                      f"łącznie **{n}** {noun}.", ""]
        else:
            lines += [f"W tym okresie komenda opublikowała **{n}** {noun}.", ""]
        lines += ["| Kategoria | Liczba |", "|---|---:|"]
        for key in SECTION_ORDER:
            if by_cat.get(key):
                c = BY_KEY[key]
                lines.append(f"| {c.emoji} {c.label} | {len(by_cat[key])} |")
        lines.append("")

        if group_by == "unit":
            for s in sorted(sources, key=lambda s: s.short_name):
                items = by_unit.get(s.id)
                if not items:
                    continue
                lines += [f"## 🏢 {s.short_name} ({len(items)})", ""]
                full = [a for a in items if a.category not in compact]
                short = [a for a in items if a.category in compact]
                for a in full:
                    c = BY_KEY[a.category or OTHER.key]
                    block = _item(a, s, show_unit=False)
                    block[0] = f"### {c.emoji} {a.title}"
                    lines += block
                if short:
                    labels = " / ".join(BY_KEY[k].label for k in compact)
                    lines += [f"**{labels}:**", ""] + [_compact(a, s, False) for a in short] + [""]
        else:
            for key in SECTION_ORDER:
                items = by_cat.get(key)
                if not items:
                    continue
                c = BY_KEY[key]
                lines += [f"## {c.emoji} {c.label}", ""]
                if key in compact:
                    lines += [_compact(a, by_id.get(a.source_id), multi) for a in items] + [""]
                    continue
                for a in items:
                    lines += _item(a, by_id.get(a.source_id), show_unit=multi)

        if multi:
            lines += ["## Aktywność jednostek", "", "| Jednostka | Komunikaty |", "|---|---:|"]
            for s in sorted(sources, key=lambda s: (-len(by_unit.get(s.id, [])), s.short_name)):
                lines.append(f"| [{s.short_name}]({s.base_url}{s.list_path}) | {len(by_unit.get(s.id, []))} |")
            lines.append("")

    src = (f"komunikaty prasowe {len(sources)} jednostek Policji (serwisy policja.gov.pl)" if multi
           else f"komunikaty prasowe – {sources[0].name} ({sources[0].base_url})")
    lines += [
        "---",
        "",
        f"*Źródło: {src}. Kronika wygenerowana automatycznie {datetime.now():%d.%m.%Y %H:%M}; "
        f"{_classifier_note(arts)}*",
        "",
    ]
    return "\n".join(lines)


def render_week(articles: list[Article], source: Source, start: date, end: date) -> str:
    """Zgodność wstecz: kronika jednej jednostki."""
    return render_chronicle(articles, [source], start, end)


__all__ = ["render_chronicle", "render_week", "week_bounds", "last_full_week", "CATEGORIES"]

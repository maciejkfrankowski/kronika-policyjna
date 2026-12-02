"""CLI: python -m kronika <polecenie> [opcje]."""
from __future__ import annotations

import argparse
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

from .categorize import categorize, detect_locations
from .chronicle import COMPACT_DEFAULT, last_full_week, render_chronicle, week_bounds
from .llm import make_classifier
from .models import Article
from .scraper import Fetcher, scrape
from .sources import REGIONS, SOURCES, Source, get_source, select_sources
from .storage import Store, export_json

DEFAULT_DB = Path("data/kronika.sqlite")
DEFAULT_CACHE = Path("data/cache")
log = logging.getLogger("kronika")


def _add_selector(p: argparse.ArgumentParser, default_source: str | None = None) -> None:
    g = p.add_mutually_exclusive_group()
    g.add_argument("--source", default=default_source, choices=sorted(SOURCES), help="jedna jednostka")
    g.add_argument("--region", choices=sorted(REGIONS), help="wszystkie jednostki województwa")


def _selected(args: argparse.Namespace) -> list[Source]:
    return select_sources(args.source, args.region)


def _scrape_one(source: Source, args: argparse.Namespace, known: set[str]) -> list[Article]:
    # Osobny Fetcher na jednostkę = osobny limit tempa na host.
    fetcher = Fetcher(cache_dir=None if args.no_cache else DEFAULT_CACHE, delay=args.delay)
    since = date.fromisoformat(args.since) if args.since else None
    out = []
    for art in scrape(fetcher, source, since=since, max_pages=args.pages, known_ids=known):
        categorize(art)
        detect_locations(art, source)
        out.append(art)
    return out


def cmd_scrape(args: argparse.Namespace) -> None:
    sources = _selected(args)
    classifier = make_classifier(args.classifier)
    total = 0
    with Store(args.db) as store:
        known = {s.id: (set() if args.refresh else store.known_ids(s.id)) for s in sources}
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(_scrape_one, s, args, known[s.id]): s for s in sources}
            for fut in as_completed(futures):
                s = futures[fut]
                try:
                    arts = fut.result()
                except Exception as exc:  # noqa: BLE001 – jedna jednostka nie wywraca całości
                    print(f"!! {s.short_name}: {exc}")
                    continue
                for a in arts:
                    if classifier:
                        classifier.classify(a, s)
                    store.upsert(a)
                total += len(arts)
                print(f"{s.short_name:<40} +{len(arts)}")
    print(f"Zapisano {total} nowych/zaktualizowanych komunikatów z {len(sources)} jednostek do {args.db}")
    if classifier:
        print(f"Klasyfikacja LLM: {classifier.stats['llm']}, fallback na reguły: {classifier.stats['fallback']}")


def cmd_discover(args: argparse.Namespace) -> None:
    from .discover import discover_region, save_registry
    sources = discover_region(args.region, Fetcher(delay=args.delay))
    for s in sources:
        print(f"{s.id:<22} {s.base_url}{s.list_path}")
    print(f"Zapisano rejestr ({len(sources)} jednostek): {save_registry(args.region, sources)}")


def cmd_classify(args: argparse.Namespace) -> None:
    """Klasyfikacja LLM komunikatów już zapisanych w bazie."""
    ids = [s.id for s in _selected(args)] if (args.source or args.region) else None
    classifier = make_classifier("llm")
    with Store(args.db) as store:
        arts = store.query(
            source_ids=ids,
            start=date.fromisoformat(args.start) if args.start else None,
            end=date.fromisoformat(args.end) if args.end else None,
        )
        todo = [a for a in arts if args.force or a.classified_by != "llm"]
        print(f"Do klasyfikacji: {len(todo)} z {len(arts)} komunikatów (model {classifier.model})")
        changed = 0
        for i, a in enumerate(todo, 1):
            before = a.category
            classifier.classify(a, SOURCES.get(a.source_id))
            if a.source_id in SOURCES:
                detect_locations(a, SOURCES[a.source_id])
            store.upsert(a)
            if before != a.category:
                changed += 1
                print(f"  [{i}/{len(todo)}] {before} → {a.category}: {a.title[:70]}")
    print(f"LLM: {classifier.stats['llm']}, fallback na reguły: {classifier.stats['fallback']}, "
          f"zmienionych kategorii: {changed}")


def cmd_recategorize(args: argparse.Namespace) -> None:
    ids = [s.id for s in _selected(args)] if (args.source or args.region) else None
    with Store(args.db) as store:
        arts = store.query(source_ids=ids)
        changed = 0
        for a in arts:
            before = (a.category, a.category_scores, a.locations, a.classified_by, a.event_place)
            keep = a.category if (a.classified_by == "llm" and not args.overwrite_llm) else None
            categorize(a)  # zawsze odświeża category_scores
            if keep:
                a.category = keep
            else:
                a.classified_by, a.event_place = "rules", None
            if a.source_id in SOURCES:
                detect_locations(a, SOURCES[a.source_id])
            # Zapis tylko przy zmianie: niezmieniona baza = brak commitu w GitHub Actions.
            if (a.category, a.category_scores, a.locations, a.classified_by, a.event_place) != before:
                store.upsert(a)
                changed += 1
    print(f"Przeliczono reguły dla {len(arts)} komunikatów, zmienionych: {changed}")


def cmd_export(args: argparse.Namespace) -> None:
    ids = [s.id for s in _selected(args)] if (args.source or args.region) else None
    with Store(args.db) as store:
        arts = store.query(
            source_ids=ids,
            start=date.fromisoformat(args.start) if args.start else None,
            end=date.fromisoformat(args.end) if args.end else None,
        )
    export_json(arts, args.out)
    print(f"Wyeksportowano {len(arts)} komunikatów do {args.out}")


def cmd_chronicle(args: argparse.Namespace) -> None:
    if not (args.source or args.region):
        raise SystemExit("Podaj --source albo --region")
    sources = _selected(args)
    if args.start or args.end:
        if not (args.start and args.end):
            raise SystemExit("Podaj jednocześnie --start i --end")
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    elif args.week:
        start, end = week_bounds(date.fromisoformat(args.week))
    else:
        start, end = last_full_week()
    with Store(args.db) as store:
        arts = store.query(source_ids=[s.id for s in sources], start=start, end=end)
    md = render_chronicle(arts, sources, start, end, group_by=args.group_by,
                          compact=() if args.full else COMPACT_DEFAULT)
    suffix = (f"{start.isocalendar()[0]}-W{start.isocalendar()[1]:02d}"
              if start.weekday() == 0 and (end - start).days == 6 else f"{start}_{end}")
    name = args.region or args.source
    out = args.out or Path(f"output/kronika_{name}_{suffix}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    print(f"Kronika {start}–{end}: {len(arts)} komunikatów -> {out}")


def cmd_site(args: argparse.Namespace) -> None:
    from .site import build_site  # import leniwy: jinja2 potrzebne tylko tu

    sources = _selected(args)
    ids = [s.id for s in sources]
    with Store(args.db) as store:
        arts = store.query(source_ids=ids,
                           start=date.fromisoformat(args.start) if args.start else None)
        last = store.last_scraped()
    label = args.title or (sources[0].name if len(sources) == 1 else f"woj. {sources[0].region}")
    n = build_site(arts, sources, args.out, label, last_scraped=f"{last} UTC" if last else None)
    print(f"Strona: {n} plików HTML, {len(arts)} komunikatów -> {args.out}/index.html")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kronika", description="Kronika policyjna z komunikatów KPP/KMP")
    p.add_argument("--db", type=Path, default=DEFAULT_DB, help="plik SQLite")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("discover", help="zbuduj rejestr jednostek województwa")
    d.add_argument("--region", required=True, choices=["zachodniopomorskie"])
    d.add_argument("--delay", type=float, default=1.0)
    d.set_defaults(func=cmd_discover)

    s = sub.add_parser("scrape", help="pobierz komunikaty")
    _add_selector(s)
    s.add_argument("--pages", type=int, default=3, help="maks. liczba stron listy na jednostkę (10/str.)")
    s.add_argument("--since", help="nie schodź poniżej tej daty (YYYY-MM-DD)")
    s.add_argument("--delay", type=float, default=1.5, help="odstęp między żądaniami do jednego hosta [s]")
    s.add_argument("--workers", type=int, default=5, help="ile jednostek pobierać równolegle")
    s.add_argument("--refresh", action="store_true", help="pobierz ponownie także znane komunikaty")
    s.add_argument("--no-cache", action="store_true")
    s.add_argument("--classifier", choices=["rules", "llm"], default="rules",
                   help="llm = Claude (wymaga ANTHROPIC_API_KEY), reguły jako fallback")
    s.set_defaults(func=cmd_scrape)

    k = sub.add_parser("classify", help="klasyfikacja LLM (Claude) komunikatów z bazy")
    _add_selector(k)
    k.add_argument("--start")
    k.add_argument("--end")
    k.add_argument("--force", action="store_true", help="także już sklasyfikowane przez LLM")
    k.set_defaults(func=cmd_classify)

    r = sub.add_parser("recategorize", help="przelicz kategorie regułami (wyniki LLM zostają)")
    _add_selector(r)
    r.add_argument("--overwrite-llm", action="store_true", help="nadpisz także kategorie z LLM")
    r.set_defaults(func=cmd_recategorize)

    e = sub.add_parser("export", help="eksport do JSON")
    _add_selector(e)
    e.add_argument("--start")
    e.add_argument("--end")
    e.add_argument("--out", type=Path, default=Path("output/komunikaty.json"))
    e.set_defaults(func=cmd_export)

    c = sub.add_parser("chronicle", help="wygeneruj kronikę (Markdown)")
    _add_selector(c)
    c.add_argument("--week", help="dowolny dzień tygodnia (YYYY-MM-DD); domyślnie poprzedni pełny tydzień")
    c.add_argument("--start", help="własny okres: od (YYYY-MM-DD), wymaga --end")
    c.add_argument("--end", help="własny okres: do (YYYY-MM-DD)")
    c.add_argument("--group-by", choices=["category", "unit"], default="category")
    c.add_argument("--full", action="store_true", help="profilaktyka w pełnej formie zamiast skrótu")
    c.add_argument("--out", type=Path)
    c.set_defaults(func=cmd_chronicle)

    w = sub.add_parser("site", help="wygeneruj statyczną stronę WWW kroniki")
    _add_selector(w)
    w.add_argument("--out", type=Path, default=Path("site"), help="katalog wyjściowy (czyszczony!)")
    w.add_argument("--start", help="pomiń komunikaty starsze niż data (YYYY-MM-DD)")
    w.add_argument("--title", help="podpis w nagłówku, domyślnie nazwa województwa")
    w.set_defaults(func=cmd_site)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")
    args.func(args)


if __name__ == "__main__":
    main()

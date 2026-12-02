from datetime import date
from pathlib import Path

from kronika.categorize import categorize, detect_locations
from kronika.chronicle import plural, render_week, week_bounds
from kronika.models import Article
from kronika.scraper import parse_article, parse_list
from kronika.sources import get_source
from kronika.storage import Store

FIX = Path(__file__).parent / "fixtures"
SRC = get_source("kpp-police")


def _art(title, lead="", body="", d=date(2026, 11, 24)):
    return Article(SRC.id, "1", "https://x/1", title, d, lead, body)


def test_parse_list():
    items = parse_list((FIX / "list.html").read_text(encoding="utf-8"), SRC)
    assert len(items) >= 10
    first = items[0]
    assert first["article_id"].isdigit()
    assert isinstance(first["published"], date)
    assert first["url"].startswith("https://")


def test_parse_article():
    meta = {"url": "https://police.policja.gov.pl/a", "article_id": "90225", "title": "x"}
    a = parse_article((FIX / "article.html").read_text(encoding="utf-8"), SRC, meta)
    assert a.published == date(2026, 11, 24)
    assert "garażu" in a.title
    assert a.lead and a.body


def test_categories():
    cases = {
        "Ponad 3 promile alkoholu – nietrzeźwa kierująca zatrzymana": "nietrzezwi",
        "Włamał się do garażu i ukradł elektronarzędzia": "kradzieze",
        "Zaginęła 15-latka. Policja prosi o pomoc w poszukiwaniach": "poszukiwania",
        "Oszustwo metodą na wnuczka – senior stracił oszczędności": "oszustwa",
        "Zderzenie dwóch aut na DK10, kierowca trafił do szpitala po wypadku": "wypadki",
        "Bezpieczny powiat": "inne",
    }
    for title, expected in cases.items():
        assert categorize(_art(title)) == expected, title


def test_locations():
    a = _art("Interwencja w Mierzynie", body="Mieszkaniec Polic zatrzymany w Szczecinie.")
    assert detect_locations(a, SRC) == ["Police", "Mierzyn", "Szczecin"]


def test_plural_and_week():
    assert [plural(n, "a", "b", "c") for n in (1, 2, 5, 12, 22, 25)] == ["a", "b", "c", "c", "b", "c"]
    assert week_bounds(date(2026, 11, 26)) == (date(2026, 11, 23), date(2026, 11, 29))


def test_store_roundtrip_and_render(tmp_path):
    a = _art("Ukradł rower", lead="Policjanci zatrzymali złodzieja.")
    categorize(a)
    with Store(tmp_path / "db.sqlite") as st:
        st.upsert(a)
        st.upsert(a)  # upsert idempotentny
        got = st.query(start=date(2026, 11, 23), end=date(2026, 11, 29))
    assert len(got) == 1 and got[0].category == "kradzieze"
    md = render_week(got, SRC, date(2026, 11, 23), date(2026, 11, 29))
    assert "Tydzień 48/2026" in md and "**1** komunikat." in md


# --- województwo ---------------------------------------------------------------

from kronika.chronicle import render_chronicle  # noqa: E402
from kronika.discover import find_news_path, parse_units  # noqa: E402
from kronika.sources import Source, select_sources  # noqa: E402


def test_parse_list_variant_without_dates():
    src = Source("kmp-koszalin", "Komenda Miejska Policji w Koszalinie",
                 "https://koszalin.policja.gov.pl", "/zk/aktual/aktualnosci", "zachodniopomorskie")
    items = parse_list((FIX / "list_strzright.html").read_text(encoding="utf-8"), src)
    assert items, "brak wpisów w wariancie li.strzRight"
    assert all(i["published"] is None for i in items)
    assert all(i["title"] and i["article_id"].isdigit() for i in items)


def test_parse_units_and_news_path():
    units = parse_units((FIX / "kwp_units.html").read_text(encoding="utf-8"))
    hosts = [h for _, h in units]
    assert len(units) == 20 and "police.policja.gov.pl" in hosts
    assert not any(h.startswith("bip.") for h in hosts)
    path = find_news_path((FIX / "home_stargard.html").read_text(encoding="utf-8"), "stargard.policja.gov.pl")
    assert path == "/zst/dzialania-policji/aktualno"


def test_region_selection_and_render():
    region = select_sources(region="zachodniopomorskie")
    assert len(region) == 20
    a = _art("Ukradł rower", lead="Zatrzymano złodzieja.")
    categorize(a)
    md = render_chronicle([a], region, date(2026, 11, 23), date(2026, 11, 29))
    assert "województwo zachodniopomorskie" in md
    assert "🏢 KPP w Policach" in md and "## Aktywność jednostek" in md
    md_unit = render_chronicle([a], region, date(2026, 11, 23), date(2026, 11, 29), group_by="unit")
    assert "## 🏢 KPP w Policach (1)" in md_unit


# --- klasyfikacja LLM (klient zamockowany, bez sieci) -----------------------

from types import SimpleNamespace  # noqa: E402

import httpx2  # noqa: E402  (transport SDK anthropic 2.x)

from kronika.llm import SCHEMA, LLMClassifier  # noqa: E402


class _FakeMessages:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def create(self, **kw):
        self.calls.append(kw)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _fake_client(reply):
    msgs = _FakeMessages(reply)
    return SimpleNamespace(beta=SimpleNamespace(messages=msgs)), msgs


def _reply(payload, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop,
                           content=[SimpleNamespace(type="text", text=json.dumps(payload))])


import json  # noqa: E402


def test_llm_classify_sets_category_and_place():
    client, msgs = _fake_client(_reply({"category": "wypadki", "event_place": "Mierzyn"}))
    clf = LLMClassifier(client=client)
    a = _art("Dwóch nietrzeźwych kierujących", body="Zderzenie aut, kierowca miał 2 promile.")
    assert clf.classify(a, SRC) == "wypadki"
    assert a.classified_by == "llm" and a.event_place == "Mierzyn"
    assert a.category_scores  # reguły też policzone (do porównań)
    kw = msgs.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_config"]["format"]["schema"] == SCHEMA
    assert kw["fallbacks"] == "default"


def test_llm_refusal_and_errors_fall_back_to_rules():
    import anthropic
    for reply in (
        _reply({}, stop="refusal"),
        anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com")),
        SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="nie-json")]),
    ):
        client, _ = _fake_client(reply)
        clf = LLMClassifier(client=client)
        a = _art("Włamał się do garażu i ukradł elektronarzędzia")
        assert clf.classify(a, SRC) == "kradzieze"
        assert a.classified_by == "rules"
        assert clf.stats["fallback"] == 1


def test_compact_profilaktyka_at_end():
    a1 = _art("Ukradł rower", lead="x"); categorize(a1)
    a2 = _art("Spotkanie z uczniami w szkole", lead="Profilaktyka w szkole, spotkanie z uczniami.")
    categorize(a2)
    assert a2.category == "profilaktyka"
    md = render_chronicle([a1, a2], [SRC], date(2026, 11, 23), date(2026, 11, 29))
    assert md.index("Kradzieże") < md.index("Profilaktyka i życie komendy\n")
    assert f"– [{a2.title}]({a2.url})" in md and f"### {a2.title}" not in md
    full = render_chronicle([a1, a2], [SRC], date(2026, 11, 23), date(2026, 11, 29), compact=())
    assert f"### {a2.title}" in full


# --- strona WWW -------------------------------------------------------------
from kronika.site import build_site, headline_score, make_entries  # noqa: E402


def _site_art(sid, aid, title, d, cat, scores=None, lead="Lead komunikatu."):
    return Article(sid, aid, f"https://x.policja.gov.pl/{aid}.html", title, d, lead=lead,
                   category=cat, category_scores=scores or {cat: 6})


def test_site_build_structure(tmp_path):
    src = [Source("kpp-a", "Komenda Powiatowa Policji w A", "https://a.policja.gov.pl", "/a", "zp"),
           Source("kpp-b", "Komenda Powiatowa Policji w B", "https://b.policja.gov.pl", "/b", "zp")]
    arts = [
        _site_art("kpp-a", "1", "Pijany <kierowca>", date(2026, 11, 24), "nietrzezwi"),
        _site_art("kpp-b", "2", "Spotkanie w szkole", date(2026, 11, 25), "profilaktyka"),
        _site_art("kpp-a", "3", "Wypadek na DK10", date(2026, 12, 1), "wypadki"),
    ]
    out = tmp_path / "site"
    n = build_site(arts, src, out, "woj. testowe", today=date(2026, 12, 2))
    assert n > 5
    for rel in ("index.html", "tydzien/2026-W48.html", "tydzien/2026-W49.html", "jednostka/kpp-b.html",
                "kategoria/wypadki.html", "wpis/kpp-a-1.html", "zrodla.html", "reguly.html",
                "szukaj.html", "static/style.css", "data/search.json"):
        assert (out / rel).exists(), rel
    week = (out / "tydzien/2026-W48.html").read_text(encoding="utf-8")
    assert "&lt;kierowca&gt;" in week                       # autoescape
    assert "w skrócie" in week                              # profilaktyka jako skrót
    assert week.index("Pijany") < week.index("Spotkanie w szkole")
    entry = (out / "wpis/kpp-a-1.html").read_text(encoding="utf-8")
    assert 'href="../static/style.css"' in entry and "x.policja.gov.pl/1.html" in entry
    idx = json.loads((out / "data/search.json").read_text(encoding="utf-8"))
    assert {i["s"] for i in idx["items"]} == {"kpp-a-1", "kpp-b-2", "kpp-a-3"}


def test_headline_skips_prevention_heavy():
    src = {"kpp-a": Source("kpp-a", "KPP A", "https://a", "/a")}
    crime, talk = make_entries([
        _site_art("kpp-a", "1", "Pobicie", date(2026, 11, 24), "przemoc", {"przemoc": 6}),
        _site_art("kpp-a", "2", "Prelekcja o przemocy", date(2026, 11, 24), "przemoc",
             {"przemoc": 6, "profilaktyka": 4}),
    ], src)[::-1]
    assert headline_score(crime)[0] > 0
    assert headline_score(talk) == (-1,)


def test_thumb_url_and_videos():
    from bs4 import BeautifulSoup

    from kronika.scraper import parse_videos
    from kronika.site import thumb_url

    assert thumb_url("https://police.policja.gov.pl/dokumenty/zalaczniki/211/211-248903.jpg?=17") == \
        "https://police.policja.gov.pl/dokumenty/zalaczniki/211/mini/211-248903_m1.jpg"
    assert thumb_url("https://example.com/a.jpg") == "https://example.com/a.jpg"
    html = ('<article><lite-youtube videoid="dQw4w9WgXcQ"></lite-youtube>'
            '<iframe src="https://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>'
            '<video src="/f/film.mp4"></video></article>')
    vids = parse_videos(BeautifulSoup(html, "html.parser"), "https://x.policja.gov.pl")
    assert vids == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://x.policja.gov.pl/f/film.mp4"]


def test_site_card_photo_credit(tmp_path):
    src = [Source("kpp-a", "Komenda Powiatowa Policji w A", "https://a.policja.gov.pl", "/a", "zp")]
    a = _site_art("kpp-a", "1", "Kradzież", date(2026, 11, 24), "kradzieze")
    a.images = ["https://a.policja.gov.pl/dokumenty/zalaczniki/1/1-2.jpg"]
    build_site([a], src, tmp_path / "s", "woj. testowe", today=date(2026, 11, 25))
    html = (tmp_path / "s/kategoria/kradzieze.html").read_text(encoding="utf-8")
    assert "/dokumenty/zalaczniki/1/mini/1-2_m1.jpg" in html and "fot. KPP w A" in html
    big = (tmp_path / "s/index.html").read_text(encoding="utf-8")   # „Najważniejsze” = pełne zdjęcie
    assert "/dokumenty/zalaczniki/1/1-2.jpg" in big

"""Kategoryzacja komunikatów oparta na regułach (regex na rdzeniach słów).

Założenie prototypu: reguły słownikowe zamiast modelu ML/LLM. Są przewidywalne,
łatwe do strojenia i nie wymagają danych treningowych. Każde trafienie w tytule
waży x3, w leadzie x2, w treści x1. Wygrywa kategoria z najwyższym wynikiem;
remisy rozstrzyga kolejność w CATEGORIES (wyżej = ważniejsza).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Article
from .sources import Source


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    emoji: str
    patterns: tuple[str, ...]


CATEGORIES: tuple[Category, ...] = (
    Category("poszukiwania", "Poszukiwania i zaginięcia", "🔎", (
        r"\bzagin\w*", r"\bposzukiw\w*", r"\blist\w* gończ\w*", r"\bwizerun\w*",
        r"\brozpozna\w*", r"\bodnalez\w*", r"\bodnalaz\w*",
    )),
    Category("wypadki", "Wypadki i kolizje drogowe", "🚑", (
        r"\bwypad\w*", r"\bkolizj\w*", r"\bpotrąc\w*", r"\bpotrąci\w*", r"\bzderz\w*",
        r"\bdachowa\w*", r"\buderz\w*", r"\bposzkodowan\w*", r"\bobrażeni\w*", r"\bzginął\b", r"\bśmierteln\w*",
    )),
    Category("nietrzezwi", "Nietrzeźwi kierujący", "🍺", (
        r"\bpromil\w*", r"\bnietrzeźw\w*", r"\bpijan\w*", r"\bpodwójnym gazie\b",
        r"\btrzeźwoś\w*", r"\btrzeźw\w*", r"\bpo alkoholu\b", r"\bpo spożyciu\b",
    )),
    Category("drogowe", "Wykroczenia drogowe", "🚓", (
        r"\bprędkoś\w*", r"\bprawo jazdy\b", r"\bprawa jazdy\b", r"\buprawnie\w*",
        r"\bmandat\w*", r"\bpunkt\w* karn\w*", r"\bteren\w* zabudowan\w*", r"\bnoga na gazie\b",
        r"\bzakaz\w* prowadzenia\b", r"\bkontrol\w* drogow\w*", r"\bkm/h\b",
    )),
    Category("oszustwa", "Oszustwa", "🎭", (
        r"\boszu\w*", r"\bna wnuczka\b", r"\bna policjanta\b", r"\bblik\w*",
        r"\binwestycj\w*", r"\bfałszyw\w*", r"\bwyłudz\w*", r"\bkryptowalut\w*",
    )),
    Category("kradzieze", "Kradzieże, włamania, zniszczenia", "🔓", (
        r"\bkradzie\w*", r"\bukradł\w*", r"\bukradzion\w*", r"\bwłama\w*", r"\bwłamał\w*",
        r"\bpaser\w*", r"\bskradzion\w*", r"\bkradł\w*", r"\bzabór\b", r"\bodzyska\w*",
        r"\bzniszcz\w*", r"\buszkodz\w*", r"\bwybił\w*", r"\bdewastac\w*",
    )),
    Category("narkotyki", "Narkotyki", "💊", (
        r"\bnarkoty\w*", r"\bmarihuan\w*", r"\bamfetamin\w*", r"\bmefedron\w*",
        r"\bkokain\w*", r"\bsubstancj\w* psychotrop\w*", r"\bśrodk\w* odurzając\w*",
    )),
    Category("przemoc", "Przemoc, rozboje, groźby", "⚠️", (
        r"\bpobi\w*", r"\brozb[oó]j\w*", r"\bnapa[dś]\w*", r"\bprzemoc\w*", r"\bznęca\w*",
        r"\bgroźb\w*", r"\bgrozi\w* pozbawieniem życia\b", r"\bnoż\w*", r"\bbójk\w*", r"\bugodzi\w*",
        r"\bbroń\b", r"\bbroni\b", r"\bmaczet\w*",
    )),
    Category("interwencje", "Interwencje i pomoc", "🤝", (
        r"\bkryzys\w*", r"\buratow\w*", r"\bpomogli\b", r"\bpomoc\w*", r"\bwychłodz\w*",
        r"\btargnąć\b", r"\bdach\w*",
    )),
    Category("profilaktyka", "Profilaktyka i życie komendy", "📣", (
        r"\bprofilakty\w*", r"\bspotkani\w*", r"\bprelekcj\w*", r"\bszkoł\w*", r"\buczni\w*",
        r"\bfestyn\w*", r"\bapel\w*", r"\bprzypominamy\b", r"\brekrutacj\w*", r"\bzawod\w*",
        r"\bsukces\w*", r"\bakcj\w*", r"\bmłodzież\w*", r"\brówieśni\w*", r"\bedukac\w*", r"\bedukuj\w*",
        r"\bwarsztat\w*", r"\bbezpieczn\w* (?:ferie|wakacje|przedszkolak|senior)\w*", r"\bodblask\w*", r"\bdebat\w*", r"\bprzedszkol\w*", r"\bfunkcjonariusz\w* (?:naszej|komendy)\b", r"\bpies\b|\bpsa\b|\bczworonoż\w*",
    )),
)

OTHER = Category("inne", "Inne", "📌", ())
BY_KEY = {c.key: c for c in (*CATEGORIES, OTHER)}
MIN_SCORE = 2
WEIGHTS = (("title", 3), ("lead", 2), ("body", 1))

_COMPILED = {c.key: [re.compile(p, re.IGNORECASE) for p in c.patterns] for c in CATEGORIES}


def score(article: Article) -> dict[str, int]:
    scores: dict[str, int] = {}
    for key, regexes in _COMPILED.items():
        total = 0
        for field, weight in WEIGHTS:
            text = getattr(article, field) or ""
            total += weight * sum(len(r.findall(text)) for r in regexes)
        if total:
            scores[key] = total
    return scores


def categorize(article: Article) -> str:
    scores = score(article)
    article.category_scores = scores
    if not scores or max(scores.values()) < MIN_SCORE:
        article.category = OTHER.key
        return article.category
    order = {c.key: i for i, c in enumerate(CATEGORIES)}
    article.category = max(scores, key=lambda k: (scores[k], -order[k]))
    return article.category


def detect_locations(article: Article, source: Source) -> list[str]:
    text = " ".join((article.title, article.lead, article.body))
    found = [name for name, pat in source.localities if re.search(pat, text)]
    article.locations = found
    return found

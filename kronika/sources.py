"""Rejestr źródeł (komend).

Źródła pochodzą z dwóch miejsc:
1. `kronika/registry/*.json` – rejestry województw generowane poleceniem
   `python -m kronika discover` (lista jednostek z KWP + autoodkrycie sekcji newsów),
2. `OVERRIDES` poniżej – ręczne uzupełnienia (np. słownik miejscowości).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

REGISTRY_DIR = Path(__file__).parent / "registry"


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    base_url: str
    list_path: str  # ścieżka listy aktualności
    region: str = ""
    # Miejscowości z terenu działania: (nazwa, regex uwzględniający odmianę).
    localities: tuple[tuple[str, str], ...] = ()

    @property
    def short_name(self) -> str:
        return (self.name.replace("Komenda Powiatowa Policji", "KPP")
                .replace("Komenda Miejska Policji", "KMP"))

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "base_url": self.base_url,
                "list_path": self.list_path, "region": self.region}


OVERRIDES: dict[str, dict] = {
    "kpp-police": {
        "localities": (
            ("Police", r"\bPolic(?:e|ach|ami|om)?\b"),
            ("Mierzyn", r"\bMierzyn(?:ie|a|em)?\b"),
            ("Dobra", r"\b(?:gmin\w+|w)\s+Dobr(?:a|ej)\b"),
            ("Kołbaskowo", r"\bKołbaskow(?:o|a|ie|em)\b"),
            ("Nowe Warpno", r"\bNow(?:e|ym|ego)\s+Warpn(?:o|ie|a)\b"),
            ("Przecław", r"\bPrzecław(?:iu|ia)?\b"),
            ("Pilchowo", r"\bPilchow(?:o|ie|a)\b"),
            ("Tanowo", r"\bTanow(?:o|ie|a)\b"),
            ("Trzebież", r"\bTrzebie(?:ż|ży)\b"),
            ("Jasienica", r"\bJasienic(?:a|y)\b"),
            ("Bezrzecze", r"\bBezrzecz(?:e|u|a)\b"),
            ("Wołczkowo", r"\bWołczkow(?:o|ie|a)\b"),
            ("Dołuje", r"\bDołuj(?:e|ach)\b"),
            ("Przęsocin", r"\bPrzęsocin(?:ie|a)?\b"),
            ("Szczecin", r"\bSzczecin(?:ie|a|em)?\b"),
        ),
    },
}

# Awaryjny wpis, gdy brak rejestru (np. świeży checkout bez `discover`).
_FALLBACK = (
    Source("kpp-police", "Komenda Powiatowa Policji w Policach",
           "https://police.policja.gov.pl", "/zpl/aktualnos/aktual", "zachodniopomorskie"),
)


def load_sources(registry_dir: Path = REGISTRY_DIR) -> dict[str, Source]:
    sources = {s.id: s for s in _FALLBACK}
    for f in sorted(registry_dir.glob("*.json")):
        for d in json.loads(f.read_text(encoding="utf-8"))["units"]:
            sources[d["id"]] = Source(**d)
    for sid, extra in OVERRIDES.items():
        if sid in sources:
            sources[sid] = replace(sources[sid], **extra)
    return sources


SOURCES: dict[str, Source] = load_sources()
REGIONS: set[str] = {s.region for s in SOURCES.values() if s.region}


def get_source(source_id: str) -> Source:
    try:
        return SOURCES[source_id]
    except KeyError as exc:
        raise SystemExit(
            f"Nieznane źródło '{source_id}'. Dostępne: {', '.join(SOURCES)}"
        ) from exc


def select_sources(source: str | None = None, region: str | None = None) -> list[Source]:
    """--source X → [X]; --region R → wszystkie z R; nic → wszystkie."""
    if source:
        return [get_source(source)]
    if region:
        out = [s for s in SOURCES.values() if s.region == region]
        if not out:
            raise SystemExit(f"Brak źródeł dla regionu '{region}'. Dostępne: {', '.join(sorted(REGIONS))}")
        return out
    return list(SOURCES.values())

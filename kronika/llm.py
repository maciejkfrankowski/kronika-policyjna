"""Klasyfikacja komunikatów przez Claude (Anthropic API) z regułami jako fallbackiem.

Wymaga klucza API: zmienna ANTHROPIC_API_KEY (lub profil `ant auth login`).
Bez klucza / przy błędzie API komunikat zostaje sklasyfikowany regułami (categorize.py).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from .categorize import BY_KEY, CATEGORIES, OTHER, categorize
from .models import Article
from .sources import Source

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
CATEGORY_KEYS = [c.key for c in (*CATEGORIES, OTHER)]

SYSTEM_PROMPT = """Jesteś redaktorem kroniki policyjnej. Klasyfikujesz komunikaty prasowe \
komend Policji z województwa zachodniopomorskiego.

Przypisz komunikatowi dokładnie jedną kategorię – tę, która opisuje GŁÓWNE zdarzenie:
{categories}

Wskazówki:
- Kontrole drogowe, przekroczenia prędkości, jazda mimo zakazu sądowego → "drogowe";
  jeśli główny wątek to alkohol lub narkotyki u kierujących → "nietrzezwi".
- Zdarzenie drogowe z poszkodowanymi lub szkodą (wypadek, kolizja, potrącenie) → "wypadki",
  także gdy sprawca był nietrzeźwy.
- Zatrzymania osób poszukiwanych listem gończym/nakazem i zaginięcia → "poszukiwania".
- Pogadanki w szkołach, apele, porady, akcje edukacyjne, sukcesy sportowe policjantów,
  rekrutacja, uroczystości → "profilaktyka".
- "inne" tylko, gdy żadna kategoria nie pasuje (np. kłusownictwo, ćwiczenia służb, nominacje).

Podaj też miejscowość, w której doszło do zdarzenia (w mianowniku, np. "Mierzyn"), \
albo null, jeśli komunikat jej nie wskazuje lub nie dotyczy konkretnego zdarzenia. \
Miejsce zamieszkania sprawcy to nie miejsce zdarzenia."""

SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": CATEGORY_KEYS},
        "event_place": {"type": ["string", "null"]},
    },
    "required": ["category", "event_place"],
    "additionalProperties": False,
}


def _system() -> str:
    cats = "\n".join(f'- "{c.key}": {c.label}' for c in (*CATEGORIES, OTHER))
    return SYSTEM_PROMPT.format(categories=cats)


def _user_content(a: Article, source: Source | None) -> str:
    unit = source.name if source else a.source_id
    return (f"Jednostka: {unit}\nData publikacji: {a.published.isoformat()}\n\n"
            f"Tytuł: {a.title}\n\nLead: {a.lead}\n\nTreść:\n{a.body}")


@dataclass
class LLMResult:
    category: str
    event_place: str | None


class LLMClassifier:
    def __init__(self, model: str = MODEL, client=None):
        import anthropic  # import leniwy: reguły działają bez pakietu

        self.anthropic = anthropic
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.system = _system()
        self.stats = {"llm": 0, "fallback": 0}

    def _call(self, a: Article, source: Source | None) -> LLMResult | None:
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=2048,
            system=self.system,
            messages=[{"role": "user", "content": _user_content(a, source)}],
            # Prosta klasyfikacja: niski effort wystarcza i ogranicza koszt.
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            # Odmowa modelu (stop_reason "refusal") → serwer ponawia na modelu zapasowym.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            log.warning("%s: model odmówił klasyfikacji", a.url)
            return None
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if not text:
            return None
        data = json.loads(text)
        if data["category"] not in BY_KEY:
            return None
        place = (data.get("event_place") or "").strip() or None
        return LLMResult(data["category"], place)

    def classify(self, a: Article, source: Source | None) -> str:
        """Ustawia category/classified_by/event_place. Przy błędzie → reguły."""
        categorize(a)  # zawsze liczymy też wyniki reguł (category_scores do porównań)
        rules_category = a.category
        try:
            res = self._call(a, source)
        except TypeError as exc:  # SDK: brak poświadczeń
            raise SystemExit(f"Brak poświadczeń Anthropic API ({exc}). Ustaw ANTHROPIC_API_KEY.") from exc
        except (self.anthropic.AuthenticationError, self.anthropic.PermissionDeniedError) as exc:
            raise SystemExit(f"Anthropic API odrzuciło klucz: {exc}") from exc
        except (self.anthropic.RateLimitError, self.anthropic.APIConnectionError,
                self.anthropic.InternalServerError) as exc:
            log.warning("%s: chwilowy błąd API (%s) – reguły", a.url, exc)
            res = None
        except self.anthropic.APIStatusError as exc:
            log.warning("%s: błąd API %s – reguły", a.url, exc.status_code)
            res = None
        except (json.JSONDecodeError, KeyError) as exc:
            log.warning("%s: niepoprawna odpowiedź (%s) – reguły", a.url, exc)
            res = None
        if res is None:
            a.category, a.classified_by = rules_category, "rules"
            self.stats["fallback"] += 1
        else:
            a.category, a.classified_by, a.event_place = res.category, "llm", res.event_place
            self.stats["llm"] += 1
        return a.category


def make_classifier(kind: str) -> LLMClassifier | None:
    """kind="rules" → None; kind="llm" → klasyfikator (błąd, gdy brak pakietu/klucza)."""
    if kind == "rules":
        return None
    try:
        return LLMClassifier()
    except ImportError as exc:
        raise SystemExit("Brak pakietu 'anthropic': pip install -r requirements.txt") from exc
    except Exception as exc:  # brak poświadczeń zgłaszany przy tworzeniu klienta
        raise SystemExit(f"Nie można utworzyć klienta Anthropic: {exc}. "
                         "Ustaw ANTHROPIC_API_KEY.") from exc

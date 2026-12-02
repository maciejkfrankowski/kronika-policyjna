from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date


@dataclass
class Article:
    """Znormalizowany komunikat policji."""

    source_id: str          # identyfikator źródła, np. "kpp-police"
    article_id: str         # ID z URL serwisu (np. "90225")
    url: str
    title: str
    published: date
    lead: str = ""
    body: str = ""
    images: list[str] = field(default_factory=list)
    videos: list[str] = field(default_factory=list)   # linki do filmów (YouTube, mp4)
    category: str | None = None
    category_scores: dict[str, int] = field(default_factory=dict)
    locations: list[str] = field(default_factory=list)
    classified_by: str = "rules"    # "rules" | "llm"
    event_place: str | None = None  # miejscowość zdarzenia (z LLM)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["published"] = self.published.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Article":
        d = dict(d)
        d["published"] = date.fromisoformat(d["published"])
        return cls(**d)

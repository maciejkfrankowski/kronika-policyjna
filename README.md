# Kronika policyjna – prototyp (v0.4: strona WWW)

Pobiera komunikaty prasowe komend powiatowych/miejskich Policji, normalizuje je do SQLite/JSON,
przypisuje kategorie zdarzeń i generuje kronikę (tygodniową lub z dowolnego okresu) w Markdown –
dla jednej jednostki albo całego województwa.

**Zasięg v0.2:** województwo zachodniopomorskie – 20 jednostek (3 KMP + 17 KPP) z listy
[KWP Szczecin → Jednostki](https://zachodniopomorska.policja.gov.pl/sz/o-policji/jednostki).
Rejestr: `kronika/registry/zachodniopomorskie.json` (generowany poleceniem `discover`).

## Architektura

```mermaid
flowchart LR
    K[KWP Szczecin<br/>lista jednostek] -->|discover.py| R[(registry/<br/>zachodniopomorskie.json)]
    R --> A[20 serwisów KPP/KMP<br/>listy Aktualności]
    A -->|scraper.py<br/>równolegle, limit/host, cache| B[parse_list / parse_article]
    B --> C[Article<br/>models.py]
    C --> D[categorize.py<br/>reguły regex + lokalizacje]
    D --> L{--classifier llm?}
    L -- tak --> M[llm.py<br/>Claude: kategoria + miejsce zdarzenia]
    M -- błąd / odmowa --> D2[wynik reguł]
    L -- nie --> D2
    M --> E[(SQLite<br/>data/kronika.sqlite)]
    D2 --> E
    E --> F[export → JSON]
    E --> G[chronicle.py → Markdown]
```

| Moduł | Rola |
|---|---|
| `kronika/discover.py` | rejestr jednostek z KWP + autoodkrycie sekcji newsów (link „pokaż więcej informacji z działu…”) |
| `kronika/sources.py` | ładowanie rejestru, ręczne uzupełnienia (słowniki miejscowości), wybór `--source/--region` |
| `kronika/scraper.py` | HTTP (User-Agent, 1,5 s odstępu, cache HTML w `data/cache/`), parsowanie listy i artykułu |
| `kronika/models.py` | dataclass `Article` – znormalizowany komunikat |
| `kronika/categorize.py` | kategorie, reguły, wykrywanie miejscowości |
| `kronika/llm.py` | klasyfikacja przez Claude (`claude-opus-5-5`, structured output), reguły jako fallback |
| `kronika/storage.py` | SQLite (upsert po `source_id+article_id`), eksport JSON |
| `kronika/chronicle.py` | renderowanie kroniki Markdown |
| `kronika/site.py` | statyczna strona WWW (Jinja2) |
| `kronika/cli.py` | CLI |

## Instalacja i użycie

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 0. (Opcjonalnie) odśwież rejestr jednostek województwa
python -m kronika discover --region zachodniopomorskie

# 1. Pobierz komunikaty: całe województwo (5 jednostek równolegle, 1,5 s/host) albo jedna jednostka
python -m kronika scrape --region zachodniopomorskie --since 2026-11-16 --pages 8
python -m kronika scrape --source kpp-police

# 2. Kronika: poprzedni pełny tydzień / wskazany tydzień / dowolny okres
python -m kronika chronicle --region zachodniopomorskie
python -m kronika chronicle --region zachodniopomorskie --week 2026-11-26 --group-by unit
python -m kronika chronicle --source kpp-police --start 2026-11-01 --end 2026-11-30

# 3. Eksport do JSON
python -m kronika export --start 2026-11-01 --out output/listopad.json

# Klasyfikacja LLM (Claude) – wymaga ANTHROPIC_API_KEY
export ANTHROPIC_API_KEY=...            # na VPS: w pliku env usługi, nie w repo
python -m kronika classify --region zachodniopomorskie --start 2026-11-23 --end 2026-11-29
python -m kronika scrape --region zachodniopomorskie --classifier llm   # od razu przy pobieraniu

# Po zmianie reguł – przelicz bez ponownego pobierania (kategorie z LLM zostają)
python -m kronika recategorize
python -m kronika recategorize --overwrite-llm   # wróć w całości do reguł

# Profilaktyka w pełnej formie zamiast skrótu na końcu kroniki
python -m kronika chronicle --region zachodniopomorskie --full

# Testy
pip install pytest && python -m pytest -q
```

Cron (VPS), poniedziałek 7:00:

```cron
0 7 * * 1  cd /opt/kronika && .venv/bin/python -m kronika scrape --region zachodniopomorskie --pages 4 && .venv/bin/python -m kronika chronicle --region zachodniopomorskie
```

## Strona WWW (v0.4)

Statyczny portal kroniki w układzie jak *grodzisk news*: generator w Pythonie (Jinja2) czyta SQLite
i zapisuje gotowe HTML/CSS/JS do `site/`. Bez frameworka JS, bez bazy po stronie serwera – hosting na
dowolnym serwerze statycznym, domyślnie **GitHub Pages + GitHub Actions (0 PLN)**.

```bash
pip install -r requirements.txt
python -m kronika site --region zachodniopomorskie --out site
python -m http.server -d site 8000      # podgląd: http://localhost:8000
```

```mermaid
flowchart LR
    CRON[GitHub Actions<br/>co 30 min, 6–22] --> SC[scrape<br/>nowe komunikaty]
    SC --> DB[(data/kronika.sqlite<br/>commit do repo)]
    DB --> RC[recategorize<br/>reguły regex]
    RC --> GEN[site.py + Jinja2]
    GEN --> OUT[site/: HTML, CSS, JS,<br/>data/search.json]
    OUT --> GP[GitHub Pages]
```

| Strona | Zawartość |
|---|---|
| `index.html` | **Aktualności**: ostatnie zdarzenia (bez profilaktyki), „Najważniejsze z 7 dni” (3 karty), sekcje kategorii po 4 karty + „Zobacz wszystkie (N)”, profilaktyka w skrócie na końcu; sidebar: Przydatne, aktywność jednostek, tygodnie |
| `tydzien/RRRR-Www.html` | **Kronika tygodnia**: statystyki, filtry kategorii/jednostki (JS), najważniejsze, sekcje, profilaktyka w skrócie, nawigacja ← → |
| `kategoria/<klucz>.html`, `jednostka/<id>.html` | pełne listy, pogrupowane miesiącami |
| `wpis/<jednostka>-<id>.html` | tytuł, data, jednostka, miejscowość, **lead**, link do pełnego komunikatu, „Dlaczego ta kategoria?” (wyniki reguł) |
| `szukaj.html` | wyszukiwarka po stronie klienta (`data/search.json`, bez polskich znaków: „zlodziej” = „złodziej”) |
| `zrodla.html` | stan pobierania: ostatni komunikat per jednostka, ⚠️ gdy brak nowych > 14 dni |
| `reguly.html` | podgląd klasyfikacji dla redakcji: wyniki wszystkich kategorii, filtr „tylko niepewne”, sortowanie |

Pliki: `kronika/site.py` (model widoku + budowa), `kronika/templates/*.html`, `kronika/static/{style.css,app.js}`.
Stałe do strojenia na górze `site.py`: `HOME_DAYS`, `HOME_PER_SECTION`, `HEADLINES`, `HEADLINE_CATS`, `STALE_DAYS`.

**„Najważniejsze”** = ranking: waga kategorii (`HEADLINE_CATS`: wypadki > przemoc > poszukiwania > …),
potem wynik reguł, potem data. Komunikaty z silnym wątkiem profilaktycznym (wynik `profilaktyka` ≥ ½ wyniku
zwycięskiej kategorii) są pomijane – to zwykle prelekcje *o* przemocy, nie zdarzenia.

**Treść publiczna:** tytuł, lead, data, jednostka, kategoria, miejscowość, zdjęcia i link do źródła.

**Zdjęcia (v0.4.1):** wyświetlane bezpośrednio z serwisów policja.gov.pl (bez kopiowania do repo), podpis
„fot. KPP w …” wg jednostki. Karty używają miniatury CMS (`.../zalaczniki/211/mini/211-248903_m1.jpg`, 300×225,
~11 KB) z fallbackiem na pełne zdjęcie; „Najważniejsze” i strona wpisu – pełne zdjęcie, na wpisie galeria pozostałych.
**Filmy:** scraper zapisuje linki YouTube (`<lite-youtube>`, iframe) i `.mp4` do kolumny `videos`; karta ma znacznik
„▶ film w komunikacie”, wpis – przyciski do filmów. Starsze komunikaty dostaną filmy po `scrape --refresh`.
Uwaga: `data/kronika.sqlite` zawiera pełne treści komunikatów – w publicznym repo będą widoczne.
Jeśli to problem: baza w osobnym prywatnym repo albo `actions/cache` zamiast commitu.

### Publikacja: GitHub Pages + Actions

1. Repozytorium **publiczne** (Pages i minuty Actions za darmo), zawartość katalogu `kronika/` w korzeniu repo.
2. *Settings → Pages → Build and deployment → Source: GitHub Actions*.
3. *Settings → Actions → General → Workflow permissions: Read and write* (commit bazy).
4. Workflow `.github/workflows/kronika.yml`: cron co 30 min (6:07–22:37 czasu zimowego), ręcznie
   (*Run workflow*) lub po zmianie kodu. Kroki: `scrape` (ostatnie 14 dni, 2 strony/jednostkę) →
   `recategorize` → commit bazy, jeśli się zmieniła → `site` → deploy.
5. Ryzyko: runnery GitHuba (IP USA/Azure) mogą nie mieć dostępu do `*.policja.gov.pl`. Krok `scrape` ma
   `continue-on-error`, więc strona i tak się publikuje (ze starymi danymi) – sprawdź log pierwszego przebiegu.
   Plan B: scraper na VPS (np. Oracle Cloud Free Tier) z cronem, który robi `git push` bazy; Actions tylko buduje stronę.

Limity: GitHub Pages – strona do 1 GB, 100 GB transferu/mies.; cron Actions potrafi się spóźniać 5–15 min.

## Model danych

Tabela `articles` (SQLite), klucz `(source_id, article_id)`:

| Pole | Opis |
|---|---|
| `article_id` | numer z URL CMS (np. `90225`) |
| `published` | data publikacji (ISO) |
| `title`, `lead`, `body` | tytuł, lead (`p.intro`), treść (akapity) |
| `images` | JSON: URL-e zdjęć |
| `category`, `category_scores` | kategoria i wyniki wszystkich kategorii (do debugowania reguł) |
| `locations` | JSON: miejscowości wykryte słownikiem |
| `classified_by` | `rules` lub `llm` |
| `event_place` | miejscowość zdarzenia wg LLM |

## Klasyfikacja LLM

- Model: `claude-opus-5-5`, `effort: low`, wynik jako JSON Schema (`category` z listy kategorii + `event_place`).
- Serwerowy fallback przy odmowie modelu (`fallbacks: "default"`); błąd API, odmowa lub zły JSON → kategoria z reguł.
- Komunikat oznaczony `classified_by = llm|rules`; `category_scores` zawsze z reguł (do porównań).
- `event_place` = miejscowość zdarzenia wskazana przez model (zastępuje słownikowe wzmianki w kronice).
- Koszt (szacunek): ~60 komunikatów/tydz. × ~1,5 tys. tokenów wejścia + ~0,5 tys. wyjścia
  ≈ 1 USD/tydz. ≈ **4 PLN/tydz.** (ceny $4/$20 za 1M tokenów, kurs ~4 PLN/USD). Każdy komunikat klasyfikowany raz.

## Kategorie

`wypadki`, `nietrzezwi`, `drogowe`, `kradzieze`, `oszustwa`, `przemoc`, `narkotyki`,
`poszukiwania`, `interwencje`, `inne`, `profilaktyka`.

Profilaktyka (spotkania, szkoły, apele, sukcesy sportowe) trafia na koniec kroniki jako skrócona lista
„data · jednostka – tytuł (link)”; `--full` przywraca pełne wpisy.

Punktacja: trafienie wzorca w tytule ×3, w leadzie ×2, w treści ×1. Wygrywa najwyższy wynik
(min. 2 pkt, inaczej `inne`); remis rozstrzyga kolejność w `CATEGORIES`.

## Założenia i ograniczenia (do decyzji)

1. **Wolumen:** w tygodniu 23–29.11.2026 jednostki zachodniopomorskie opublikowały 62 komunikaty (0–7 na jednostkę).
   Kronika wojewódzka ma ~500 linii Markdown – do publikacji raczej wybór (np. bez „Profilaktyki”) lub skróty.
2. **Dwa warianty szablonu listy:** kafelki `li.nnews` (z datą) i `li.strzRight` (KMP Koszalin, bez daty – data z artykułu).
   Granica `--since`: 3 kolejne starsze wpisy kończą przeglądanie (odporność na przypięte wpisy).
3. **Przedruki pomijane:** listy zawierają linki do KWP/KGP (policja.pl) – brane są tylko artykuły z hosta jednostki.
   Brak deduplikacji treści między jednostkami (nie zaobserwowano duplikatów w danych testowych).
4. **Pominięte jednostki:** OPP, Komisariat Wodny, SPKP (nie publikują kroniki zdarzeń), serwisy BIP.
5. **Reguły jako fallback LLM.** Same reguły mylą się na tekstach mieszanych
   (np. „dwa poważne zdarzenia drogowe i dwóch nietrzeźwych” → nietrzeźwi, nie wypadki) – stąd `classify` przez Claude.
6. **Lokalizacje = wzmianki**, tylko dla KPP Police (słownik w `sources.py:OVERRIDES`). Dla pozostałych jednostek brak –
   docelowo słownik TERYT per powiat.
7. **Skrót = lead komunikatu**, bez parafrazy; zdjęcia nie są republikowane, tylko linkowane.
   Przed publikacją kroniki: prawo autorskie/cytat, RODO, ew. rejestracja tytułu prasowego (patrz mapa źródeł).
8. **Nieustalone (założenia robocze):** archiwum – przechowujemy wszystko w SQLite bez retencji;
   odbiorca kroniki – na razie wewnętrzny (pliki Markdown), nic nie jest publikowane.
9. **Uprzejmy scraping:** 1,5 s odstępu na host, max 5 hostów równolegle, cache artykułów, `robots.txt` blokuje tylko `/ftp/`.
   Pełne pobranie 2 tygodni województwa ≈ 75 s.
10. Zmiana szablonu CMS zepsuje selektory – testy na fixture'ach w `tests/fixtures/` to wychwycą.
11. **Środowisko chmurowe:** hosty jednostek są na allowliście sieci; nowe województwo = nowe hosty do dodania.

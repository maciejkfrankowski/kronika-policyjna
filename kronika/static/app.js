// Kronika policyjna – drobna interaktywność (bez bibliotek): filtry tygodnia, wyszukiwarka, sortowanie tabel.
(() => {
  "use strict";
  const norm = (s) => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/ł/g, "l");
  const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const root = (document.querySelector('link[rel=stylesheet]').getAttribute("href") || "").replace("static/style.css", "");

  // --- Filtry na stronie tygodnia (kategoria + jednostka) ---
  const filters = document.querySelector("[data-filters]");
  if (filters) {
    let cat = "", unit = "";
    const apply = () => {
      let visible = 0;
      document.querySelectorAll("[data-cat][data-unit]").forEach((el) => {
        const ok = (!cat || el.dataset.cat === cat) && (!unit || el.dataset.unit === unit);
        el.hidden = !ok; if (ok) visible++;
      });
      document.querySelectorAll("[data-section], .headlines").forEach((sec) => {
        sec.hidden = !sec.querySelector("[data-cat]:not([hidden])");
      });
      document.querySelector(".empty-filter").hidden = visible > 0;
    };
    filters.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-filter-cat]"); if (!b) return;
      cat = b.dataset.filterCat;
      filters.querySelectorAll("[data-filter-cat]").forEach((x) => x.classList.toggle("is-on", x === b));
      apply();
    });
    filters.querySelector("[data-filter-unit]").addEventListener("change", (ev) => { unit = ev.target.value; apply(); });
  }

  // --- Wyszukiwarka (indeks data/search.json) ---
  const form = document.querySelector("[data-search]");
  if (form) {
    const out = document.querySelector("[data-search-results]");
    const count = document.querySelector("[data-search-count]");
    let index = [], cats = {};
    const run = () => {
      const terms = norm(form.q.value.trim()).split(/\s+/).filter(Boolean);
      const c = form.c.value;
      if (!terms.length && !c) { out.innerHTML = ""; count.textContent = `${index.length} komunikatów w indeksie.`; return; }
      const hits = index.filter((r) => (!c || r.c === c) && terms.every((t) => r._n.includes(t))).slice(0, 100);
      count.textContent = `Znaleziono: ${hits.length}${hits.length === 100 ? "+" : ""}`;
      out.innerHTML = hits.map((r) => `
        <article class="card cat-${r.c}${r.i ? " has-photo" : ""}">
          ${r.i ? `<figure class="thumb"><img src="${esc(r.i)}" alt="" loading="lazy"><figcaption>fot. ${esc(r.u)}</figcaption></figure>` : ""}
          <div class="card-body">
          <a class="tag cat-${r.c}" href="${root}kategoria/${r.c}.html">${esc(cats[r.c] || r.c)}</a>
          <h3><a href="${root}wpis/${r.s}.html">${esc(r.t)}</a></h3>
          <p class="meta"><time>${r.d.split("-").reverse().join(".")}</time><span class="unit">${esc(r.u)}</span></p>
          <p class="lead">${esc(r.l)}</p>
          </div>
        </article>`).join("");
    };
    fetch(`${root}data/search.json`).then((r) => r.json()).then((data) => {
      cats = data.cats;
      index = data.items.map((r) => ({ ...r, _n: norm(`${r.t} ${r.l} ${r.u}`) }));
      const q = new URLSearchParams(location.search).get("q"); if (q) form.q.value = q;
      run();
    });
    form.addEventListener("input", run);
  }

  // --- Podgląd reguł: tylko niepewne + sortowanie ---
  const only = document.querySelector("[data-only-unsure]");
  if (only) only.addEventListener("change", () => {
    document.querySelectorAll("table.rules tbody tr").forEach((tr) => { tr.hidden = only.checked && !tr.classList.contains("unsure"); });
  });
  document.querySelectorAll("table[data-sortable] th").forEach((th, i) => th.addEventListener("click", () => {
    const tbody = th.closest("table").tBodies[0];
    const dir = th.dataset.dir = th.dataset.dir === "asc" ? "desc" : "asc";
    const key = (tr) => { const t = tr.cells[i].textContent.trim(); const m = t.match(/^(\d\d)\.(\d\d)\.(\d{4})$/); return m ? `${m[3]}${m[2]}${m[1]}` : t; };
    [...tbody.rows].sort((a, b) => key(a).localeCompare(key(b), "pl") * (dir === "asc" ? 1 : -1)).forEach((r) => tbody.appendChild(r));
  }));
})();

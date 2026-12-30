/* Testy osoby (Filip 2026-12-30: „te najważniejsze w danych testach rozwinięte”, „okienko wyboru metryki w każdym teście”):
   w każdym teście kafelki stałych metryk, dotknięty otwiera pod spodem duży wykres; „Wybierz metrykę” to cała lista VALD jak na laptopie,
   a wybrana dochodzi jako kafelek i zostaje, także u następnej osoby. Liczby liczy laptop (vald/telefon_trenera.py), duże wykresy rysuje testy.js. */
"use strict";
window.APH_METRYKI = (S, T, { $, esc, liczba, dm, data, pam, zapam, pobierz, rysuj }) => {
  Object.assign(S, { met: null, kaf: {}, tZw: pam("zwiniete") || {}, wm: pam("metryki") || {} });      // met: lista VALD, kaf: otwarty wykres (kod testu → metryka), tZw: zwinięte testy, wm: wybrane metryki
  const SZARY = "#cfccc4", LEWA = "#8fbcff", PRAWA = "#f5a959";
  const ost = (l) => l[l.length - 1], lp = (m) => m.typ === "lp";
  const serie = (m) => (lp(m) ? [{ pkt: m.L || [], kol: LEWA }, { pkt: m.P || [], kol: PRAWA }] : [{ pkt: m.pkt, kol: SZARY }]);
  const dniM = (m) => [...new Set(serie(m).flatMap((s) => s.pkt.map((p) => p.d)))].sort();
  const wDniu = (l, d) => (l || []).find((p) => p.d === d);
  // minus = lewa; próg jak na laptopie, zwykle 10 %
  const asym = (L, P) => { const mx = L && P ? Math.max(L.v, P.v) : 0; return mx > 0 ? (P.v - L.v) / mx * 100 : null; };
  const klasaA = (a, prog) => (a < 0 ? "l" : a > 0 ? "p" : "") + (Math.abs(a) > prog ? " duza" : "");
  const jedn = (m) => (m.j ? `<small>${esc(m.j)}</small>` : "");

  /* ── lista VALD: pobierana raz po nowych testach; w pamięci podręcznej, żeby nie zabierała miejsca niezapisanym zmianom planów ── */
  const MAG = "aph-metryki", POD = "/trener/_metryki";
  const zPamieci = async () => { try { const r = await (await caches.open(MAG)).match(POD); return r ? await r.json() : null; } catch (e) { return null; } };
  const doPamieci = async (t) => { try { await (await caches.open(MAG)).put(POD, new Response(JSON.stringify(t))); } catch (e) { /* bez pamięci */ } };
  const zapomnij = async (wszystko) => { S.met = null; if (wszystko) Object.assign(S, { kaf: {}, tZw: {}, wm: {} }); zamknij(); try { await caches.delete(MAG); } catch (e) { /* bez pamięci */ } };
  let leci = null;
  function wez() {
    const h = S.start && S.start.metryki;
    if (!h || (S.met && S.met.h === h)) return Promise.resolve();
    leci = leci || (async () => {
      const byl = S.met, moje = (d) => { if (d && d.osoby && S.start) S.met = d; };                       // po wylogowaniu nic już nie zostaje
      if (!S.met) moje(await zPamieci());
      if (!S.met || S.met.h !== h) { const d = await pobierz("?metryki=1").catch(() => null); moje(d); if (S.met && S.met === d) await doPamieci(d); }
      leci = null;
      if (okno) lista();
      if (S.met !== byl && S.w && S.w.tab === "testy") rysuj();
    })();
    return leci;
  }
  const klucz = (w) => w[0] + "|" + w[2];                                                                // ta sama nazwa bywa w N i w N/kg
  const zLaptopa = (kod) => (S.met && (S.met.osoby[S.d.vald] || {})[kod]) || { dni: [], m: [] };
  const podpis = (w) => (w[0] === "RSI-modified" ? "z czasu lotu" : w[2]);                                // żeby nie pomylić go z RSI-mod
  function metryka(kod, w) {
    const { dni } = zLaptopa(kod), [et, , j, dec, kier, v, zm, a] = w, pkt = (x, z) => dni.map((d, i) => ({ d, v: x[i], zm: z[i] })).filter((p) => p.v != null);
    return { id: klucz(w), wybrana: true, et: et === "RSI-modified" ? et + " · z czasu lotu" : et, j, dec, kier, prog: (S.met.progi || {})[et], as: Object.fromEntries(dni.map((d, i) => [d, a[i]])),
      ...(Array.isArray(v[0]) ? { typ: "lp", L: pkt(v[0], zm[0]), P: pkt(v[1], zm[1]) } : { typ: "v", pkt: pkt(v, zm) }) };
  }

  /* ── kafelek: nazwa, wynik, zmiana od poprzedniego testu i mały wykres; przy jednej nodze lewa, prawa i różnica ── */
  function mini(m, d) {
    const s = serie(m), dni = dniM(m), n = dni.length; if (n < 2) return "";
    const kropka = (x, y, kol) => `<path d="M${x.toFixed(1)} ${y.toFixed(1)}h.01" stroke="${kol}" stroke-width="7"/>`;
    let h = "";
    if (m.s3) {                                                                                           // testy siły: słupki od zera, trzy ostatnie dni
      const o = dni.slice(-3), mx = Math.max(...s.flatMap((q) => q.pkt.map((p) => p.v))) || 1, st = 100 / o.length, b = Math.min(st * .26, 13);
      o.forEach((x, i) => s.forEach((q, si) => { const p = wDniu(q.pkt, x); if (!p) return;
        const w = Math.max(1, p.v / mx * 28), lewy = st * (i + .5) + (s.length > 1 ? (si ? 1 : -b - 1) : -b / 2);
        h += `<rect x="${lewy.toFixed(1)}" y="${(32 - w).toFixed(1)}" width="${b.toFixed(1)}" height="${w.toFixed(1)}" fill="${q.kol}" fill-opacity="${x === d ? 1 : .45}"/>`; }));
    } else {
      // wysokość to co najmniej 10 % wyniku, jak na dużym wykresie: zmiana o 1 % nie wygląda na skok
      const vs = s.flatMap((q) => q.pkt.map((p) => p.v)), min = Math.min(...vs), max = Math.max(...vs), zak = Math.max(max - min, Math.abs(max + min) * .05) || 1;
      const x = (i) => 6 + 88 * i / (n - 1), y = (v) => 5 + 24 * (1 - (v - (min + max - zak) / 2) / zak);
      s.forEach((q) => { const p = wDniu(q.pkt, d);
        h += `<polyline points="${q.pkt.map((r) => x(dni.indexOf(r.d)).toFixed(1) + "," + y(r.v).toFixed(1)).join(" ")}" stroke="${q.kol}" stroke-opacity=".6" stroke-width="1.6"/>` + (p ? kropka(x(dni.indexOf(d)), y(p.v), q.kol) : ""); });
    }
    return `<svg viewBox="0 0 100 34" preserveAspectRatio="none" aria-hidden="true">${h}</svg>`;
  }
  const maWykres = (m) => dniM(m).length > 1 || !!m.s3 || (m.strefy || []).length > 0;                    // z jednego testu nie ma wykresu, chyba że słupek siły albo strefy
  function kafel(m, kod, dz, naj, szeroki) {
    const dni = dniM(m), ma = maWykres(m), otw = ma && S.kaf[kod] === m.id, d = dni.includes(dz) ? dz : dz === naj || otw ? ost(dni) : "", v = esc(kod + "|" + m.id);
    const L = lp(m) && wDniu(m.L, d), P = wDniu(lp(m) ? m.P : m.pkt, d), a = lp(m) ? asym(L, P) : null, tag = ma ? "button" : "div";
    const w = (p) => (p ? liczba(p.v, m.dec) : "—"), zm = lp(m) ? (a == null ? "" : `<span class="zm ${klasaA(a, m.prog || 10)}">${liczba(Math.abs(a), 0)} %</span>`) : P ? T.zmiana(P.zm, m.kier) : "";
    const dop = [d && d !== dz ? "z " + dm(d) : "", !lp(m) && P && P.dop].filter(Boolean).join(" · "), wy = mini(m, d);
    return `<div class="kf${szeroki ? " sz" : ""}${otw ? " on" : ""}"><${tag} class="kfb"${ma ? ` type="button" data-act="m_kafel" aria-expanded="${otw}"` : ""} data-v="${v}"><span class="ke">${esc(m.et)}</span><span class="kv">${
      lp(m) ? `<i>${w(L)}</i><i>${w(P)}</i>` : w(P)}${L || P ? jedn(m) : ""}</span>${dop ? `<span class="kd">${esc(dop)}</span>` : ""}${zm || wy ? `<span class="kw">${zm || `<span class="zm"></span>`}${wy}</span>` : ""}</${tag}>${
      m.wybrana ? `<button type="button" class="kfx" data-act="m_usun" data-v="${v}" aria-label="Usuń z widoku: ${esc(m.et)}">×</button>` : ""}</div>`;
  }
  function karta(m, kod, tytul) {                                                                         // duży wykres; dzień wybiera kropka, wspólnie dla całego testu
    const dni = dniM(m), d = dni.includes(S.kropka[kod]) ? S.kropka[kod] : ost(dni), a = lp(m) ? asym(wDniu(m.L, d), wDniu(m.P, d)) : (m.as || {})[d];
    return `<div class="kx" data-k="${esc(kod + "|" + m.id)}">${T.htmlMetryka({ ...m, nazwa: tytul }, kod)}${a == null ? "" : `<div class="kas">Asymetria<b class="${klasaA(a, m.prog || 10)}">${liczba(Math.abs(a), 1)} %${a ? (a < 0 ? " lewa" : " prawa") : ""}</b></div>`}</div>`;
  }
  // duży wykres pokazuje wszystkie dni testów i przy wielu liczba weszłaby na sąsiednie kropki: staje wtedy po drugiej stronie punktu
  // albo dalej na kresce wybranego dnia; szara (pierwszy i ostatni dzień) bez wolnego miejsca znika, bo widać ją po dotknięciu
  function podpisy() {
    document.querySelectorAll("#tresc .kx svg.wyk").forEach((s) => {
      const kropki = [...s.querySelectorAll("circle")].map((c) => ["cx", "cy", "r"].map((a) => +c.getAttribute(a))), zajete = [], dol = s.viewBox.baseVal.height - 22, wyb = (t) => t.classList.contains("ost");
      [...s.querySelectorAll("text.wv")].sort((a, b) => wyb(b) - wyb(a)).forEach((t) => {
        const y = +t.getAttribute("y"), b = t.getBBox(), x0 = b.x - 1, x1 = b.x + b.width + 1;
        const wolne = (q) => q > 9 && q < dol && !zajete.some((z) => x0 < z.x1 && z.x0 < x1 && Math.abs(q - z.q) < 11)
          && !kropki.some(([cx, cy, r]) => Math.hypot(Math.max(x0 - cx, 0, cx - x1), Math.max(q - 9 - cy, 0, cy - q - 1)) < r + 1);
        const kier = kropki.some(([cx, cy]) => cx > x0 - 2 && cx < x1 + 2 && Math.abs(cy - y - 9) < .2) ? -1 : 1, naprzeciw = y - 26 * kier;         // -1: liczba stoi nad punktem
        const dalej = wyb(t) ? [4, 8, 12, 16, 20, 25, 30, 40, 50, 60].flatMap((k) => [y + k * kier, naprzeciw - k * kier]) : [];
        const q = [y, naprzeciw, ...dalej].find(wolne);
        if (q == null && !wyb(t)) return t.remove();
        if (q != null) t.setAttribute("y", q);
        zajete.push({ x0, x1, q: q == null ? y : q });
      });
    });
  }
  // dwa kafelki w rzędzie, przy nieparzystej liczbie pierwszy szeroki; wykres staje pod rzędem dotkniętego, więc nic nie przeskakuje
  function siatka(l, kod, dz, naj, tytul) {
    const np = l.length % 2, o = l.findIndex((m) => m.id === S.kaf[kod] && maWykres(m)), po = o < 0 ? -1 : (o + np) % 2 ? o : o + 1;
    return l.length ? `<div class="kg">${l.map((m, i) => kafel(m, kod, dz, naj, np && !i) + (i === po ? karta(l[o], kod, tytul(l[o])) : "")).join("")}</div>` : "";
  }

  /* ── test ── */
  const kodyB = (k) => k.kody || [[k.test, k.test, 0]];
  const stale = (k, kod) => [...k.metryki, ...(k.wiecej || [])].filter((m) => !m.kod || m.kod === kod).map((m) => ({ ...m, id: m.id || m.nazwa, et: m.et || m.nazwa }));      // bez kodu: wyniki wysłane przed tą zmianą
  const wybrane = (kod) => (S.wm[kod] || []).map((id) => zLaptopa(kod).m.find((w) => klucz(w) === id)).filter(Boolean).map((w) => metryka(kod, w)).filter((m) => dniM(m).length);
  const zwiniety = (k) => (k.test in S.tZw ? S.tZw[k.test] : !!k.inny);
  function blok(k) {
    const otw = !zwiniety(k), kody = kodyB(k), wiele = kody.length > 1; let dzien = k.ostatni, inny = false, h = "";
    if (otw) for (const [kod, nazwa] of kody) {
      const st = stale(k, kod), wy = wybrane(kod), dni = [...new Set([...st, ...wy].flatMap(dniM))].sort(), naj = ost(dni), dz = dni.includes(S.kropka[kod]) ? S.kropka[kod] : naj;
      const tytul = (m) => (wiele ? nazwa + " · " + m.et : m.et);
      if (!wiele && naj) { dzien = dz; inny = dz !== naj; }
      if (naj) h += (wiele ? `<h3 class="tk">${esc(nazwa)}<span${dz !== naj ? ` class="wyb"` : ""}>${esc(data(dz))}</span></h3>` : "") + siatka(st, kod, dz, naj, tytul) + siatka(wy, kod, dz, naj, tytul);
    }
    return `<section class="ts" data-t="${esc(k.test)}"><button type="button" class="th" data-act="test" data-v="${esc(k.test)}" aria-expanded="${otw}"><span class="n"><b>${esc(k.test)}</b><span${inny ? ` class="wyb"` : ""}>${esc(data(dzien))}</span></span><span class="wy">${T.metryki(k).map(glowny).join("")}</span><i class="st">▸</i></button>${
      otw ? `<div class="tr">${h}${S.start.metryki && kody.some((x) => x[2]) ? `<button type="button" class="wm" data-act="m_okno" data-v="${esc(k.test)}">Wybierz metrykę</button>` : ""}${asymetrie(k)}</div>` : ""}</section>`;
  }
  function glowny(m) {
    if (!lp(m)) { const p = ost(m.pkt); return `<span class="v">${liczba(p.v, m.dec)}${jedn(m)}</span>${T.zmiana(p.zm, m.kier) || `<span class="zm"></span>`}${p.dop ? `<span class="dop">${esc(p.dop)}</span>` : ""}`; }
    const d = ost(dniM(m)), L = wDniu(m.L, d), P = wDniu(m.P, d), a = asym(L, P);
    return `<span class="v"><i>${L ? liczba(L.v, m.dec) : "—"}</i><i>${P ? liczba(P.v, m.dec) : "—"}</i>${jedn(m)}</span><span class="zm ${a ? klasaA(a, 1e9) : ""}">${a == null ? "" : liczba(Math.abs(a), 0) + " %"}</span>`;
  }
  const asOtw = (k) => (k.test in S.aOtw ? S.aOtw[k.test] : !(k.metryki.length + (k.wiecej || []).length));                  // zwinięte, chyba że test to same asymetrie
  function asymetrie(k) {
    if (!k.asym.length) return "";
    const otw = asOtw(k), dni = [...new Set(k.asym.flatMap((a) => a.v.map((x) => x.d)))].sort().slice(-4), wiele = new Set(k.asym.map((a) => a.test)).size > 1;
    const kom = (a, d) => { const x = wDniu(a.v, d); return x ? `<td class="${klasaA(x.v, a.prog)}">${liczba(Math.abs(x.v), 1)}</td>` : "<td>–</td>"; };
    return `<button type="button" class="asb" data-act="asym" data-v="${esc(k.test)}" aria-expanded="${otw}">Asymetrie<i>▸</i></button>` + (!otw ? "" : `<table class="as" style="--naz:${[0, 74, 60, 50, 42][dni.length]}%"><tr><th>%</th>${dni.map((d) => `<th>${esc(dm(d))}</th>`).join("")}</tr>${
      k.asym.map((a) => `<tr><td>${esc(wiele ? a.test + ": " + a.nazwa : a.nazwa)}</td>${dni.map((d) => kom(a, d)).join("")}</tr>`).join("")}</table>`);
  }
  function html(t, vald) {
    if (S.d.vald !== vald) { S.d.vald = vald; S.kropka = {}; }                                             // u następnej osoby od razu ostatni wynik
    S.d.testy = t;
    const inne = t.testy.filter((k) => k.inny);
    return (t.testy.length > 3 ? `<nav class="zch" aria-label="Testy"><div>${t.testy.map((k) => `<button type="button" data-act="m_skok" data-v="${esc(k.test)}">${esc(k.test)}</button>`).join("")}</div></nav>` : "")
      + t.testy.filter((k) => !k.inny).map(blok).join("") + (inne.length ? `<h2 class="ti2">Więcej testów</h2>` + inne.map(blok).join("") : "");
  }

  /* ── okienko „Wybierz metrykę” ── */
  let okno = null, krok = false, pomin = false;                                                           // okno: {k: test, kod}; krok: okienko ma swój wpis w historii, więc zamyka je też gest „wstecz”
  const wartosc = (kod, w) => { const m = metryka(kod, w), d = ost(dniM(m)), P = wDniu(lp(m) ? m.P : m.pkt, d), L = lp(m) && wDniu(m.L, d), a = lp(m) ? asym(L, P) : null;
    return `<span class="v">${lp(m) ? `<i>${L ? liczba(L.v, m.dec) : "—"}</i><i>${P ? liczba(P.v, m.dec) : "—"}</i>` : P ? liczba(P.v, m.dec) : "—"}${podpis(w) ? `<small>${esc(podpis(w))}</small>` : ""}</span>${lp(m) ? (a == null ? "" : `<span class="zm ${klasaA(a, m.prog || 10)}">${liczba(Math.abs(a), 0)} %</span>`) : P ? T.zmiana(P.zm, m.kier) : ""}`; };
  function lista() {
    const { k, kod } = okno, m = zLaptopa(kod).m, gr = [...new Set(m.map((w) => w[1]))], ma = new Set(S.wm[kod] || []);
    $("mlista").innerHTML = m.length ? gr.map((g, i) => `<section data-g="${i}"><h3>${esc(g)}</h3>${m.filter((w) => w[1] === g).map((w) => `<button type="button" class="om" data-act="m_metryka" data-v="${esc(klucz(w))}" aria-pressed="${ma.has(klucz(w))}"><span class="n">${esc(w[0])}</span><span class="wy">${wartosc(kod, w)}</span></button>`).join("")}</section>`).join("")
      + `<p class="pusto" hidden>Nie ma takiej metryki</p>` : `<p class="pusto">${leci ? "Wczytuję metryki…" : S.met ? "Brak metryk" : "Brak połączenia"}</p>`;
    $("mgrupy").innerHTML = gr.map((g, i) => `<button type="button" data-act="m_grupa" data-v="${i}">${esc(g)}</button>`).join("");
    $("mtesty").innerHTML = kodyB(k).filter((x) => x[2]).map(([x, n], i, l) => (l.length > 1 ? `<button type="button" class="${x === kod ? "on" : ""}" data-act="m_test" data-v="${esc(x)}" aria-pressed="${x === kod}">${esc(n)}</button>` : "")).join("");
    szukaj();
  }
  function szukaj() {                                                                                     // każde wpisane słowo musi być w nazwie, w dowolnej kolejności
    const s = $("mszukaj").value.toLowerCase().split(/\s+/).filter(Boolean); let jest = 0;
    $("mlista").querySelectorAll("section").forEach((e) => { let n = 0; e.querySelectorAll(".om").forEach((b) => { b.hidden = !s.every((x) => b.dataset.v.toLowerCase().includes(x)); n += !b.hidden; }); e.hidden = !n; jest += n;
      $("mgrupy").children[e.dataset.g].hidden = !n; });
    const p = $("mlista").querySelector("section ~ .pusto"); if (p) p.hidden = jest > 0;
  }
  function otworz(test) {
    const k = S.d.testy.testy.find((x) => x.test === test); if (!k) return;
    okno = { k, kod: kodyB(k).find((x) => x[2])[0] };
    if (!$("okno")) document.body.insertAdjacentHTML("beforeend", `<div id="okno"><div class="ark" role="dialog" aria-modal="true" aria-label="Wybierz metrykę"><div class="ot"><h2 id="mtyt"></h2><button type="button" data-act="m_zamknij" aria-label="Zamknij">×</button></div>
      <div class="prz" id="mtesty"></div><input id="mszukaj" type="search" placeholder="Szukaj metryki" aria-label="Szukaj metryki" autocomplete="off" autocorrect="off" spellcheck="false" enterkeyhint="done"><div class="ogr" id="mgrupy"></div><div id="mlista"></div></div></div>`);
    $("mtyt").textContent = test; $("mszukaj").value = ""; $("okno").hidden = false; tlo(true); wez(); lista(); $("mlista").scrollTop = 0;
    // ekran pod spodem zostaje, gdzie był: przeglądarka nie przewija go sama przy zamykaniu
    try { history.scrollRestoration = "manual"; history.pushState({ ...history.state, okno: 1 }, ""); krok = true; } catch (e) { krok = false; }
  }
  const tlo = (stoi) => { $("app").inert = $("dol").inert = stoi; document.documentElement.classList.toggle("okno", stoi); };
  function schowaj() { okno = null; tlo(false); $("okno").hidden = true; }
  function zamknij() { if (!okno) return; schowaj(); if (krok) { krok = false; pomin = true; history.back(); setTimeout(() => { pomin = false; }, 1000); } }
  const wstecz = () => { if (pomin) { pomin = false; return true; } if (!okno) return false; krok = false; schowaj(); return true; };        // gest „wstecz”: true = to było okienko
  document.addEventListener("input", (e) => { if (e.target.id === "mszukaj") { szukaj(); $("mlista").scrollTop = 0; } });
  document.addEventListener("keydown", (e) => { if (okno && e.key === "Escape") zamknij(); else if (e.target.id === "mszukaj" && e.key === "Enter") e.target.blur(); });
  document.addEventListener("touchmove", (e) => { if (okno && e.target.closest("#mlista")) $("mszukaj").blur(); }, { passive: true });         // klawiatura nie zasłania listy, którą przewija
  document.addEventListener("click", (e) => { if (e.target.id === "okno") zamknij(); });

  /* ── dotknięcia ── */
  const el = (sel, v) => [...document.querySelectorAll(sel)].find((e) => e.dataset.v === v || e.dataset.k === v || e.dataset.t === v);
  const wGore = () => { const n = document.querySelector("#tresc .zch"); return n ? n.offsetHeight + 6 : 8; };
  function pokazWykres(v) {                                                                               // cały wykres nad dolnym menu
    const x = el(".kx", v), f = el(".kfb", v); if (!x || !f) return;
    const brak = x.getBoundingClientRect().bottom - (innerHeight - $("dol").offsetHeight - 10), zapas = f.getBoundingClientRect().top - wGore();
    if (brak > 0) scrollBy({ top: Math.min(brak, zapas), behavior: "smooth" });
  }
  function akcja(a, v = "") {
    if (!okno && /^m_(test|grupa|metryka)$/.test(a)) return;                                              // drugie dotknięcie w okienku, które już się zamknęło
    const i = v.indexOf("|"), kod = v.slice(0, i), id = v.slice(i + 1);
    if (a === "m_kafel") {
      const y = () => { const e = el(".kfb", v); return e ? e.getBoundingClientRect().top : 0; }, bylo = y();
      S.kaf[kod] = S.kaf[kod] === id ? "" : id; rysuj(); scrollBy(0, y() - bylo); pokazWykres(v);          // wykres zamknięty wyżej nie odsuwa kafelka spod palca
    } else if (a === "m_usun") { S.wm[kod] = (S.wm[kod] || []).filter((x) => x !== id); zapam("metryki", S.wm); if (S.kaf[kod] === id) S.kaf[kod] = ""; rysuj(); }
    else if (a === "m_okno") otworz(v);
    else if (a === "m_zamknij") zamknij();
    else if (a === "m_test") { okno.kod = v; lista(); $("mlista").scrollTop = 0; }
    else if (a === "m_grupa") { const s = $("mlista").querySelector(`section[data-g="${v}"]`); $("mszukaj").blur(); $("mlista").scrollTop += s.getBoundingClientRect().top - $("mlista").getBoundingClientRect().top; }
    else if (a === "m_metryka") {
      const { k, kod: t } = okno, w = zLaptopa(t).m.find((x) => klucz(x) === v), st = stale(k, t).find((m) => m.et === w[0] && m.j === w[2]);
      if (!st && !(S.wm[t] || []).includes(v)) { S.wm[t] = [...(S.wm[t] || []), v]; zapam("metryki", S.wm); }
      S.kaf[t] = st ? st.id : v; zamknij(); rysuj(); const p = el(".kfb", t + "|" + S.kaf[t]);              // metryka, która już ma kafelek, tylko się otwiera
      if (p) scrollBy(0, p.getBoundingClientRect().top - wGore() - 4);
    } else if (a === "m_skok") {
      if (zwiniety(S.d.testy.testy.find((x) => x.test === v))) { S.tZw[v] = false; rysuj(); } const e = el(".ts", v);
      scrollBy({ top: e.getBoundingClientRect().top - wGore(), behavior: "smooth" });
    }
  }
  function zwin(k) { S.tZw[k.test] = !zwiniety(k); zapam("zwiniete", S.tZw); rysuj(); }
  const test = (v) => zwin(S.d.testy.testy.find((x) => x.test === v));
  const asymetria = (v) => { S.aOtw[v] = !asOtw(S.d.testy.testy.find((x) => x.test === v)); rysuj(); };

  return { html, podpisy, akcja, test, asymetria, wez, wstecz, zapomnij };
};

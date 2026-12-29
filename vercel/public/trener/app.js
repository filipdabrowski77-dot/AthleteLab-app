/* Apka trenera na telefonie (Filip 2026-12-29): główny ekran = powiadomienia i lista do zrobienia, pod nimi kafelki
   podopiecznych i Performance testing; kafelek osoby od razu otwiera jej plan z wykonaniem, „Zmień” poprawia plan (zmien.js).
   Dane: /api/trener (vercel/trener/trener_api.py). Plan rysuje ten sam widok co na laptopie (plan.txt = views/app_shell),
   wykresy testów ten sam kod co na stronie podopiecznego (testy.js). */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const liczba = (v, dec) => (v == null ? "—" : Number(v).toFixed(dec).replace(".", ","));
  const dm = (iso) => (iso ? iso.slice(8, 10) + "." + iso.slice(5, 7) : "");
  const ROK = String(new Date().getFullYear());
  const data = (iso) => dm(iso) + (iso && iso.slice(0, 4) !== ROK ? "." + iso.slice(0, 4) : "");
  const odm = (n, a, b, c) => (n === 1 ? a : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? b : c);

  /* S.d, S.kropka, S.opis czyta testy.js; reszta to stan ekranu */
  const S = { d: { testy: null }, kropka: {}, opis: "", start: null, testy: null, plany: {}, lista: "osoby", otw: "", wsz: {}, tOtw: {}, aOtw: {}, w: null, offline: false };
  const T = window.APH_TESTY(S, esc, liczba, dm);
  const API = "/api/trener", PAM = "aph.trener.";

  /* ── pamięć telefonu: ostatnie dane od razu na ekranie, świeże dochodzą w tle ── */
  const pam = (k) => { try { return JSON.parse(localStorage.getItem(PAM + k)); } catch (e) { return null; } };
  const zapam = (k, v) => { try { localStorage.setItem(PAM + k, JSON.stringify(v)); } catch (e) { /* bez pamięci */ } };
  const usunPam = (k) => { try { localStorage.removeItem(PAM + k); } catch (e) { /* bez pamięci */ } };
  // po wygaśnięciu hasła niezapisane zmiany planu i zgoda na powiadomienia czekają na ponowne wejście; „Wyloguj” czyści wszystko
  const zapomnij = (wszystko) => { try { Object.keys(localStorage).filter((k) => k.startsWith(PAM) && (wszystko || !(k.startsWith(PAM + "szkic.") || k === PAM + "push"))).forEach((k) => localStorage.removeItem(k)); } catch (e) { /* bez pamięci */ } };
  const ILE_PLANOW = 15;
  function schowajPlan(p) {
    S.plany[p.id] = p;
    const l = [p.id, ...(pam("plany") || []).filter((x) => x !== p.id)];
    l.slice(ILE_PLANOW).forEach((x) => { try { localStorage.removeItem(PAM + "plan." + x); } catch (e) { /* nic */ } });
    zapam("plany", l.slice(0, ILE_PLANOW)); zapam("plan." + p.id, p);
  }
  const mamPlan = (id) => S.plany[id] || (S.plany[id] = pam("plan." + id));
  // plan w telefonie jest aktualny, gdy ma ten sam odcisk co na liście z serwera
  const aktualny = (id) => { const p = mamPlan(id), l = S.start.osoby.flatMap((o) => o.plany).find((x) => x.id === id); return !!p && !!l && p.h === l.h; };

  async function pobierz(q, wyslij) {
    const r = await fetch(API + q, Object.assign({ credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout ? AbortSignal.timeout(35000) : undefined },
      wyslij && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(wyslij) }));
    const j = await r.json().catch(() => null);
    if (r.ok && j) return j;                                               // urwana w połowie odpowiedź to brak połączenia, nie puste dane
    throw Object.assign(new Error((j && j.blad) || "Serwer nie odpowiada"), { kod: r.ok ? 0 : r.status, dane: j || {} });
  }

  /* ── wejście ── */
  function doHasla(wyloguj) {
    zapomnij(wyloguj === true); S.wiesc = null;
    Object.assign(S, { start: null, testy: null, plany: {}, w: null, otw: "" });
    try { history.replaceState({ w: null }, ""); } catch (e) { /* bez historii */ }      // po ponownym wejściu „wstecz” prowadzi na Start
    pokaz("wejscie");
  }
  $("formularz").addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = e.target.querySelector("button"), h = $("haslo");
    b.disabled = true; $("zle").textContent = "";
    try {
      await pobierz("", { haslo: h.value });
      h.value = ""; h.blur();
      pokaz(""); napis("Wczytuję…");
      await odswiez(true);
      if (Pw) Pw.doczeka();
    } catch (x) { $("zle").textContent = x.kod ? x.message : "Brak połączenia"; }
    b.disabled = false;
  });

  /* ── dane ── */
  let trwa = null, tPobrano = 0;
  function odswiez(wejscie) {
    trwa = trwa || (async () => {
      try {
        const d = await pobierz("");
        S.start = d; S.offline = false; tPobrano = Date.now();
        zapam("start", d);
        if (!S.testy || S.testy.kiedy !== d.testy_kiedy) { S.testy = await pobierz("?testy=1"); zapam("testy", S.testy); }
        if (S.w && S.w.tab === "zmien") { banerek(); Zm.otworz(); } else rysuj();      // ekranu, na którym właśnie pisze, nie rysuję od nowa
        if (S.w && S.w.tab === "plan" && S.w.plan && !aktualny(S.w.plan)) await wezPlan(S.w.plan, true);
        setTimeout(naZapas, 600);
        if (Pw) Pw.pilnuj();
      } catch (x) {
        if (x.kod === 401) { doHasla(); if (wejscie) throw x; return; }
        S.offline = true; if (S.w && S.w.tab === "zmien") banerek(); else if (S.start) rysuj(); else napis("Brak połączenia. Spróbuję ponownie za chwilę.");
      } finally { trwa = null; }
    })();
    return trwa;
  }
  // plany, po które najpewniej sięgnie: z powiadomień i trwające; po jednym, gdy nic innego nie leci
  async function naZapas() {
    const d = S.start; if (!d || S.offline || document.hidden) return;
    const ids = [...new Set([...d.powiadomienia.map((n) => n.plan_id), ...d.osoby.filter((o) => o.teraz).map((o) => o.plan)])].filter((id) => id && !aktualny(id));
    for (const id of ids.slice(0, 15)) { if (document.hidden || S.offline) return; await wezPlan(id, true); }
  }
  async function wezPlan(id, cicho) {
    try {
      const p = await pobierz("?plan=" + encodeURIComponent(id));
      schowajPlan(p);
      if (S.w && S.w.tab === "plan" && S.w.plan === id) dajPlan();
    } catch (x) {
      if (x.kod === 401) return doHasla();
      if (!cicho && S.w && S.w.plan === id && !mamPlan(id)) { $("tresc").innerHTML = `<div class="pusto">${esc(x.kod ? x.message : "Brak połączenia")}</div>`; }
    }
  }
  const wrocil = () => { if (!document.hidden && S.start && Date.now() - tPobrano > 20000) odswiez(); };
  document.addEventListener("visibilitychange", wrocil);
  addEventListener("pageshow", wrocil); addEventListener("online", () => { tPobrano = 0; wrocil(); });
  setInterval(() => { if (!document.hidden && S.start && Date.now() - tPobrano > 120000) odswiez(); }, 15000);

  /* ── ekrany ── */
  function pokaz(id) {
    for (const x of ["wejscie", "dom", "osoba"]) $(x).hidden = x !== id;
    $("dol").hidden = id !== "osoba"; $("app").classList.toggle("zdolem", id === "osoba");
    banerek();
  }
  function banerek() {
    const b = $("baner"); b.hidden = !(S.offline && S.start) || !$("wejscie").hidden;
    if (!b.hidden) b.textContent = "Brak połączenia" + (S.start.kiedy ? ` · dane z ${S.start.kiedy}` : "");
  }
  const napis = (t) => { pokaz("dom"); $("dom").innerHTML = `<div class="pusto">${esc(t)}</div>`; };
  function rysuj() { if (!S.start) return; if (S.w) rysujOsobe(); else rysujDom(); }

  /* nowe = jeszcze nieotwarte na tym telefonie i nie starsze niż tydzień; te same reguły co dzwonek na laptopie */
  const klucz = (n) => [n.plan_id, n.sid, n.wk, Math.max(1, n.raz || 0), n.powtarza ? "p" : ""].join("|");
  const WIDZ = "widziane";
  const widziane = () => pam(WIDZ) || [];
  const obejrzane = (k) => { const l = widziane(); if (!l.includes(k)) zapam(WIDZ, [k, ...l].slice(0, 300)); };
  const swieze = (n) => { const [d, m] = String(n.doszlo || n.date || "").split(".").map(Number), t = new Date(), x = new Date(t.getFullYear(), m - 1, d);
    if (x - t > 864e5) x.setFullYear(x.getFullYear() - 1); return t - x < 8 * 864e5; };
  const nowa = (n, widz) => !widz.includes(klucz(n)) && swieze(n);
  const powt = (raz) => (raz > 1 ? ` (powtórka${raz > 2 ? " " + (raz - 1) : ""})` : "");

  // znaczki jak na laptopie: ile ćwiczeń nie zrobił i ile zostawił uwag
  const IKS = `<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7.5" fill="currentColor"/><path stroke="var(--tlo-zn,var(--blok))" stroke-width="2" stroke-linecap="round" d="M5.4 5.4l5.2 5.2M10.6 5.4l-5.2 5.2"/></svg>`;
  const DYM = `<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M3 1.2h10a2.3 2.3 0 0 1 2.3 2.3v6a2.3 2.3 0 0 1-2.3 2.3H7.8l-3.6 3.2v-3.2H3A2.3 2.3 0 0 1 .7 9.5v-6A2.3 2.3 0 0 1 3 1.2z"/><path stroke="var(--tlo-zn,var(--blok))" stroke-width="1.5" stroke-linecap="round" d="M4.3 5.1h7.4M4.3 8h4.9"/></svg>`;
  const zn = (n, kl, ik, op) => (n ? `<span class="zn ${kl}" aria-label="${op}: ${n}">${ik}${n}</span>` : "");
  const wiecej = (k, lista, ile) => (lista.length > ile && !S.wsz[k] ? `<button type="button" class="wiecej" data-act="wsz" data-v="${k}">Więcej · ${lista.length - ile}</button>` : "");
  const ciecie = (k, lista, ile) => (S.wsz[k] ? lista : lista.slice(0, ile));

  function listaPow(widz) {
    const l = [...S.start.powiadomienia].sort((a, b) => nowa(b, widz) - nowa(a, widz));
    if (!l.length) return `<div class="lista"><div class="pusto">Nic nowego</div>${Pw ? Pw.wiersz(true) : ""}</div>`;
    return `<div class="lista">` + ciecie("pow", l, 5).map((n) => `<button type="button" class="w${nowa(n, widz) ? " nowe" : ""}" data-act="pow" data-v="${esc(klucz(n))}">
      <span class="t"><b>${esc(n.athlete)}</b><span class="co">${n.powtarza ? `powtarza Week ${esc(n.week)}${n.raz > 2 ? powt(n.raz) : ""}${n.powod ? " · " + esc(n.powod) : ""}`
        : `${esc(n.trening)} · Week ${esc(n.week)}${powt(n.raz)}`}${zn(n.nie, "nie", IKS, "Niewykonane ćwiczenia")}${zn(n.uwagi, "uwg", DYM, "Uwagi")}</span></span>
      <span class="kiedy">${esc(n.date)}</span></button>`).join("") + wiecej("pow", l, 5) + (Pw ? Pw.wiersz(true) : "") + `</div>`;
  }

  const DNI = ["niedz.", "pon.", "wt.", "śr.", "czw.", "pt.", "sob."];
  function listaZad() {
    const z = S.start.zadania, zad = z.filter((x) => x.typ !== "konczy");
    const konce = z.filter((x) => x.typ === "konczy").sort((a, b) => (a.dni < 0) - (b.dni < 0) || (a.dni < 0 ? b.dni - a.dni : a.dni - b.dni));
    const koniec = (k) => (k.dni < 0 ? "plan skończył się " + k.termin : k.dni === 0 ? "plan kończy się dziś" : `plan kończy się za ${k.dni} ${odm(k.dni, "dzień", "dni", "dni")}`);
    const termin = (x) => (x.dni == null ? ["", ""] : x.dni < 0 ? [x.termin, "zle"] : x.dni === 0 ? ["dziś", "dzis"] : x.dni === 1 ? ["jutro", ""]
      : [(x.dni <= 7 && x.iso ? DNI[new Date(x.iso + "T12:00").getDay()] + " " : "") + x.termin, ""]);
    const wiersz = (tytul, co, [t, kl], osoba, plan) => `<${osoba ? "button type=\"button\"" : "div"} class="w"${osoba ? ` data-act="osoba" data-v="${esc(osoba)}"${plan ? ` data-plan="${esc(plan)}"` : ""}` : ""}>
      <span class="t"><b>${esc(tytul)}</b>${co ? `<span class="co">${esc(co)}</span>` : ""}</span>${t ? `<span class="kiedy ${kl}">${esc(t)}</span>` : ""}</${osoba ? "button" : "div"}>`;
    const w = zad.map((x) => { const tytul = x.typ === "dash" ? x.kto || x.tekst : x.osoba || x.kto || x.tekst;
      const co = x.typ === "rozpisz" ? "Do rozpisania" + (x.tekst && x.tekst !== tytul ? " · " + x.tekst : "") : x.co || "";
      return wiersz(tytul, [co, x.koniec ? koniec(x.koniec) : ""].filter(Boolean).join(" · "), termin(x), x.osoba); });
    const k = konce.map((x) => wiersz(x.osoba, x.tekst, [x.dni < 0 ? `${-x.dni} ${odm(-x.dni, "dzień", "dni", "dni")} temu` : x.dni === 0 ? "dziś" : `za ${x.dni} ${odm(x.dni, "dzień", "dni", "dni")}`,
      x.dni < 0 ? "" : x.dni <= 2 ? "zle" : "dzis"], x.osoba, x.plan_id));
    return `<div class="lista">${w.length ? ciecie("zad", w, 6).join("") + wiecej("zad", w, 6) : `<div class="pusto">Nic nie czeka</div>`}${k.length ? `<div class="lh">Kończą się plany</div>${k.join("")}` : ""}</div>`;
  }

  // imię mniejsze, nazwisko duże; ksywka z cudzysłowu do imienia
  const imieNazwisko = (n) => { const c = n.trim().split(/\s+/); return c.length < 2 ? ["", n] : [c.slice(0, -1).join(" "), c[c.length - 1]]; };
  const kafel = (n, dol, kl, akt) => { const [i, z] = imieNazwisko(n);
    return `<button type="button" class="os${kl}" ${akt}>${i ? `<span class="im">${esc(i)}</span>` : ""}<span class="nz"${z.length > 11 ? ` style="font-size:${(19.5 * 10.6 / z.length).toFixed(1)}px"` : ""}>${esc(z)}</span>${dol}</button>`; };

  function rysujDom() {
    const d = S.start, widz = widziane(), nowe = d.powiadomienia.filter((n) => nowa(n, widz)), zad = d.zadania.filter((z) => z.typ !== "konczy"), pilne = zad.filter((z) => z.dni != null && z.dni <= 0).length;
    const dzien = new Date().toLocaleDateString("pl-PL", { weekday: "long", day: "numeric", month: "long" });
    const gora = (k, tytul, ile, obok, kl = "") => `<button type="button" class="kaf${S.otw === k ? " on" : ""}" data-act="otw" data-v="${k}" aria-expanded="${S.otw === k}"><span class="et">${tytul}</span><span class="ile${kl}">${ile}${obok}</span></button>`;
    const osoby = d.osoby.map((o) => kafel(o.n, Zm && o.plany.some((p) => Zm.ileSzkicu(p.id)) ? `<span class="td szkic">niezapisane zmiany</span>` : o.teraz ? `<span class="td">Week ${esc(o.teraz.w)}<span class="dn">${o.teraz.dni.slice(0, 5).map((x) => `<b class="${x.s}">${esc(x.l)}</b>`).join("")}</span></span>` : "",
      (o.teraz ? "" : " bez") + (nowe.some((n) => n.athlete === o.n) ? " nowa" : ""), `data-act="osoba" data-v="${esc(o.n)}"`));
    const testy = d.testy.map((t) => kafel(t.n, `<span class="td">${esc(data(t.d))}</span>`, "", `data-act="testy_osoby" data-v="${esc(t.vald)}"`));
    $("dom").innerHTML = `<div class="gora"><h1 class="hej">Hej${d.imie ? ", " + esc(d.imie) : ""}</h1><span>${esc(dzien)}</span></div>
      <div class="dwa">${gora("pow", "Powiadomienia", nowe.length || d.powiadomienia.length, nowe.length ? `<em>${odm(nowe.length, "nowe", "nowe", "nowych")}</em>` : "", nowe.length ? " nowe" : "")}${
        gora("zad", "Do zrobienia", zad.length, pilne ? `<em class="pilne">${pilne} na dziś</em>` : "")}</div>
      ${S.otw === "pow" ? listaPow(widz) : S.otw === "zad" ? listaZad() : ""}${Pw ? Pw.wiersz(false) : ""}
      <div class="prz" role="group" aria-label="Lista">${[["osoby", "Podopieczni"], ["testy", "Performance testing"]].map(([k, t]) => `<button type="button" class="${S.lista === k ? "on" : ""}" data-act="lista" data-v="${k}" aria-pressed="${S.lista === k}">${t}</button>`).join("")}</div>
      <div class="siatka">${(S.lista === "osoby" ? osoby : testy).join("") || `<div class="pusto">Brak wyników</div>`}</div>
      <div class="stopka"><span>${d.kiedy ? "Dane z " + esc(d.kiedy) : ""}</span><button type="button" data-act="wyloguj">Wyloguj</button></div>`;
    pokaz("dom");
  }

  /* ── osoba: plan z wykonaniem, testy, lista planów ── */
  const osobaPo = (n) => S.start.osoby.find((o) => o.n === n);
  function rysujOsobe() {
    const w = S.w, o = osobaPo(w.n) || { plany: [], testy: w.vald || "" };
    $("kto").textContent = w.n;
    $("dol").innerHTML = [["start", "Start", true], ["plan", "Plan", o.plany.length], ["testy", "Testy", o.testy], ["plany", "Plany", o.plany.length > 1]].filter((x) => x[2])
      .map(([k, t]) => `<button type="button" class="${w.tab === k ? "on" : ""}" data-act="tab" data-v="${k}" aria-pressed="${w.tab === k}">${t}</button>`).join("");
    if (ramka) ramka.hidden = true;
    $("ksub").textContent = ""; $("tresc").inert = false;
    const zm = $("zmien"), ile = Zm && w.tab === "plan" && w.plan ? Zm.ileSzkicu(w.plan) : 0;
    zm.hidden = !Zm || w.tab !== "plan" || !w.plan; zm.classList.toggle("ma", ile > 0); zm.textContent = ile ? `Zmień · ${ile}` : "Zmień";
    const wi = $("wiesc"); wi.hidden = !(S.wiesc && w.tab === "plan" && S.wiesc.plan === w.plan);
    if (!wi.hidden) { S.wiesc.widac = true; wi.innerHTML = `<span>${esc(S.wiesc.t)}</span>${S.wiesc.cofnij ? `<button type="button" data-act="cofnij_zmiane" data-v="${esc(S.wiesc.cofnij)}">Cofnij</button>` : ""}`; }
    if (w.tab === "zmien") { pokaz("osoba"); return Zm ? Zm.rysuj() : idz({ n: w.n, vald: w.vald, tab: "plan", plan: w.plan }, true); }
    if (w.tab === "testy") rysujTesty(o.testy);
    else if (w.tab === "plany") rysujPlany(o);
    else if (!w.plan) $("tresc").innerHTML = `<div class="pusto">Brak planów</div>`;
    else { $("tresc").innerHTML = `<div class="pusto">Wczytuję plan…</div>`; dajPlan(); }
    pokaz("osoba");
  }
  function rysujPlany(o) {
    $("tresc").innerHTML = o.plany.map((p) => `<button type="button" class="pl" data-act="plan" data-v="${esc(p.id)}"><span class="t"><b>${esc(p.n)}</b><span class="co">${
      esc(p.k)}${p.z ? ` · zrobione ${p.z} z ${p.w}` : ""}</span></span>${p.s ? `<span class="p ${p.s}">${p.s === "teraz" ? "Teraz" : "Następny"}</span>` : ""}</button>`).join("");
  }

  /* plan w ramce: ten sam widok co na laptopie, strona udaje mu Streamlita */
  let ramka = null, gotowa = false, dane = "", wRamce = "";
  // jedno okno na wszystkie plany, odcięte od reszty strony (bez dostępu do logowania); treść z pamięci telefonu, więc rusza też bez zasięgu
  async function zrobRamke() {
    if (ramka) return;
    const r = await fetch("/trener/plan.txt").catch(() => null), html = r && r.ok ? await r.text() : "";
    if (ramka || !html) return;
    // świeżo wgrana apka: strona z pamięci jest starsza od widoku planu, więc raz się przeładowuję
    const skrypt = (/<!--skrypt (\S+)-->/.exec(html) || [])[1];
    if (!document.querySelector("meta[http-equiv]").content.includes(skrypt) && !sessionStorage.getItem(PAM + "od_nowa")) { sessionStorage.setItem(PAM + "od_nowa", "1"); return location.reload(); }
    ramka = document.createElement("iframe");
    ramka.id = "ramka"; ramka.title = "Plan i wykonanie"; ramka.hidden = true;
    ramka.setAttribute("sandbox", "allow-scripts"); ramka.setAttribute("scrolling", "no");
    ramka.srcdoc = html;
    $("osoba").append(ramka);
  }
  function dajPlan() {
    const w = S.w, p = mamPlan(w.plan);
    if (!p) return;
    if (w.wroc && wRamce === w.plan) w.wyslany = true;                     // powrót z „Testy”: zostaje wybrany wcześniej trening
    if (!gotowa) return zrobRamke();
    $("tresc").innerHTML = "";
    const { h, ...plan } = p, teraz = JSON.stringify(plan), args = { screen: "plan", data: { plan, user: { name: "", initials: "" } }, tryb: "ciemny", po_kolei: false };
    const nowe = !w.wyslany;
    ramka.hidden = false;
    if (!nowe && teraz === dane) return;                                   // te same dane: nie rysuję od nowa pod palcem
    if (nowe) {
      const cw = w.cw || ostatni(p);
      S.wyb = { plan: p.id, sid: cw.sid, wk: cw.wk };
      if (cw.sid) obejrzane(klucz({ plan_id: p.id, sid: cw.sid, wk: cw.wk, raz: cw.raz }));      // otwarty trening przestaje być nowy
      args.exview = { cw }; ramka.style.visibility = "hidden";                                    // plan poprzedniej osoby nie mignie
    }
    dane = teraz; wRamce = w.plan; w.wyslany = true;
    ramka.contentWindow.postMessage({ type: "streamlit:render", args }, "*");
  }
  // na wejściu ostatni zrobiony (albo zaczęty) trening; bez wpisów bieżący tydzień z całą rozpiską
  function ostatni(p) {
    let o = null;
    p.dni.forEach((d) => d.kol.forEach((k) => { if (k.iso && (!o || k.iso > o.iso || (k.iso === o.iso && k.wk > o.wk))) o = { iso: k.iso, sid: d.sid, wk: k.wk, raz: k.raz }; }));
    return o ? { plan: p.id, sid: o.sid, wk: o.wk, raz: o.raz, wtw: false } : { plan: p.id };
  }
  addEventListener("message", (e) => {
    if (!ramka || e.source !== ramka.contentWindow) return;
    const m = e.data || {};
    if (m.type === "streamlit:componentReady") { gotowa = true; if (S.w && S.w.tab === "plan" && S.w.plan) dajPlan(); }
    else if (m.type === "aph:obejrzany") obejrzane(String(m.k).slice(0, 80));
    else if (m.type === "aph:wybrane" && S.w) S.wyb = { plan: S.w.plan, sid: String(m.sid || ""), wk: +m.wk || 0 };
    else if (m.type === "streamlit:setFrameHeight" && !ramka.hidden) { ramka.style.height = Math.max(0, +m.height || 0) + "px"; ramka.style.visibility = ""; }
  });
  zrobRamke();

  /* „Zmień”: otwiera się na treningu, na który patrzy, a gdy jest już zrobiony, na najbliższym niezrobionym tygodniu tego dnia */
  const Zm = window.APH_ZMIEN && window.APH_ZMIEN(S, { $, esc, odm, pam, zapam, usunPam, pobierz, idz, poZapisie, doHasla, wiesc: (pid, t) => { S.wiesc = { plan: pid, t }; if (S.w && S.w.tab === "plan" && S.w.plan === pid) rysujOsobe(); } });
  const Pw = window.APH_POWIADOM && window.APH_POWIADOM(S, { pam, zapam, pobierz, odswiez, otworz: otworzPow, doHasla, rysuj: () => { if (S.start && !S.w) rysujDom(); } });
  function zmienPlan() {
    const w = S.w, p = mamPlan(w.plan), wyb = S.wyb && S.wyb.plan === w.plan ? S.wyb : {}, d = p && (p.dni.find((x) => x.sid === wyb.sid) || p.dni[0]);
    const zrobiony = (x) => { const k = d && d.kol.filter((y) => y.wk === x).pop(); return !!k && k.status === "zapisany"; };
    let wk = wyb.wk || (p && p.tydz) || 1;
    for (let x = wk; p && x <= p.weeks; x += 1) if (!zrobiony(x)) { wk = x; break; }
    idz({ n: w.n, vald: w.vald, tab: "zmien", plan: w.plan, z: Zm.gdzieSzkic(w.plan) || { sid: d ? d.sid : "", wk } });
    Zm.otworz();                                                         // otwierany drugi raz: plan mógł się od tamtej pory zmienić
  }
  let poWstecz = null;
  function poZapisie(p, co, gdzie, ostatnia) {
    schowajPlan(p); tPobrano = 0;
    const w = S.w, plan = () => {
      poWstecz = null;
      S.w = { n: w.n, vald: w.vald, tab: "plan", plan: p.id, cw: gdzie.sid ? { plan: p.id, sid: gdzie.sid, wk: gdzie.wk, wtw: false } : w.cw };
      try { history.replaceState({ w: S.w }, ""); } catch (e) { /* bez historii */ }
      S.wiesc = { plan: p.id, t: co === "zapisane" ? "Zapisane. Podopieczny zobaczy zmianę, gdy otworzy link albo do niego wróci." : "Cofnięte, plan jest jak przed zmianą.", cofnij: co === "zapisane" && ostatnia ? ostatnia.id : "" };
      rysuj(); scrollTo(0, 0); odswiez();
    };
    if (!w || w.plan !== p.id) return odswiez();
    if (w.tab !== "zmien") return plan();
    poWstecz = plan; history.go(w.z.cw !== undefined ? -2 : -1);           // z powrotem na planie, a „wstecz” stamtąd prowadzi na Start
    setTimeout(() => poWstecz && poWstecz(), 500);
  }

  /* testy: jeden wiersz na test z głównym wynikiem i zmianą; po dotknięciu wykresy, też reszty wybranych metryk, i zwinięte asymetrie */
  function rysujTesty(vald) {
    const t = S.testy && S.testy.osoby[vald];
    if (!t) { $("tresc").innerHTML = `<div class="pusto">${S.testy ? "Brak testów" : "Wczytuję testy…"}</div>`; return; }
    S.d.testy = t;
    $("ksub").textContent = "Ostatni dzień testowy: " + dm(t.ostatni) + "." + t.ostatni.slice(0, 4);
    $("tresc").innerHTML = t.testy.map((k) => { const otw = !!S.tOtw[k.test];
      return `<div class="ts"><button type="button" class="th" data-act="test" data-v="${esc(k.test)}" aria-expanded="${otw}"><span class="n"><b>${esc(k.test)}</b><span>${esc(data(k.ostatni))}</span></span><span class="wy">${T.metryki(k).map(glowny).join("")}</span><i class="st">${otw ? "▾" : "▸"}</i></button>${
        otw ? `<div class="tr">${[...T.metryki(k), ...(k.wiecej || [])].map((m) => T.htmlMetryka(m, k.test)).join("")}${asymetrie(k)}</div>` : ""}</div>`; }).join("");
  }
  const jedn = (m) => (m.j ? `<small>${esc(m.j)}</small>` : "");
  function glowny(m) {
    const ost = (l) => l && l[l.length - 1];
    if (m.typ !== "lp") { const p = ost(m.pkt); return `<span class="v">${liczba(p.v, m.dec)}${jedn(m)}</span>${T.zmiana(p.zm, m.kier) || `<span class="zm"></span>`}${p.dop ? `<span class="dop">${esc(p.dop)}</span>` : ""}`; }
    const d = [ost(m.L), ost(m.P)].filter(Boolean).map((p) => p.d).sort().pop(), w = (l) => (l || []).find((p) => p.d === d), L = w(m.L), P = w(m.P);
    const r = L && P ? Math.abs(P.v - L.v) / Math.max(P.v, L.v) * 100 : null;
    return `<span class="v">${L ? `<i>${liczba(L.v, m.dec)}</i>` : "<i>—</i>"}${P ? `<i>${liczba(P.v, m.dec)}</i>` : "<i>—</i>"}${jedn(m)}</span><span class="zm${!r ? "" : P.v > L.v ? " p" : " l"}">${r == null ? "" : liczba(r, 0) + " %"}</span>`;
  }
  function asymetrie(k) {
    if (!k.asym.length) return "";
    const kl = S.d.testy.ostatni + "|" + k.test, otw = !!S.aOtw[k.test], dni = [...new Set(k.asym.flatMap((a) => a.v.map((x) => x.d)))].sort().slice(-4), wiele = new Set(k.asym.map((a) => a.test)).size > 1;
    const kom = (a, d) => { const x = a.v.find((y) => y.d === d); if (!x) return "<td>–</td>";
      const b = Math.abs(x.v); return `<td class="${x.v < 0 ? "l" : x.v > 0 ? "p" : ""}${b > a.prog ? " duza" : ""}">${liczba(b, 1)}</td>`; };
    return `<button type="button" class="asb" data-act="asym" data-v="${esc(k.test)}" aria-expanded="${otw}">Asymetrie<i>${otw ? "▾" : "▸"}</i></button>` + (!otw ? "" : `<table class="as" data-k="${esc(kl)}" style="--naz:${[0, 74, 60, 50, 42][dni.length]}%"><tr><th>%</th>${dni.map((d) => `<th>${esc(dm(d))}</th>`).join("")}</tr>${
      k.asym.map((a) => `<tr><td>${esc(wiele ? a.test + ": " + a.nazwa : a.nazwa)}</td>${dni.map((d) => kom(a, d)).join("")}</tr>`).join("")}</table>`);
  }

  /* ── nawigacja: każde wejście w osobę i w starszy plan to krok, z którego wraca gest „wstecz” ── */
  let przewDom = 0;
  function idz(w, zamien) {
    if (!S.w) przewDom = scrollY;
    if (!zamien && S.wiesc && S.wiesc.widac) S.wiesc = null;
    S.w = w;
    try { history[zamien ? "replaceState" : "pushState"]({ w: w && { n: w.n, vald: w.vald, tab: w.tab, plan: w.plan, cw: w.cw, z: w.z } }, ""); } catch (e) { /* bez historii */ }
    rysuj(); scrollTo(0, w ? 0 : przewDom);
    if (w && w.tab === "plan" && w.plan && !aktualny(w.plan)) wezPlan(w.plan);
  }
  addEventListener("popstate", (e) => { if (poWstecz) return poWstecz(); S.w = (e.state && e.state.w) || null; if (!S.start) return; rysuj(); scrollTo(0, S.w ? 0 : przewDom); if (S.w && S.w.tab === "plan" && S.w.plan && !aktualny(S.w.plan)) wezPlan(S.w.plan); });

  function otworzOsobe(n, plan, cw) {
    const o = osobaPo(n); if (!o && !plan) return;
    const id = plan || o.plan;
    if (id) idz({ n, tab: "plan", plan: id, cw });
    else idz({ n, tab: o.testy ? "testy" : "plan", plan: "" });
  }
  // trening z listy albo z dotkniętego powiadomienia
  function otworzPow(k) {
    const n = S.start.powiadomienia.find((x) => klucz(x) === k); if (!n) return false;
    obejrzane(k); otworzOsobe(n.athlete, n.plan_id, n.sid ? { plan: n.plan_id, sid: n.sid, wk: n.wk, raz: n.raz || 0, wtw: false } : undefined);
    return true;
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]"); if (!b) return;
    const a = b.dataset.act, v = b.dataset.v;
    if (a.startsWith("z_")) return Zm.akcja(a, v);
    if (a.startsWith("p_")) return Pw.akcja(a);
    if (a === "zmien") zmienPlan();
    else if (a === "cofnij_zmiane") { b.disabled = true; Zm.cofnij(S.w.plan, v); }
    else if (a === "otw") { S.otw = S.otw === v ? "" : v; rysujDom(); }
    else if (a === "lista") { S.lista = v; rysujDom(); }
    else if (a === "wsz") { S.wsz[v] = true; rysujDom(); }
    else if (a === "pow") otworzPow(v);
    else if (a === "osoba") otworzOsobe(v, b.dataset.plan);
    else if (a === "testy_osoby") { const o = S.start.osoby.find((x) => x.testy === v); idz({ n: o ? o.n : v, vald: v, tab: "testy", plan: o ? o.plan : "" }); }
    else if (a === "tab") { const w = S.w, o = osobaPo(w.n) || {};
      if (v === "start") doStartu();
      else if (v !== w.tab) idz({ n: w.n, vald: w.vald, tab: v, plan: w.plan || o.plan, wroc: true }, true);
      else if (v === "plan" && o.plan && w.plan !== o.plan) idz({ n: w.n, vald: w.vald, tab: v, plan: o.plan }, true); }      // „Plan” ze starszego planu: na bieżący
    else if (a === "plan") idz({ n: S.w.n, vald: S.w.vald, tab: "plan", plan: v });
    else if (a === "wstecz") { if (history.state && history.state.w) history.back(); else idz(null, true); }
    else if (a === "test") { S.tOtw[v] = !S.tOtw[v]; rysujOsobe(); }
    else if (a === "asym") { S.aOtw[v] = !S.aOtw[v]; rysujOsobe(); }
    else if (a === "kropka") { const [t, d] = v.split("|"); S.kropka[t] = d; rysujOsobe(); }
    else if (a === "opis") { S.opis = S.opis === v ? "" : v; rysujOsobe(); }
    else if (a === "wyloguj" && confirm("Wylogować ten telefon?")) { pobierz("", { wyloguj: true, e: Pw ? Pw.adres() : "" }).catch(() => {}); if (Pw) Pw.wyloguj(); doHasla(true); }
  });
  function doStartu() { S.w = null; try { history.pushState({ w: null }, ""); } catch (e) { /* bez historii */ } rysuj(); scrollTo(0, przewDom); }

  /* ── start ── */
  const cz = document.createElement("link");           // czcionka w tle: bez zasięgu strona i tak rusza od razu
  cz.rel = "stylesheet"; cz.href = "https://fonts.googleapis.com/css2?family=Archivo:wght@400;500;600;700;800&family=Barlow+Condensed:wght@500;600;700&display=swap";
  document.head.append(cz);
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/trener/sw.js", { scope: "/trener/" }).catch(() => {});
  S.start = pam("start"); S.testy = pam("testy");
  if (!(S.start && S.start.osoby && S.start.powiadomienia)) S.start = null;
  if (!(S.testy && S.testy.osoby)) S.testy = null;
  if (S.start) { S.w = (history.state && history.state.w) || null; rysuj(); odswiez(); }
  else pokaz("wejscie");
  if (Pw) Pw.start();
})();

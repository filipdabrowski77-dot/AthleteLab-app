/* Praca bez laptopa (Filip 2026-12-31: „czy jestem w stanie zrobić wszystko z poziomu telefonu, gdyby na przykład laptop mi padł”):
   zakładka „Plany” z linkiem podopiecznego, nowy plan (kolejny blok, kopia, pusty albo wklejona rozpiska), nazwa, daty i dni planu,
   nowa osoba i „Do zrobienia”. Zapisuje dopiero przycisk; serwer: vald/plany_tel.py, a nazwę, daty i dni vald/zmiany_tel.py. */
(() => {
  "use strict";
  window.APH_PLANY = (S, { $, esc, odm, dm, pam, zapam, usunPam, pobierz, idz, rysuj, nowyStart, poUkladzie, naPlany, otworzOsobe, doHasla, Zm }) => {
    /* f = formularze „Nowy plan” {osoba: …}, u = nazwa, daty i dni otwartego planu, os i zad = otwarte pola na ekranie głównym */
    const P = { f: {}, u: null, os: null, zad: null, linki: {}, wiesc: null, odh: null, leci: "", skop: "" };
    const blad = (x) => (x.kod && x.kod < 500 ? x.message : (x.kod ? "Baza nie odpowiada." : "Brak internetu.") + " Dotknij jeszcze raz za chwilę.");
    const dzis = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
    const plus = (iso, dni) => new Date(Date.parse(iso + "T12:00Z") + dni * 864e5).toISOString().slice(0, 10);
    const zakres = (start, tyg) => (start ? `${dm(start)} – ${dm(plus(start, 7 * tyg - 1))}` : "");
    const naEkranie = (tab) => !!S.w && S.w.tab === tab;

    /* prośba do serwera: ekran, z którego poszła, zostaje z wpisanymi wartościami, dopóki nie ma odpowiedzi */
    async function rob(co, pola, gdzie) {
      if (P.leci) return null;
      P.leci = co; gdzie.blad = ""; rysuj();
      try { const j = await pobierz("", { rob: co, ...pola }); if (j.start) nowyStart(j.start); return j; }
      catch (x) { if (x.kod === 401) doHasla(); else gdzie.blad = blad(x); return null; }
      finally { P.leci = ""; rysuj(); }
    }
    function kopiuj(tekst, co) {
      const gotowe = () => { P.skop = co; rysuj(); setTimeout(() => { if (P.skop === co) { P.skop = ""; if (!zajety()) rysuj(); } }, 4000); };
      (navigator.clipboard ? navigator.clipboard.writeText(tekst) : Promise.reject()).then(gotowe, () => { prompt("Zaznacz i skopiuj:", tekst); });
    }

    /* ── klocki ekranu ── */
    const info = (t, zle, b = "") => (t ? `<div class="zinfo${zle ? " zle" : ""}" role="status"><span>${t}</span>${b}</div>` : "");
    const pole = (et, srodek) => `<label class="fp"><span>${et}</span>${srodek}</label>`;
    const krok = (et, k, v, min, max) => `<div class="fp"><span>${et}</span><div class="krok"><button type="button" data-act="l_krok" data-v="${k}|-1" aria-label="${et}: mniej"${v <= min ? " disabled" : ""}>−</button><b>${v}</b><button type="button" data-act="l_krok" data-v="${k}|1" aria-label="${et}: więcej"${v >= max ? " disabled" : ""}>+</button></div></div>`;
    const pasek = (dol) => { $("dol").innerHTML = dol; $("dol").hidden = !dol; $("app").classList.toggle("zdolem", !!dol); };
    const wstaw = (tresc, dol) => { $("tresc").innerHTML = tresc; $("tresc").inert = !!P.leci; pasek(dol); };
    const zapiszB = (a, t, nie) => `<button type="button" class="zap" data-act="${a}"${P.leci || nie ? " disabled" : ""}>${P.leci ? "Chwila…" : t}</button>`;

    /* ── zakładka „Plany”: link podopiecznego, nowy plan, wszystkie plany ── */
    async function wezLink(pid) {
      P.linki[pid] = null;
      try { P.linki[pid] = (await pobierz("?link=" + encodeURIComponent(pid))).link; }
      catch (x) { if (x.kod === 401) return doHasla(); P.linki[pid] = false; setTimeout(() => { delete P.linki[pid]; }, 5000); }      // bez zasięgu: następne otwarcie pyta znowu
      if (naEkranie("plany")) rysuj();
    }
    function plany(o) {
      const w = P.wiesc && P.wiesc.n === o.n ? P.wiesc : null, l = o.plan ? P.linki[o.plan] : "";
      if (o.plan && l === undefined) wezLink(o.plan);
      const link = !o.plan ? "" : `<div class="lk"><h2>Link podopiecznego</h2><div>${l === false ? "<span>Brak internetu</span>" : l === null || l === undefined ? "<span>Wczytuję…</span>"
        : !l ? `<button type="button" data-act="l_link" data-v="${esc(o.plan)}"${P.leci ? " disabled" : ""}>Utwórz link</button>`
          : `${navigator.share ? `<button type="button" data-act="l_wyslij" data-v="${esc(o.plan)}">Wyślij</button>` : ""}<button type="button" data-act="l_kopiuj" data-v="${esc(o.plan)}">${P.skop === "link" ? "Skopiowany" : "Kopiuj"}</button><a href="${esc(l)}" target="_blank" rel="noopener">Otwórz</a>`}</div></div>`;
      return (w ? info(esc(w.blad || w.t), w.blad, w.plan ? `<button type="button" data-act="l_przywroc" data-v="${esc(w.plan)}">Cofnij</button>` : "") : "") + link
        + `<button type="button" class="nowyp" data-act="l_nowy">+ Nowy plan</button>`
        + o.plany.map((p) => `<button type="button" class="pl" data-act="${p.pusty ? "l_rozpisz" : "plan"}" data-v="${esc(p.id)}"><span class="t"><b>${esc(p.n)}</b><span class="co">${
          esc(p.k)}${p.pusty ? " · bez ćwiczeń" : p.z ? ` · zrobione\u00a0${p.z}\u00a0z\u00a0${p.w}` : ""}</span></span>${p.pusty ? `<span class="p potem">Rozpisz</span>` : p.s ? `<span class="p ${p.s}">${p.s === "teraz" ? "Teraz" : "Następny"}</span>` : ""}</button>`).join("");
    }

    /* ── „Nowy plan” ── */
    /* wklejona rozpiska z odpowiedziami zostaje w telefonie, dopóki nie powstanie z niej plan: bez zasięgu zapis się odwleka, a iPhone
       potrafi zamknąć apkę, gdy przejdzie się do Claude (Filip 2026-12-31). Ten sam numer prośby = drugi raz ten sam plan nie powstanie */
    const schowajF = (f) => (f.tekst.trim() ? zapam("rozpiska." + S.w.n, { tekst: f.tekst, wybory: f.wybory, idw: f.idw }) : usunPam("rozpiska." + S.w.n));
    const gotowaF = (n) => { delete P.f[n]; usunPam("rozpiska." + n); };
    const forma = () => P.f[S.w.n] = P.f[S.w.n] || { id: Zm.losowe(), idw: Zm.losowe(), d: null, skad: "", z: "", nazwa: "", swoja: false, start: "", tyg: 4, dni: 2, tekst: "", instr: "", wybory: {}, wynik: null, blad: "", leci: false, ...pam("rozpiska." + S.w.n) };
    const lista = (f) => (f.skad === "blok" ? f.d.bloki : f.skad === "kopia" ? f.d.kopie : []);
    function wybierz(f, skad, z) {
      f.skad = skad; f.blad = "";
      const l = lista(f), x = l.find((y) => y.id === z) || (skad === "blok" ? l[0] : null);
      f.z = x ? x.id : ""; f.start = f.start || f.d.start;
      if (!f.swoja) f.nazwa = (x && x.nazwa) || f.d.nazwa;                   // nazwy wpisanej ręcznie już nie podmieniam
      if (x) f.tyg = x.tyg;
    }
    async function wezForme(f, n) {
      if (f.leci) return;
      f.leci = true; f.blad = "";
      try { f.d = await pobierz("?nowy=" + encodeURIComponent(n)); wybierz(f, f.d.bloki.length ? "blok" : "pusty"); }
      catch (x) { if (x.kod === 401) return doHasla(); f.blad = x.kod ? x.message : "Brak internetu. Plan założysz, gdy wróci zasięg."; }
      finally { f.leci = false; }
      if (naEkranie("nowy") && S.w.n === n) rysuj();
    }
    async function wezInstrukcje(f, n) {
      if (f.instr) return;
      try { f.instr = (await pobierz("?instrukcja=" + encodeURIComponent(n))).tekst; } catch (x) { if (x.kod === 401) return doHasla(); f.blad = blad(x); }
      if (naEkranie("nowy") && S.w.n === n && !pisze()) rysuj();
    }
    /* link pokazuje najnowszy plan, który trwa, a gdy żaden nie trwa, najbliższy przyszły (_plan_zawodnika w vald/ui_training.py) */
    function widzi(f) {
      const { trwa, potem } = f.d, od = f.start;
      if (f.skad === "pusty") return "Podopieczny zobaczy go, gdy będą w nim ćwiczenia.";
      if (od > dzis()) return trwa || (potem && potem <= od) ? `Podopieczny zobaczy go od ${dm(od)}.` : "Podopieczny zobaczy go od razu.";
      return trwa > od ? "Podopieczny dalej będzie widział obecny plan." : trwa ? "Podopieczny od razu zobaczy go zamiast obecnego." : "Podopieczny zobaczy go od razu.";
    }
    const opcja = (f, x) => `<option value="${esc(x.id)}"${x.id === f.z ? " selected" : ""}>${esc(x.n)}${x.k ? ` · ${esc(x.k)}` : ""}</option>`;
    function zCzego(f) {
      if (f.skad === "blok") return pole("Na podstawie", `<select data-pole="z">${f.d.bloki.map((x) => opcja(f, x)).join("")}</select>`);
      if (f.skad !== "kopia") return "";
      const osoby = [...new Set(f.d.kopie.map((x) => x.kto))].sort((a, b) => a.localeCompare(b, "pl"));
      return pole("Kopia planu", `<select data-pole="z"><option value="">Wybierz plan</option>${osoby.map((o) => `<optgroup label="${esc(o)}">${f.d.kopie.filter((x) => x.kto === o).map((x) => opcja(f, x)).join("")}</optgroup>`).join("")}</select>`);
    }
    function rysujNowy() {
      const n = S.w.n, f = forma();
      $("ksub").textContent = "Nowy plan";
      if (!f.d) { if (!f.blad) wezForme(f, n); return wstaw(f.blad ? info(esc(f.blad), true, `<button type="button" data-act="l_znowu">Jeszcze raz</button>`) : `<div class="pusto">Wczytuję…</div>`, ""); }
      const zrodla = [["blok", "Kolejny blok"], ["kopia", "Kopia"], ["pusty", "Pusty"], ["wklej", "Wklej"]].filter(([k]) => k !== "blok" || f.d.bloki.length).filter(([k]) => k !== "kopia" || f.d.kopie.length);
      const gora = info(esc(f.blad), true) + `<div class="prz zrodla" role="group" aria-label="Z czego">${zrodla.map(([k, t]) => `<button type="button" class="${f.skad === k ? "on" : ""}" data-act="l_skad" data-v="${k}" aria-pressed="${f.skad === k}">${t}</button>`).join("")}</div>`;
      if (f.skad === "wklej") return f.wynik ? podglad(f, gora) : wstaw(gora
        + `<button type="button" class="fb" data-act="l_instr"${f.instr ? "" : " disabled"}>${P.skop === "instr" ? "Skopiowana" : "Kopiuj instrukcję dla Claude"}</button>
        <p class="fn">Wklej ją w apce Claude, podyktuj plan i wklej tu odpowiedź.</p>${pole("Rozpiska", `<textarea data-pole="tekst" rows="10" autocapitalize="off" autocorrect="off" spellcheck="false">${esc(f.tekst)}</textarea>`)}`, zapiszB("l_sprawdz", "Sprawdź"));
      wstaw(gora + zCzego(f) + pole("Nazwa", `<input type="text" data-pole="nazwa" maxlength="80" autocomplete="off" autocorrect="off" enterkeyhint="done" value="${esc(f.nazwa)}">`)
        + `<div class="fdw">${pole("Start", `<input type="date" data-pole="start" value="${esc(f.start)}">`)}${krok("Tygodnie", "tyg", f.tyg, 1, 52)}</div>${f.skad === "pusty" ? krok("Treningi w tygodniu", "dni", f.dni, 1, 7) : ""}
        <p class="fn" id="fnota">${nota(f)}</p>`, zapiszB("l_utworz", "Utwórz plan"));
    }
    const nota = (f) => (!f.start ? "" : `${zakres(f.start, f.tyg)}. ${f.skad === "blok" ? "Dawki z ostatniego tygodnia stają się Week\u00a01. " : f.skad === "kopia" ? "Cała rozpiska, bez wyników. " : ""}${widzi(f)}`);
    async function utworz() {
      const n = S.w.n, w = S.w, f = forma(), wys = JSON.stringify([f.skad, f.z, f.nazwa, f.start, f.tyg, f.dni]);
      if (f.skad === "kopia" && !f.z) { f.blad = "Wybierz plan do skopiowania"; return rysuj(); }
      const byla = f.wys; f.wys = wys;
      const j = await rob("plan", { id: f.id, kto: n, skad: f.skad, z: f.z, nazwa: f.nazwa, start: f.start, tyg: f.tyg, dni: f.dni }, f);
      if (!j) return;
      gotowaF(n);
      // poprzednia próba jednak doszła, a od niej coś zmienił w formularzu: plan jest jeden, z tamtymi ustawieniami
      if (j.byl && byla && byla !== wys) P.wiesc = { n, t: "Ten plan powstał już przy poprzedniej próbie. Sprawdź jego nazwę i daty." };
      if (S.w !== w) return;                                                 // zdążył wyjść: plan czeka na liście
      naPlany(n, 1, () => { if (!P.wiesc) rozpisz(j.plan); });
    }
    const rozpisz = (pid) => idz({ n: S.w.n, vald: S.w.vald, tab: "zmien", plan: pid, z: Zm.gdzieSzkic(pid) || { sid: "", wk: 1 } });

    /* ── wklejona rozpiska: najpierw widać, co z niej wyjdzie ── */
    function podglad(f, gora) {
      const j = f.wynik, zostalo = j.pytania.filter((q) => f.wybory[q.t.toLowerCase()] === undefined).length, wybrana = (t) => { const v = f.wybory[t.toLowerCase()]; return v === undefined ? "" : v || t; };
      const bez = [...new Set(j.dni.flatMap((d) => d.cw).map((c) => (c.zle ? wybrana(c.n) : c.n)))].filter((n) => n && Zm.bezFilmu(n));
      wstaw(gora + j.uwagi.map((u) => info(esc(u))).join("") + (j.dawki.length ? info("Sprawdź te dawki:<br>" + j.dawki.map((d) => esc(d.replace(/^linia \d+: /, ""))).join("<br>"), true) : "")
        + j.pytania.map((q) => { const v = f.wybory[q.t.toLowerCase()]; return `<div class="fq"><h2>„${esc(q.t)}” to:</h2>${[...q.k.map((k) => [k, k]), ["", "Nowe ćwiczenie, spoza Bazy"]].map(([k, t]) =>
          `<button type="button" class="${v === k ? "on" : ""}" data-act="l_wybor" data-t="${esc(q.t)}" data-v="${esc(k)}" aria-pressed="${v === k}">${esc(t)}</button>`).join("")}</div>`; }).join("")
        + `<div class="fh"><b>${esc(j.nazwa)}</b><span>${esc(j.k)} · ${j.tyg} tyg.</span></div>`
        + j.dni.map((d) => `<div class="zs"><h2>${esc(d.n)}</h2>${d.cw.map((c) => `<div class="zw${c.zle && !wybrana(c.n) ? " inne" : ""}"><i>${esc(c.nr)}</i><span class="t"><b>${esc(c.zle ? wybrana(c.n) || c.n + "?" : c.n)}</b><small>${esc(c.d.join(" | "))}</small>${c.uw ? `<small>${esc(c.uw)}</small>` : ""}</span></div>`).join("")}</div>`).join("")
        + (bez.length ? `<div class="zs bf"><h2>Bez filmu</h2>${bez.map((n) => `<div><b>${esc(n)}</b>${Zm.film(n)}</div>`).join("")}</div>` : ""),
      `<button type="button" class="odrz" data-act="l_popraw">Popraw</button>${zapiszB("l_wklej", zostalo ? `${zostalo} ${odm(zostalo, "pytanie", "pytania", "pytań")}` : j.jest ? "Zapisz w planie" : "Utwórz plan", zostalo > 0)}`);
    }
    async function wklejone(zapisz) {
      const n = S.w.n, w = S.w, f = forma();
      if (!f.tekst.trim()) { f.blad = "Najpierw wklej rozpiskę"; return rysuj(); }
      const j = await rob("wklejone", { id: f.idw, kto: n, tekst: f.tekst, wybory: f.wybory, zapisz }, f);
      if (!j) return;
      if (j.pytania) { f.wynik = j; if (naEkranie("nowy")) { rysuj(); scrollTo(0, 0); } return; }
      gotowaF(n);
      if (S.w !== w) return;
      naPlany(n, 1, () => idz({ n, tab: "plan", plan: j.plan }));
    }

    /* ── nazwa, daty i dni planu ── */
    const obrazU = (u) => JSON.stringify([u.nazwa.trim(), u.start, u.tyg, u.dni.map((d) => [d.sid || "", d.n.trim()])]);
    const zmienionyU = () => !!P.u && obrazU(P.u) !== obrazU(P.u.b);
    const nowyU = (pid, b) => { P.u = { pid, b, h: b.h, nazwa: b.nazwa, start: b.start, tyg: b.tyg, dni: b.dni.map((d) => ({ ...d })), id: Zm.losowe(), blad: "" }; };
    function rysujUklad() {
      const w = S.w, b = Zm.uklad(w.plan);
      if (!b) return idz({ n: w.n, vald: w.vald, tab: "zmien", plan: w.plan, z: { sid: "", wk: 1 } }, true);       // po przeładowaniu apki: plan wczyta ekran „Zmień”
      if (!P.u || P.u.pid !== w.plan || (P.u.h !== b.h && !P.leci && !zmienionyU())) nowyU(w.plan, b);
      const u = P.u, wyniki = u.dni.some((d) => d.w) || b.dni.some((d) => d.w);
      $("ksub").textContent = b.nazwa;
      wstaw(info(esc(u.blad), true) + pole("Nazwa", `<input type="text" data-pole="u_nazwa" maxlength="80" autocomplete="off" autocorrect="off" enterkeyhint="done" value="${esc(u.nazwa)}">`)
        + `<div class="fdw">${pole("Start", `<input type="date" data-pole="u_start" value="${esc(u.start)}">`)}${krok("Tygodnie", "u_tyg", u.tyg, b.min, 52)}</div><p class="fn" id="fnota">${zakres(u.start, u.tyg)}</p>
        <div class="fp"><span>Treningi</span>${u.dni.map((d, i) => `<div class="fd"><input type="text" data-pole="u_dzien" data-nr="${i}" maxlength="40" autocomplete="off" autocorrect="off" enterkeyhint="done" aria-label="Nazwa treningu" placeholder="${d.sid ? "" : "Nowy trening"}" value="${esc(d.n)}"><em>${
          d.w ? "są wyniki" : d.ile ? `${d.ile} ${odm(d.ile, "ćwiczenie", "ćwiczenia", "ćwiczeń")}` : "pusty"}</em>${d.w || u.dni.length < 2 ? "" : `<button type="button" data-act="l_usdz" data-v="${i}" aria-label="Usuń ${esc(d.n || "trening")}">×</button>`}</div>`).join("")}</div>
        <button type="button" class="fb" data-act="l_dodz"${u.dni.length > 13 ? " disabled" : ""}>+ Trening</button>${wyniki ? "" : `<button type="button" class="fb us" data-act="l_usun">Usuń plan</button>`}`, dolU());
    }
    const dolU = () => (zmienionyU() || P.leci ? `<button type="button" class="odrz" data-act="l_odrzucu">Odrzuć</button>${zapiszB("l_zapiszu", "Zapisz")}` : "");
    async function zapiszUklad() {
      const u = P.u, w = S.w;
      if (P.leci) return;
      P.leci = "uklad"; u.blad = ""; rysuj();
      try {
        const j = await pobierz("", { plan: u.pid, id: u.id, uklad: { h: u.h, nazwa: u.nazwa, start: u.start, tyg: u.tyg, dni: u.dni.map((d) => (d.sid ? { sid: d.sid, n: d.n } : { n: d.n })) } });
        P.leci = ""; P.u = null; Zm.przyjmij(u.pid, j.edycja); poUkladzie(j.plan, S.w === w, j.edycja);
      } catch (x) {
        P.leci = "";
        if (x.kod === 401) return doHasla();
        if (x.dane && x.dane.edycja) { Zm.przyjmij(u.pid, x.dane.edycja); if (x.dane.edycja.uklad.h !== u.h) nowyU(u.pid, x.dane.edycja.uklad); }
        if (P.u) P.u.blad = blad(x);
        rysuj();
      }
    }
    async function usunPlan() {
      const u = P.u, n = S.w.n, w = S.w;
      if (P.leci || !confirm(`Usunąć plan „${u.b.nazwa}”?`)) return;
      const j = await rob("usun", { plan: u.pid }, u);
      if (!j) return;
      P.u = null; P.wiesc = { n, t: `Usunięty: ${u.b.nazwa}`, plan: u.pid };
      if (S.w === w) naPlany(n, 2);
    }

    /* ── ekran główny: nowa osoba i „Do zrobienia” ── */
    const kafelOsoby = () => `<button type="button" class="os bez dod" data-act="l_osoba" aria-expanded="${!!P.os}"><span class="nz">+ Osoba</span></button>`;
    const formaOsoby = () => (!P.os ? "" : `<div class="fo">${info(esc(P.os.blad), true)}<div><input type="text" data-pole="osoba" maxlength="60" autocomplete="off" autocorrect="off" autocapitalize="words" spellcheck="false" enterkeyhint="done" placeholder="Imię i nazwisko" value="${esc(P.os.t)}"><button type="button" class="ok" data-act="l_dodajos"${P.leci ? " disabled" : ""}>Dodaj</button><button type="button" class="nie" data-act="l_osoba" aria-label="Zamknij">×</button></div></div>`);
    async function dodajOsobe() {
      const o = P.os; if (!o.t.trim()) return $("dom").querySelector("[data-pole=osoba]").focus();
      const j = await rob("osoba", { nazwa: o.t }, o);
      if (!j) return;
      P.os = null;
      if (S.w) return;
      const jest = S.start.osoby.find((x) => x.n === j.osoba);               // dodana przed chwilą, tylko odpowiedź nie dotarła: dalej tak samo jak nowa
      if (jest && (jest.plany.length || jest.testy)) otworzOsobe(j.osoba); else { idz({ n: j.osoba, tab: "plany", plan: "" }); idz({ n: j.osoba, tab: "nowy", plan: "" }); }
    }
    /* odhaczyć da się to, co dodane w tej apce; pozycje z Personal Dashboard zostają do odhaczenia tam */
    const ptaszek = (x, tytul) => (x.typ === "rozpisz" && x.id ? `<button type="button" class="odh" data-act="l_zrob" data-v="${esc(x.id)}" data-t="${esc(tytul)}" aria-label="Zrobione: ${esc(tytul)}"${P.leci ? " disabled" : ""}></button>` : "");
    const nadLista = () => (!P.odh ? "" : `<div class="pwl"><span>${P.odh.blad ? esc(P.odh.blad) : `Zrobione: ${esc(P.odh.t)}`}</span>${P.odh.blad ? "" : `<button type="button" data-act="l_niezrob"${P.leci ? " disabled" : ""}>Cofnij</button>`}</div>`);
    const podLista = () => (!P.zad ? `<button type="button" class="wiecej" data-act="l_zad">+ Dodaj</button>` : `<div class="fo wl">${info(esc(P.zad.blad), true)}
      <input type="text" data-pole="zad_kto" list="osoby" maxlength="60" autocomplete="off" autocorrect="off" autocapitalize="words" enterkeyhint="next" placeholder="Kto" value="${esc(P.zad.kto)}"><datalist id="osoby">${S.start.osoby.map((o) => `<option value="${esc(o.n)}">`).join("")}</datalist>
      <input type="text" data-pole="zad_co" maxlength="120" autocomplete="off" enterkeyhint="done" placeholder="Co, np. plan 3.0" value="${esc(P.zad.co)}">
      <div><input type="date" required aria-required="false" data-pole="zad_kiedy" aria-label="Na kiedy" value="${esc(P.zad.kiedy)}"><button type="button" class="ok" data-act="l_dodajzad"${P.leci ? " disabled" : ""}>Dodaj</button><button type="button" class="nie" data-act="l_zad" aria-label="Zamknij">×</button></div></div>`);
    async function dodajZadanie() {
      const z = P.zad; if (!(z.kto + z.co).trim()) return $("dom").querySelector("[data-pole=zad_kto]").focus();
      if (await rob("zadanie", { id: z.id, kto: z.kto, co: z.co, kiedy: z.kiedy }, z)) { P.zad = null; rysuj(); }
    }
    async function zrobione(id, t, tak) {
      const o = P.odh = { id, t, blad: "" };
      const j = await rob("zadanie", { zrobione: id, tak }, o);
      if (j && !tak) P.odh = null;
      rysuj();
    }

    /* ── dotknięcia ── */
    const dotknij = (sel) => { const p = document.querySelector(sel); if (p) p.focus(); };
    function akcja(a, v, b) {
      if (P.leci) return;
      const f = naEkranie("nowy") ? forma() : null, u = P.u;
      if (a === "l_wyslij") navigator.share({ url: P.linki[v] }).catch(() => {});       // link jest już pobrany: iPhone otwiera „Udostępnij” tylko prosto z dotknięcia
      else if (a === "l_kopiuj") kopiuj(P.linki[v], "link");
      else if (a === "l_link") { P.wiesc = { n: S.w.n, t: "" }; rob("link", { plan: v }, P.wiesc).then((j) => { if (j) { P.wiesc = null; P.linki[v] = j.link; rysuj(); } }); }
      else if (a === "l_przywroc") rob("przywroc", { plan: v }, P.wiesc).then((j) => { if (j) { P.wiesc = null; rysuj(); } });
      else if (a === "l_nowy") { P.wiesc = null; idz({ n: S.w.n, vald: S.w.vald, tab: "nowy", plan: S.w.plan }); }
      else if (a === "l_rozpisz") rozpisz(v);
      else if (a === "l_znowu") { f.blad = ""; rysuj(); }
      else if (a === "l_skad") { wybierz(f, v); if (v === "wklej") wezInstrukcje(f, S.w.n); rysuj(); }
      else if (a === "l_krok") { const [k, o] = v.split("|"); if (k === "u_tyg") zmienU({ tyg: u.tyg + +o }); else f[k] += +o; rysuj(); }
      else if (a === "l_utworz") utworz();
      else if (a === "l_instr") kopiuj(f.instr, "instr");
      else if (a === "l_sprawdz") wklejone(false);
      else if (a === "l_wklej") wklejone(true);
      else if (a === "l_popraw") { f.wynik = null; f.blad = ""; rysuj(); scrollTo(0, 0); }
      else if (a === "l_wybor") { f.wybory[b.dataset.t.toLowerCase()] = v; schowajF(f); rysuj(); }
      else if (a === "l_uklad") idz({ n: S.w.n, vald: S.w.vald, tab: "uklad", plan: S.w.plan });
      else if (a === "l_dodz") { zmienU({ dni: [...u.dni, { sid: "", n: "", ile: 0, w: false }] }); rysuj(); }
      else if (a === "l_usdz") { zmienU({ dni: u.dni.filter((_, i) => i !== +v) }); rysuj(); }
      else if (a === "l_odrzucu") { nowyU(u.pid, u.b); rysuj(); }
      else if (a === "l_zapiszu") zapiszUklad();
      else if (a === "l_usun") usunPlan();
      else if (a === "l_osoba") { P.os = P.os ? null : { t: "", blad: "" }; rysuj(); dotknij("[data-pole=osoba]"); }
      else if (a === "l_dodajos") dodajOsobe();
      else if (a === "l_zad") { P.zad = P.zad ? null : { kto: "", co: "", kiedy: "", blad: "", id: Zm.losowe() }; rysuj(); dotknij("[data-pole=zad_kto]"); }
      else if (a === "l_dodajzad") dodajZadanie();
      else if (a === "l_zrob") zrobione(v, b.dataset.t, true);
      else if (a === "l_niezrob") zrobione(P.odh.id, P.odh.t, false);
    }
    const zmienU = (x) => { Object.assign(P.u, x, { id: Zm.losowe(), blad: "" }); };       // po każdej zmianie nowy numer zapisu; ponowienie idzie ze starym
    document.addEventListener("input", (e) => {
      const t = e.target, k = t.dataset && t.dataset.pole; if (!k || P.leci) return;
      if (k === "osoba") P.os.t = t.value;
      else if (k.startsWith("zad_")) Object.assign(P.zad, { [k.slice(4)]: t.value, id: Zm.losowe() });
      else if (k === "u_dzien") { P.u.dni[+t.dataset.nr].n = t.value; zmienU({}); }
      else if (k.startsWith("u_")) zmienU({ [k.slice(2)]: t.value });
      else { const f = forma(); if (k === "z") { wybierz(f, f.skad, t.value); rysuj(); } else f[k] = t.value; if (k === "nazwa") f.swoja = !!t.value.trim(); if (k === "tekst") { f.wybory = {}; f.idw = Zm.losowe(); schowajF(f); } }
      const p = $("fnota");
      if (p && k === "start") p.innerHTML = nota(forma()); else if (p && k === "u_start") p.textContent = zakres(P.u.start, P.u.tyg);
      if (k.startsWith("u_")) pasek(dolU());                                 // pole zostaje pod palcem, zmienia się tylko dół ekranu
    });
    document.addEventListener("keydown", (e) => { const k = e.key === "Enter" && e.target.dataset && e.target.dataset.pole; if (!k || k === "tekst") return;
      e.preventDefault(); if (k === "osoba") akcja("l_dodajos"); else if (k === "zad_kto") dotknij("[data-pole=zad_co]"); else e.target.blur(); });

    const pisze = () => { const a = document.activeElement; return !!(a && a.dataset && a.dataset.pole); };
    // otwarty formularz: apka nie przeładowuje się i nie rysuje go od nowa pod palcem
    const zajety = () => !!(P.leci || (P.os && P.os.t.trim()) || (P.zad && (P.zad.kto + P.zad.co).trim())) || naEkranie("nowy") || naEkranie("uklad");
    const trzyma = () => pisze() || naEkranie("uklad") || (naEkranie("nowy") && !!forma().d);
    return { plany, rysuj: () => (naEkranie("nowy") ? rysujNowy() : rysujUklad()), kafelOsoby, formaOsoby, ptaszek, nadLista, podLista, akcja, zajety, trzyma, otwarta: () => { P.odh = null; },
      zapomnij: () => Object.assign(P, { f: {}, u: null, os: null, zad: null, linki: {}, wiesc: null, odh: null, skop: "" }) };
  };
})();

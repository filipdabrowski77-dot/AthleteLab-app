/* Ekran „Zmień” (Filip 2026-12-29: „np 3 week chcę zedytować i to będzie w apce”, „żeby nie wywaliło podczas korzystania
   z apki przez podopiecznego”): dzień i tydzień, lista ćwiczeń, a po dotknięciu ćwiczenia dawki tydzień po tygodniu jak w edytorze.
   Zmiany leżą w telefonie i idą jednym zapisem po „Zapisz”, więc podopieczny nie widzi planu w połowie przeróbek. Zmienia się tylko
   wskazany tydzień; dalsze dopiero po zaznaczeniu. Serwer (vald/zmiany_tel.py) nanosi to na świeży plan i pilnuje wpisów.
   Bez zasięgu (Filip 2026-12-31: „A co, jak na przykład nie ma WiFi”) plan otwiera się z pamięci telefonu, a „Zapisz” czeka i idzie samo. */
(() => {
  "use strict";
  window.APH_ZMIEN = (S, { $, esc, odm, pam, zapam, usunPam, pobierz, idz, poZapisie, doHasla, wiesc }) => {
    /* e = plan z serwera; zm = zmienione ćwiczenia {"dzień|numer": {n, tyg: {tydzień: {d, n, u}}, uw}}; nowe = dopisane;
       wys = zapisy, które poszły, a odpowiedź nie dotarła: nie wiadomo, czy są już w planie; czeka = numer zapisu po „Zapisz” */
    const Z = { pid: "", e: null, zm: {}, nowe: [], wys: [], id: "", czeka: "", dalej: null, szuka: false, leci: false, pobiera: false, info: "", zle: false, otw: {}, cof: {} };
    let nazwy = pam("nazwy") || { l: [] };
    const KRESKA = /^[-–—]$/, ta = (a, b) => (a || "").trim().toLowerCase() === (b || "").trim().toLowerCase();
    // „3x8 rpe 8” i „3 x 8 @ rpe 8” to ta sama dawka
    const goly = (t) => (t || "").toLowerCase().replace(/×/g, "x").replace(/[\s@]/g, "").replace(/,(?=\d+x\d)/g, "+"), rowne = (a, b) => goly(a) === goly(b);
    const gladko = (t) => String(t || "").toLowerCase().replace(/ł/g, "l").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    const losowe = () => [...crypto.getRandomValues(new Uint8Array(12))].map((x) => x.toString(16).padStart(2, "0")).join("");

    /* ── szkic w pamięci telefonu ── */
    const schowaj = () => (ile() ? zapam("szkic." + Z.pid, { zm: Z.zm, nowe: Z.nowe, id: Z.id, wys: Z.wys, czeka: Z.czeka, e: Z.e }) : usunPam("szkic." + Z.pid));     // z planem: otwiera się też bez zasięgu
    const zapiszSzkic = () => { Z.id = losowe(); schowaj(); };                      // po każdej zmianie nowy numer zapisu; ponowienie idzie ze starym
    const wczytaj = (pid) => { const s = pam("szkic." + pid) || {};
      Object.assign(Z, { pid, e: s.e || pam("edycja." + pid), zm: s.zm || {}, nowe: s.nowe || [], wys: s.wys || [], id: s.id || losowe(), czeka: s.czeka || "", dalej: null, info: "", zle: false }); };
    const ile = () => Object.keys(Z.zm).length + Z.nowe.filter(gotowe).length;
    const gotowe = (x) => !!x.nowe.trim() && Object.keys(x.tyg).length > 0;
    const POLA = { uw: "uw", nr: "sl", tp: "tp" };                                 // uwaga, numer i tempo: jedno na wszystkie tygodnie; po prawej nazwa w planie z serwera
    const pelna = (z) => Object.keys(z.tyg).length > 0 || Object.keys(POLA).some((p) => z[p] !== undefined);
    const szkic = (pid) => (Z.pid === pid && Z.e ? Z : pam("szkic." + pid)) || { zm: {}, nowe: [] };
    const czeka = (pid) => { const s = szkic(pid); return !!s.czeka && s.czeka === s.id; };      // „Zapisz” dotknięte, a od tamtej pory nic nie zmienił
    const ileSzkicu = (pid) => { const s = szkic(pid); return Object.keys(s.zm).length + s.nowe.filter(gotowe).length; };
    /* dzień i tydzień pierwszej niezapisanej zmiany: tam wraca „Zmień · 3” */
    const gdzieSzkic = (pid) => { const s = szkic(pid), [k, x] = Object.entries(s.zm)[0] || ["", s.nowe.find(gotowe)]; return x && { sid: k ? k.slice(0, k.lastIndexOf("|")) : x.sid, wk: +Object.keys(x.tyg)[0] || 1 }; };

    const dzien = () => Z.e.dni.find((d) => d.sid === S.w.z.sid) || Z.e.dni[0];
    const T = () => Z.e.tyg.length;
    const wk = () => Math.min(Math.max(1, S.w.z.wk || 1), T());
    const nazwaT = (w) => "Week " + Z.e.tyg[w - 1];
    const stoi = (d, w) => d.stop.includes(w);                                     // zrobiony trening: nie do ruszenia
    const klucz = (d, c) => d.sid + "|" + c.i;
    const szukaj = (d, n, i, sek) => d && d.cw.filter((y) => ta(y.n, n) && (!sek || y.sek === sek)).sort((a, b) => Math.abs(a.i - i) - Math.abs(b.i - i))[0];
    /* ćwiczenie, na którym stoi ekran: po zmianie na laptopie pod tym numerem może być inne, więc pilnuję nazwy */
    function to() {
      const z = S.w.z, d = Z.e.dni.find((x) => x.sid === z.sid);
      if (z.cw === undefined || !d) return null;
      if (String(z.cw)[0] === "n") return Z.nowe.find((x) => x.id === z.cw && x.sid === z.sid) || null;
      const c = d.cw[z.cw] && ta(d.cw[z.cw].n, z.cn) ? d.cw[z.cw] : szukaj(d, z.cn, z.cw);
      if (c) z.cw = c.i;
      return c || null;
    }
    /* co będzie po zapisie: ćwiczenie i dawka w tygodniu w */
    const kom = (d, c, w) => { const z = (Z.zm[klucz(d, c)] || { tyg: {} }).tyg[w]; return z ? { d: z.d, n: z.n || c.n, zm: true } : { d: c.d[w - 1], n: c.n, zm: false }; };

    function ustaw(d, c, w, k) {                                                    // k = {d, n, u}; to samo co w planie = bez zmiany
      if (c.nowe !== undefined) { if (k && k.d && !KRESKA.test(k.d)) c.tyg[w] = { d: k.d }; else delete c.tyg[w]; return; }
      const kl = klucz(d, c), z = Z.zm[kl] || { n: c.n, tyg: {} }, inne = !!k && !!k.n && !ta(k.n, c.n) && !KRESKA.test(k.d);
      if (!k || (!inne && rowne(k.d, c.d[w - 1]))) delete z.tyg[w];
      else z.tyg[w] = inne ? { d: k.d, n: k.n, u: k.u || "" } : { d: k.d };
      if (pelna(z)) Z.zm[kl] = z; else delete Z.zm[kl];
    }
    function ustawPole(d, c, p, v) {                                                // to samo co w planie = bez zmiany
      const kl = klucz(d, c), z = Z.zm[kl] || { n: c.n, tyg: {} };
      if (v.trim() === c[POLA[p]].trim()) delete z[p]; else z[p] = v;
      if (pelna(z)) Z.zm[kl] = z; else delete Z.zm[kl];
    }

    /* ── wejście i świeży plan ── */
    async function otworz() {
      const pid = S.w.plan;
      if (Z.pobiera === pid || Z.leci) return;
      if (Z.pid !== pid) wczytaj(pid);
      wezNazwy();
      Z.pobiera = pid;
      try {
        const e = await pobierz("?zmien=" + encodeURIComponent(pid));
        if (Z.pid !== pid || Z.leci) return;
        if (czeka(pid)) return void doslij();                                      // jest zasięg: idzie zapis, który na niego czekał
        // to samo albo właśnie pisze: nie rysuję pod palcem (zapisu i tak pilnuje serwer)
        if (Z.e && (JSON.stringify(Z.e) === JSON.stringify(e) || (document.activeElement && document.activeElement.closest("#tresc")))) return;
        const odpadlo = przenies(e);
        if (odpadlo) komunikat(odpadlo, true, true); else rysuj();
      } catch (x) {
        if (x.kod === 401) return doHasla();
        if (Z.pid === pid && !Z.e) { Z.info = x.kod ? x.message : "Brak internetu. Plan zmienisz, gdy wróci zasięg."; rysuj(); }
        else if (naEkranie(pid) && !Z.leci && czeka(pid)) komunikat(poczeka(x), true);
      } finally { if (Z.pobiera === pid) Z.pobiera = false; }
    }
    const wezNazwy = () => { const dzis = new Date().toDateString();
      if (nazwy.d !== dzis || !nazwy.f) pobierz("?nazwy=1").then((j) => { nazwy = { d: dzis, l: j.nazwy, f: j.filmy }; zapam("nazwy", nazwy); rysujFilm(); }).catch(() => {}); };
    /* plan zmienił się po rozpoczęciu szkicu (laptop, podopieczny skończył trening): zostają zmiany, które dalej mają sens */
    function przenies(e) {
      const zm = Z.zm, nowe = Z.nowe, wys = Z.wys.filter((x) => e.ids.includes(x.id)).pop(), zrobione = new Set(), zniknelo = new Set(), dawne = Z.e ? Z.e.tyg : [], bezTyg = (w) => zniknelo.add("Week " + (dawne[w - 1] || w)), gdzie = (d, w) => `${d.nazwa} · Week ${e.tyg[w - 1]}`;
      Object.assign(Z, { e, zm: {}, nowe: [], wys: wys ? [] : Z.wys, dalej: null });
      const nanies = (d, c, w, z) => {
        if (w > e.tyg.length) return bezTyg(w);
        if (!stoi(d, w) && !(c.w.includes(w) && (z.n || KRESKA.test(z.d)))) ustaw(d, c, w, z);
        else if (!rowne(z.d, c.d[w - 1]) || (z.n && !ta(z.n, c.n))) zrobione.add(gdzie(d, w));
      };
      const uwaga = (d, c, uw) => { if (uw !== undefined) ustawPole(d, c, "uw", uw); };
      for (const [k, x] of Object.entries(zm)) {
        const sid = k.slice(0, k.lastIndexOf("|")), i = +k.slice(k.lastIndexOf("|") + 1), d = e.dni.find((y) => y.sid === sid), c = szukaj(d, x.n, i), bylo = (wys || { zm: {} }).zm[k] || {}, poszlo = bylo.tyg || {};
        let brak = false;
        for (const [w, z] of Object.entries(x.tyg)) {
          const n = (poszlo[w] || {}).n, cel = n ? szukaj(d, n, i) : c;            // ta zamiana jest już w planie, tylko odpowiedź nie dotarła
          if (!cel) brak = true; else { nanies(d, cel, +w, n && ta(z.n, n) ? { d: z.d } : z); if (n && ta(z.n, n)) uwaga(d, cel, z.u); }
        }
        // numer, który już poszedł, serwer mógł dopasować („1” obok „1a” to „1c”), więc drugi raz go nie wysyłam
        for (const p of Object.keys(POLA)) if (x[p] !== undefined) { if (c) { if (p !== "nr" || bylo.nr !== x.nr) ustawPole(d, c, p, x[p]); } else brak = true; }
        if (brak) zniknelo.add(x.n);
      }
      for (const x of nowe) {
        const d = e.dni.find((y) => y.sid === x.sid), poszlo = wys && wys.nowe.find((y) => y.id === x.id), c = poszlo && szukaj(d, poszlo.nowe, 1e9, x.sek);
        if (!d) zniknelo.add(x.nowe);
        else if (c) { for (const [w, z] of Object.entries(x.tyg)) nanies(d, c, +w, { d: z.d, n: x.nowe }); uwaga(d, c, x.uw || ""); }      // już dopisane
        else {
          const byly = Object.keys(x.tyg), zle = byly.filter((w) => stoi(d, +w) || +w > e.tyg.length);
          zle.forEach((w) => { delete x.tyg[w]; if (+w > e.tyg.length) bezTyg(+w); else zrobione.add(gdzie(d, +w)); });
          if (!byly.length || zle.length < byly.length) Z.nowe.push(x);
        }
      }
      zapiszSzkic();
      return [zrobione.size && `${[...zrobione].join(", ")}: są tam już wyniki podopiecznego, więc te zmiany zniknęły.`, zniknelo.size && `${[...zniknelo].join(", ")}: nie ma już w planie, więc te zmiany zniknęły.`].filter(Boolean).join(" ");
    }
    const rosnie = (p) => { p.style.height = "auto"; p.style.height = p.scrollHeight + 2 + "px"; };
    const naEkranie = (pid) => !!S.w && S.w.tab === "zmien" && S.w.plan === pid;
    const komunikat = (t, zle, trzymaj) => { if (!naEkranie(Z.pid)) return wiesc(Z.pid, t); Z.info = t; Z.zle = !!zle; Z.trzymaj = trzymaj ? Date.now() + 6000 : 0; rysuj(); scrollTo(0, 0); };

    /* ── rysowanie ── */
    function rysuj() {
      if (!S.w || S.w.tab !== "zmien") return;
      if ((Z.pid !== S.w.plan || !Z.e && !Z.info) && Z.pobiera !== S.w.plan) otworz();
      const w = S.w, nieTen = Z.pid !== w.plan; w.z = w.z || {}; $("tresc").inert = Z.leci && !nieTen;
      // zapis poprzedniego planu jeszcze leci: tamtego planu tu nie rysuję, żeby nikt nie zmienił nie tego (losowe stukanie, 31.12.2026)
      if (nieTen) { $("kto").textContent = w.n; $("ksub").textContent = ""; $("tresc").innerHTML = `<div class="pusto">Wczytuję plan…</div>`; $("dol").hidden = true; $("app").classList.remove("zdolem"); return; }
      if (Z.e && !Z.e.dni.some((d) => d.sid === w.z.sid)) { w.z.sid = Z.e.dni.length ? dzien().sid : ""; delete w.z.cw; } $("kto").textContent = w.n; $("ksub").textContent = Z.e ? Z.e.nazwa : "";
      const cw = Z.e && to();
      if (Z.e && !cw) delete w.z.cw;
      $("tresc").innerHTML = (Z.info ? `<div class="zinfo${Z.zle ? " zle" : ""}" role="status">${esc(Z.info)}</div>` : "") + (!Z.e ? (Z.info ? "" : `<div class="pusto">Wczytuję plan…</div>`) : !Z.e.dni.length ? `<div class="pusto">W tym planie nie ma jeszcze treningów.</div>${UKLAD}` : cw ? cwiczenie(cw) : lista());
      document.querySelectorAll("#tresc textarea").forEach(rosnie);
      document.querySelectorAll(".zch div").forEach((x) => { const on = x.querySelector(".on"); if (on) x.scrollLeft = on.offsetLeft - x.offsetLeft - (x.clientWidth - on.offsetWidth) / 2; });
      pasek();
    }

    function pasek() {
      const n = ile(), dol = $("dol");
      dol.hidden = !n; $("app").classList.toggle("zdolem", !!n);
      dol.innerHTML = !n ? "" : `<button type="button" class="odrz" data-act="z_odrzuc">Odrzuć</button><button type="button" class="zap" data-act="z_zapisz"${Z.leci ? " disabled" : ""}>${
        Z.leci ? "Zapisuję…" : `Zapisz · ${n} ${odm(n, "zmiana", "zmiany", "zmian")}`}</button>`;
    }

    const UKLAD = `<button type="button" class="fb" data-act="l_uklad">Nazwa, daty i dni planu</button>`;
    const zmieniony = (d, w) => Object.entries(Z.zm).some(([k, x]) => k.startsWith(d.sid + "|") && (w ? x.tyg[w] : true)) || Z.nowe.some((x) => x.sid === d.sid && gotowe(x) && (!w || x.tyg[w]));
    const chipy = (d) => `<div class="zch">${Z.e.dni.length < 2 ? "" : `<div role="group" aria-label="Dzień">${Z.e.dni.map((x) => `<button type="button" class="${x === d ? "on" : ""}${zmieniony(x) ? " ma" : ""}" data-act="z_dzien" data-v="${esc(x.sid)}" aria-pressed="${x === d}">${esc(x.nazwa)}</button>`).join("")}</div>`}${
      T() < 2 ? "" : `<div role="group" aria-label="Tydzień">${Z.e.tyg.map((x, i) => `<button type="button" class="${i + 1 === wk() ? "on" : ""}${stoi(d, i + 1) ? " ok" : ""}${zmieniony(d, i + 1) ? " ma" : ""}" data-act="z_tydz" data-v="${i + 1}" aria-pressed="${i + 1 === wk()}">${stoi(d, i + 1) ? "✓ " : ""}Week ${esc(x)}</button>`).join("")}</div>`}</div>`;

    function lista() {
      const d = dzien(), w = wk(), stop = stoi(d, w);
      const wiersz = (id, nr, k, byla, bylaN, uw) => { const nie = KRESKA.test(k.d);
        return `<button type="button" class="zw${k.zm || uw ? " inne" : ""}${nie ? " nie" : ""}" data-act="z_cw" data-v="${esc(id)}"><i>${esc(nie ? "" : nr)}</i><span class="t"><b>${esc(k.n)}</b>${
          k.zm && bylaN && !ta(bylaN, k.n) ? `<s>${esc(bylaN)}</s>` : ""}${uw ? `<small>${esc(uw)}</small>` : ""}</span><span class="d">${esc(nie ? (k.zm ? "usunięte" : "nie w tym tyg.") : k.d || "bez dawki")}${k.zm && byla && byla !== k.d && !KRESKA.test(byla) ? `<s>${esc(byla)}</s>` : ""}</span></button>`; };
      const sekcja = (s) => { const prep = /^Prep/.test(s.k) && d.sekcje.length > 1 && d.cw.some((c) => c.sek === s.k), n = d.cw.filter((c) => c.sek === s.k && !KRESKA.test(kom(d, c, w).d)).length;
        if (prep && !Z.otw[s.k]) return `<div class="zs s-${esc(s.k.slice(0, 4))}"><button type="button" class="zsh" data-act="z_sek" data-v="${esc(s.k)}" aria-expanded="false">${esc(s.t)}<em>${n} ${odm(n, "ćwiczenie", "ćwiczenia", "ćwiczeń")}</em>▸</button></div>`;
        return `<div class="zs s-${esc(s.k.slice(0, 4))}">${prep ? `<button type="button" class="zsh" data-act="z_sek" data-v="${esc(s.k)}" aria-expanded="true">${esc(s.t)}<em></em>▾</button>` : `<h2>${esc(s.t)}</h2>`}${d.cw.filter((c) => c.sek === s.k).map((c) => wiersz(c.i, c.nr[w - 1] || c.nr.find(Boolean) || "", kom(d, c, w), c.d[w - 1], c.n, inne(Z.zm[klucz(d, c)] || {}))).join("")}${
        Z.nowe.filter((x) => x.sid === d.sid && x.sek === s.k && (x.tyg[w] || (x.nowe.trim() && !Object.keys(x.tyg).length))).map((x) => wiersz(x.id, "+", { d: (x.tyg[w] || {}).d || "", n: x.nowe || "Nowe ćwiczenie", zm: true })).join("")}${
        stop ? "" : `<button type="button" class="zd" data-act="z_dodaj" data-v="${esc(s.k)}">+ Ćwiczenie</button>`}</div>`; };
      const inne = (z) => [z.nr !== undefined && `numer ${z.nr || "–"}`, z.tp !== undefined && `tempo ${z.tp || "–"}`, z.uw !== undefined && "zmieniona uwaga"].filter(Boolean).join(" · ");
      const o = Z.e.ostatnia;
      return chipy(d) + (stop ? `<div class="zinfo">Ten trening jest zrobiony, więc się nie zmienia. Wybierz inny tydzień.</div>` : "") + d.sekcje.map(sekcja).join("") + UKLAD
        + (o && !ile() ? `<div class="zo"><span><b>Ostatnia zmiana z telefonu, ${esc(kiedy(o.kiedy))}</b>${o.opis.slice(0, 6).map((x) => `<br>${esc(x)}`).join("")}${o.opis.length > 6 ? `<br>i ${o.opis.length - 6} więcej` : ""}</span><button type="button" data-act="z_cofnij" data-v="${esc(o.id)}"${Z.leci ? " disabled" : ""}>Cofnij</button></div>` : "");
    }
    const kiedy = (iso) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}, ${iso.slice(11, 16)}`;

    /* jedno ćwiczenie: dawka w każdym tygodniu, zamiana, uwaga, usunięcie */
    const KLAWISZE = [["x", " x "], ["@ rpe", " @ rpe "], ["-", "-"], ["+", " + "], ["sec", " sec"], ["/str", "/str"]];
    function cwiczenie(c) {
      const d = dzien(), w = wk(), nowe = c.nowe !== undefined, k = nowe ? { d: (c.tyg[w] || {}).d || "", n: c.nowe } : kom(d, c, w), zm = nowe || Z.zm[klucz(d, c)];
      const pola = Z.e.tyg.map((_, i) => { const x = i + 1, y = nowe ? { d: (c.tyg[x] || {}).d || "", n: c.nowe, zm: !!c.tyg[x] } : kom(d, c, x), nie = KRESKA.test(y.d), stop = stoi(d, x), wpisy = !nowe && c.w.includes(x);
        return `<div class="zp${x === w ? " on" : ""}${y.zm ? " inne" : ""}"><label for="zp${x}">${esc(nazwaT(x))}${stop ? "<em>zrobiony</em>" : wpisy ? "<em>są wpisy</em>" : !nowe && !ta(y.n, c.n) ? `<em class="in">${esc(y.n)}</em>` : ""}</label>${
          stop ? `<span class="zst">${esc(nie || nowe ? "–" : y.d || "bez dawki")}</span>` : `<textarea id="zp${x}" data-wk="${x}" rows="1" inputmode="${S.w.z.abc ? "text" : "decimal"}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" enterkeyhint="done" maxlength="200" placeholder="${esc(nie ? "nie w tym tygodniu" : nowe ? "np. 3 x 8 @ rpe 7" : c.d[i] || "dawka")}">${esc(nie ? "" : y.d)}</textarea>`}</div>`; }).join("");
      const dalsze = Z.e.tyg.map((_, i) => i + 1).filter((x) => x > w && !stoi(d, x)), u = !nowe && k.zm && !ta(k.n, c.n);
      const uwaga = u ? (Z.zm[klucz(d, c)].tyg[w] || {}).u || "" : nowe ? c.uw || "" : zm && zm.uw !== undefined ? zm.uw : c.uw;
      const reszta = (p) => (nowe ? c[p] || "" : zm && zm[p] !== undefined ? zm[p] : c[POLA[p]]), maNr = !u && !/^Prep/.test(c.sek), maTp = !u && c.sek === "Main";
      const gdzie = "z " + nazwaT(w) + (Z.dalej && dalsze.length ? " i dalszych" : "");
      return `<div class="zc"><div class="znz"><h2>${esc(k.n || "Nowe ćwiczenie")}</h2>${u ? `<span>zamiast: ${esc(c.n)}</span>` : ""}${film(nowe || u ? czysta(k.n) : k.n)}</div>
        ${nowe || Z.szuka ? `<div class="zsz"><input id="zszuk" type="text" autocomplete="off" autocorrect="off" spellcheck="false" enterkeyhint="done" maxlength="80" placeholder="${nowe ? "Nazwa ćwiczenia" : "Na jakie ćwiczenie?"}" value="${esc(nowe ? c.nowe : "")}"><div id="zpod"></div></div>` : ""}
        <div class="zk" aria-label="Klawisze">${KLAWISZE.map(([t], i) => `<button type="button" data-klaw="${i}">${esc(t)}</button>`).join("")}<button type="button" data-klaw="abc">${S.w.z.abc ? "123" : "ABC"}</button></div>
        <div class="zpp">${pola}</div>
        ${dalsze.length ? `<label class="zt"><input type="checkbox" id="zdalej"${Z.dalej ? " checked" : ""}><span>Tak samo w dalszych tygodniach (${dalsze.map((x) => esc(nazwaT(x))).join(", ")})</span></label>` : ""}
        ${maNr ? `<div class="fdw waski"><label class="fp"><span>Numer</span><input type="text" data-zpole="nr" maxlength="4" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" enterkeyhint="done" placeholder="${nowe ? "kolejny" : "np. 2b"}" value="${esc(reszta("nr"))}"></label>${
          maTp ? `<label class="fp"><span>Tempo</span><input type="text" data-zpole="tp" maxlength="60" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" enterkeyhint="done" placeholder="np. 3010" value="${esc(reszta("tp"))}"></label>` : ""}</div>` : ""}
        <label class="zu"><span>Uwaga${u ? ` do: ${esc(k.n)}` : ""}, w każdym tygodniu</span><textarea id="zuw" rows="2" maxlength="500">${esc(uwaga)}</textarea></label>
        <div class="za">${nowe || stoi(d, w) || KRESKA.test(k.d) ? "" : `<button type="button" data-act="z_szukaj">${Z.szuka ? "Zostaw to ćwiczenie" : "Zamień ćwiczenie"}</button>`}${
          nowe ? `<button type="button" data-act="z_dodaj" data-v="${esc(c.sek)}">+ Następne ćwiczenie</button><button type="button" class="us" data-act="z_skasuj">Usuń</button>` : stoi(d, w) ? "" : KRESKA.test(k.d) ? "" : `<button type="button" class="us" data-act="z_usun">Usuń ${esc(gdzie)}</button>`}${
          !nowe && zm ? `<button type="button" data-act="z_przywroc">Przywróć jak było</button>` : ""}</div></div>`;
    }

    /* ── film (Filip 2026-12-31: „mam linki do ćwiczeń z tej bazy”): z Bazy po nazwie, tak jak na linku podopiecznego (exlib.film), a gdy go
       nie ma, wkleja się tu link z YouTube. Ćwiczenie spoza Bazy wchodzi z nim do Bazy. Poprawić da się tylko film dodany tym telefonem ── */
    const F = { n: "", t: "", leci: false, info: null };                             // otwarte pole na link: ćwiczenie i co w nim jest; info = [ćwiczenie, tekst]
    const czysta = (n) => n.trim().replace(/\s+/g, " ").slice(0, 80), rdzen = (n) => n.trim().toLowerCase().replace(/\s*\((easy|medium|high)\)$/, "");
    const filmId = (u) => (/(?:youtu\.be\/|youtube(?:-nocookie)?\.com\/(?:watch\?(?:\S*&)?v=|shorts\/|live\/|embed\/))([\w-]{11})(?![\w-])/i.exec(u || "") || [])[1] || "";
    const wBazie = (n) => nazwy.l.some((x) => ta(x, n)), bezFilmu = (n) => !!nazwy.f && !filmy(n).length;
    function filmy(n) {
      const m = Object.fromEntries(Object.entries(nazwy.f || {}).map(([k, u]) => [k.toLowerCase(), u]));
      const jeden = (x) => [x.trim().toLowerCase(), rdzen(x), ...["easy", "medium", "high"].map((y) => `${rdzen(x)} (${y})`)].map((y) => m[y]).find(Boolean);
      const czesci = (/\(([^()]*\s\+\s[^()]*)\)/.exec(n) || ["", ""])[1].split(" + ").map(jeden);      // kompleks „(a + b)”: film do każdej części
      return jeden(n) ? [jeden(n)] : czesci.every(Boolean) ? czesci : [];
    }
    function film(n) {
      if (!n) return "";
      const u = filmy(n), moj = u.length && (pam("filmy") || {})[rdzen(n)] === u[0], przycisk = (t) => `<button type="button" data-act="z_film" data-v="${esc(n)}">${t}</button>`;
      return `<div class="flm" data-n="${esc(n)}">${!nazwy.l.length ? "" : F.n && ta(F.n, n)
        ? `<input type="text" inputmode="url" data-film="" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" enterkeyhint="done" maxlength="300" placeholder="Link z YouTube" aria-label="Link do filmu z YouTube" value="${esc(F.t)}"><button type="button" class="ok" data-act="z_filmdodaj"${F.leci ? " disabled" : ""}>${F.leci ? "Chwila…" : moj ? "Zapisz" : "Dodaj"}</button><button type="button" class="nie" data-act="z_film" data-v="" aria-label="Zamknij">×</button>`
        : u.length ? u.map((x, i) => `<a href="${esc(x)}" target="_blank" rel="noopener">▶ Film${u.length > 1 ? " " + (i + 1) : ""}</a>`).join("") + (moj ? przycisk("Zmień") : "")
          : `<span>${wBazie(rdzen(n)) || wBazie(n) ? "bez filmu" : "spoza Bazy, bez filmu"}</span>${nazwy.f ? przycisk("+ Film") : ""}`}${F.info && ta(F.info[0], n) ? `<em role="status">${esc(F.info[1])}</em>` : ""}</div>`;
    }
    const rysujFilm = () => document.querySelectorAll("#tresc .flm").forEach((x) => { x.outerHTML = film(x.dataset.n); });
    function otworzFilm(n) { Object.assign(F, { n, t: n && filmy(n)[0] || "", info: null }); rysujFilm(); const p = n && document.querySelector("#tresc [data-film]"); if (p) p.focus(); }
    async function dodajFilm() {
      const n = F.n, link = F.t.trim(), id = filmId(link), moje = pam("filmy") || {}, zamiast = moje[rdzen(n)] || "";
      if (F.leci) return;
      if (!id && (link || !zamiast)) { F.info = [n, "Wklej link do filmu z YouTube"]; return rysujFilm(); }
      const inne = Object.keys(nazwy.f).filter((x) => id && filmId(nazwy.f[x]) === id && rdzen(x) !== rdzen(n));
      if (inne.length && !confirm(`Ten film ma już: ${inne.join(", ")}. Dodać go też tutaj?`)) return;
      F.leci = true; F.info = null; rysujFilm();
      try {
        const j = await pobierz("", { rob: "film", nazwa: n, url: link, zamiast });
        if (j.film) nazwy.f[j.nazwa] = j.film; else for (const x of Object.keys(nazwy.f)) if (ta(x, j.nazwa)) delete nazwy.f[x];
        if (!wBazie(j.nazwa)) nazwy.l.push(j.nazwa);
        zapam("nazwy", nazwy); F.n = "";
        if (filmId(j.film) === id) zapam("filmy", { ...moje, [rdzen(n)]: j.film }); else F.info = [n, "To ćwiczenie miało już film, zostaje tamten."];
      } catch (x) {
        if (x.kod === 401) return doHasla();
        F.info = [n, x.kod && x.kod < 500 ? x.message : (x.kod ? "Baza nie odpowiada." : "Brak internetu.") + " Dotknij jeszcze raz za chwilę."];
      } finally { F.leci = false; rysujFilm(); }
    }

    /* ── zmiany na ekranie ćwiczenia ── */
    const bezDawek = (c) => c.nowe === undefined && c.d.every((y) => !y);             // wtedy zmienia się we wszystkich tygodniach naraz
    const tygodnie = (c, w = wk()) => { const d = dzien(); return Z.e.tyg.map((_, i) => i + 1).filter((x) => !stoi(d, x) && (x === w || (Z.dalej && w === wk() && x > w) || bezDawek(c))); };
    function wpisano(inp) {                                                          // dawka w polu tygodnia; pusta = zostaje, co było
      const d = dzien(), c = to(), w = +inp.dataset.wk, t = inp.value.trim().replace(/\s+/g, " ");
      if (!c) return;
      for (const x of tygodnie(c, w)) {
        if (KRESKA.test(t) && c.nowe === undefined && c.w.includes(x)) continue;        // ma wpisane wyniki: można zmienić dawkę, nie usunąć
        const teraz = c.nowe !== undefined ? {} : (Z.zm[klucz(d, c)] || { tyg: {} }).tyg[x] || {};
        ustaw(d, c, x, t ? { d: KRESKA.test(t) ? "-" : t, n: teraz.n, u: teraz.u } : teraz.n ? { d: c.d[x - 1], n: teraz.n, u: teraz.u } : null);
        if (x !== w) $("zp" + x).value = t;
        rosnie($("zp" + x));
        $("zp" + x).closest(".zp").classList.toggle("inne", c.nowe !== undefined ? !!c.tyg[x] : kom(d, c, x).zm);
      }
      zmienione();
    }
    function zmienione() { Z.info = ""; zapiszSzkic(); pasek(); const i = document.querySelector("#tresc .zinfo"); if (i) i.remove(); }
    function dalejTez(tak) {
      const d = dzien(), c = to(), w = wk();
      if (!c) return;
      if (tak) {
        Z.dalej = JSON.stringify([Z.zm[klucz(d, c)] || null, c.nowe !== undefined ? c.tyg : null]);
        const k = c.nowe !== undefined ? c.tyg[w] : (Z.zm[klucz(d, c)] || { tyg: {} }).tyg[w];
        // sama zamiana ćwiczenia: każdy tydzień zostaje przy swojej dawce; zmieniona dawka idzie dalej
        if (k) for (const x of tygodnie(c)) if (x !== w && !(c.nowe === undefined && c.w.includes(x) && (k.n || KRESKA.test(k.d))))
          ustaw(d, c, x, { ...k, d: k.n && k.d === c.d[w - 1] && c.d[x - 1] && !KRESKA.test(c.d[x - 1]) ? c.d[x - 1] : k.d });
      } else {
        const [zm, tyg] = JSON.parse(Z.dalej || "[null,null]"), kl = klucz(d, c), moje = c.nowe !== undefined ? c.tyg[w] : (Z.zm[kl] || { tyg: {} }).tyg[w];
        if (c.nowe !== undefined) c.tyg = { ...tyg, ...(moje && { [w]: moje }) };
        else { if (zm) Z.zm[kl] = zm; else delete Z.zm[kl]; ustaw(d, c, w, moje); }
        Z.dalej = null;
      }
      zmienione(); rysuj();
    }
    function wybrano(nazwa) {
      const c = to(), d = dzien(); if (!c) return;
      nazwa = czysta(nazwa); if (!nazwa) return;
      if (c.nowe !== undefined) { c.nowe = nazwa; zmienione(); rysuj(); const p = $("zp" + wk()); if (p && !p.value) p.focus(); return; }
      const nie = [];
      for (const x of tygodnie(c)) {
        const k = kom(d, c, x), dawka = KRESKA.test(k.d) ? c.d[x - 1] : k.d;             // usunięte przed chwilą wraca z dawką z planu
        if (c.w.includes(x)) nie.push(nazwaT(x));
        else ustaw(d, c, x, { d: KRESKA.test(dawka) ? c.d.find((y) => !KRESKA.test(y)) : dawka, n: nazwa });
      }
      Z.szuka = false; zmienione(); rysuj();
      if (nie.length) komunikat(`${nie.join(", ")}: są już wpisane wyniki, więc zostaje ${c.n}.`, true);
    }
    function podpowiedzi() {
      const p = $("zpod"), q = $("zszuk"); if (!p || !q) return;
      const slowa = gladko(q.value).split(/\s+/).filter(Boolean), t = q.value.trim();
      const l = !slowa.length ? [] : nazwy.l.filter((n) => { const g = gladko(n); return slowa.every((s) => g.includes(s)); })
        .sort((a, b) => gladko(b).startsWith(slowa[0]) - gladko(a).startsWith(slowa[0]) || a.length - b.length).slice(0, 7);
      p.innerHTML = l.map((n) => `<button type="button" data-act="z_wybierz" data-v="${esc(n)}">${esc(n)}</button>`).join("")
        + (t && !l.some((n) => ta(n, t)) ? `<button type="button" class="spoza" data-act="z_wybierz" data-v="${esc(t)}">„${esc(t)}” <span>spoza Bazy, bez filmu</span></button>` : "");
    }

    /* ── zapis ── */
    async function wyslij(cialo, dobrze) {
      if (Z.leci) return;
      Z.leci = true; Z.info = ""; rysuj();
      const pid = Z.pid;
      try {
        const j = await pobierz("", { plan: pid, ...cialo });
        if (Z.pid !== pid) { Z.leci = false; usunPam("szkic." + pid); return poZapisie(j.plan, dobrze, {}, j.edycja); }
        Object.assign(Z, { leci: false, e: j.edycja, zm: {}, nowe: [], wys: [], dalej: null }); zapiszSzkic();
        const tu = naEkranie(pid);
        poZapisie(j.plan, dobrze, { sid: tu ? dzien().sid : "", wk: tu ? wk() : 0 }, j.edycja);
      } catch (x) {
        Z.leci = false;
        if (x.kod >= 400 && x.kod < 500) Z.wys = Z.wys.filter((y) => y.id !== cialo.id);        // na pewno się nie zapisało
        if (x.kod === 401) return doHasla();
        if (x.kod >= 400 && x.kod < 500) { Z.czeka = ""; schowaj(); }                // serwer odmówił: sam już tego nie wysyłam
        if (x.dane && x.dane.edycja) {
          const odpadlo = przenies(x.dane.edycja);
          return odpadlo ? komunikat(odpadlo + (ile() ? " Reszta czeka: sprawdź i zapisz jeszcze raz." : ""), true, true)
            : komunikat(`${x.message}.${ile() ? " Twoje zmiany zostały, sprawdź je i zapisz jeszcze raz." : ""}`.replace("..", "."), true);
        }
        if (x.kod && x.kod < 500) komunikat(x.message, true);
        else if (cialo.cofnij) komunikat((x.kod ? "Baza nie odpowiada." : "Brak internetu.") + " Dotknij „Cofnij” jeszcze raz za chwilę.", true);
        else if (naEkranie(pid)) komunikat(poczeka(x), true);                       // gdzie indziej mówi o tym kafelek osoby
      } finally { if (S.w && S.w.plan !== pid) rysuj(); }                            // w tym czasie otworzył inny plan: teraz jego kolej
    }
    const pola = (x) => Object.fromEntries(Object.keys(POLA).filter((p) => x[p] !== undefined).map((p) => [p, x[p]]));
    const prosba = () => [...Object.entries(Z.zm).map(([k, x]) => ({ sid: k.slice(0, k.lastIndexOf("|")), i: +k.slice(k.lastIndexOf("|") + 1), n: x.n, tyg: x.tyg, ...pola(x) })),
      ...Z.nowe.filter(gotowe).map((x) => ({ sid: x.sid, nowe: x.nowe, sek: x.sek, tyg: x.tyg, ...pola({ ...x, nr: x.nr || undefined }) }))];
    const poczeka = (x) => (x.kod ? "Baza nie odpowiada." : "Brak internetu.") + " Zmiany czekają w telefonie i zapiszą się same, gdy wróci połączenie. Apka musi być wtedy otwarta.";
    function zapisz() {
      if (Z.leci) return;
      if (document.activeElement) document.activeElement.blur();
      const brak = Z.nowe.find((x) => !gotowe(x) && (x.nowe.trim() || Object.keys(x.tyg).length));
      if (brak && S.w.z.cw !== brak.id) idz({ ...S.w, z: { ...S.w.z, sid: brak.sid, cw: brak.id, cn: "" } }, S.w.z.cw !== undefined);      // od razu przed nim: bywa w innym dniu
      if (brak) return komunikat(brak.nowe.trim() ? `„${brak.nowe}” nie ma dawki. Wpisz ją albo usuń to ćwiczenie.` : "Nowe ćwiczenie nie ma nazwy.", true);
      poslij();
    }
    /* „Zapisz” dotknięte bez zasięgu idzie samo, gdy apka jest otwarta i ma połączenie. Serwer sprawdza je tak samo jak dotknięcie: gdy plan
       zmienił się w tym czasie, odmawia, a zmiany zostają do sprawdzenia. Nie rusza, gdy otwarty jest inny plan albo właśnie ktoś pisze */
    const doWyslania = () => (S.start ? S.start.osoby.flatMap((o) => o.plany).map((p) => p.id).find(czeka) : "");
    function doslij() {
      const w = S.w, a = document.activeElement, pid = w && w.tab === "zmien" && czeka(w.plan) ? w.plan : doWyslania();
      if (!pid || Z.leci || (w && (w.tab === "uklad" || (w.tab === "zmien" && w.plan !== pid))) || (a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName))) return false;
      if (Z.pid !== pid || !Z.e) wczytaj(pid);
      poslij();
      return true;
    }
    async function poslij() {
      const pid = Z.pid;
      if (Z.wys.some((x) => x.id !== Z.id)) {                                       // poprzedni zapis bez odpowiedzi, a potem dalsze zmiany: najpierw sprawdzam, czy doszedł
        Z.leci = true; rysuj();
        const e = await pobierz("?zmien=" + encodeURIComponent(pid)).catch(() => null);
        Z.leci = false;
        if (Z.pid !== pid) return;
        if (e && e.ids.some((x) => Z.wys.some((y) => y.id === x))) { const odpadlo = przenies(e); if (odpadlo) return komunikat(odpadlo, true, true); }
      }
      const zmiany = prosba();
      if (!zmiany.length) return rysuj();
      Z.wys = JSON.parse(JSON.stringify([...Z.wys.filter((x) => x.id !== Z.id), { id: Z.id, zm: Z.zm, nowe: Z.nowe }].slice(-4))); Z.czeka = Z.id; schowaj();      // zapamiętane, zanim poleci
      wyslij({ id: Z.id, zmiany, h: Object.fromEntries(Z.e.dni.map((d) => [d.sid, d.h])) }, "zapisane");
    }
    const cofnij = (id) => wyslij({ id: Z.cof[id] = Z.cof[id] || losowe(), cofnij: id }, "cofnięte");      // to samo id przy ponowieniu

    /* ── dotknięcia ── */
    function akcja(a, v) {
      const w = S.w, z = w.z, krok = (zmiana, zamien) => { if (Date.now() > (Z.trzymaj || 0)) Z.info = ""; idz({ ...w, z: { ...z, ...zmiana } }, zamien); };
      if (a === "z_dzien") krok({ sid: v }, true);
      else if (a === "z_tydz") krok({ wk: +v }, true);
      else if (a === "z_sek") { Z.otw[v] = !Z.otw[v]; rysuj(); }
      else if (a === "z_cw") { Z.dalej = null; Z.szuka = false; krok({ sid: dzien().sid, cw: v[0] === "n" ? v : +v, cn: v[0] === "n" ? "" : dzien().cw[+v].n }); }
      else if (a === "z_dodaj") { const x = { id: "n" + losowe().slice(0, 6), sid: dzien().sid, sek: v, nowe: "", tyg: {}, uw: "" };
        Z.nowe = Z.nowe.filter((y) => y.nowe.trim() || Object.keys(y.tyg).length).concat(x);
        // plan dopiero rozpisywany: dawka z Week 1 idzie od razu we wszystkie tygodnie, a potem poprawia się każdy osobno
        const od_zera = !Z.e.dni.some((d) => d.stop.length || d.cw.some((c) => c.w.length));
        Z.dalej = od_zera ? JSON.stringify([null, {}]) : null;
        krok({ sid: x.sid, cw: x.id, cn: "", ...(od_zera && { wk: 1 }) }, z.cw !== undefined); $("zszuk").focus(); }
      else if (a === "z_szukaj") { Z.szuka = !Z.szuka; rysuj(); if (Z.szuka) $("zszuk").focus(); }
      else if (a === "z_wybierz") wybrano(v);
      else if (a === "z_usun") { const c = to(), d = dzien(), nie = []; if (!c) return rysuj();
        for (const x of tygodnie(c)) if (c.w.includes(x)) nie.push(nazwaT(x)); else ustaw(d, c, x, { d: "-" });
        zmienione();
        if (nie.length) komunikat(`${nie.join(", ")}: są już wpisane wyniki, więc ćwiczenie zostaje.`, true); else history.back(); }
      else if (a === "z_skasuj") { Z.nowe = Z.nowe.filter((x) => x.id !== z.cw); zmienione(); history.back(); }
      else if (a === "z_przywroc") { const c = to(); if (c) delete Z.zm[klucz(dzien(), c)]; Z.dalej = null; Z.szuka = false; zmienione(); rysuj(); }
      else if (a === "z_odrzuc") { const n = ile(); if (!confirm(`Odrzucić ${n} ${odm(n, "zmianę", "zmiany", "zmian")}?`)) return;
        Object.assign(Z, { zm: {}, nowe: [], wys: [], dalej: null, info: "" }); zapiszSzkic(); if (z.cw !== undefined && String(z.cw)[0] === "n") history.back(); else rysuj(); }
      else if (a === "z_zapisz") zapisz();
      else if (a === "z_film") otworzFilm(v);
      else if (a === "z_filmdodaj") dodajFilm();
      else if (a === "z_cofnij") cofnij(v);
    }
    /* ── pisanie: klawisze obok cyfr działają bez chowania klawiatury ── */
    let pole = null;
    document.addEventListener("focusin", (e) => { if (!e.target.dataset || !e.target.dataset.wk) return;
      pole = e.target; const w = +pole.dataset.wk;
      if (w === wk()) return;
      S.w.z.wk = w; Z.dalej = null; document.querySelectorAll(".zp").forEach((x) => x.classList.toggle("on", x.contains(pole)));
      odswiezDol(); });
    // po przejściu do innego tygodnia zmienia się tylko dół ekranu (dalsze tygodnie, „Usuń z Week N”), pole zostaje pod palcem
    function odswiezDol() {
      const c = to(), t = document.createElement("div"); if (!c) return;
      t.innerHTML = cwiczenie(c);
      for (const s of [".zt", ".za"]) { const a = document.querySelector("#tresc " + s), b = t.querySelector(s); if (a && b) a.replaceWith(b); else if (a) a.remove(); else if (b) document.querySelector("#tresc .zpp").after(b); }
    }
    document.addEventListener("pointerdown", (e) => { const k = e.target.closest("[data-klaw]"); if (k) e.preventDefault(); });
    document.addEventListener("mousedown", (e) => { const k = e.target.closest("[data-klaw]"); if (k) e.preventDefault(); });
    function klawisz(v) {
      const p = pole && document.contains(pole) ? pole : $("zp" + wk()); if (!p) return;
      if (v === "abc") { S.w.z.abc = !S.w.z.abc; document.querySelectorAll(".zp textarea").forEach((x) => { x.inputMode = S.w.z.abc ? "text" : "decimal"; });
        document.querySelector('[data-klaw="abc"]').textContent = S.w.z.abc ? "123" : "ABC"; p.blur(); p.focus(); return; }
      if (document.activeElement !== p) p.focus();
      const [od, po] = [p.selectionStart, p.selectionEnd]; let t = KLAWISZE[v][1];
      if (t[0] === " " && (od === 0 || p.value[od - 1] === " ")) t = t.slice(1);
      p.setRangeText(t, od, po, "end"); wpisano(p);
    }
    document.addEventListener("input", (e) => { const t = e.target;
      if (t.dataset && t.dataset.wk) wpisano(t);
      else if (t.id === "zszuk") { const c = to(); if (c && c.nowe !== undefined) { c.nowe = t.value; zmienione(); } podpowiedzi(); }
      else if (t.id === "zuw") { rosnie(t); const d = dzien(), c = to(); if (!c) return; const u = t.value.trim(), kl = klucz(d, c);
        if (c.nowe !== undefined) c.uw = u;
        else if (Z.zm[kl] && (Z.zm[kl].tyg[wk()] || {}).n) { const n = Z.zm[kl].tyg[wk()].n; for (const x of Object.values(Z.zm[kl].tyg)) if (x.n && ta(x.n, n)) x.u = u; }
        else ustawPole(d, c, "uw", u);
        zmienione(); }
      else if (t.dataset && t.dataset.film !== undefined) F.t = t.value;
      else if (t.dataset && t.dataset.zpole) { const c = to(); if (!c) return; if (c.nowe !== undefined) c[t.dataset.zpole] = t.value.trim(); else ustawPole(dzien(), c, t.dataset.zpole, t.value); zmienione(); }
      else if (t.id === "zdalej") dalejTez(t.checked); });
    document.addEventListener("keydown", (e) => { if (e.key !== "Enter") return; const t = e.target;
      if (t.dataset && (t.dataset.wk || t.dataset.zpole)) { e.preventDefault(); t.blur(); } else if (t.id === "zszuk") { e.preventDefault(); wybrano(t.value); } else if (t.dataset && t.dataset.film !== undefined) { e.preventDefault(); dodajFilm(); } });
    document.addEventListener("click", (e) => { const k = e.target.closest("[data-klaw]"); if (k) klawisz(k.dataset.klaw === "abc" ? "abc" : +k.dataset.klaw); });

    return { rysuj, otworz, akcja, ileSzkicu, gdzieSzkic, losowe, czeka, doWyslania, doslij, wezNazwy, film, bezFilmu, uklad: (pid) => (Z.pid === pid && Z.e ? Z.e.uklad : null),
      przyjmij: (pid, e) => { if (Z.pid !== pid) return; const odpadlo = przenies(e); if (odpadlo) Object.assign(Z, { info: odpadlo, zle: true, trzymaj: Date.now() + 6000 }); },      // po zmianie nazwy, dat albo dni
      cofnij: (pid, id) => { if (Z.pid === pid) cofnij(id); } };
  };
})();

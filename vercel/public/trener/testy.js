/* ze strony podopiecznego (tools/telefon_trenera.py) */
"use strict";
window.APH_TESTY = (S, esc, liczba, dm) => {
  function zmiana(zm, kier) {
    if (zm == null) return "";
    const kl = !kier || !zm ? "" : (zm > 0) === (kier > 0) ? " plus" : " minus";
    return `<span class="zm${kl}">${zm > 0 ? "+" : zm < 0 ? "−" : ""}${liczba(Math.abs(zm), 1)} %</span>`;
  }
  // mały wykres wyników w czasie (Filip 2026-12-24): kolejne dni testów od lewej; tło pola jaśniejsze
  // niż kafelek, żeby punkty się nie zlewały. Pełna kropka z kreską to dzień, którego wynik stoi nad
  // wykresem: ostatni albo dotknięty (Filip 2026-12-26: „jak kliknę na jakąś kropkę, to widzę wyniki”)
  // stref: progi RSI (Filip 2026-12-26: „tylko na wykresie”) — strefy to pasy w tle z nazwą po prawej,
  // widać wszystkie, więc wystarczy jeden wynik
  function wykres(serie, dec, stref, inne = [], test = "") {
    const dni = [...new Set([...serie, ...inne].flatMap((s) => s.pkt.map((p) => p.d)))].sort(), n = dni.length;
    if (n < 2 && !stref) return "";
    const W = 320, H = stref ? 188 : 118, L = 16, R = stref ? 128 : 16, T = stref ? 0 : 24, B = stref ? 18 : 40;
    const vs = [...serie, ...inne].flatMap((s) => s.pkt.map((p) => p.v)), prog = (stref || []).slice(1).map((z) => z.od);
    // cała wysokość to co najmniej 10 % wyniku, jak w panelu trenera: zmiana o 1 % nie wygląda na skok
    let min = Math.min(...vs), max = Math.max(...vs);
    if (stref) { const m = (prog[prog.length - 1] - prog[0]) * .35; min = Math.min(min, prog[0]) - m; max = Math.max(max, prog[prog.length - 1]) + m; }
    const zak = Math.max(max - min, Math.abs(max + min) * .05) || 1;
    const lo = (min + max - zak) / 2;
    const x = (d) => n < 2 ? (L + W - R) / 2 : L + (W - L - R) * dni.indexOf(d) / (n - 1);
    const y = (v) => T + (H - T - B) * (1 - (v - lo) / zak);
    const dz = dni.includes(S.kropka[test]) ? S.kropka[test] : dni[n - 1];
    // liczby i daty obok wybranego dnia ustępują mu miejsca
    const ciasno = (d, ile) => d !== dz && Math.abs(x(d) - x(dz)) < ile;
    let h = `<svg class="wyk" viewBox="0 0 ${W} ${H}" role="img" aria-label="Wyniki w kolejnych testach">`
      + `<rect class="wtlo" x="0" y="0" width="${W}" height="${H - 18}" rx="4"/>`;
    const tu = stref && ([...serie, ...inne].map((s) => s.pkt.find((p) => p.d === dz)).find(Boolean) || {}).s;
    (stref || []).forEach((z, i) => {
      const g = i < prog.length ? y(prog[i]) : 0, d = i ? y(prog[i - 1]) : H - 18, jest = z.n === tu;
      h += `<rect x="0" y="${(g + .5).toFixed(1)}" width="${W}" height="${(d - g - 1).toFixed(1)}" fill="${esc(z.k)}" fill-opacity="${jest ? .24 : .09}"/>`
        + `<text class="ws" x="${W - 10}" y="${((g + d) / 2 + 4).toFixed(1)}" text-anchor="end"${jest ? ` style="fill:${esc(z.k)};font-weight:700"` : ""}>${esc(z.n.toUpperCase())}</text>`;
    });
    if (n > 1) h += `<line class="wl" x1="${x(dz).toFixed(1)}" y1="0" x2="${x(dz).toFixed(1)}" y2="${H - 18}"/>`;
    // przy prawym brzegu tekst idzie w lewo, żeby nie wejść na nazwy stref
    const tekst = (kl, cx, cy, co) => { const pr = cx > W - R - 26; return `<text class="${kl} hal" x="${(cx + (pr ? 12 : 0)).toFixed(1)}" y="${cy.toFixed(1)}"`
      + ` text-anchor="${cx < 30 ? "start" : pr ? "end" : "middle"}">${co}</text>`; };
    const wDniu = (s, d) => s.pkt.find((p) => p.d === d);
    // drugi test na tym samym wykresie: osobna linia, nazwa nad ostatnią kropką (pod nią, gdy tego dnia
    // główny test wyszedł wyżej)
    inne.forEach((s) => {
      if (s.pkt.length > 1) h += `<polyline points="${s.pkt.map((p) => x(p.d).toFixed(1) + "," + y(p.v).toFixed(1)).join(" ")}"`
        + ` fill="none" stroke="#cfccc4" stroke-opacity=".35" stroke-width="1.4" stroke-dasharray="3 4"/>`;
      s.pkt.forEach((p, i) => {
        const o = i === s.pkt.length - 1, cx = x(p.d), cy = y(p.v), g = wDniu(serie[0], p.d), dol = g && g.v > p.v, w = p.d === dz;
        h += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3.6" fill="${w && !g ? "#cfccc4" : "#1e2126"}" stroke="#cfccc4" stroke-width="1.6"/>`;
        if (w || (o || i === 0) && !ciasno(p.d, 34)) h += tekst(w && !g ? "wv ost" : "wv", cx, cy + (dol ? 17 : -9), liczba(p.v, dec));
        if (o && !ciasno(p.d, 42)) h += tekst("wn", cx, cy + (dol ? 30 : -22), esc(s.nazwa));
      });
    });
    serie.forEach((s, si) => {
      const pk = s.pkt, ost = pk[pk.length - 1];
      if (pk.length > 1) h += `<polyline points="${pk.map((p) => x(p.d).toFixed(1) + "," + y(p.v).toFixed(1)).join(" ")}"`
        + ` fill="none" stroke="${s.kol}" stroke-opacity=".5" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>`;
      pk.forEach((p, i) => {
        const o = p === ost, w = p.d === dz, cx = x(p.d), cy = y(p.v);
        // dwie serie (lewa/prawa): liczba tylko w wybranym dniu — wyższa nad punktem, niższa pod
        const inna = serie.length > 1 && wDniu(serie[1 - si], p.d), pod = inna && (p.v < inna.v || (p.v === inna.v && si === 1));
        h += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${w ? 4.4 : 2.9}" fill="${w ? s.kol : "#1e2126"}" stroke="${s.kol}" stroke-width="1.6"/>`;
        const opis = w || (serie.length < 2 && ((inne.length ? n <= 5 : pk.length <= 6) || o || i === 0) && !ciasno(p.d, 34));
        // liczba pod punktem, gdy linia idzie stąd w górę (albo do ostatniego punktu schodzi z góry)
        const obok = inne.map((q) => wDniu(q, p.d)).find(Boolean);
        const dol = serie.length > 1 ? pod : obok ? obok.v >= p.v
          : (o ? (i > 0 && pk[i - 1].v > p.v) : (pk[i + 1].v > p.v)) || cy < 20;
        if (opis) h += `<text class="wv${w ? " hal ost" : ""}" x="${cx.toFixed(1)}" y="${(cy + (dol ? 17 : -9)).toFixed(1)}"`
          + ` text-anchor="${cx < 30 ? "start" : cx > W - 30 ? "end" : "middle"}"${serie.length > 1 ? ` style="fill:${s.kol}"` : ""}>${liczba(p.v, dec)}</text>`;
      });
    });
    dni.forEach((d, i) => {
      if (d === dz || (n <= 5 || i === 0 || i === n - 1) && !ciasno(d, 42)) h += `<text class="wd${d === dz ? " ost" : ""}" x="${x(d).toFixed(1)}" y="${H - 4}"`
        + ` text-anchor="${n < 2 ? "middle" : i === 0 ? "start" : i === n - 1 ? "end" : "middle"}">${esc(dm(d))}</text>`;
    });
    // dotyk: cały pas dnia, bo sama kropka jest za mała na palec; przyciski nad wykresem, nie kształty w nim —
    // z tych Safari nie wysyła kliknięcia
    const pr = (v) => (v / W * 100).toFixed(2) + "%";
    return `<div class="wdt">${h}</svg>` + (n < 2 ? "" : dni.map((d, i) => {
      const a = i ? (x(dni[i - 1]) + x(d)) / 2 : 0, b = i < n - 1 ? (x(d) + x(dni[i + 1])) / 2 : W;
      return `<button type="button" class="wdz" data-act="kropka" data-v="${esc(test + "|" + d)}" style="left:${pr(a)};width:${pr(b - a)}"`
        + ` aria-pressed="${d === dz}" aria-label="Wynik z ${esc(dm(d))}"></button>`;
    }).join("")) + `</div>`;
  }
  // słupki 3D jak na Przeglądzie u trenera (Filip 2026-12-26): od zera, starszy dzień ciemniejszy;
  // biały punkt na słupku = Force at 100 ms, obok × masy ciała i N. serie: jedna albo para lewa / prawa
  const mieszaj = (a, b, ile) => "#" + [1, 3, 5].map((i) => Math.round(parseInt(a.slice(i, i + 2), 16) * ile
    + parseInt(b.slice(i, i + 2), 16) * (1 - ile)).toString(16).padStart(2, "0")).join("");
  function slupy3d(serie, dec, cele, kier) {
    // ASH nie ma siły w 100 ms: mieszczą się trzy dni, a progi mają podpisy z lewej
    const para = serie.length > 1, w100 = serie.some((s) => s.pkt.some((p) => p.f != null)), dni = [...new Set(serie.flatMap((s) => s.pkt.map((p) => p.d)))].sort().slice(para && w100 ? -2 : -3), n = dni.length;
    const W = 320, H = 180, x0 = w100 || !cele.length ? 0 : 34, st = (W - x0) / n, a = Math.min(n < 2 ? 26 : 20, !para ? st * .22 : w100 ? (st - 98) / 4 : st * .17), b = a * .42, y0 = H - 27 - b, hM = y0 - b - 24;
    const w = (s, d) => s.pkt.find((p) => p.d === d), mx = Math.max(0, ...cele.map((c) => c.v), ...serie.flatMap((s) => dni.map((d) => (w(s, d) || {}).v || 0)));
    const f = (x) => x.toFixed(1), wielo = (pkt, kol) => `<polygon fill="${kol}" points="${pkt.map((q) => f(q[0]) + "," + f(q[1])).join(" ")}"/>`;
    const wys = (v) => y0 - v / mx * hM;
    let h = "", t = "", stoja = [];
    dni.forEach((d, i) => {
      const sx = x0 + st * (i + .5), ost = i === n - 1;
      h += `<ellipse cx="${f(sx)}" cy="${f(y0 + 1)}" rx="${f((para ? 2 * a + 3 : a) + 9)}" ry="${f(b + 6)}" fill="#f4f2ed" fill-opacity=".07"/>`;
      serie.forEach((s, si) => {
        const p = w(s, d);
        if (!p) return;
        const x = sx + (para ? (si ? 1 : -1) * (a + 3) : 0), yg = wys(p.v), k = ost ? s.kol : mieszaj(s.kol, "#1e2126", .5), prawo = !para || si;
        h += wielo([[x - a, yg], [x, yg + b], [x, y0 + b], [x - a, y0]], k) + wielo([[x + a, yg], [x, yg + b], [x, y0 + b], [x + a, y0]], mieszaj(k, "#000000", .68))
          + wielo([[x - a, yg], [x, yg - b], [x + a, yg], [x, yg + b]], mieszaj(k, "#ffffff", .6));
        stoja.push({ x, v: p.v });
        // liczba nad słupkiem nie stoi na linii progu, tylko nad nią
        const yt = cele.reduce((y, c) => (wys(c.v) < y + 4 && wys(c.v) > y - 13 ? wys(c.v) - 5 : y), yg - b - 5);
        t += `<text class="wv hal${ost ? " ost" : ""}" x="${f(x)}" y="${f(yt)}" text-anchor="middle"${para ? ` style="fill:${s.kol}"` : ""}>${liczba(p.v, dec)}</text>`;
        if (p.f == null) return;
        const yf = wys(p.f);
        h += `<path d="M${f(x - a)} ${f(yf)}L${f(x)} ${f(yf + b)}L${f(x + a)} ${f(yf)}" fill="none" stroke="#f4f2ed" stroke-opacity=".75" stroke-width="1.4"/>`
          + `<circle cx="${f(x)}" cy="${f(yf + b)}" r="4" fill="#f4f2ed" stroke="#1e2126" stroke-width="1.5"/>`;
        const xt = f(x + (prawo ? a + 7 : -a - 7)), kot = prawo ? "start" : "end";
        t += `<text class="wv hal${ost ? " ost" : ""}" x="${xt}" y="${f(yf + 1)}" text-anchor="${kot}">${liczba(p.f, dec)}</text>`
          + (p.fn ? `<text class="wsn hal${ost ? " ost" : ""}" x="${xt}" y="${f(yf + 13)}" text-anchor="${kot}">${p.fn} N</text>` : "");
      });
      t += `<text class="wd" x="${f(sx)}" y="${H - 4}" text-anchor="middle">${esc(dm(d))}</text>`;
    });
    // progi z tabeli przecinają słupki z przodu, każdy w kolorze swojej strefy: na słupku, który sięga progu, linia jest ciągła (Filip 2026-12-26)
    const yt = cele.map((c) => wys(c.v));                     // podpisy z lewej: bliskie progi rozsunięte
    for (let i = 1; i < yt.length; i++) { const br = 12 - (yt[i - 1] - yt[i]); if (br > 0) { yt[i - 1] += br / 2; yt[i] -= br / 2; } }
    cele.forEach((c, i) => {
      const yc = wys(c.v), y = f(yc), nad = stoja.filter((q) => q.v >= c.od), kol = c.k ? ` style="--k:${esc(c.k)}"` : "";
      h += `<g${kol}><path class="prg" d="M${x0} ${y}${nad.map((q) => `H${f(q.x - a)}M${f(q.x + a)} ${y}`).join("")}H${W}"/>`
        + nad.map((q) => ["prn tl", "prn"].map((kl) => `<path class="${kl}" d="M${f(q.x - a)} ${y}L${f(q.x)} ${f(yc + b)}L${f(q.x + a)} ${y}"/>`).join("")).join("") + "</g>";
      t += x0 ? `<text class="wc hal"${kol} x="5" y="${f(yt[i] + 4)}">${liczba(c.v, dec)}</text>`
        : `<text class="wc hal"${kol} x="${n > 1 ? W / 2 : 8}" y="${f(yc + (i || cele.length < 2 ? -5 : 12))}" text-anchor="${n > 1 ? "middle" : "start"}">${esc(c.t)}</text>`;
    });
    const zm = serie.map((s, si) => [w(s, dni[n - 1]), si]).filter(([p]) => p && p.fz != null)
      .map(([p, si]) => (para ? `<b class="${si ? "p" : "l"}">${si ? "P" : "L"}</b>` : "") + zmiana(p.fz, kier)).join(" ");
    return (w100 ? `<div class="leg3"><i></i>Force at 100 ms<span>${zm}</span></div>` : "") + `<svg class="wyk" viewBox="0 0 ${W} ${H}" role="img" aria-label="Wyniki w kolejnych testach">`
      + `<rect class="wtlo" x="0" y="0" width="${W}" height="${H - 18}" rx="4"/>${h}${t}</svg>`;
  }
  // osadzenie w tabeli (ASH): jeden wiersz z nazwami stref, każda w swoim kolorze, strefa wyniku podświetlona;
  // przy lewej i prawej stronie w strefie stoi L / P
  function strefy(m, gdzie) {
    if (!(m.strefy || []).length || !gdzie.some((g) => g.s)) return "";
    return `<div class="stf" role="group" aria-label="Strefa wyniku">` + m.strefy.map((z) => {
      const tu = gdzie.filter((g) => g.s === z.n);
      return `<span class="${tu.length ? "tu" : ""}" style="--k:${esc(z.k)}">${esc(z.n)}`
        + tu.filter((g) => g.kto).map((g) => `<b class="${g.kl}">${g.kto}</b>`).join("") + `</span>`;
    }).join("") + `</div>`;
  }
  function htmlMetryka(m, test) {
    const cele = m.cele || [];
    const j = m.j ? `<small>${esc(m.j)}</small>` : "", klucz = test + "|" + m.nazwa, kr = S.kropka[test];
    const dzien = (d) => esc(dm(d) + (d.slice(0, 4) === S.d.testy.ostatni.slice(0, 4) ? "" : "." + d.slice(0, 4)));
    const ik = ikonaOpisu(m.nazwa, klucz), op = ik && S.opis === klucz ? `<div class="topis">${esc(OPISY[m.nazwa])}</div>` : "";
    if (m.typ === "lp") {
      const dni = [...new Set([...(m.L || []), ...(m.P || [])].map((p) => p.d))].sort(), ost = dni.includes(kr) ? kr : dni[dni.length - 1];
      const w = (lista, d) => (lista || []).find((p) => p.d === d);
      const strona = (kl, nazwa, p) => `<div><div class="str ${kl}">${nazwa}</div>`
        + `<span class="mv">${p ? liczba(p.v, m.dec) : "—"}${p ? j : ""}</span>${p && zmiana(p.zm, m.kier) || (dni.length > 1 && !m.s3 ? `<span class="zm">&nbsp;</span>` : "")}</div>`;
      return `<div class="met"><div class="mn">${esc(m.nazwa)}${ik}<span>${dzien(ost)}</span></div>${op}`
        + `<div class="lp">${strona("l", "Lewa", w(m.L, ost))}${strona("p", "Prawa", w(m.P, ost))}</div>`
        + strefy(m, [{ s: (w(m.L, ost) || {}).s, kto: "L", kl: "l" }, { s: (w(m.P, ost) || {}).s, kto: "P", kl: "p" }])
        + (m.s3 ? slupy3d([{ pkt: m.L || [], kol: "#8fbcff" }, { pkt: m.P || [], kol: "#f5a959" }], m.dec, cele, m.kier)
          : wykres([{ pkt: m.L || [], kol: "#8fbcff" }, { pkt: m.P || [], kol: "#f5a959" }].filter((s) => s.pkt.length), m.dec, null, [], test))
        + `</div>`;
    }
    // dotknięta kropka drugiego testu (Drop Jump przy Hop Test): nad wykresem stoi jego wynik
    const wDniu = (q) => q.pkt.find((x) => x.d === kr), g = wDniu(m) ? m : (m.inne || []).find(wDniu) || m;
    const p = m.pkt, o = wDniu(g) || p[p.length - 1], pasy = (m.strefy || []).some((z) => z.od) ? m.strefy : null;
    return `<div class="met"><div class="mn">${esc(g.nazwa)}${ik}<span>${dzien(o.d)}</span></div>${op}`
      + `<div class="mw"><span class="mv">${liczba(o.v, m.dec)}${j}</span>${zmiana(o.zm, m.kier)}</div>`
      + (g.pkt.some((x) => x.dop) ? `<div class="mdop">${esc(o.dop || "") || "&nbsp;"}</div>` : "")
      + (pasy ? "" : strefy(m, [{ s: o.s }]))
      + (m.s3 ? slupy3d([{ pkt: p, kol: "#cfccc4" }], m.dec, cele, m.kier) : wykres([{ pkt: p, kol: "#cfccc4" }], m.dec, pasy, m.inne, test))
      + (m.uw ? `<div class="muw">${esc(m.uw)}</div>` : "") + `</div>`;
  }
  // „dowiedz się więcej” przy teście i przy metryce: RSI, RSI-mod i SJ słowami Filipa (2026-12-26)
  const F100 = " Biały punkt na słupku to siła po 100 ms: im wyżej, tym szybciej ją rozwijasz.";
  const OPISY = {
    CMJ: "Skok z zamachem w dół. Wysokość pokazuje siłę eksplozywną nóg.",
    "RSI-mod": "Wskaźnik biorący pod uwagę wysokość wyskoku i czas całego ruchu. Im wyższy skok i szybsze jego wykonanie, tym wskaźnik lepszy."
      + " Ocenia, jak „atletyczny” jest skok. Ważniejszy wskaźnik niż sama w sobie wysokość skoku.",
    SJ: "Test oceniający czyste możliwości koncentryczne ciała: tylko ruch w górę, bez hamowania (ekscentryki).",
    RSI: "Reactive Strength Index: wskaźnik oceniający, jak efektywnie staw skokowy oddaje energię w podłoże podczas krótkiego kontaktu. Im wyższy, tym lepszy."
      + " Bierze pod uwagę czas kontaktu i wysokość wyskoku: im krótszy czas kontaktu z podłożem, a wyższy skok, tym wyższy wskaźnik.",
    IMTP: "Ciągnięcie nieruchomej sztangi z całej siły. Pokazuje siłę maksymalną nóg. Wynik to wielokrotność masy ciała." + F100,
    "Ankle ISO push": "Pchanie z całej siły w nieruchomą przeszkodę, na jednej nodze. Pokazuje siłę łydki. Wynik to wielokrotność masy ciała." + F100,
    "Knee ISO push": "Pchanie z całej siły w nieruchomą przeszkodę, na jednej nodze. Pokazuje siłę wzorca push kolana. Wynik to wielokrotność masy ciała." + F100,
    "SL CMJ": "Skok z zamachem na jednej nodze. Pokazuje, ile wyskoku daje każda noga osobno.",
    ASH: "Nacisk wyprostowaną ręką na platformę. Pokazuje siłę barku/góry ciała w 3 różnych ustawieniach: I, Y i T.",
  };
  const IKONA_I = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">`
    + `<circle cx="12" cy="12" r="9.5"/><path d="M12 11.2v5.6M12 7.4v.1"/></svg>`;
  const ikonaOpisu = (nazwa, klucz) => !OPISY[nazwa] ? ""
    : `<button type="button" class="ti" data-act="opis" data-v="${esc(klucz)}" aria-expanded="${S.opis === klucz}"`
      + ` aria-label="Dowiedz się więcej: ${esc(nazwa)}">${IKONA_I}</button>`;
  // ASH (Filip 2026-12-27): progi I, Y i T w jednej tabeli, a w niej ostatni wynik lewej i prawej ręki; niżej RFD z celem
  function htmlAsh(a) {
    const tab = (rog, wiersze) => `<table class="ash"><tr><th>${rog}</th>${a.litery.map((q) => `<th>${esc(q.n)}</th>`).join("")}</tr>${wiersze}</table>`;
    const kto = (q, z) => ["L", "P"].filter((r) => q.s[r] === z.n).map((r) => `<b class="${r === "L" ? "l" : "p"}">${r}</b>`).join(" ");
    const rfd = (r, nazwa) => `<tr><td class="${r === "L" ? "l" : "p"}">${nazwa}</td>` + a.litery.map((q) => { const v = q.rfd[r];
      return v == null ? "<td>—</td>" : `<td${v >= a.cel ? ' class="ok"' : ""}>${v}${v >= a.cel ? " ✓" : ""}</td>`; }).join("") + "</tr>";
    return tab("N/kg", a.strefy.map((z, i) => `<tr><td><i style="background:${esc(z.k)}"></i>${esc(z.n)}</td>`
        + a.litery.map((q) => { const t = kto(q, z);
          return `<td${t ? ` class="tu" style="--k:${esc(z.k)}"` : ""}>${esc(q.progi[i].replace(/\./g, ",").replace(" – ", "–"))}${t ? `<span>${t}</span>` : ""}</td>`; }).join("") + "</tr>").join(""))
      + `<small>Siła na kilogram masy ciała</small>`
      + `<p><b>RFD</b> to tempo narastania siły: jak szybko rośnie w pierwszych 100 ms nacisku.<br><b>Cel: ${a.cel} N/s</b></p>`
      + (a.litery.some((q) => q.rfd.L != null || q.rfd.P != null) ? tab("N/s", rfd("L", "Lewa") + rfd("P", "Prawa")) : "");
  }
  function htmlOpis(k) {
    const m = k.metryki.find((x) => (x.strefy || []).some((z) => z.od)), pr = m && m.strefy.map((z) => z.od);
    const eur = k.eur;
    return `<div class="topis">${esc(OPISY[k.test])}${k.ash ? htmlAsh(k.ash) : ""}`
      + (eur ? `<p><b>EUR ${liczba(eur.v, 2)}</b> · ${esc(dm(eur.d))}<br>Najlepszy CMJ ÷ najlepszy SJ z tego samego dnia.`
        + ` Pokazuje, jak korzystasz z ekscentryki podczas generowania mocy.</p><table>`
        + eur.strefy.map((z) => `<tr${z.n === eur.s ? ' class="tu"' : ""}><td><i style="background:${esc(z.k)}"></i>${esc(z.n)}</td>`
          + `<td>${esc(z.z.replace("<", "poniżej").replace(">", "powyżej").replace(/\./g, ",").replace(" – ", "–"))}</td></tr>`).join("") + `</table>` : "")
      + (m ? `<table>` + m.strefy.map((z, i) => `<tr><td><i style="background:${esc(z.k)}"></i>${esc(z.n)}</td><td>`
        + (!i ? `poniżej ${liczba(pr[1], 1)}` : i === pr.length - 1 ? `od ${liczba(pr[i], 1)}` : `${liczba(pr[i], 1)}–${liczba(pr[i + 1], 1)}`) + `</td></tr>`).join("")
        + `</table><small>${m.zr ? "Strefy: " + esc(m.zr) : "Strefy orientacyjne"}</small>` : "") + `</div>`;
  }
  // RSI to jeden wykres (Filip 2026-12-26): nowszy test jest główny, drugi podpisany nazwą przy kropce
  const metryki = (k) => {
    if (k.test !== "RSI" || k.metryki.length < 2) return k.metryki;
    const ost = (m) => m.pkt[m.pkt.length - 1].d, [g, ...inne] = [...k.metryki].reverse().sort((a, b) => ost(b).localeCompare(ost(a)));
    return [{ ...g, inne }];
  };
  return { zmiana, metryki, htmlMetryka };
};

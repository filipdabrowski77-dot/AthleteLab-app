/* Powiadomienia na telefon trenera: włączenie jednym dotknięciem, pilnowanie, żeby serwer znał ten telefon, i otwarcie treningu
   z dotkniętego powiadomienia. Pokazuje je sw.js, wysyła /api/powiadom. iPhone: tylko w apce dodanej do ekranu głównego. */
"use strict";
window.APH_POWIADOM = (S, { pam, zapam, pobierz, odswiez, otworz, doHasla, rysuj }) => {
  const JEST = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const IPHONE = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const Z_IKONY = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
  let reg = null, sub = null, wiem = !JEST, leci = false, pilnuje = false, raz = 0, info = "";
  // system bywa, że nie odpowiada wcale (iPhone bez usługi powiadomień): każde pytanie ma koniec, a apka mówi, co się stało
  const wCzas = (p, sekund) => Promise.race([p, new Promise((_, nie) => setTimeout(() => nie(new Error("czas")), sekund * 1000))]);
  const koniec = (s) => s.endpoint.slice(-16);
  const bajty = (t) => Uint8Array.from(atob(t.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  const tekst = (b) => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const zapisz = () => reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bajty(S.start.push.klucz) });
  async function dopisz(s, proba) {
    const k = s.toJSON().keys;
    await pobierz("", { push: "wlacz", tel: { endpoint: s.endpoint, p256dh: k.p256dh, auth: k.auth }, proba });
    sub = s; S.start.push.tel.push(koniec(s));
  }

  /* pam("push"): 1 = włączone na tym telefonie, 0 = wyłączone albo „nie teraz” (zostaje na dole listy powiadomień) */
  const wlaczone = () => !!sub && S.start.push.tel.includes(koniec(sub));
  function wiersz(wLiscie) {
    if (!S.start || !S.start.push || !wiem || (!JEST && !IPHONE)) return "";
    const wl = wlaczone(), naStarcie = !!info || (!wl && pam("push") !== 0);
    if (naStarcie === wLiscie) return "";
    const zgoda = JEST ? Notification.permission : "", nie = wLiscie ? "" : `<button type="button" class="nie" data-act="p_nie" aria-label="Nie teraz">×</button>`;
    const w = (t, b = "") => `<div class="pwl"><span>${t}</span>${b}</div>`;
    if (info) return w(info, zgoda === "granted" && wl ? "" : `<button type="button" data-act="p_wlacz">Włącz</button>` + nie);
    if (wl) return w("Powiadomienia na tym telefonie", `<button type="button" data-act="p_wylacz">Wyłącz</button>`);
    if (!JEST) return w(Z_IKONY ? "Powiadomienia działają od iOS 16.4" : "Powiadomienia działają w apce z ekranu głównego: Udostępnij → Do ekranu głównego", nie);
    if (zgoda === "denied") return w("Powiadomienia są zablokowane: " + (IPHONE ? "Ustawienia → Powiadomienia → APH Coach" : "włącz je w ustawieniach przeglądarki"), nie);
    return w("Powiadomienie, gdy ktoś skończy trening", `<button type="button" data-act="p_wlacz"${leci ? " disabled" : ""}>${leci ? "Włączam…" : "Włącz"}</button>` + nie);
  }

  const NIE_UDALO = "Nie udało się włączyć. Spróbuj jeszcze raz.";
  function wlacz() {
    if (leci) return;
    if (!reg) { info = NIE_UDALO; rysuj(); pilnuj(); return; }
    leci = true; raz += 1; info = "";
    // iPhone pyta o zgodę tylko wtedy, gdy prośba idzie prosto z dotknięcia: przed nią na nic nie czekam
    wCzas(zapisz(), 60).then((s) => dopisz(s, true)).then(() => {
      zapam("push", 1); info = "Włączone. Zaraz przyjdzie próbne powiadomienie.";
      setTimeout(() => { info = ""; rysuj(); }, 12000);
    }, (e) => {
      if (e.kod === 401) return doHasla();
      info = e.kod ? e.message : Notification.permission === "denied" ? "" : NIE_UDALO;
    }).finally(() => { leci = false; rysuj(); });
    rysuj();
  }
  function wylacz() {
    const s = sub; if (!s) return;
    zapam("push", 0); sub = null; raz += 1; rysuj();
    pobierz("", { push: "wylacz", e: s.endpoint }).catch(() => {}).then(() => s.unsubscribe()).catch(() => {});       // bez zasięgu: adres i tak gaśnie
  }
  // po każdym pobraniu danych: telefon ma zgodę, a serwer go nie zna (nowe hasło, przeglądarka wymieniła adres), więc dopisuję go po cichu
  async function pilnuj() {
    const p = S.start && S.start.push;
    if (!JEST || !p || leci || pilnuje) return;
    pilnuje = true;
    const moja = raz;                                         // w międzyczasie włączone albo wyłączone: tamto jest nowsze
    try {
      reg = reg || await wCzas(navigator.serviceWorker.ready, 10);
      let s = await wCzas(reg.pushManager.getSubscription(), 5);
      const k = s && s.options && s.options.applicationServerKey;
      if (k && tekst(k) !== p.klucz) { await s.unsubscribe(); s = null; }
      const chce = pam("push") === 1 || (s && pam("push") !== 0);       // adres bez wpisu: zgoda przyszła, gdy apka już nie czekała
      if (moja === raz && chce && Notification.permission === "granted") {
        s = s || await wCzas(zapisz(), 30);
        if (!p.tel.includes(koniec(s))) await dopisz(s, false);
        zapam("push", 1);
      }
      if (moja === raz) sub = s;
    } catch (e) { /* następna próba przy kolejnym pobraniu danych */ }
    pilnuje = false;
    if (!wiem) { wiem = true; rysuj(); }
  }

  /* dotknięte powiadomienie: apka otwiera się na tym treningu. Klucz przychodzi w adresie (była zamknięta), w wiadomości od sw.js
     albo z jego notatki (iOS bywa, że wraca do otwartej apki bez jednego i drugiego) */
  let czeka = "", bylo = { k: "", t: 0 };
  async function doczeka() {
    for (let i = 0; i < 3 && czeka && S.start; i += 1) {
      if (otworz(czeka)) czeka = ""; else { await odswiez(); if (S.offline) break; }
    }
    if (S.start) czeka = "";                                  // niezalogowany: trening czeka na hasło
  }
  function odbierz(k) {
    if (!k || (k === bylo.k && Date.now() - bylo.t < 10000)) return;
    bylo = { k, t: Date.now() }; czeka = k; doczeka();
  }
  async function naWierzchu() {
    if (document.hidden) return;
    try {
      if (navigator.clearAppBadge) navigator.clearAppBadge().catch(() => {});
      const c = await caches.open("aph-push"), r = await c.match("/trener/_otworz"), d = r && await r.json();
      await c.delete("/trener/_licznik");
      if (d) { await c.delete("/trener/_otworz"); if (Date.now() - d.t < 60000) odbierz(d.k); }
    } catch (e) { /* bez pamięci */ }
  }
  if (JEST) {
    navigator.serviceWorker.addEventListener("message", (e) => { const d = e.data || {}; if (d.aph === "otworz") odbierz(d.k); else if (d.aph === "nowe" && S.start) odswiez(); });
    document.addEventListener("visibilitychange", naWierzchu); addEventListener("pageshow", naWierzchu);
  }
  const zAdresu = new URLSearchParams(location.search).get("o");
  if (zAdresu) history.replaceState(history.state, "", "/trener/");
  return { wiersz, pilnuj, doczeka, zajety: () => leci || !!czeka, czeka: () => czeka, start: () => { if (zAdresu) odbierz(zAdresu); }, adres: () => (sub ? sub.endpoint : ""),
    wyloguj: () => { const s = sub; sub = null; if (s) s.unsubscribe().catch(() => {}); },
    akcja: (a) => { if (a === "p_wlacz") wlacz(); else if (a === "p_wylacz") wylacz(); else { zapam("push", 0); info = ""; rysuj(); } } };
};

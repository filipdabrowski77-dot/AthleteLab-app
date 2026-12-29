/* Apka trenera otwiera się także bez zasięgu: strona z pamięci telefonu, a w niej ostatnio pobrane plany i testy.
   Najpierw sieć (świeża wersja), pamięć dopiero gdy sieć nie odpowiada. Danych (/api/) nie dotyka. */
const PAMIEC = "aph-trener-1";
const PLIKI = ["/trener/", "/trener/plan.txt", "/trener/app.js", "/trener/testy.js", "/trener/testy.css", "/trener/styl.css", "/trener/manifest.json", "/trener/ikona-180.png"];
self.addEventListener("install", (e) => { self.skipWaiting(); e.waitUntil(caches.open(PAMIEC).then((c) => c.addAll(PLIKI)).catch(() => {})); });
self.addEventListener("activate", (e) => e.waitUntil(caches.keys()
  .then((ks) => Promise.all(ks.filter((k) => k.startsWith("aph-trener-") && k !== PAMIEC).map((k) => caches.delete(k))))
  .then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url), p = u.pathname === "/trener" || u.pathname === "/trener/index.html" ? "/trener/" : u.pathname;
  if (e.request.method !== "GET" || u.origin !== location.origin || !PLIKI.includes(p)) return;
  const zPamieci = () => caches.open(PAMIEC).then((c) => c.match(p));
  e.respondWith(new Promise((ok) => {
    const t = setTimeout(() => zPamieci().then((r) => r && ok(r)), 3000);
    fetch(e.request).then((r) => { clearTimeout(t); if (r.ok) { const k = r.clone(); caches.open(PAMIEC).then((c) => c.put(p, k)); } ok(r); },
      () => { clearTimeout(t); zPamieci().then((r) => ok(r || Response.error())); });
  }));
});

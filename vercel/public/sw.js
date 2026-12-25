/* Link zawodnika: strona i komponent zostają w telefonie, żeby link otwierał się
   także bez zasięgu (Filip 2026-12-24: „link, który zawsze działa”).
   Zawsze najpierw sieć — świeża wersja; pamięć tylko wtedy, gdy sieć nie
   odpowiada. Zapytań /api/ nie dotyka: plan pamięta sama strona (localStorage),
   wpisy — komponent (kolejka w telefonie). */
const PAMIEC = "aph-zaw-1";
const SKORUPA = { "/": 1, "/panel.html": 1, "/aph-trener-180.png": 1 };

self.addEventListener("install", (e) => {
  self.skipWaiting();
  e.waitUntil(caches.open(PAMIEC).then((c) => c.addAll(["/", "/panel.html"])).catch(() => {}));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((ks) => Promise.all(ks.filter((k) => k !== PAMIEC).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
function zCzasem(req, ms) {
  return new Promise((ok, zle) => {
    const t = setTimeout(() => zle(new Error("czas")), ms);
    fetch(req).then((r) => { clearTimeout(t); ok(r); }, (err) => { clearTimeout(t); zle(err); });
  });
}
self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const u = new URL(req.url);
  if (u.origin === self.location.origin) {
    const klucz = u.pathname === "/index.html" ? "/" : u.pathname;
    if (!SKORUPA[klucz]) return;                       // /api/ i reszta: prosto do sieci
    e.respondWith(zCzasem(req, 6000).then((r) => {
      if (r && r.ok) { const kopia = r.clone(); caches.open(PAMIEC).then((c) => c.put(klucz, kopia)); }
      return r;
    }).catch(() => caches.open(PAMIEC).then((c) => c.match(klucz)).then((r) => r || Response.error())));
    return;
  }
  // czcionka: z pamięci, w tle odświeżana
  if (u.hostname === "fonts.googleapis.com" || u.hostname === "fonts.gstatic.com") {
    e.respondWith(caches.open(PAMIEC).then((c) => c.match(req).then((jest) => {
      const siec = fetch(req).then((r) => { if (r && (r.ok || r.type === "opaque")) c.put(req, r.clone()); return r; })
        .catch(() => jest || Response.error());
      return jest || siec;
    })));
  }
});

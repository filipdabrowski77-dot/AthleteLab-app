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
    .then((ks) => Promise.all(ks.filter((k) => k.startsWith("aph-zaw-") && k !== PAMIEC).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
function zCzasem(p, ms) {
  return new Promise((ok, zle) => {
    const t = setTimeout(() => zle(new Error("czas")), ms);
    p.then((r) => { clearTimeout(t); ok(r); }, (err) => { clearTimeout(t); zle(err); });
  });
}
// Z sieci tylko nasza strona i tylko cała: błąd serwera, obca strona albo urwana w połowie otwierały się zamiast dobrej
// kopii z telefonu i nie dało się trenować (symulacja 2026-12-29)
async function zSieci(req, klucz) {
  const r = await fetch(req), kopia = r.clone();
  const t = klucz.endsWith(".png") ? "" : await r.clone().text();
  if (!r.ok || !klucz.endsWith(".png") && !(/<\/html>\s*$/.test(t) && t.includes("streamlit:setComponentValue"))) throw new Error("nie ta strona");
  caches.open(PAMIEC).then((c) => c.put(klucz, kopia)).catch(() => {});
  return r;
}
self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const u = new URL(req.url);
  if (u.origin === self.location.origin) {
    const klucz = u.pathname === "/index.html" ? "/" : u.pathname;
    if (!SKORUPA[klucz]) return;                       // /api/ i reszta: prosto do sieci
    const siec = zSieci(req, klucz);
    e.waitUntil(siec.catch(() => {}));                 // wolna sieć: teraz kopia z telefonu, a świeża dochodzi na następny raz
    e.respondWith(zCzasem(siec, 6000).catch(() => caches.open(PAMIEC).then((c) => c.match(klucz)).then((r) => r || siec))
      .catch(() => Response.error()));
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

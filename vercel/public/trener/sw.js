/* Apka trenera otwiera się od razu, także bez zasięgu: cała strona leży w pamięci telefonu, a w niej ostatnio pobrane plany i testy.
   Nowa wersja dochodzi sama: telefon pobiera ją w tle w komplecie, każdy plik sprawdzony odciskiem, i dopiero wtedy zamienia
   (przechodzi na nią app.js: nowaWersja), więc plików dwóch wersji nigdy nie miesza. Danych (/api/) nie dotyka. */
const WERSJA = "36b10238c0", PLIKI = {"/trener/app.js": "sha256-W2+lJjmYMVPKQ33ujgWvi8Vejs2hs2dSjOXnfSvIWRI=", "/trener/ikona-180.png": "sha256-qoDQWFTlhL5HqSSXHcAyDmH5DLhpwv37VudZBKHS+5M=", "/trener/": "sha256-/OU4sGz2DRpCq5Xa0nM2JOHvEXW0nz4CcIol8YRom7I=", "/trener/manifest.json": "sha256-kDwiSKTMXDHgaQ3odx8DQ30GzvtlRvnLmrJjk0jPK0Y=", "/trener/metryki.js": "sha256-tXodCVgqCqe2aVXksehzkKk4ugntsJHU7wPu/FpxYBo=", "/trener/plan.txt": "sha256-2rU136hPSu1bCstkRd2wRjkGYDq4gd1E01j8OVU8Iks=", "/trener/plany.js": "sha256-PSlPTIxVmfqafREeMU24rGA8ZfhYEDOdLATBwLHYXMc=", "/trener/powiadom.js": "sha256-xmt9+C/T+lkbB80/bhC4O90yGTieMfz4eO1i5Xi2YH4=", "/trener/styl.css": "sha256-5Dg8a3RJzpXVgfQuO8+8+CCTpMAnVHCVpV3yABcl3VY=", "/trener/testy.css": "sha256-Z64432p0uS2Z5J6Hlo4PdzbdQHtggTwBmN1nLpJp1og=", "/trener/testy.js": "sha256-EfQb/FdBXgy37vbWFmFJHhojo/14xC1HOtjXfi7uttk=", "/trener/zmien.js": "sha256-Czs51wkUr6SQVWvT8nq9QaBtynIyYEtz7LisFKKm9e4="};                               // adres pliku → odcisk; wpisuje tools/telefon_trenera.py
const PAMIEC = "aph-trener-" + WERSJA;
self.addEventListener("install", (e) => { self.skipWaiting(); e.waitUntil(caches.open(PAMIEC).then((c) => c.addAll(Object.keys(PLIKI).map((p) => new Request(p, { cache: "reload", integrity: PLIKI[p] }))))); });
self.addEventListener("activate", (e) => e.waitUntil(caches.keys()
  .then((ks) => Promise.all(ks.filter((k) => k.startsWith("aph-trener-") && k !== PAMIEC).map((k) => caches.delete(k))))
  .then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url), p = u.pathname === "/trener" || u.pathname === "/trener/index.html" ? "/trener/" : u.pathname;
  if (e.request.method !== "GET" || u.origin !== location.origin || !PLIKI[p]) return;
  e.respondWith(caches.open(PAMIEC).then(async (c) => await c.match(p) || fetch(e.request).then((r) => { if (r.ok) c.put(p, r.clone()); return r; })).catch(() => fetch(e.request)));
});

/* Powiadomienia (/api/powiadom). Dla telefonu bez internetu Apple trzyma tylko jedno, zwykle ostatnie, więc każde niesie też
   wcześniejsze z tygodnia: d.n od najstarszego, a telefon dokłada te, których jeszcze nie pokazał. */
const czytaj = async (co, brak) => { try { const r = await (await caches.open("aph-push")).match("/trener/" + co); return r ? await r.json() : brak; } catch (e) { return brak; } };
const zapisz = async (co, v) => { try { await (await caches.open("aph-push")).put("/trener/" + co, new Response(JSON.stringify(v))); } catch (e) { /* bez pamięci */ } };
const okna = async () => (await self.clients.matchAll({ type: "window", includeUncontrolled: true })).filter((c) => new URL(c.url).pathname.startsWith("/trener"));
self.addEventListener("push", (e) => {
  let n = [];
  try { n = e.data.json().n.filter((x) => x && x.k && x.t); } catch (x) { /* nieczytelne: i tak coś pokazuję, bo za ciche powiadomienie Safari odbiera zgodę */ }
  const ostatnie = n.pop() || { k: "aph", t: "APH Coach", b: "Otwórz apkę: jest coś nowego." };
  const pokaz = (x) => self.registration.showNotification(x.t, { body: x.b || "", tag: x.k, data: { k: x.k }, icon: "/trener/ikona-180.png", lang: "pl" });
  e.waitUntil((async () => {
    const byly = await Promise.race([czytaj("_pokazane", []), new Promise((ok) => setTimeout(ok, 800, null))]);
    const brak = byly ? n.filter((x) => !byly.includes(x.k)) : [];
    for (const x of brak) await pokaz(x).catch(() => {});
    await pokaz(ostatnie);
    if (byly) await zapisz("_pokazane", [...new Set([ostatnie.k, ...brak.map((x) => x.k), ...byly])].slice(0, 200));
    const ile = await czytaj("_licznik", 0) + brak.length + 1;
    await zapisz("_licznik", ile);
    if (navigator.setAppBadge) await navigator.setAppBadge(ile).catch(() => {});
    for (const o of await okna()) o.postMessage({ aph: "nowe" });
  })());
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const k = String((e.notification.data || {}).k || ""), trening = k.includes("|"), adres = "/trener/" + (trening ? "?o=" + encodeURIComponent(k) : "");
  e.waitUntil((async () => {
    const notatka = trening ? zapisz("_otworz", { k, t: Date.now() }) : null, o = (await okna())[0];
    if (o && trening) o.postMessage({ aph: "otworz", k });
    await (o ? o.focus().catch(() => self.clients.openWindow(adres)) : self.clients.openWindow(adres));
    await notatka;
  })());
});

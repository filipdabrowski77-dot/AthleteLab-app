/* Apka trenera otwiera się także bez zasięgu: strona z pamięci telefonu, a w niej ostatnio pobrane plany i testy.
   Najpierw sieć (świeża wersja), pamięć dopiero gdy sieć nie odpowiada. Danych (/api/) nie dotyka. */
const PAMIEC = "aph-trener-3";
const PLIKI = ["/trener/", "/trener/plan.txt", "/trener/app.js", "/trener/zmien.js", "/trener/powiadom.js", "/trener/metryki.js", "/trener/testy.js", "/trener/testy.css", "/trener/styl.css", "/trener/manifest.json", "/trener/ikona-180.png"];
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

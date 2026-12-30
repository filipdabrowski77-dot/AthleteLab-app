"""Apka trenera na telefonie (vercel/trener): to, co zna tylko komputer Filipa.

Plany i wykonanie leżą w Supabase, więc telefon czyta je sam. Wyników testów i pozycji „Praca” z TO DO Personal Dashboardu
tam nie ma — ta apka wysyła je do dokumentu `trener_telefon`, gdy coś się zmieni (wątek w app.py, obok wyników na linkach).

Filip 2026-12-29: „wyniki może nie wszystkie, tylko rozwijana lista: główna performance i asymetrie w rozwijanej”. Metryki
liczy testy_link.dla_osoby (te same liczby co na laptopie i u podopiecznego), tu dochodzą testy siły dwójek i asymetrie.

Filip 2026-12-30: „te najważniejsze w danych testach rozwinięte”, „okienko wyboru metryki w każdym teście”. Najważniejsze
to stałe wiersze testu z laptopa (w CMJ sześć, które zawsze bierze), a do okienka idzie cały katalog VALD (`_katalog`).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

from . import testy_link

KLUCZ = "trener_telefon"
KLUCZ_M = "trener_telefon_metryki"     # „Wybierz metrykę”; osobno, bo jest duży, a o `trener_telefon` telefon pyta co dwie minuty
_ILE_TESTOW = 999     # na wykresach wszystkie dni testów (Filip 2026-12-25), na linku podopiecznego ostatnie 12
_ILE_DNI = 4           # tyle ostatnich dni w tabeli asymetrii mieści się na telefonie
# kolejność zakładek Performance testing (Filip 2026-12-25)
_WYBOR = [
    ("CMJ", [("CMJ", "jh", None), ("CMJ", "rsimod", None)]),
    ("SL CMJ", [("SLJ", "jh", None), ("SLJ", "rsimod", None)]),
    ("SJ", [("SJ", "jh", None)]),
    ("RSI", [("HJ", "rsi", "Hop Test · RSI"), ("DJ", "rsi", "Drop Jump · RSI")]),
    ("SL Hop Test", [("SLHJ", "rsi", None)]),
    ("IMTP", [("IMTP", "pfbw", None)]),
    ("Squat ISO", [("ISOSQT", "pfbw", None)]),
    ("Ankle ISO push", [("RSAIP", "pfbw", None)]),
    ("Knee ISO push", [("RSKIP", "pfbw", None)]),
    ("ASH", [("SHLDISOI", "pfkg", "ASH I · Peak Force"), ("SHLDISOY", "pfkg", "ASH Y · Peak Force"),
             ("SHLDISOT", "pfkg", "ASH T · Peak Force")]),
    ("Hamstring 90/20", [("SLHNTI", "pfmax", None)]),
    ("Hamstring 90/90", [("SLHNNI", "pfmax", None)]),
    ("Broad Jump", [("BJ", "bj", None)]),
    ("SL Broad Jump", [("SLBJ", "bj", None)]),
]
# kolejność kafelków pod głównym wynikiem: przy RSI najpierw czas kontaktu i wysokość, w CMJ Countermovement Depth ostatnie
_KOLEJ = {"rsi5": 1, "ctk": 2, "jh": 3, "cmd": 9}
_ETYKIETY = {("HJ", "rsi"): "RSI · najlepszy hop", ("HJ", "rsi5"): "RSI · średnia z 5"}
_WSKAZNIKI = {"SJ": ("eur", "SJ", "EUR_ZONES"), "IMTP": ("dsi", "IMTP", "DSI_ZONES")}
_DIP = {False: "SJ z dipem", None: "dip niesprawdzony"}


def _wskaznik(dane: dict, czeka: set, wid: str, typ: str, tabela: str) -> list[dict]:
    """EUR w dniach SJ albo DSI w dniach IMTP: te same dni, liczby i strefy co na dole profilu na laptopie."""
    from . import pt_dane
    w = next((x for x in dane["wskazniki"] if x["id"] == wid), None)
    if not w:
        return []
    cmj, czysty = w.get("cmj_dzien") or {}, w.get("czysty") or {}      # CMJ do DSI bywa z innego dnia niż IMTP
    obce = {t: set((dane["testy"].get(t) or {}).get("inna_masa") or []) for t in (typ, "CMJ")}
    pkt = testy_link.punkty(w["v"], w.get("zm"), w["dec"], czeka | obce[typ] | {d for d in w["v"] if cmj.get(d, d) in obce["CMJ"]}, ile=_ILE_TESTOW)
    strefy = testy_link.tabela_stref(tabela)
    for p in pkt:
        z = cmj.get(p["d"])
        p["dop"] = " · ".join(x for x in (pt_dane._strefa(w["v"][p["d"]], strefy, w["dec"]), _DIP.get(czysty.get(p["d"], True)),
                                          z and f"CMJ z {z[8:]}.{z[5:7]}") if x)
    return [{"kod": typ, "id": wid, "nazwa": w["nazwa"], "et": w["nazwa"], "j": w["j"], "dec": w["dec"], "kier": w["kier"], "typ": "v", "pkt": pkt}] if pkt else []


def _asymetrie(dane: dict, typy: list, czeka: set) -> list[dict]:
    """Asymetrie bloku: [{nazwa, prog, v: [{d, v}]}], minus = lewa. Przy teście na jednej nodze różnica głównej metryki."""
    out = []
    for typ, wid in typy:
        t = dane["testy"].get(typ)
        if not t or typ + ":as" in dane["ukryte"]:          # IMTP bez asymetrii u tych, którym Filip jej nie włączył
            continue
        obce = set(t.get("inna_masa") or []) | czeka
        for w in t["wiersze"]:
            v = w["v"] if w["typ"] == "asym" else w["as"] if w["typ"] == "lp" and w["id"] == wid else {}
            v = [{"d": d, "v": round(float(x), 1)} for d, x in sorted(v.items()) if x is not None and d not in obce]
            if v and not any(a["nazwa"] == w["nazwa"] and a["test"] == t["nazwa"] for a in out):
                out.append({"nazwa": w["nazwa"], "test": t["nazwa"], "prog": w.get("prog") or 10, "v": v[-_ILE_DNI:]})
    return out


def _bloki(dane: dict) -> list[tuple]:
    """(nazwa bloku, kody testów, główne metryki): najpierw testy z Przeglądu, potem „Loaded Jump” i „More tests”."""
    inne = [(dane["testy"][typ]["nazwa"], [typ], [(typ, x, None) for x in dane["testy"][typ]["kafel"] if x[:2] != "a:"]) for typ in dane["poza"]]
    return [(t, list(dict.fromkeys(x[0] for x in l)), l) for t, l in _WYBOR] + inne


def _reszta(dane: dict, kody: list, glowne: list) -> list[tuple]:
    """Pozostałe stałe wiersze testu z laptopa. EUR i DSI dokłada `_wskaznik`."""
    out, juz = [], {x[:2] for x in glowne}
    for typ in kody:
        t = dane["testy"].get(typ) or {"wiersze": []}
        w = [x for x in t["wiersze"] if x["typ"] not in ("asym", "strefy") and not x.get("tylko") and (typ, x["id"]) not in juz]
        for x in sorted(w, key=lambda x: _KOLEJ.get(x["id"], 5)):
            et = _ETYKIETY.get((typ, x["id"]), x["nazwa"])
            out.append((typ, x["id"], f"{t['nazwa']} · {et}" if len(kody) > 1 else et))
    return out


def _dane(vald: str, plec: str) -> tuple[dict, set]:
    """Performance testing osoby i dni, które czekają na sprawdzenie."""
    from . import pt_dane
    dane = pt_dane.zbuduj(vald, strefy_rsi=testy_link._strefy_rsi(plec), strefy_eur=testy_link.tabela_stref("EUR_ZONES"),
                          plec={"male": "M", "female": "K"}.get((plec or "").lower()))
    return dane, pt_dane.do_sprawdzenia(vald, dane)


def osoba(vald: str, plec: str = "") -> dict | None:
    """Testy jednej osoby (nazwa jak w VALD): główny wynik, pozostałe stałe metryki i asymetrie."""
    dane, czeka = _dane(vald, plec)
    bloki, testy = _bloki(dane), []
    karty = lambda co: {k["test"]: k for k in (testy_link.dla_osoby(vald, plec, co, _ILE_TESTOW) or {"testy": []})["testy"]}      # noqa: E731
    glowne, reszta = karty([(t, l) for t, _, l in bloki]), karty([(t, _reszta(dane, kody, l)) for t, kody, l in bloki])
    for t, kody, l in bloki:
        k = {"nazwa": "", "metryki": [], **glowne.get(t, {}), "test": t}
        k["wiecej"] = [{**m, **{s: [{x: v for x, v in p.items() if x not in ("f", "fz", "fn")} for p in m[s]] for s in ("pkt", "L", "P") if s in m}}
                       for m in reszta.get(t, {}).get("metryki", [])]                       # siła w 100 ms stoi już przy Peak Force
        if t in _WSKAZNIKI:
            k["wiecej"] += _wskaznik(dane, czeka, *_WSKAZNIKI[t])
        for m in (*k["metryki"], *k["wiecej"]):
            m["et"] = _ETYKIETY.get((m["kod"], m["id"]), m["et"])
        if t == "SJ" and k["metryki"]:                                                      # najlepszy SJ dnia, ale z dipem: widać to od razu
            czysty = next(x for x in dane["testy"]["SJ"]["wiersze"] if x["id"] == "jh")["czysty"]
            for p in k["metryki"][0]["pkt"]:
                if _DIP.get(czysty.get(p["d"])):
                    p["dop"] = _DIP[czysty.get(p["d"])]
        k["asym"] = _asymetrie(dane, [x[:2] for x in l] or [(kody[0], "")], czeka)
        dni = [p["d"] for m in (*k["metryki"], *k["wiecej"]) for s in ("pkt", "L", "P") for p in m.get(s, ())] + [p["d"] for a in k["asym"] for p in a["v"]]
        if not dni:
            continue
        # w bloku z kilku testów (RSI, ASH) nagłówki i okienko metryk idą po testach; ostatnia liczba: ile metryk jest do wyboru
        k.update(ostatni=max(dni), kody=[[x, dane["testy"][x]["nazwa"], len(dane["testy"][x]["katalog"])] for x in kody if x in dane["testy"]])
        if kody[0] in dane["poza"]:
            k["inny"] = True
        testy.append(k)
    return {"ostatni": max(k["ostatni"] for k in testy), "testy": testy} if testy else None


def _katalog(vald: str, plec: str = "") -> dict:
    """„Wybierz metrykę” z laptopa, te same liczby: {kod testu: {dni, m: [[nazwa, grupa, jednostka, miejsca, kierunek, wyniki, zmiany, asymetria]]}}.
    Listy idą w kolejności dni, a przy teście na jednej nodze wyniki i zmiany to [lewa, prawa]. Metryki, które laptop ma tylko
    pod „Więcej”, dochodzą do swojej grupy: wynik na kilogram tuż pod tą samą metryką w N, masa ciała na koniec; te, które VALD
    ma pod prawie tą samą nazwą i z tymi samymi liczbami („… / BM”), już nie, żeby nie stały dwa razy."""
    dane, czeka = _dane(vald, plec)
    out = {}
    for typ, t in dane["testy"].items():
        obce = set(t.get("inna_masa") or []) | czeka
        dni = [d for d in t["dni"] if d not in obce]

        def lista(v, dec):
            return [None if v.get(d) is None else round(float(v[d]), dec) if dec else round(v[d]) for d in dni]

        def wpis(m, grupa):
            n = ("L", "P") if "L" in m else ("",)
            w, z = [], []
            for s in n:
                p = {x["d"]: x for x in testy_link.punkty(m[s or "v"], m.get("zm" + s), m["dec"], obce, ile=_ILE_TESTOW)}
                w.append(lista({d: x["v"] for d, x in p.items()}, m["dec"]))
                z.append(lista({d: x["zm"] for d, x in p.items()}, 1))
            return [m.get("nazwa") or m["id"], grupa, m["j"], m["dec"], m["kier"], *((w, z) if len(n) > 1 else (w[0], z[0])), lista(m.get("a") or m.get("as") or {}, 1)]
        # katalog trzyma listy po dniach, wiersze z „Więcej” słowniki
        kat = [{**m, **{x: dict(zip(t["dni"], m[x])) for x in ("v", "zm", "L", "P", "zmL", "zmP", "a", "as") if x in m}} for m in t["katalog"]]
        ma = {(m["id"], m["j"]) for m in kat} | {(w["nazwa"], w["j"]) for w in t["wiersze"]}
        wiecej = [w for w in t.get("wiecej") or [] if w["typ"] != "asym" and (w["nazwa"], w["j"]) not in ma]
        m = [wpis(x, x["gr"]) for x in kat]
        rdzen = lambda n: re.sub(r"\W", "", n.lower()).removesuffix("bm")       # noqa: E731
        for w in wiecej:
            nowa, grupy = wpis(w, ""), [x[1] for x in m]
            if any(x[2] == nowa[2] and x[5] == nowa[5] and rdzen(x[0]) == rdzen(nowa[0]) for x in m):
                continue
            gdzie = next((i for i, x in enumerate(m) if x[0] == w["nazwa"]), None)
            if gdzie is None:                                 # bez bliźniaczki: grupa z pierwszego słowa nazwy, inaczej ostatnia
                g = w["nazwa"].split()[0]
                gdzie = max((i for i, x in enumerate(grupy) if x == g), default=len(m) - 1)
            nowa[1] = grupy[gdzie] if m else "Other"
            m.insert(gdzie + 1, nowa)
        if dni and m:
            out[typ] = {"dni": dni, "m": m}
    return out


def zbierz() -> tuple[dict, dict]:
    """(dokument dla telefonu, katalog metryk każdej osoby)"""
    from . import profiles
    from .shell import _todo_dashboardu
    osoby, katalog = {}, {}
    for n in sorted(testy_link._lista()):
        plec = (profiles.get_profile(n) or {}).get("sex") or ""
        w = osoba(n, plec)
        if w:
            osoby[n], katalog[n] = w, _katalog(n, plec)
    return {"osoby": osoby, "zadania": _todo_dashboardu()}, katalog


_ostatni = None


def dopilnuj() -> bool:
    """Wątek apki trenera woła to co chwilę: zmieniły się testy, ustalenia o próbach, profile albo TO DO → świeży dokument.
    True, gdy wysłał. Tylko na komputerze z biblioteką testów i tylko w przestrzeni Filipa."""
    global _ostatni
    from . import library, pt_dane, store
    from .shell import _todo_dashboardu
    if library.LIBRARY_DIR != library._LOCAL_DIR or not store.enabled() or store.workspace() or store.tylko_plany():
        return False
    z = testy_link._znak()
    znak = (*z[:3], z[-1], json.dumps(_todo_dashboardu(), ensure_ascii=False))      # z[-2] to plany, tu bez znaczenia
    if znak == _ostatni or not testy_link._lista():
        return False
    (dok, katalog), byl = zbierz(), store.kv_get(KLUCZ) or {}
    dok["metryki"] = hashlib.md5(json.dumps(katalog, sort_keys=True).encode()).hexdigest()[:10]
    nowe = bool(dok["osoby"]) and any(dok[k] != byl.get(k) for k in dok)
    if nowe:
        if dok["metryki"] != byl.get("metryki"):             # katalog przed odciskiem: telefon sięga po niego, gdy zobaczy nowy odcisk
            store.kv_put(KLUCZ_M, {"h": dok["metryki"], "progi": pt_dane._PROG_ASYM, "osoby": katalog})
        store.kv_put(KLUCZ, {**dok, "kiedy": datetime.now().isoformat(timespec="minutes")})
    _ostatni = znak
    return nowe

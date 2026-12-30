"""Wybrane wyniki testów na link zawodnika — kafelek „Performance tests”.

Filip 2026-12-24: zawodnik widzi na telefonie najważniejsze metryki po kolei —
CMJ, SJ, RSI, IMTP, SL CMJ lewa/prawa: aktualny wynik, zmiana w % do poprzedniego
testu (jak w aplikacji) i mały wykres wyników w czasie. Bez asymetrii.

Link (Vercel) nie ma biblioteki VALD, więc gotowe liczby liczy aplikacja
trenera (`opublikuj`) i zapisuje do dokumentu `testy_link`; link tylko je
czyta (`czytaj`). Liczby są te same co w Performance testing (pt_dane) —
z tymi samymi wyłączeniami prób i dni.

Od 2026-12-26 wyniki ma każda osoba z listy Performance testing, która ma plan
(Filip: „natywnie dodajesz testy każdej osoby, tylko zmienia się plan”). Apka na
komputerze trenera sama je odświeża (`dopilnuj`, wątek w app.py), gdy zmienią się
testy, ustalenia o próbach, profile albo plany. Dzień z próbą, która odstaje,
czeka na sprawdzenie (`pt_dane.do_sprawdzenia`).
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import date

from .library import LIBRARY_DIR

_KLUCZ = "testy_link"
_PLIK = LIBRARY_DIR / "testy_link.json"
# bloki kafelka w kolejności Filipa: CMJ, SJ, RSI, IMTP, SL CMJ; po IMTP dwa ISO push (2026-12-26), na końcu ASH (bark)
# (tytuł bloku, [(test pt_dane, wiersz, nazwa metryki albo None = jak w pt_dane)])
_WYBOR = [
    ("CMJ", [("CMJ", "jh", None), ("CMJ", "rsimod", None)]),
    ("SJ", [("SJ", "jh", None)]),
    ("RSI", [("HJ", "rsi", "Hop Test"), ("DJ", "rsi", "Drop Jump")]),
    ("IMTP", [("IMTP", "pfbw", None)]),
    ("Ankle ISO push", [("RSAIP", "pfbw", None)]),
    ("Knee ISO push", [("RSKIP", "pfbw", None)]),
    ("SL CMJ", [("SLJ", "jh", None), ("SLJ", "rsimod", None)]),
    ("ASH", [("SHLDISOI", "pfkg", "ASH I · Peak Force"), ("SHLDISOY", "pfkg", "ASH Y · Peak Force"),
             ("SHLDISOT", "pfkg", "ASH T · Peak Force")]),
    ("Broad Jump", [("BJ", "bj", None)]),               # mierzone taśmą (Filip 2026-12-27)
    ("SL Broad Jump", [("SLBJ", "bj", None)]),
]
_ILE_DNI = 12     # tyle ostatnich dni testów na wykresie
_ASH = ("SHLDISOI", "SHLDISOY", "SHLDISOT")
_SLUPKI = ("IMTP", "ISOSQT", "RSAIP", "RSKIP", "SLHNTI", "SLHNNI", *_ASH)      # testy siły: słupki 3D jak na Przeglądzie


def _klucz_osoby(osoba: str, folder: str = "") -> str:
    """Osoba w sensie linku: nazwa + folder (dwie osoby o tym samym nazwisku
    w różnych klubach nie mogą zobaczyć swoich wyników)."""
    return f"{(osoba or '').strip().lower()}|{(folder or '').strip().lower()}"


def _wczytaj() -> dict:
    from . import store
    if store.enabled():
        return store.kv_get(_KLUCZ) or {}
    try:
        return json.loads(_PLIK.read_text(encoding="utf-8"))
    except Exception:
        return {}


def czytaj(plan: dict) -> dict | None:
    """Wyniki osoby z planu dla linku albo None. Nigdy nie rzuca — link ma
    działać także wtedy, gdy dokumentu z testami nie da się przeczytać."""
    try:
        osoby = _wczytaj().get("osoby") or {}
        klucz = _klucz_osoby(plan.get("athlete") or "", plan.get("group") or "")
        # po zmianie folderu: ten sam plan tej samej osoby (2026-12-24: kafelek znikał)
        w = osoby.get(klucz) or next(
            (v for k, v in osoby.items() if k.split("|")[0] == klucz.split("|")[0]
             and plan.get("id") and plan["id"] in (v.get("plany") or [])), None)
        return w if isinstance(w, dict) and w.get("testy") else None
    except Exception:
        return None


def _strefy_rsi(plec: str) -> list:
    """Tabela stref RSI ta sama co w panelu: RSI_ZONES_MALE / RSI_ZONES_FEMALE z app.py."""
    return tabela_stref("RSI_ZONES_FEMALE" if (plec or "").lower() in ("female", "k") else "RSI_ZONES_MALE")


def tabela_stref(naz: str) -> list:
    """Tabela stref z app.py (RSI_ZONES_*, EUR_ZONES, DSI_ZONES). app.py to skrypt
    Streamlita — nie da się go zaimportować, czytam samą tabelę."""
    import ast
    import pathlib
    import re
    try:
        src = (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
        return ast.literal_eval(re.search(r"^" + naz + r" = (\[.*?^\])", src, re.S | re.M).group(1))
    except Exception:
        return []


def _opis_ash(testy: dict, czeka: set) -> dict:
    """„Dowiedz się więcej” przy ASH (Filip 2026-12-27: „tabelka I Y T z progami, przejrzysta”, „RFD cel 500”): progi
    każdej litery, a z jej ostatniego dnia strefa i RFD lewej i prawej ręki. Bez masy ciała same progi."""
    from . import pt_dane
    litery = []
    for typ in _ASH:
        t = testy.get(typ) or {}
        w = {x["id"]: x for x in t.get("wiersze") or []}
        pf, rfd = w.get("pfkg") or {}, w.get("rfd100") or {}
        obce = czeka | set(t.get("inna_masa") or [])
        d = max((d for r in "LP" for d, x in (pf.get(r) or {}).items() if x is not None and d not in obce), default="")
        v = {r: (rfd.get(r) or {}).get(d) for r in "LP"}
        litery.append({"n": typ[-1], "progi": [z["label"] for z in pt_dane._strefy_ash(typ)],
                       "s": {r: (pf.get("strefa" + r) or {}).get(d) for r in "LP"},
                       "rfd": {r: round(x) if x is not None else None for r, x in v.items()}})
    return {"strefy": [{"n": z["name"], "k": z["color"]} for z in pt_dane._strefy_ash(_ASH[0])],
            "litery": litery, "cel": pt_dane._CEL_RFD}


def punkty(v: dict, zm: dict | None, dec: int, obce: set, strefa: dict | None = None, ile: int = _ILE_DNI) -> list:
    dni = [d for d in sorted(v) if v[d] is not None and d not in obce]
    wszystkie = [d for d in sorted(v) if v[d] is not None]
    p = []
    for d in dni[-ile:]:
        i = wszystkie.index(d)
        # zmiana tylko do poprzedniego dnia tej samej osoby
        z = (zm or {}).get(d) if i and wszystkie[i - 1] not in obce else None
        p.append({"d": d, "v": round(float(v[d]), dec),
                  "zm": round(float(z), 1) if z is not None else None})
        if (strefa or {}).get(d):
            p[-1]["s"] = strefa[d]
    return p


def dla_osoby(vald: str, plec: str = "", wybor: list | None = None, ile: int = _ILE_DNI) -> dict | None:
    """Karty testów osoby (nazwa jak w VALD) z danych Performance testing; wybor, ile: inne bloki i liczba dni (telefon trenera)."""
    from . import pt_dane
    rsi_tab, eur_tab = _strefy_rsi(plec), tabela_stref("EUR_ZONES")
    if not (rsi_tab and eur_tab):        # bez app.py obok strefy znikały z linku po cichu (2026-12-26)
        raise RuntimeError("brak tabel stref RSI i EUR — uruchom z katalogu z app.py")
    dane = pt_dane.zbuduj(vald, strefy_rsi=rsi_tab, strefy_eur=eur_tab,
                          plec={"male": "M", "female": "K"}.get((plec or "").lower()))
    testy = dane.get("testy") or {}
    tabele = dane.get("strefy") or {}
    czeka = pt_dane.do_sprawdzenia(vald, dane)

    out = []
    for tytul, wiersze in wybor or _WYBOR:
        met, nazwy = [], []
        for typ, wid, nazwa in wiersze:
            t = testy.get(typ)
            w = t and next((w for w in t["wiersze"] if w["id"] == wid), None)
            if not w or w["typ"] == "asym":
                continue
            # dni, w których na platformie stał ktoś inny — nie wynik tej osoby; i dni do sprawdzenia
            obce = set(t.get("inna_masa") or []) | czeka
            m = {"nazwa": nazwa or w["nazwa"], "j": w["j"], "dec": w["dec"], "kier": w["kier"]}
            if wybor:                        # telefon trenera: z którego testu i wiersza jest metryka i jak nazywa się na laptopie
                m.update(kod=typ, id=wid, et=w["nazwa"])
            # osadzenie w tabeli stref (RSI, ASH), od najniższej; RSI z progami — strefy są tłem wykresu
            tab = tabele.get(w.get("strefy") or "")
            # (strefy RSI są inne dla kobiet i mężczyzn: bez płci w profilu ich nie pokazuję)
            if isinstance(tab, list) and tab and (plec or wid != "rsi"):
                m["strefy"] = [{"n": z["name"], "k": z["color"]} for z in sorted(
                    tab, key=lambda z: (z.get("lo") is not None, z.get("lo") or 0))]
                if wid == "rsi":
                    for z in m["strefy"]:
                        z["od"] = next(x["lo"] for x in tab if x["name"] == z["n"])
                    # progi dla kobiet nie mają publikacji (komentarz przy RSI_ZONES_FEMALE w app.py)
                    m["zr"] = "" if (plec or "").lower() in ("female", "k") else "Flanagan, 2025"
            if w["typ"] == "lp":
                m.update(typ="lp", L=punkty(w["L"], w.get("zmL"), w["dec"], obce, w.get("strefaL"), ile),
                         P=punkty(w["P"], w.get("zmP"), w["dec"], obce, w.get("strefaP"), ile))
                if not (m["L"] or m["P"]):
                    continue
            else:
                # RSI: zmiana w % zawsze (Filip 2026-12-26), także gdy skrzynia w Drop Jumpie była inna
                zm = pt_dane._zmiany(w["v"], w["dec"])[0] if wid == "rsi" else w.get("zm")
                m.update(typ="v", pkt=punkty(w["v"], zm, w["dec"], obce, w.get("strefa"), ile))
                if not m["pkt"]:
                    continue
                # Drop Jump z różnych skrzyń: pod wykresem stoi, z jakiej skrzyni był wynik
                sk = {p["d"]: (w.get("skrzynia") or {}).get(p["d"]) for p in m["pkt"]}
                wys = {d: f"{max(x):g}" for d, x in sk.items() if x}
                if len(set(wys.values())) > 1:
                    m["uw"] = "Skrzynia: " + ", ".join(
                        f"{d[8:10]}.{d[5:7]} {h} cm" for d, h in sorted(wys.items()))
                if w.get("n"):                    # IMTP: obok × masy ciała także N
                    for p in m["pkt"]:
                        n = w["n"].get(p["d"])
                        if n:
                            p["dop"] = f"{n:.0f} N"
                for p in m["pkt"]:                # RSI: czas kontaktu i wysokość tego samego skoku (Filip 2026-12-26)
                    sk = (w.get("skok") or {}).get(p["d"])
                    if sk and None not in sk:
                        p["dop"] = f"{sk[0]:.0f} ms · {sk[1]:.1f} cm".replace(".", ",")
            if typ in _SLUPKI:       # progi z tabeli testu w kolorach stref; Level 1 i 2 to dla zawodnika „cel”
                m.update(s3=True, cele=pt_dane.podpisy_progow(w, nazwy=typ in _ASH))
            f100 = typ in _SLUPKI and next((x for x in t["wiersze"] if x["id"] == "f100"), None)
            if f100:
                # w 100 ms: × masy ciała, N i zmiana od poprzedniego testu (Filip 2026-12-26)
                for k, noga in (("pkt", ""), ("L", "L"), ("P", "P")):
                    if not m.get(k):
                        continue
                    n = f100.get("n") or {}
                    n = (n.get(noga) or {}) if noga else n
                    w100 = {q["d"]: q for q in punkty(f100[noga or "v"], f100.get("zm" + noga), w["dec"], obce, ile=ile)}
                    for p in m[k]:
                        if p["d"] in w100:
                            p.update(f=w100[p["d"]]["v"], fz=w100[p["d"]]["zm"], fn=round(n[p["d"]]) if n.get(p["d"]) else None)
            met.append(m)
            nazwy.append(t["nazwa"])
        if met:
            dni = sorted({p["d"] for m in met for k in ("pkt", "L", "P") for p in m.get(k) or []})
            # podtytuł = pełna nazwa testu, gdy blok to jeden test i mówi coś więcej niż tytuł
            pod = nazwy[0] if len(set(nazwy)) == 1 and tytul.lower() not in nazwy[0].lower() else ""
            out.append({"test": tytul, "nazwa": pod, "ostatni": dni[-1], "metryki": met})
            # EUR w opisie SJ: najlepszy CMJ ÷ SJ z tego samego dnia (tak liczy pt_dane), więc wyższy CMJ
            # za dwa tygodnie go nie zmieni; SJ z dipem to nie jest czysty SJ — ten dzień się nie liczy
            eur = tytul == "SJ" and next((x for x in dane.get("wskazniki") or [] if x["id"] == "eur"), None)
            obce = czeka | {d for k in ("SJ", "CMJ") for d in (testy.get(k) or {}).get("inna_masa") or []}
            dni = [d for d, x in (eur["v"] if eur else {}).items()
                   if x is not None and d not in obce and (eur.get("czysty") or {}).get(d) is not False]
            if dni:
                d = max(dni)
                out[-1]["eur"] = {"d": d, "v": round(float(eur["v"][d]), 2), "s": eur["strefa"][d],
                                  "strefy": [{"n": z["name"], "k": z["color"], "z": z["label"]} for z in eur_tab]}
            if tytul == "ASH":
                out[-1]["ash"] = _opis_ash(testy, czeka)
    if not out:
        return None
    return {"ostatni": max(k["ostatni"] for k in out), "testy": out}


def _lista() -> set:
    """Osoby z Performance testing, czyli te w bibliotece testów. Nie pt_osoby.json:
    tam są tylko osoby z ustaleniami o próbach („nie licz”)."""
    from .library import get_athletes_summary
    return {a["name"] for a in get_athletes_summary()}


def zbierz() -> dict:
    """Dokument dla linków: każda osoba z Performance testing, która ma plan."""
    from . import profiles
    from .training import _load_all
    lista, byli = _lista(), _wczytaj().get("osoby") or {}
    plany: dict[str, list] = {}
    for p in _load_all()["plans"]:
        if (p.get("athlete") or "").strip():
            plany.setdefault(_klucz_osoby(p["athlete"], p.get("group") or ""), []).append(p)
    foldery = Counter(k.split("|")[0] for k in plany)
    osoby = {}
    for klucz, jej in plany.items():
        nazwa = jej[0]["athlete"].strip()
        prof = profiles.get_profile(nazwa) or {}
        vald, stare = prof.get("vald") or nazwa, byli.get(klucz) or {}
        # samo imię w dwóch folderach to mogą być dwie osoby: wyniki zostają tam, gdzie już były
        if vald not in lista or (" " not in nazwa and foldery[klucz.split("|")[0]] > 1 and not stare):
            continue
        try:
            w = dla_osoby(vald, prof.get("sex") or "")
        except Exception:       # tej osobie zostają poprzednie wyniki, reszta idzie dalej
            logging.getLogger(__name__).exception("wyniki na link: %s", nazwa)
            w = stare
        if w:
            # plan przeniesiony do innego folderu `czytaj` poznaje po numerze
            obok = {p.get("id") for k, v in plany.items() if k.split("|")[0] == klucz.split("|")[0] for p in v}
            osoby[klucz] = {**w, "plany": sorted({p["id"] for p in jej if p.get("id")} | obok & set(stare.get("plany") or []))}
    return {"aktualizacja": date.today().isoformat(), "osoby": osoby}


def opublikuj() -> dict:
    """Przelicza wyniki i zapisuje dokument dla linków, gdy coś się w nim zmieniło.
    Zwraca {klucz osoby: data ostatniego testu}."""
    from . import store
    dok = zbierz()
    # nikogo = nie wczytały się plany albo biblioteka, nie „nikt nie ma testów”: linki zostają, jak były
    if dok["osoby"] and dok["osoby"] != (_wczytaj().get("osoby") or {}):
        if store.enabled():
            store.kv_put(_KLUCZ, dok)
        else:
            _PLIK.parent.mkdir(parents=True, exist_ok=True)
            _PLIK.write_text(json.dumps(dok, ensure_ascii=False), encoding="utf-8")
    return {k: v["ostatni"] for k, v in dok["osoby"].items()}


def _znak() -> tuple:
    """Od czego zależą wyniki na linkach. Bez sieci: plany i profile z ostatniego pobrania apki."""
    from . import library, profiles, pt_dane, store, training
    pliki = [pt_dane._odcisk(p) for p in (library.LIBRARY_PATH, pt_dane._plik_osob(), library.LIBRARY_DIR / "przebiegi")]
    if not store.enabled():
        return (*pliki, pt_dane._odcisk(training.PLANS_PATH), pt_dane._odcisk(profiles.PROFILES_PATH))
    plany, prof = ((store._cache.get(k) or (0, None))[1] or {} for k in (training._STORE_KEY, profiles._STORE_KEY))
    return (*pliki, frozenset((p.get("athlete"), p.get("group"), p.get("id")) for p in plany.get("plans") or []),
            frozenset((n, p.get("vald"), p.get("sex")) for n, p in (prof.get("profiles") or {}).items()))


_ostatni_znak = None


def dopilnuj() -> bool:
    """Wątek apki trenera (app.py) woła to co chwilę: coś się zmieniło → wyniki na linkach liczę od nowa.
    True, gdy liczył. Tylko na komputerze z biblioteką testów: chmura i drugi trener jej nie mają,
    więc zostawiliby wszystkich bez wyników."""
    global _ostatni_znak
    from . import library, store, telefon_trenera
    znak = library.LIBRARY_DIR == library._LOCAL_DIR and _znak()
    nowe = bool(znak and znak != _ostatni_znak and not store.workspace() and not store.tylko_plany() and _lista())
    if nowe:
        opublikuj()
        _ostatni_znak = znak
    telefon_trenera.dopilnuj()      # ten sam wątek: testy i TO DO w apce trenera na telefonie (Filip 2026-12-29)
    return nowe

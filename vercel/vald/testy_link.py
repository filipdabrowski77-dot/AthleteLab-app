"""Wybrane wyniki testów na link zawodnika — kafelek „Performance tests”.

Filip 2026-12-24: zawodnik widzi na telefonie najważniejsze metryki po kolei —
CMJ, SJ, RSI, IMTP, SL CMJ lewa/prawa: aktualny wynik, zmiana w % do poprzedniego
testu (jak w aplikacji) i mały wykres wyników w czasie. Bez asymetrii.

Link (Vercel) nie ma biblioteki VALD, więc gotowe liczby liczy aplikacja
trenera (`opublikuj`) i zapisuje do dokumentu `testy_link`; link tylko je
czyta (`czytaj`). Liczby są te same co w Performance testing (pt_dane) —
z tymi samymi wyłączeniami prób i dni. Tylko osoby z listy Performance testing,
które trener sam wskazał: `opublikuj(["Imię Nazwisko"])`. Kto raz dostał wyniki,
dostaje je przy każdym następnym `opublikuj()`.
"""
from __future__ import annotations

import json
from datetime import date

from .library import LIBRARY_DIR

_KLUCZ = "testy_link"
_PLIK = LIBRARY_DIR / "testy_link.json"
# bloki kafelka w kolejności Filipa: CMJ, SJ, RSI, IMTP, SL CMJ; na końcu ASH (bark)
# (tytuł bloku, [(test pt_dane, wiersz, nazwa metryki albo None = jak w pt_dane)])
_WYBOR = [
    ("CMJ", [("CMJ", "jh", None), ("CMJ", "rsimod", None)]),
    ("SJ", [("SJ", "jh", None)]),
    ("RSI", [("HJ", "rsi", "Hop Test"), ("DJ", "rsi", "Drop Jump")]),
    ("IMTP", [("IMTP", "pfbw", None)]),
    ("SL CMJ", [("SLJ", "jh", None)]),
    ("ASH", [("SHLDISOI", "pfkg", "ASH I · Peak Force"), ("SHLDISOY", "pfkg", "ASH Y · Peak Force"),
             ("SHLDISOT", "pfkg", "ASH T · Peak Force")]),
]
_ILE_DNI = 12     # tyle ostatnich dni testów na wykresie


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


def dla_osoby(vald: str, plec: str = "") -> dict | None:
    """Karty testów osoby (nazwa jak w VALD) z danych Performance testing."""
    from . import pt_dane
    dane = pt_dane.zbuduj(vald, strefy_rsi=_strefy_rsi(plec), strefy_eur=[])
    testy = dane.get("testy") or {}
    tabele = dane.get("strefy") or {}
    def punkty(v: dict, zm: dict | None, dec: int, obce: set, strefa: dict | None = None) -> list:
        dni = [d for d in sorted(v) if v[d] is not None and d not in obce]
        wszystkie = [d for d in sorted(v) if v[d] is not None]
        p = []
        for d in dni[-_ILE_DNI:]:
            i = wszystkie.index(d)
            # zmiana tylko do poprzedniego dnia tej samej osoby
            z = (zm or {}).get(d) if i and wszystkie[i - 1] not in obce else None
            p.append({"d": d, "v": round(float(v[d]), dec),
                      "zm": round(float(z), 1) if z is not None else None})
            if (strefa or {}).get(d):
                p[-1]["s"] = strefa[d]
        return p

    out = []
    for tytul, wiersze in _WYBOR:
        met, nazwy = [], []
        for typ, wid, nazwa in wiersze:
            t = testy.get(typ)
            w = t and next((w for w in t["wiersze"] if w["id"] == wid), None)
            if not w or w["typ"] == "asym":
                continue
            # dni, w których na platformie stał ktoś inny — nie wynik tej osoby
            obce = set(t.get("inna_masa") or [])
            m = {"nazwa": nazwa or w["nazwa"], "j": w["j"], "dec": w["dec"], "kier": w["kier"]}
            # osadzenie w tabeli stref (RSI, ASH): same nazwy i kolory, od najniższej
            tab = tabele.get(w.get("strefy") or "")
            if isinstance(tab, list) and tab:
                m["strefy"] = [{"n": z["name"], "k": z["color"]} for z in sorted(
                    tab, key=lambda z: (z.get("lo") is not None, z.get("lo") or 0))]
            if w["typ"] == "lp":
                m.update(typ="lp", L=punkty(w["L"], w.get("zmL"), w["dec"], obce, w.get("strefaL")),
                         P=punkty(w["P"], w.get("zmP"), w["dec"], obce, w.get("strefaP")))
                if not (m["L"] or m["P"]):
                    continue
            else:
                m.update(typ="v", pkt=punkty(w["v"], w.get("zm"), w["dec"], obce, w.get("strefa")))
                if not m["pkt"]:
                    continue
                # Drop Jump z różnych skrzyń nie jest tym samym testem: Performance
                # testing nie liczy wtedy zmiany, a pod wykresem stoi, z jakiej skrzyni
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
            met.append(m)
            nazwy.append(t["nazwa"])
        if met:
            dni = sorted({p["d"] for m in met for k in ("pkt", "L", "P") for p in m.get(k) or []})
            # podtytuł = pełna nazwa testu, gdy blok to jeden test i mówi coś więcej niż tytuł
            pod = nazwy[0] if len(set(nazwy)) == 1 and not nazwy[0].startswith(tytul) else ""
            out.append({"test": tytul, "nazwa": pod, "ostatni": dni[-1], "metryki": met})
    if not out:
        return None
    return {"ostatni": max(k["ostatni"] for k in out), "testy": out}


def _lista() -> set:
    """Osoby z Performance testing, czyli te w bibliotece testów. Nie pt_osoby.json:
    tam są tylko osoby z ustaleniami o próbach („nie licz”)."""
    from .library import get_athletes_summary
    return {a["name"] for a in get_athletes_summary()}


def zbierz(dodaj=()) -> dict:
    """Dokument dla linku: osoby wskazane teraz (`dodaj`) albo wcześniej, o ile
    są na liście Performance testing. Reszta listy nie trafia do linku (Filip 2026-12-24)."""
    from . import profiles
    from .training import _load_all
    lista = _lista()
    byli = _wczytaj().get("osoby") or {}
    ich_plany = {i for w in byli.values() for i in (w.get("plany") or [])}
    dodaj = {n.strip().lower() for n in dodaj}
    plany: dict[str, list] = {}
    for p in _load_all()["plans"]:
        if (p.get("athlete") or "").strip():
            plany.setdefault(_klucz_osoby(p["athlete"], p.get("group") or ""), []).append(p)
    osoby = {}
    for klucz, jej in plany.items():
        nazwa, ids = jej[0]["athlete"].strip(), [p["id"] for p in jej if p.get("id")]
        if nazwa.lower() not in dodaj and klucz not in byli and not ich_plany & set(ids):
            continue
        prof = profiles.get_profile(nazwa) or {}
        vald = prof.get("vald") or nazwa
        if vald not in lista:
            continue
        try:
            w = dla_osoby(vald, prof.get("sex") or "")
        except Exception:
            w = None
        if w:
            osoby[klucz] = {**w, "plany": ids}
    return {"aktualizacja": date.today().isoformat(), "osoby": osoby}


def opublikuj(dodaj=()) -> dict:
    """Przelicza i zapisuje dokument dla linku. Zwraca {klucz osoby: data ostatniego testu}."""
    from . import store
    dok = zbierz(dodaj)
    if store.enabled():
        store.kv_put(_KLUCZ, dok)
    else:
        _PLIK.parent.mkdir(parents=True, exist_ok=True)
        _PLIK.write_text(json.dumps(dok, ensure_ascii=False), encoding="utf-8")
    return {k: v["ostatni"] for k, v in dok["osoby"].items()}

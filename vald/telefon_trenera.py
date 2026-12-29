"""Apka trenera na telefonie (vercel/trener): to, co zna tylko komputer Filipa.

Plany i wykonanie leżą w Supabase, więc telefon czyta je sam. Wyników testów i pozycji „Praca” z TO DO Personal Dashboardu
tam nie ma — ta apka wysyła je do dokumentu `trener_telefon`, gdy coś się zmieni (wątek w app.py, obok wyników na linkach).

Filip 2026-12-29: „wyniki może nie wszystkie, tylko rozwijana lista: główna performance i asymetrie w rozwijanej”. Metryki
liczy testy_link.dla_osoby (te same liczby co na laptopie i u podopiecznego), tu dochodzą testy siły dwójek i asymetrie.
"""
from __future__ import annotations

import json
from datetime import datetime

from . import testy_link

KLUCZ = "trener_telefon"
_ILE_DNI = 4          # tyle ostatnich dni w tabeli asymetrii mieści się na telefonie
# kolejność zakładek Performance testing (Filip 2026-12-25)
_WYBOR = [
    ("CMJ", [("CMJ", "jh", None), ("CMJ", "rsimod", None)]),
    ("SL CMJ", [("SLJ", "jh", None), ("SLJ", "rsimod", None)]),
    ("SJ", [("SJ", "jh", None)]),
    ("RSI", [("HJ", "rsi", "Hop Test"), ("DJ", "rsi", "Drop Jump")]),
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


def osoba(vald: str, plec: str = "") -> dict | None:
    """Karty testów jednej osoby (nazwa jak w VALD) z asymetriami."""
    from . import pt_dane
    w = testy_link.dla_osoby(vald, plec, _WYBOR)
    if not w:
        return None
    dane = pt_dane.zbuduj(vald, strefy_rsi=testy_link._strefy_rsi(plec), strefy_eur=testy_link.tabela_stref("EUR_ZONES"),
                          plec={"male": "M", "female": "K"}.get((plec or "").lower()))
    typy, czeka = {t: [(x[0], x[1]) for x in l] for t, l in _WYBOR}, pt_dane.do_sprawdzenia(vald, dane)
    for k in w["testy"]:
        k["asym"] = _asymetrie(dane, typy[k["test"]], czeka)
    return w


def zbierz() -> dict:
    from . import profiles
    from .shell import _todo_dashboardu
    osoby = {}
    for n in sorted(testy_link._lista()):
        w = osoba(n, (profiles.get_profile(n) or {}).get("sex") or "")
        if w:
            osoby[n] = w
    return {"osoby": osoby, "zadania": _todo_dashboardu()}


_ostatni = None


def dopilnuj() -> bool:
    """Wątek apki trenera woła to co chwilę: zmieniły się testy, ustalenia o próbach, profile albo TO DO → świeży dokument.
    True, gdy wysłał. Tylko na komputerze z biblioteką testów i tylko w przestrzeni Filipa."""
    global _ostatni
    from . import library, store
    from .shell import _todo_dashboardu
    if library.LIBRARY_DIR != library._LOCAL_DIR or not store.enabled() or store.workspace() or store.tylko_plany():
        return False
    z = testy_link._znak()
    znak = (*z[:3], z[-1], json.dumps(_todo_dashboardu(), ensure_ascii=False))      # z[-2] to plany, tu bez znaczenia
    if znak == _ostatni or not testy_link._lista():
        return False
    dok, byl = zbierz(), store.kv_get(KLUCZ) or {}
    nowe = bool(dok["osoby"]) and any(dok[k] != byl.get(k) for k in dok)
    if nowe:
        store.kv_put(KLUCZ, {**dok, "kiedy": datetime.now().isoformat(timespec="minutes")})
    _ostatni = znak
    return nowe

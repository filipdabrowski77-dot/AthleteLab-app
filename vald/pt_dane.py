"""
Performance testing — dane nowego widoku testów (views/pt_panel): jeden słownik
na osobę („kontrakt v1").

Reguły i liczby są te same co w PDF „Testy" zatwierdzonym przez Filipa (skill
testy-pdf, zbiorczy.py), inne jest tylko źródło: biblioteka apki zamiast surowych
pulli. Wynik dnia = najlepsza próba, strategia i asymetrie = średnia dnia,
asymetria = (P − L) / większa × 100, minus = lewa ma więcej.

Wejścia:
- library.get_athlete_data — `Date` to naiwny UTC, dzień testu liczę w Warszawie;
- <LIBRARY_DIR>/pt_osoby.json — ustalenia o osobie: decyzje o próbach (TrialId), pominięte dni;
- <LIBRARY_DIR>/przebiegi/<TestId>.json — krzywe siły i dip w SJ (tools/pt_przebiegi.py).

Bez importu streamlit: tak samo liczy w apce, w skrypcie i w teście.
"""
from __future__ import annotations

import contextlib
import copy
import csv
import fcntl
import functools
import hashlib
import json
import logging
import math
import os
import re
import stat
import statistics
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import library
from .metryki_vald import BEZ_ZNAKU, KOLUMNA, METRYKI

_log = logging.getLogger(__name__)
_PULLE = Path(__file__).resolve().parent.parent / "vald-api" / "data"
_WARSZAWA = ZoneInfo("Europe/Warsaw")
_PULL_W_TOKU_S = 180    # tyle najdłużej trwa przeliczenie po pullu (limit w app.py)
G = 9.80665

# ── kolumny biblioteki ────────────────────────────────────────────────────────
# Pole → kolumna, dosłownie (część nazw ma jednostkę i spację na końcu). Sprawdzone
# próba po próbie z surowymi pullami VALD 2026-12-23, wszędzie bez przeliczania.
# „RSI-modified (Imp-Mom) [m/s] " to wariant z czasu lotu — nie używać.
_SKOK = {
    "jh": "Jump Height (Imp-Mom) [cm] ",
    "rsimod": "RSI-modified (Imp-Mom)",
    "ct": "Contraction Time [ms] ",
    "ed": "Eccentric Duration [ms] ",
    "cmd": "Countermovement Depth [cm] ",
    "epv": "Eccentric Peak Velocity [m/s] ",
    "lot": "Flight Time",
    "conc": "Concentric Duration",
    "pp": "Peak Power / BM [W/kg] ",
    "mc": "Bodyweight in Kilograms",
}
_HOP = {
    "rsi": "RSI (Flight/Contact Time)",
    "ctk": "Contact Time [ms] ",
    "lot": "Flight Time",
    "jh": "Jump Height (Flight Time)",
}
_ISO = {
    "pfn": "Peak Vertical Force",
    "pfbw": "Peak Vertical Force / BW",
    "f100": "Force at 100ms",
    "f150": "Force at 150ms",
}
KOLUMNY = {
    "CMJ": {
        **_SKOK,
        "cmf": "Concentric Mean Force / BW",
        "fzvkg": "Force at Zero Velocity / BM [N/kg] ",
        "rfdkg": "Eccentric Deceleration RFD / BM [N/s/kg] ",
        "cpf": "Concentric Peak Force",                 # do DSI
    },
    "SJ": {
        **{k: _SKOK[k] for k in ("jh", "lot", "pp", "mc")},
        "cpf": "Concentric Peak Force",
        "rfd100": "Concentric RFD - 100ms",
    },
    "SLJ": {
        **_SKOK,
        "Eccentric": "Eccentric Deceleration Mean Force",
        "FZV": "Force at Zero Velocity / BM [N/kg] ",   # siła w N: patrz _fzv_w_n
        "Concentric": "Concentric Mean Force",
        "Landing": "Peak Landing Force",
        "ebi": "Eccentric Braking Impulse",
        "edi": "Eccentric Deceleration Impulse",
        "rfd": "Eccentric Deceleration RFD",
        "ci": "Concentric Impulse",
        "p1": "P1 Concentric Impulse",
        "p2": "P2 Concentric Impulse",
    },
    "HJ": _HOP,
    "SLHJ": {**_HOP, "pf": "Mean Peak Force"},
    "DJ": {
        "rsi": "RSI (Flight Time/Contact Time)",
        "ctk": "Contact Time [ms] ",                    # w Drop Jump są tu SEKUNDY
        "jh": "Jump Height (Flight Time)",
        "skrzynia": "Drop Height",
        "spad": "Effective Drop",
    },
    "IMTP": {**{k: _ISO[k] for k in ("pfn", "pfbw", "f100")}, "f200": "Force at 200ms"},
    "SLHNTI": {                                         # ponad ciężar nogi na platformie
        "pfn": "Net Peak Vertical Force",
        "f100": "Net Force at 100ms",
        "f200": "Net Force at 200ms",
    },
    "RSAIP": _ISO,
    "RSKIP": _ISO,
    **{typ: {"pfn": "Peak Vertical Force", "rfd100": "RFD - 100ms"}
       for typ in ("SHLDISOI", "SHLDISOY", "SHLDISOT")},
    "SQT": {"glebokosc": "Squat Depth", "emf": "Eccentric Mean Force"},
}
# Metryki z dwóch platform: kolumny „<metryka> (L)", „<metryka> (R)"
# i „<metryka> % (Asym) (%)" — procent VALD ma już nasz znak (minus = lewa).
# Zestaw i kolejność asymetrii w CMJ, SJ i SL CMJ: Filip 2026-12-23.
_ASYM = [
    ("Eccentric Braking Impulse", ""),
    ("Eccentric Deceleration Impulse", ""),
    ("Eccentric Deceleration RFD", "jak szybko hamuje ekscentrykę"),
    ("Force at Zero Velocity", "najniższy moment zejścia\u00a0– przejście ecc w conc"),
    ("Concentric Impulse", ""),
    ("P1 Concentric Impulse", ""),
    ("P2 Concentric Impulse", ""),
    ("Peak Landing Force", ""),
]
_CMJ_ASYM2 = ["Eccentric Mean Force", "Concentric Mean Force", "Concentric Impulse-100ms", "Landing Stiffness"]
_SJ_ASYM = ["Concentric Impulse", "P1 Concentric Impulse", "P2 Concentric Impulse", "Peak Landing Force"]
_SJ_ASYM2 = ["Concentric Mean Force", "Concentric Peak Force"]
_IMTP_ASYM2 = {f"Force at {ms} ms": f"Force at {ms}ms" for ms in (50, 100, 150, 200)}
_SQT_ASYM = [
    ("Eccentric Deceleration Impulse", ""),
    ("Eccentric Mean Force", "faza zejścia w dół / hamowania"),
    ("Eccentric Deceleration RFD", "jak szybko hamuje ekscentrykę"),
    ("Peak Force", ""),
    ("Concentric Mean Force", ""),
]
DWIE_PLATFORMY = {
    "CMJ": [m for m, _ in _ASYM] + _CMJ_ASYM2,
    "SJ": _SJ_ASYM + _SJ_ASYM2,
    "HJ": ["Mean Peak Force"],
    "DJ": ["Peak Drop Landing Force", "Peak Drive-Off Force"],
    "IMTP": ["Peak Vertical Force", *_IMTP_ASYM2.values()],
    "SQT": [m for m, _ in _SQT_ASYM],
}
# procent L/P w fazach skoku na krzywej (SJ ma z nich tylko Concentric i Landing)
_FAZY = {
    "Eccentric": "Eccentric Mean Force",
    "FZV": "Force at Zero Velocity",
    "Concentric": "Concentric Mean Force",
    "Landing": "Peak Landing Force",
}
# SL CMJ: wartości obu nóg do tych samych asymetrii co w CMJ (_ASYM), pole → nazwa, jednostka, miejsca
_SILY = {
    "ebi": ("Eccentric Braking Impulse", "N·s", 1),
    "edi": ("Eccentric Deceleration Impulse", "N·s", 1),
    "rfd": ("Eccentric Deceleration RFD", "N/s", 0),
    "FZV": ("Force at Zero Velocity", "N", 0),
    "ci": ("Concentric Impulse", "N·s", 1),
    "p1": ("P1 Concentric Impulse", "N·s", 1),
    "p2": ("P2 Concentric Impulse", "N·s", 1),
    "Landing": ("Peak Landing Force", "N", 0),
}

# ── etykiety (jak w PDF) ──────────────────────────────────────────────────────
# typ → nazwa, polskie objaśnienie, rodzina, skrót, jak nazywa się jedna próba
NAZWY = {
    "CMJ": ("Counter Movement Jump", "skok z przeciwruchem", "skok", "CMJ", "Skok"),
    "SJ": ("Squat Jump", "skok z pauzowanej pozycji", "skok", "SJ", "Skok"),
    "SLJ": ("Single Leg CMJ", "skok jednonóż", "skok_lp", "SL CMJ", "Skok"),
    "HJ": ("Hop Test", "pogo obunóż", "hop", "Hop Test", "Seria"),
    "SLHJ": ("Single Leg Pogo Jumps", "pogo jednonóż", "hop_lp", "SL Pogo", "Seria"),
    "DJ": ("Drop Jump", "zeskok ze skrzyni", "hop", "Drop Jump", "Próba"),
    "IMTP": ("IMTP", "izometryczny ciąg z połowy uda", "iso", "IMTP", "Próba"),
    "SLHNTI": ("Hamstring 90/20", "zginacze", "iso_lp", "Hamstring 90/20", "Próba"),
    "RSAIP": ("Run Specific Ankle ISO Push", "siłowo łydka", "iso_lp", "Ankle ISO push", "Próba"),
    "RSKIP": ("Run Specific Knee ISO Push", "siłowo czwórka", "iso_lp", "Knee ISO push", "Próba"),
    "SHLDISOI": ("ASH I", "bark, ramię 180°", "iso_lp", "ASH I", "Próba"),
    "SHLDISOY": ("ASH Y", "bark, ramię 135°", "iso_lp", "ASH Y", "Próba"),
    "SHLDISOT": ("ASH T", "bark, ramię 90°", "iso_lp", "ASH T", "Próba"),
    "SQT": ("Squat Assessment", "przysiad bez obciążenia", "asym", "Squat", "Powtórzenie"),
}
# pole próby → nazwa kolumny na liście prób, jednostka, miejsca po przecinku
KOL_OPIS = {
    "jh": ("Wysokość wyskoku", "cm", 1),
    "rsimod": ("RSI-mod", "m/s", 2),
    "ct": ("Contraction Time", "ms", 0),
    "ed": ("Eccentric Duration", "ms", 0),
    "cmd": ("Countermovement Depth", "cm", 1),
    "epv": ("Eccentric Peak Velocity", "m/s", 2),
    "lot": ("Flight Time", "ms", 0),
    "conc": ("Concentric Duration", "ms", 0),
    "pp": ("Peak Power / BM", "W/kg", 1),
    "dip": ("Dip", "% m.c.", 1),
    "rsi": ("RSI", "", 2),
    "rsi5": ("RSI · średnia z 5 najlepszych", "", 2),
    "ctk": ("Czas kontaktu", "ms", 0),
    "n": ("Skoków w serii", "", 0),
    "skrzynia": ("Skrzynia", "cm", 0),
    "pfn": ("Peak Force", "N", 0),
    "pfbw": ("Peak Force", "× m.c.", 2),
    "pfkg": ("Peak Force", "N/kg", 2),
    "rfd100": ("RFD 100 ms", "N/s", 0),
    "f100": ("Force at 100 ms", "N", 0),
    "f150": ("Force at 150 ms", "N", 0),
    "f200": ("Force at 200 ms", "N", 0),
}

# ── progi i kolory: wszystkie z zatwierdzonego PDF (zbiorczy.py) ──────────────
_PROG_ASYM = {"Eccentric Deceleration RFD": 15, "Peak Landing Force": 20}   # reszta 10 %
_CEL = {"RSKIP": 4, "f100": 2}               # × masa ciała: czwórka, Force at 100 ms
# Ankle ISO push: A. Natera, „Plyometric Dose-Prescription” (VALD, 1 str.) — Peak Force
# na Level 1 i 2, na Level 3 Force at 100 ms, wszystko × masa ciała; do poziomu podział
# plyometrii w % (low, moderate, high), bez liczby skoków (Filip 2026-12-25)
NATERA = {"M": (3.0, 3.25, 2.2), "K": (2.75, 3.0, 2.0)}
PLYO_NATERY = {1: (75, 15, 10), 2: (50, 20, 30), 3: (25, 25, 50)}
# Knee ISO push: siła szybka a maksymalna (VALD Cheat Sheet „Quadrant Plots — Knee Iso Push
# Rapid vs. Maximal Force”, Natera). Rugby, mężczyźni, poziom elity: tylko dla mężczyzn (Filip 2026-12-25)
KWADRANT = {"x": 4.25, "y": 70}
# ASH: Peak Force w N/kg wg Ashwortha (Sportsmith 2023), tabela z „badanie barku v2.pdf”, str. 2:
# Excellent powyżej, Good powyżej, Poor poniżej; wynik równy progowi zostaje klasę niżej
_ASH = {"SHLDISOI": (2.10, 1.85, 1.47), "SHLDISOY": (1.76, 1.60, 1.25), "SHLDISOT": (1.58, 1.40, 1.15)}
_ASH_RFD = {"cel": 500, "udzial": 0.93}      # N/s; RFD tylko z prób o sile ≥ 93 % najlepszej (Filip)
_BEZ_MASY = ("SLHNTI", *_ASH)                # na platformie leży noga albo ręka, nie stoi człowiek
_DIP_MAX = 5                                 # % masy ciała; większy spadek przed wybiciem = dip
_ROZGRZEWKA = {"CMJ": "jh", "SJ": "jh", "DJ": "rsi", "IMTP": "pfn"}   # pole, po którym ją widać
# testy siłowe: podejście o Peak Force niższym o co najmniej 20 % od najlepszego tej samej
# nogi albo ręki to rozgrzewka przed właściwymi próbami i się nie liczy (Filip 2026-12-25)
_SILOWE, _BUILD_UP = ("RSKIP", "RSAIP", "IMTP", *_ASH), 0.8
_INNA_MASA = {"kg": 1, "udzial": 0.1}        # inny skaczący albo złe ważenie: od CMJ dnia, od sąsiednich dni
_STREFY_ASYM = {
    "domyslna": {"zielona": 10, "pomaranczowa": 15},
    "Eccentric Deceleration RFD": {"zielona": 15, "pomaranczowa": None},
    "Peak Landing Force": {"zielona": 20, "pomaranczowa": None},
}
_KOLORY = {
    "L": "#3B6FB0", "P": "#E08A2B", "strefa": "#3BA776",
    "fazy": {"Eccentric": "#B9A6E0", "Concentric": "#E9A3BA",
             "Flight": "#BDBAB2", "Landing": "#EBD58A"},
}


# ── liczby ────────────────────────────────────────────────────────────────────
def _fl(x, nd: int = 6):
    """Kontrakt niesie 6 miejsc; na ekranie zaokrągla dopiero widok, raz."""
    return None if x is None else round(x, nd)


def _rnd(x: float, dec: int) -> float:
    """Liczba taka, jaką widać: połówki od zera, jak w PDF i w widoku."""
    p = 10 ** dec
    return math.copysign(math.floor(abs(x) * p + 0.5 + 1e-9) / p, x)


def _ok(v) -> list:
    return [x for x in v if x is not None]


def _max(v):
    return max(_ok(v), default=None)


def _sr(v):
    v = _ok(v)
    return sum(v) / len(v) if v else None


def _abs_sr(v):
    """Metryki ujemne w VALD (głębokość zejścia, prędkość ekscentryczna) pokazuję
    wielkością."""
    v = _sr(v)
    return None if v is None else abs(v)


def _sr3(v):
    """Średnia z 3 najlepszych; przy mniej niż 3 próbach nie ma jej z czego policzyć."""
    v = sorted(_ok(v))[-3:]
    return sum(v) / 3 if len(v) == 3 else None


def _asy(l, p):
    if l is None or p is None or not (l or p):
        return None
    l, p = abs(l), abs(p)
    return (p - l) / max(l, p) * 100


def _zmiany(v: dict, dec: int, te_same=None) -> tuple[dict, dict]:
    """Δ % do poprzedniego i do pierwszego dnia z wynikiem: 0, gdy obie pokazane liczby
    są równe; None, gdy `te_same(dzień, dzień)` mówi, że warunki były inne."""
    dni = [d for d in v if v[d] is not None]

    def delta(d, baza):
        if not v[baza] or (te_same and not te_same(d, baza)):
            return None
        if _rnd(v[d], dec) == _rnd(v[baza], dec):
            return 0.0
        return _fl((v[d] - v[baza]) / abs(v[baza]) * 100)

    return ({d: delta(d, dni[i - 1]) if i else None for i, d in enumerate(dni)},
            {d: delta(d, dni[0]) if i else None for i, d in enumerate(dni)})


def _strefa(x, strefy: list, dec: int):
    """Strefa liczby pokazanej: 2,896 widać jako 2,90, więc jest już w strefie od 2,9."""
    if x is None:
        return None
    x = _rnd(x, dec)
    return next((z["name"] for z in strefy
                 if (z["lo"] is None or x >= z["lo"]) and (z["hi"] is None or x < z["hi"])), None)


# ── pliki ─────────────────────────────────────────────────────────────────────
def _norm(nazwa) -> str:
    return " ".join(str(nazwa).split())


def _plik_osob() -> Path:
    return library.LIBRARY_DIR / "pt_osoby.json"


def _odcisk(p) -> tuple | None:
    """Zmienia się przy każdym zapisie pliku, także w tej samej sekundzie
    (os.replace daje nowy inode)."""
    try:
        s = os.stat(p)
    except OSError:
        return None
    return s.st_mtime_ns, s.st_size, s.st_ino


def _czytaj_osoby() -> dict:
    p = _plik_osob()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"wersja": 1, "osoby": {}}
    except ValueError:
        d = None
    if not isinstance(d, dict) or not isinstance(d.get("osoby"), dict):
        raise ValueError(f"{p.name} jest uszkodzony — przywróć kopię z {p.parent / 'backups'}/")
    return d


_OSOBY: dict = {"odcisk": None, "tresc": None}


def osoby() -> dict:
    """Treść pt_osoby.json (brak pliku = brak ustaleń). Uszkodzony plik to ValueError:
    bez decyzji o próbach wyszłyby inne liczby, więc lepiej nie pokazać żadnych."""
    odcisk = (str(_plik_osob()), _odcisk(_plik_osob()))
    if _OSOBY["odcisk"] != odcisk:
        _OSOBY.update(tresc=_czytaj_osoby(), odcisk=odcisk)
    return copy.deepcopy(_OSOBY["tresc"])


def _klucz_osoby(stan: dict, nazwa: str) -> str | None:
    return next((k for k in stan["osoby"] if _norm(k) == _norm(nazwa)), None)


def _wpis(nazwa: str) -> dict:
    stan = osoby()
    return stan["osoby"].get(_klucz_osoby(stan, nazwa)) or {}


def _pominiete(df: pd.DataFrame, wpis: dict) -> pd.Series:
    pomin_dni = wpis.get("pomin_dni") or {}
    return df["Test Type"].isin(wpis.get("pomin_testy") or []) | pd.Series(
        [d in (pomin_dni.get(t) or []) for t, d in zip(df["Test Type"], df["_dzien"])],
        index=df.index, dtype=bool)


def _przebiegi(testy) -> tuple[dict, dict]:
    """({TrialId: krzywa}, {plik: odcisk}) z magazynu. Nieczytelny plik albo
    niepełna próba = brak krzywej."""
    krzywe, odciski = {}, {}
    for test in testy:
        p = library.LIBRARY_DIR / "przebiegi" / f"{test}.json"
        odciski[p] = _odcisk(p)
        if odciski[p] is None:
            continue
        try:
            plik = json.loads(p.read_text(encoding="utf-8"))
            for tid, w in plik["proby"].items():
                if ({"L", "P"} <= set(w) or "S" in w) and len(w["fazy"]) == 5:
                    krzywe[tid] = {"hz": plik["hz"], **w}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            _log.warning("nieczytelny przebieg %s — próby bez krzywej", p)
    return krzywe, odciski


# ── biblioteka → próby ────────────────────────────────────────────────────────
def _fzv_w_n() -> dict:
    """{TrialId: Force at Zero Velocity w N} dla SL CMJ, wprost z pliku. Import zapisuje
    tę metrykę dwa razy pod nagłówkiem „… / BM [N/kg] ": w N i (z dopiskiem „.1")
    w N/kg. load_library zostawia samo N/kg, a z niego N wychodzi tylko w przybliżeniu."""
    kolumna = KOLUMNY["SLJ"]["FZV"]
    try:
        t = pd.read_parquet(library.LIBRARY_PATH, columns=["TrialId", kolumna],
                            filters=[("Test Type", "==", "SLJ")])
    except (OSError, ValueError, KeyError):
        return {}
    return dict(zip(t["TrialId"], _liczby(t, kolumna)))


def _wczytaj(nazwa: str) -> pd.DataFrame:
    """Wiersze biblioteki osoby w kolejności wykonania + kolumny robocze: `_start`
    (początek testu), `_dzien` (data w Warszawie) i `_nr` (numer próby w dniu
    w obrębie typu testu, ciągły przez kilka nagrań)."""
    df = library.get_athlete_data(nazwa)
    wymagane = ["Test Type", "TestId", "TrialId", "Date"]
    if df is None or not set(wymagane) <= set(df.columns):
        df = pd.DataFrame(columns=wymagane)
    df = df.assign(Date=pd.to_datetime(df["Date"], errors="coerce")).dropna(subset=wymagane)
    for k in ("TrialLimb", "BW [KG]", "Drop Landing"):
        if k not in df.columns:
            df[k] = float("nan")
    if "Rep" not in df.columns:
        df["Rep"] = df.groupby("TrialId").cumcount()
    df = df.drop_duplicates(["TrialId", "Rep"], keep="last")
    df["_start"] = df.groupby("TestId")["Date"].transform("min")
    df["_proba"] = df.groupby("TrialId")["Date"].transform("min")
    # Drop Jump: wszystkie próby testu mają w VALD ten sam czas — kolejność z Drop Landing
    df["_ladowanie"] = df["Drop Landing"].where(df["Test Type"] == "DJ")
    df["_pozycja"] = pd.factorize(df["TrialId"])[0]
    df = df.sort_values(["_start", "TestId", "_proba", "_ladowanie", "_pozycja", "Rep"])
    df["_dzien"] = (df["_start"].dt.tz_localize("UTC").dt.tz_convert(_WARSZAWA)
                    .dt.strftime("%Y-%m-%d"))
    proby = df.drop_duplicates("TrialId")
    nr = proby.groupby(["_dzien", "Test Type"]).cumcount() + 1
    df["_nr"] = df["TrialId"].map(dict(zip(proby["TrialId"], nr)))
    return df


def _liczby(t: pd.DataFrame, kolumna: str) -> list:
    """Kolumna jako liczby; brak kolumny, pusta i nieliczbowa wartość = None."""
    if kolumna not in t.columns:
        return [None] * len(t)
    return [float(x) if math.isfinite(x) else None
            for x in pd.to_numeric(t[kolumna], errors="coerce")]


def _proby(df: pd.DataFrame, typ: str, wpis: dict) -> dict:
    """{dzień: [próba, …]} jednego typu testu. Próba: `x` = pola wg KOLUMNY i `i` = numer wiersza,
    `lp` = {metryka: (lewa, prawa, asymetria %)}, `powt` = to samo dla każdego
    powtórzenia (hopy, przysiady). Decyzje „nie licz" są już nałożone."""
    t = df[df["Test Type"] == typ]
    metryki = list(DWIE_PLATFORMY.get(typ, []))
    if typ == "CMJ":
        metryki += [m for m, _ in wpis.get("cmj_asym") or []]
    x = {k: _liczby(t, c) for k, c in {**KOLUMNY[typ], "bw": "BW [KG]"}.items()}
    lp = {m: list(zip(_liczby(t, f"{m} (L)"), _liczby(t, f"{m} (R)"),
                      _liczby(t, f"{m} % (Asym) (%)"))) for m in metryki}
    decyzje = wpis.get("proby") or {}
    out: dict = {}
    wg_id: dict = {}
    for i, (tid, dzien, nr, noga) in enumerate(
            zip(t["TrialId"], t["_dzien"], t["_nr"], t["TrialLimb"])):
        w = {"x": {**{k: v[i] for k, v in x.items()}, "i": i},
             "lp": {m: v[i] for m, v in lp.items() if None not in v[i]}}
        if tid not in wg_id:
            decyzja = decyzje.get(tid) or {}
            nie_licz = decyzja.get("liczona") is False
            wg_id[tid] = {
                **w, "powt": [], "tid": tid, "id": tid[:8], "nr": int(nr),
                "noga": noga if noga in ("Left", "Right") else "Both",
                "liczona": not nie_licz, "wymus": decyzja.get("liczona") is True,
                "powod": (decyzja.get("powod") or "ręcznie") if nie_licz else "",
            }
            out.setdefault(dzien, []).append(wg_id[tid])
        wg_id[tid]["powt"].append(w)
    return out


def _rozgrzewka(D: dict, pole: str) -> None:
    """Znak przy pierwszych próbach dnia, gdy najlepsza z nich jest o ponad 10 % poniżej
    najsłabszej z pozostałych (reguła z PDF). Tylko znak: nie liczyć ich może trener."""
    for proby in D.values():
        s = [q for q in proby if q["liczona"] and q["x"][pole] is not None]
        v = [q["x"][pole] for q in s]
        ile = max((k for k in range(1, min(6, len(v))) if max(v[:k]) < 0.9 * min(v[k:])), default=0)
        for q in s[:ile]:
            q["rozg"] = True


def _bez_build_up(D: dict) -> None:
    """Testy siłowe: podejścia rozgrzewkowe wypadają z wyników dnia. „Licz" trenera zostaje."""
    for proby in D.values():
        for noga in {q["noga"] for q in proby}:
            s = [q for q in proby if q["liczona"] and q["noga"] == noga and q["x"]["pfn"] is not None]
            naj = _max([q["x"]["pfn"] for q in s])
            for q in s:
                if q["x"]["pfn"] <= _BUILD_UP * naj and not q["wymus"]:
                    q["liczona"], q["powod"] = False, "rozgrzewka"


# ── wiersze i testy kontraktu ─────────────────────────────────────────────────
def _dzien(D: dict, f, pole: str, noga: str | None = None) -> dict:
    """{dzień: f(wartości pola w liczonych próbach)}."""
    return {d: _fl(f([q["x"][pole] for q in proby
                      if q["liczona"] and noga in (None, q["noga"])]))
            for d, proby in D.items()}


def _lp(D: dict, f, pole: str) -> dict:
    return {"L": _dzien(D, f, pole, "Left"), "P": _dzien(D, f, pole, "Right")}


def _w(id_: str, nazwa: str, j: str, dec: int, typ: str, kier: int, regula: str,
       opis: str = "", te_same=None, **kw) -> dict:
    """Wiersz + pola pochodne."""
    w = dict(id=id_, nazwa=nazwa, j=j, dec=dec, typ=typ, kier=kier, regula=regula,
             opis=opis, **kw)
    if typ == "lp":
        w["zmL"], w["zm0L"] = _zmiany(w["L"], dec)
        w["zmP"], w["zm0P"] = _zmiany(w["P"], dec)
        w["as"] = {d: _fl(_asy(w["L"][d], w["P"][d])) for d in w["L"]}
    elif typ != "asym":
        w["zm"], w["zm0"] = _zmiany(w["v"], dec, te_same)
    return w


def _w_asym(nazwa: str, v: dict, opis: str = "", regula: str = "średnia dnia") -> dict:
    return _w("a:" + nazwa, nazwa, "%", 1, "asym", 0, regula, opis,
              v=v, prog=_PROG_ASYM.get(nazwa, 10))


def _asym(D: dict, metryka: str) -> dict:
    """{dzień: średnia asymetria ze znakiem z liczonych prób}. Wartość ≤ 0 którejś nogi
    (zdarza się w Landing Stiffness) to nieudany pomiar, nie asymetria."""
    return {d: _fl(_sr([q["lp"][metryka][2] for q in proby
                        if q["liczona"] and metryka in q["lp"] and min(q["lp"][metryka][:2]) > 0]))
            for d, proby in D.items()}


def _tabela(D: dict, kolumny: list, grupy: list) -> dict:
    """Tabela lewa | prawa dnia, jak w PDF z testami ISO. Grupa = (nazwa, wiersze), wiersz =
    (jednostka, miejsca, cel, f), a f(noga, dzień) daje po liczbie na kolumnę. Asymetria
    grupy z jej ostatniego wiersza, który nie jest procentem."""
    out = []
    for nazwa, wiersze in grupy:
        w = [dict(j=j, dec=dec, cel=cel, **{s: {d: [_fl(v) for v in f(s, d)] for d in D} for s in "LP"})
             for j, dec, cel, f in wiersze]
        z = [x for x in w if x["j"] != "% Peak Force"][-1]
        out.append(dict(nazwa=nazwa, w=w, **{"as": {
            d: [_fl(_asy(l, p)) for l, p in zip(z["L"][d], z["P"][d])] for d in D}}))
    return dict(kolumny=kolumny, grupy=out)


def _test(typ: str, D: dict, pola: tuple, wiersze: list, kafel: list, **kw) -> dict:
    nazwa, pl, rodzina, skrot, proba_nazwa = NAZWY[typ]

    def pole(q, k):
        v = q["x"][k]
        return v if k == "n" else _fl(abs(v) if v is not None and k in ("cmd", "epv") else v)

    def proba(q):
        p = {"nr": q["nr"], "id": q["id"], "noga": q["noga"],
             "liczona": q["liczona"], "powod": q["powod"],
             "w": {k: pole(q, k) for k in pola},
             "a": {m: _fl(v[2]) for m, v in q["lp"].items()} if typ in ("CMJ", "SJ") else {},
             "k": q.get("k")}
        if typ == "SLJ":
            p["f"] = {k: _fl(v) for k, v in q["f"].items()}
        if q.get("rozg"):
            p["rozg"] = True
        return p

    jest = {w["id"] for w in wiersze}
    return dict(
        nazwa=nazwa, skrot=skrot, pl=pl, rodzina=rodzina, dni=list(D), wiersze=wiersze,
        proby={d: [proba(q) for q in proby] for d, proby in D.items()} if pola else {},
        proba_nazwa=proba_nazwa,
        kolumny=[dict(zip(("k", "nazwa", "j", "dec"), (k, *KOL_OPIS[k]))) for k in pola],
        kafel=[k for k in kafel if k in jest], **kw)


def _naj(D: dict, pole: str, noga: str | None = None) -> dict:
    """{dzień: id liczonej próby z najwyższą wartością pola}."""
    s = {d: [q for q in proby if q["liczona"] and noga in (None, q["noga"])
             and q["x"][pole] is not None] for d, proby in D.items()}
    return {d: max(x, key=lambda q: q["x"][pole])["id"] if x else None for d, x in s.items()}


def _skok_dnia(D: dict, noga: str | None = None) -> dict:
    """CMJ i SL CMJ: dzień reprezentuje skok z najwyższym RSI-mod (Filip 2026-12-23),
    a gdy VALD nie podał RSI-mod — najwyższy."""
    rsi, wys = _naj(D, "rsimod", noga), _naj(D, "jh", noga)
    return {d: rsi[d] or wys[d] for d in D}


def _naj_lp(D: dict, pole: str) -> dict:
    lewa, prawa = _naj(D, pole, "Left"), _naj(D, pole, "Right")
    return {d: {"L": lewa[d], "P": prawa[d]} for d in D}


_POLA_SKOKU = ("jh", "rsimod", "ct", "ed", "cmd", "epv", "lot", "conc", "pp")


def _cmj(D: dict, dodatkowe: list) -> dict:
    asym = dict(_ASYM)
    for m, opis in dodatkowe:
        asym.setdefault(m, opis)          # metryka podana drugi raz nie robi drugiego wiersza
    wiersze = [
        _w("jh", "Wysokość wyskoku", "cm", 1, "wynik", 1, "najwyższy skok dnia",
           v=_dzien(D, _max, "jh")),
        _w("rsimod", "RSI-mod", "m/s", 2, "wynik", 1, "najlepszy wynik dnia",
           "bierze pod uwagę wysokość skoku i czas trwania całego skoku; im wyższy, tym lepszy",
           v=_dzien(D, _max, "rsimod")),
        _w("epv", "Eccentric Peak Velocity", "m/s", 2, "strategia", 0, "średnia dnia",
           v=_dzien(D, _abs_sr, "epv")),
        _w("cmd", "Countermovement Depth", "cm", 1, "strategia", 0, "średnia dnia",
           "głębokość zejścia w dół", v=_dzien(D, _abs_sr, "cmd")),
        _w("ct", "Contraction Time", "ms", 0, "strategia", 0, "średnia dnia",
           "od startu ruchu aż do wybicia", v=_dzien(D, _sr, "ct")),
        _w("ed", "Eccentric Duration", "ms", 0, "strategia", 0, "średnia dnia",
           "od startu ruchu do najniższego momentu", v=_dzien(D, _sr, "ed")),
    ] + [_w_asym(m, _asym(D, m), opis) for m, opis in asym.items()]
    wiecej = [
        _w("conc", "Concentric Duration", "ms", 0, "strategia", 0, "średnia dnia",
           v=_dzien(D, _sr, "conc")),
        _w("pp", "Peak Power / BM", "W/kg", 1, "wynik", 1, "najlepszy wynik dnia",
           v=_dzien(D, _max, "pp")),
        _w("cmf", "Concentric Mean Force", "× masa ciała", 2, "wynik", 1, "najlepszy wynik dnia",
           v=_dzien(D, _max, "cmf")),
        _w("fzvkg", "Force at Zero Velocity", "N/kg", 1, "wynik", 1, "najlepszy wynik dnia",
           v=_dzien(D, _max, "fzvkg")),
        _w("rfdkg", "Eccentric Deceleration RFD", "N/s/kg", 0, "wynik", 1, "najlepszy wynik dnia",
           v=_dzien(D, _max, "rfdkg")),
    ] + [_w_asym(m, _asym(D, m)) for m in _CMJ_ASYM2 if m not in asym]
    return _test("CMJ", D, _POLA_SKOKU, wiersze, ["jh", "rsimod"], wiecej=wiecej,
                 naj=_skok_dnia(D))


def _sj(D: dict, cmj: dict) -> dict:
    """Wynik dnia = najwyższy skok bez dipu; gdy każdy ma dip — ten z najmniejszym.
    Próba bez przebiegu ma dip nieznany i liczy się jak bez dipu."""
    wybor = {}
    for d, proby in D.items():
        s = [q for q in proby if q["liczona"] and q["x"]["jh"] is not None]
        bez_dipu = [q for q in s if (q["x"]["dip"] or 0) <= _DIP_MAX]
        wybor[d] = (max(bez_dipu, key=lambda q: q["x"]["jh"]) if bez_dipu
                    else min(s, key=lambda q: q["x"]["dip"], default=None))
    czysty = {d: None if q is None or q["x"]["dip"] is None else q["x"]["dip"] <= _DIP_MAX
              for d, q in wybor.items()}

    def te_same(a, b):       # skok bez dipu, z dipem i niesprawdzony to trzy różne rzeczy
        return czysty[a] == czysty[b]

    eur = {}
    for d, q in wybor.items():
        naj_cmj = _max([c["x"]["jh"] for c in cmj.get(d, []) if c["liczona"]])
        eur[d] = _fl(naj_cmj / q["x"]["jh"]) if naj_cmj and q and q["x"]["jh"] else None

    def z_wyniku(pole, nazwa, j, dec):       # każda liczba z tego samego skoku co wysokość
        # RFD ≤ 0: siła w pierwszych 100 ms spadła (dip), więc nie ma co mierzyć
        return _w(pole, nazwa, j, dec, "wynik", 1, "najwyższy skok bez dipu",
                  v={d: _fl(q["x"][pole]) if q and (q["x"][pole] or 0) > 0 else None
                     for d, q in wybor.items()},
                  nr={d: q["nr"] if q else None for d, q in wybor.items()},
                  czysty=czysty, te_same=te_same)

    wiersze = [z_wyniku("jh", "Wysokość wyskoku", "cm", 1)]
    if _ok(eur.values()):
        wiersze.append(_w("eur", "EUR", "", 2, "strefy", 0, "najlepszy CMJ ÷ SJ",
                          "jak korzystasz z ekscentryki podczas generowania mocy",
                          v=eur, strefy="eur", te_same=te_same, czysty=czysty))
    wiersze += [_w_asym(m, _asym(D, m)) for m in _SJ_ASYM]
    wiecej = [z_wyniku("pp", "Peak Power / BM", "W/kg", 1),
              z_wyniku("cpf", "Concentric Peak Force", "N", 0),
              z_wyniku("rfd100", "Concentric RFD 100 ms", "N/s", 0),
              ] + [_w_asym(m, _asym(D, m)) for m in _SJ_ASYM2]
    return _test("SJ", D, ("jh", "lot", "pp", "dip"), wiersze, ["jh", "a:Concentric Impulse"],
                 wiecej=wiecej, te_same=te_same,
                 naj={d: q["id"] if q else None for d, q in wybor.items()})


def _slj(D: dict, fzv_w_n: dict, lot_cmj: float | None) -> dict:
    for q in (q for proby in D.values() for q in proby):
        x, n = q["x"], fzv_w_n.get(q["tid"])
        # zmiana nazwiska i usunięcie testu zostawiają w tej kolumnie samo N/kg, a po kolejnym
        # imporcie load_library go nie widzi
        na_kg = n if x["FZV"] is None else x["FZV"]
        if (na_kg or 0) > 100:                 # 100 N/kg to 10 mas ciała na jednej nodze: w kolumnie są N
            na_kg = None
        z_masy = na_kg * x["mc"] if None not in (na_kg, x["mc"]) else None
        # wartość z pliku tylko, gdy to na pewno N: zgadza się z N/kg × masa ciała
        jest_n = None not in (n, z_masy) and abs(n - z_masy) < 0.01
        q["f"] = {**{k: x[k] for k in (*_FAZY, *_SILY)}, "FZV": n if jest_n else z_masy}
        # na jednej nodze dłużej w powietrzu niż w najlepszym CMJ osoby = złe nagranie
        if q["liczona"] and None not in (x["lot"], lot_cmj) and x["lot"] > lot_cmj:
            q["liczona"], q["powod"] = False, "błąd rejestracji"
    wiersze = [
        _w("jh", "Wysokość wyskoku", "cm", 1, "lp", 1, "najwyższy skok", **_lp(D, _max, "jh")),
        _w("rsimod", "RSI-mod", "m/s", 2, "lp", 1, "najlepszy wynik", **_lp(D, _max, "rsimod")),
        _w("epv", "Eccentric Peak Velocity", "m/s", 2, "lp", 0, "średnia dnia",
           **_lp(D, _abs_sr, "epv")),
        _w("cmd", "Countermovement Depth", "cm", 1, "lp", 0, "średnia dnia",
           **_lp(D, _abs_sr, "cmd")),
        _w("ct", "Contraction Time", "ms", 0, "lp", 0, "średnia dnia", **_lp(D, _sr, "ct")),
        _w("ed", "Eccentric Duration", "ms", 0, "lp", 0, "średnia dnia", **_lp(D, _sr, "ed")),
    ]

    def srednia(d, pole, noga):
        return _sr([q["f"][pole] for q in D[d] if q["liczona"] and q["noga"] == noga])

    opisy = dict(_ASYM)
    wiersze += [_w_asym(nazwa, {d: _fl(_asy(srednia(d, k, "Left"), srednia(d, k, "Right"))) for d in D},
                        opisy[nazwa]) for k, (nazwa, _, _) in _SILY.items()]
    # w szczycie lądowania druga stopa zwykle też stoi na platformie, a VALD podaje tu sumę obu
    next(w for w in wiersze if w["nazwa"] == _SILY["Landing"][0])["nota"] = "obie platformy"
    # każda lewa z każdą prawą tego dnia, także z próbą nieliczoną — trener wybiera parę sam
    pary = {d: {f"{l['id']}|{p['id']}": {**{k: _fl(_asy(l["f"][k], p["f"][k])) for k in l["f"]},
                                         **{k: _fl(_asy(l["x"][k], p["x"][k])) for k in _POLA_SKOKU}}
                for l in proby if l["noga"] == "Left" for p in proby if p["noga"] == "Right"}
            for d, proby in D.items()}
    lewa, prawa = _skok_dnia(D, "Left"), _skok_dnia(D, "Right")
    wiecej = [_w_asym(nazwa, {d: _fl(_asy(srednia(d, k, "Left"), srednia(d, k, "Right"))) for d in D})
              for k, nazwa in (("Eccentric", "Eccentric Deceleration Mean Force"),
                               ("Concentric", "Concentric Mean Force"))]
    return _test("SLJ", D, _POLA_SKOKU, wiersze, ["jh", "rsimod"], wiecej=wiecej, pary=pary,
                 sily=[dict(k=k, nazwa=n, j=j, dec=dec, **({"nota": "obie platformy"} if k == "Landing" else {}))
                       for k, (n, j, dec) in _SILY.items()],
                 naj={d: {"L": lewa[d], "P": prawa[d]} for d in D})


def _serie(D: dict, lot_cmj: float | None) -> None:
    """Wynik serii hopów: najlepszy skok i średnie z 5 najlepszych wg RSI. Hop dłużej
    w powietrzu niż najlepszy CMJ osoby to dwa hopy złączone w nagraniu — poza
    liczeniem, razem ze średnią siłą tej serii, bo VALD go do niej wliczył."""
    for q in (q for proby in D.values() for q in proby):
        hopy = [h["x"] for h in q["powt"]
                if None not in (h["x"]["rsi"], h["x"]["ctk"], h["x"]["lot"], h["x"]["jh"])]
        dobre = [h for h in hopy if lot_cmj is None or h["lot"] <= lot_cmj]
        if len(dobre) < len(hopy):
            q["lp"], q["x"]["pf"], q["x"]["zlaczone"] = {}, None, True
        top = sorted(dobre, key=lambda h: -h["rsi"])[:5]
        q["x"].update(rsi=_max([h["rsi"] for h in top]), rsi5=_sr([h["rsi"] for h in top]),
                      ctk=_sr([h["ctk"] for h in top]), jh=_sr([h["jh"] for h in top]),
                      n=len(dobre), top=[h["i"] for h in top])


def _najlepsza_seria(proby: list, noga: str) -> dict | None:
    s = [q for q in proby if q["liczona"] and q["noga"] == noga and q["x"]["rsi5"] is not None]
    return max(s, key=lambda q: q["x"]["rsi5"], default=None)


_POLA_SERII = ("rsi", "rsi5", "ctk", "jh", "n")


def _hj(D: dict, lot_cmj: float | None) -> dict:
    _serie(D, lot_cmj)
    asym = _asym(D, "Mean Peak Force")   # ze wszystkich serii, zanim słabsze odpadną
    for proby in D.values():
        naj = _najlepsza_seria(proby, "Both")
        for q in proby:
            if naj and q["liczona"] and q is not naj:
                q["liczona"], q["powod"] = False, "słabsza seria"
    wiersze = [
        _w("rsi", "RSI", "", 2, "wynik", 1, "najlepszy skok", v=_dzien(D, _max, "rsi"),
           strefy="rsi"),
        _w("ctk", "Czas kontaktu", "ms", 0, "strategia", 0, "średnia z 5 najlepszych",
           v=_dzien(D, _max, "ctk")),
        _w("jh", "Wysokość wyskoku", "cm", 1, "wynik", 1, "średnia z 5 najlepszych",
           v=_dzien(D, _max, "jh")),
        _w_asym("Peak Force", asym, regula="średnia z serii"),
    ]
    return _test("HJ", D, _POLA_SERII, wiersze, ["rsi"], naj=_naj(D, "rsi5"))


def _slhj(D: dict, lot_cmj: float | None) -> dict:
    _serie(D, lot_cmj)
    naj = {s: {d: _najlepsza_seria(proby, noga) for d, proby in D.items()}
           for s, noga in (("L", "Left"), ("P", "Right"))}

    def lp(pole):
        return {s: {d: _fl(q["x"][pole]) if q else None for d, q in v.items()}
                for s, v in naj.items()}

    regula = "średnia z 5 najlepszych skoków"
    wiersze = [
        _w("rsi", "RSI", "", 2, "lp", 1, regula, **lp("rsi5")),
        _w("ctk", "Czas kontaktu", "ms", 0, "lp", 0, regula, **lp("ctk")),
        _w("jh", "Wysokość wyskoku", "cm", 1, "lp", 1, regula, **lp("jh")),
        _w("pf", "Peak Force", "N", 0, "lp", 1, "średnia z prób dnia (po 5 najlepszych)",
           **_lp(D, _sr, "pf")),
    ]
    return _test("SLHJ", D, _POLA_SERII, wiersze, ["rsi"], naj=_naj_lp(D, "rsi5"))


def _dj(D: dict) -> dict:
    top3, skrzynia = {}, {}
    for d, proby in D.items():
        for q in proby:
            if q["x"]["ctk"] is not None:
                q["x"]["ctk"] *= 1000   # s → ms
            if (q["x"]["skrzynia"] or 0) < 1:
                q["x"]["skrzynia"] = None   # ułamki centymetra = nikt nie podał wysokości
            elif q["x"]["spad"] is not None and abs(q["x"]["skrzynia"] - q["x"]["spad"]) < .01:
                q["x"]["skrzynia"] = None   # nikt nie wpisał skrzyni: VALD powtarza tu Effective Drop każdej próby
        liczone = [q["x"] for q in proby if q["liczona"]]
        top3[d] = sorted((x for x in liczone if x["rsi"] is not None),
                         key=lambda x: -x["rsi"])[:3]
        h = _ok(x["skrzynia"] for x in liczone)
        skrzynia[d] = [_rnd(min(h), 0), _rnd(max(h), 0)] if h else None

    def te_same(a, b):       # rozłączne zakresy skrzyni (25 i 30 cm) to inne warunki
        x, y = skrzynia[a], skrzynia[b]
        return x == y or bool(x and y and x[0] <= y[1] and y[0] <= x[1])

    def srednia(pole):
        return {d: _fl(_sr([x[pole] for x in t])) if len(t) == 3 else None
                for d, t in top3.items()}

    wiersze = [
        _w("rsi", "RSI", "", 2, "wynik", 1, "najlepsza próba", v=_dzien(D, _max, "rsi"),
           strefy="rsi", skrzynia=skrzynia, te_same=te_same),
        _w("ctk", "Czas kontaktu", "ms", 0, "strategia", 0, "średnia z 3 najlepszych prób",
           v=srednia("ctk"), te_same=te_same),
        _w("jh", "Wysokość wyskoku", "cm", 1, "wynik", 1, "średnia z 3 najlepszych prób",
           v=srednia("jh"), te_same=te_same),
        _w_asym("Peak Drop Landing Force", _asym(D, "Peak Drop Landing Force"),
                "siła szczytowa w lądowaniu"),
    ]
    return _test("DJ", D, ("rsi", "ctk", "jh", "skrzynia"), wiersze,
                 ["rsi", "ctk", "jh", "a:Peak Drop Landing Force"], naj=_naj(D, "rsi"), te_same=te_same,
                 wiecej=[_w_asym("Peak Drive-Off Force", _asym(D, "Peak Drive-Off Force"))])


def _najmocniejsze(proby: list, noga: str, ile: int) -> list:
    """Pola liczonych prób nogi, od najwyższego Peak Force."""
    return sorted((q["x"] for q in proby
                   if q["liczona"] and q["noga"] == noga and q["x"]["pfn"] is not None),
                  key=lambda x: -x["pfn"])[:ile]


def _imtp(D: dict) -> dict:
    """Peak Force, Force at 100 i 200 ms z jednej próby — tej o najwyższym Peak Force."""
    naj = {d: next(iter(_najmocniejsze(proby, "Both", 1)), None) for d, proby in D.items()}
    for x in filter(None, naj.values()):
        ciezar = (x["bw"] or 0) * G
        for k in ("f100", "f200"):
            x["x" + k] = x[k] / ciezar if ciezar and x[k] is not None else None

    def z_najlepszej(id_, nazwa, pole, n):
        return _w(id_, nazwa, "× masa ciała", 2, "wynik", 1, "najlepsza próba",
                  v={d: _fl(x[pole]) if x else None for d, x in naj.items()},
                  n={d: _fl(x[n]) if x else None for d, x in naj.items()})

    wiersze = [
        z_najlepszej("pfbw", "Peak Force", "pfbw", "pfn"),
        z_najlepszej("f100", "Force at 100 ms", "xf100", "f100"),
        z_najlepszej("f200", "Force at 200 ms", "xf200", "f200"),
        _w_asym("Peak Force", _asym(D, "Peak Vertical Force")),
    ]
    return _test("IMTP", D, ("pfn", "pfbw", "f100", "f200"), wiersze, ["pfbw", "a:Peak Force"],
                 wiecej=[_w_asym(nazwa, _asym(D, m)) for nazwa, m in _IMTP_ASYM2.items()],
                 naj=_naj(D, "pfn"))


def _slhnti(D: dict) -> dict:
    """Wszystko z najlepszej próby nogi (najwyższy Peak Force netto), obok średnia
    z 3 najmocniejszych."""
    top3 = {(s, d): _najmocniejsze(proby, noga, 3) for d, proby in D.items()
            for s, noga in (("L", "Left"), ("P", "Right"))}

    def dwie(pole):
        def f(s, d):
            v = [x[pole] for x in top3[s, d]]
            return [v[0] if v else None, _sr3(v)]
        return f

    def lp(pole, i=0):
        return {s: {d: _fl(dwie(pole)(s, d)[i]) for d in D} for s in "LP"}

    wiersze = [
        _w("pfmax", "Peak Force netto", "N", 0, "lp", 1, "najlepsza próba", **lp("pfn")),
        _w("pfm3", "Peak Force netto", "N", 0, "lp", 1, "średnia z 3 najlepszych prób",
           **lp("pfn", 1)),
        _w("f100", "Force at 100 ms", "N", 0, "lp", 1, "najlepsza próba", **lp("f100")),
        _w("f200", "Force at 200 ms", "N", 0, "lp", 1, "najlepsza próba", **lp("f200")),
    ]
    t = _test("SLHNTI", D, ("pfn", "f100", "f200"), wiersze, ["pfmax"], naj=_naj_lp(D, "pfn"),
              tabela=_tabela(D, ["najlepsza", "średnia z 3"], [
                  (nazwa, [("N", 0, None, dwie(pole))]) for nazwa, pole in
                  (("Peak Force netto", "pfn"), ("Force at 100 ms", "f100"), ("Force at 200 ms", "f200"))]))
    t["kolumny"][0]["nazwa"] = "Peak Force netto"
    return t


def deficyt_kolana(nogi: list) -> str:
    """Co wychodzi z kwadrantu przy słabszej nodze; [(Peak Force × m.c., % przy 100 ms), …]."""
    sila = any(_rnd(x, 2) < KWADRANT["x"] for x, _ in nogi)
    rfd = any(_rnd(y, 0) < KWADRANT["y"] for _, y in nogi)
    return "deficyt siły i RFD" if sila and rfd else "deficyt siły" if sila else "deficyt RFD" if rfd else "bez deficytu"


def _kwadrant(sila: dict, szybkosc) -> dict:
    """Noga → {dzień: [Peak Force × m.c., Force at 100 ms w % Peak Force]}, progi Natery i wniosek."""
    p, stan = {}, {}
    for s in "LP":
        w = {d: (v, szybkosc(s, d)[0]) for d, v in sila[s].items() if v is not None}
        p[s] = {d: [x, _fl(y)] for d, (x, y) in w.items() if y is not None}
        stan[s] = {d: deficyt_kolana([v]) for d, v in p[s].items()}
    return dict(KWADRANT, **p, stan=stan) if p["L"] or p["P"] else {}


def _poziom_natery(pf, f100, progi: tuple) -> int:
    """0: poniżej Level 1 (najpierw siła); wyżej poziomy po kolei — bez siły z Level 2
    sama szybkość nie daje Level 3."""
    sila1, sila2, szybkosc = progi
    if pf is None or _rnd(pf, 2) < sila1:
        return 0
    if _rnd(pf, 2) < sila2:
        return 1
    return 3 if f100 is not None and _rnd(f100, 2) >= szybkosc else 2


def _strefy_natery(plec: str) -> list:
    a, b, c = (f"{x:g}" for x in NATERA[plec])
    return [dict(name="Poniżej", label=f"< {a}", color="#ef4444"),
            dict(name="Level 1", label=f"≥ {a}", color="#f59e0b", plyo=list(PLYO_NATERY[1])),
            dict(name="Level 2", label=f"≥ {b}", color="#22c55e", plyo=list(PLYO_NATERY[2])),
            dict(name="Level 3", label=f"Force at 100 ms ≥ {c}", color="#06b6d4", plyo=list(PLYO_NATERY[3]))]


def _iso(typ: str, D: dict, plec: str | None = None) -> dict:
    """RSAIP / RSKIP: na nogę maksimum każdej wielkości z 4 prób o najwyższym
    Peak Force i średnia z 3 najwyższych; siła w 100 i 150 ms w × masy ciała z testu
    i w % najwyższego Peak Force nogi. Cel w RSAIP zależy od płci (Natera)."""
    natera = NATERA.get(plec) if typ == "RSAIP" else None
    cel, cel100 = (natera[0], natera[2]) if natera else (_CEL.get(typ), None if typ == "RSAIP" else _CEL["f100"])
    top4 = {}
    for d, proby in D.items():
        for q in proby:
            ciezar = (q["x"]["bw"] or 0) * G
            for k in ("f100", "f150"):
                jest = ciezar > 0 and q["x"][k] is not None
                q["x"]["x" + k] = q["x"][k] / ciezar if jest else None
        for s, noga in (("L", "Left"), ("P", "Right")):
            top4[s, d] = sorted(
                (q["x"] for q in proby
                 if q["liczona"] and q["noga"] == noga and q["x"]["pfbw"] is not None),
                key=lambda x: -x["pfbw"])[:4]

    def lp(pole):
        return {s: {d: _fl(_max([x[pole] for x in top4[s, d]])) for d in D} for s in "LP"}

    def dwie(pole, procent=False):
        def f(s, d):
            v = [x[pole] for x in top4[s, d]]
            sto = _max([x["pfn"] for x in top4[s, d]]) if procent else 100
            return [y / sto * 100 if y is not None and sto else None for y in (_max(v), _sr3(v))]
        return f

    MC, PF = "× masa ciała", "% Peak Force"
    tabela = _tabela(D, ["maksimum", "średnia z 3"], [
        ("Peak Force", [("N", 0, None, dwie("pfn")), (MC, 2, cel, dwie("pfbw"))]),
        ("Force at 100 ms", [("N", 0, None, dwie("f100")), (MC, 2, cel100, dwie("xf100")),
                             (PF, 0, None, dwie("f100", True))]),
        ("Force at 150 ms", [("N", 0, None, dwie("f150")), (PF, 0, None, dwie("f150", True))]),
    ])
    wiersze = [
        _w("pfbw", "Peak Force", "× masa ciała", 2, "lp", 1, "maks.",
           cel=cel, n=lp("pfn"), **lp("pfbw")),
        _w("f100", "Force at 100 ms", "× masa ciała", 2, "lp", 1, "maks.",
           cel=cel100, n=lp("f100"), **lp("xf100")),
        _w("f150", "Force at 150 ms", "× masa ciała", 2, "lp", 1, "maks.",
           n=lp("f150"), **lp("xf150")),
    ]
    if natera:                                  # poziom nogi; osoby: słabszej z nóg
        sila, szybkosc, nazwy = wiersze[0], wiersze[1], [z["name"] for z in _strefy_natery(plec)]
        nogi = {s: {d: _poziom_natery(sila[s][d], szybkosc[s][d], natera) for d in D if sila[s][d] is not None} for s in "LP"}
        sila.update(poziom={d: min(n[d] for n in nogi.values() if d in n) for d in D if any(d in n for n in nogi.values())},
                    **{"strefa" + s: {d: nazwy[p] for d, p in n.items()} for s, n in nogi.items()})
    kw = _kwadrant(wiersze[0], dwie("f100", True)) if typ == "RSKIP" and plec == "M" else {}
    return _test(typ, D, ("pfn", "pfbw", "f100", "f150"), wiersze, ["pfbw"],
                 naj=_naj_lp(D, "pfbw"), tabela=tabela, **({"kwadrant": kw} if kw else {}))


def _strefy_ash(typ: str) -> list:
    e, g, p = _ASH[typ]
    t = lambda x: f"{x:.2f}"
    return [dict(name=n, label=l, lo=lo, hi=hi, color=k) for n, l, lo, hi, k in (
        ("Excellent", f"> {t(e)}", e + 0.005, None, "#06b6d4"),
        ("Good", f"> {t(g)}", g + 0.005, e + 0.005, "#22c55e"),
        ("Average", f"{t(p)} – {t(g)}", p, g + 0.005, "#f59e0b"),
        ("Poor", f"< {t(p)}", None, p, "#ef4444"))]


def _ash(typ: str, D: dict, masy: dict) -> dict:
    """Jedna litera testu ASH. Peak Force ręki z najlepszej próby, na kg masy z testu
    na stojąco; RFD 100 najwyższe z prób o sile ≥ 93 % najlepszej — słaba próba
    (np. rozgrzewkowa) z wysokim RFD się nie liczy."""
    for d, proby in D.items():
        for q in proby:
            q["x"]["pfkg"] = q["x"]["pfn"] / masy[d] if q["x"]["pfn"] is not None and masy.get(d) else None

    def lp(f):
        return {s: {d: _fl(f(_najmocniejsze(proby, noga, len(proby)))) for d, proby in D.items()}
                for s, noga in (("L", "Left"), ("P", "Right"))}

    def rfd(proby):
        return _max([x["rfd100"] for x in proby if x["pfn"] >= _ASH_RFD["udzial"] * proby[0]["pfn"]])

    def pole(k):
        return lambda proby: proby[0][k] if proby else None

    sila = _w("pfkg", "Peak Force", "N/kg", 2, "lp", 1, "najlepsza próba",
              strefy=typ, n=lp(pole("pfn")), **lp(pole("pfkg")))
    wiersze = [
        sila,
        _w("rfd100", "RFD 100 ms", "N/s", 0, "lp", 1, "najwyższe z prób o sile ≥ 93 % najlepszej",
           cel=_ASH_RFD["cel"], **lp(rfd)),
    ]
    return _test(typ, D, ("pfn", "pfkg", "rfd100"), wiersze, ["pfkg", "rfd100"], naj=_naj_lp(D, "pfn"))


def _sqt(D: dict) -> dict:
    """Przysiad bez obciążenia: średnia ze wszystkich powtórzeń dnia. Powtórzenie
    płytsze niż połowa mediany serii to nie przysiad; seria, w której siła
    w ekscentryce odbiega od ciężaru ciała o ≥ 2 %, była z obciążeniem."""
    powt: dict = {d: [] for d in D}
    for d, q in ((d, q) for d, proby in D.items() for q in proby if q["liczona"]):
        gl = [p["x"]["glebokosc"] for p in q["powt"]]
        polowa = abs(statistics.median(_ok(gl))) / 2 if _ok(gl) else 0
        ok = [p for p, g in zip(q["powt"], gl) if g is not None and abs(g) >= polowa]
        ciezar = (q["x"]["bw"] or 0) * G
        if ciezar and any(abs(p["x"]["emf"] / ciezar - 1) >= 0.02 for p in ok
                          if p["x"]["emf"] is not None):
            continue
        powt[d] += [p["lp"] for p in ok]
        q["x"]["top"] = [p["x"]["i"] for p in ok]
    wiersze = []
    for m, opis in _SQT_ASYM:
        # lewa = prawa = 0: VALD nie wyznaczył fazy, to nie jest 0 % asymetrii
        v = {d: _fl(_sr([p[m][2] for p in lst if m in p and (p[m][0] or p[m][1])]))
             for d, lst in powt.items()}
        wiersze.append(_w_asym(m, v, opis, "średnia z powtórzeń dnia"))
    return _test("SQT", D, (), wiersze, [wiersze[0]["id"]])


def _dsi(cmj: dict, imtp: dict) -> dict:
    """Dynamic Strength Index w dniach IMTP: najwyższy Concentric Peak Force z CMJ ÷ najwyższy
    Peak Force z IMTP, oba w N. CMJ z tego samego dnia, a gdy go nie ma — z dnia najbliższego
    temu IMTP, nigdy po prostu najnowszy (Filip 2026-12-24); `cmj_dzien` mówi wtedy, z którego."""
    a = {d: _max([q["x"]["cpf"] for q in lst if q["liczona"]]) for d, lst in cmj.items()}
    a = {d: x for d, x in a.items() if x}
    b = {d: _max([q["x"]["pfn"] for q in lst if q["liczona"]]) for d, lst in imtp.items()}
    dni = [d for d in b if b[d] and a]
    z = {d: min(a, key=lambda c: (abs(pd.Timestamp(c) - pd.Timestamp(d)), c)) for d in dni}
    return _w("dsi", "DSI", "", 2, "strategia", 0, "CMJ ÷ IMTP", v={d: _fl(a[z[d]] / b[d]) for d in dni},
              strefy="dsi", cmj={d: _fl(a[z[d]]) for d in dni}, imtp={d: _fl(b[d]) for d in dni},
              cmj_dzien={d: c for d, c in z.items() if c != d})


# ── „Wybierz metrykę”: każda metryka VALD testu w czasie (Filip 2026-12-25) ───
# metryki, z których liczy się najlepsza próba dnia, tak samo jak w wierszach panelu; reszta to średnia
_NAJLEPSZE = {
    "CMJ": ("Jump Height (", "RSI-modified", "Peak Power", "Concentric Mean Force", "Force at Zero Velocity",
            "Eccentric Deceleration RFD"),
    "SLJ": ("Jump Height (", "RSI-modified", "Peak Power"),
    "DJ": ("RSI (",), "HJ": ("RSI (",),
}
# test → (reguła zwykła, reguła najlepszej wartości)
_REGULY = {
    "CMJ": ("średnia dnia", "najlepszy wynik dnia"),
    "SLJ": ("średnia dnia", "najlepszy wynik dnia"),
    "SJ": ("najwyższy skok bez dipu", ""),
    "DJ": ("średnia z 3 najlepszych prób", "najlepsza próba"),
    "HJ": ("średnia z 5 najlepszych skoków", "najlepszy skok"),
    "SLHJ": ("średnia z 5 najlepszych skoków", ""),
    "IMTP": ("najlepsza próba", ""),
    "SLHNTI": ("najlepsza próba", ""),
    "RSAIP": ("najmocniejsza próba", "maks. z 4 najmocniejszych prób"),
    "RSKIP": ("najmocniejsza próba", "maks. z 4 najmocniejszych prób"),
    **{typ: ("najmocniejsza próba", "najwyższe z prób o sile ≥ 93 % najlepszej") for typ in _ASH},
    "SQT": ("średnia z powtórzeń dnia", ""),
}


def _z_dnia(typ: str, proby: list, noga: str, naj) -> tuple[list, list, list]:
    """Numery wierszy, z których powstaje wynik dnia: (zwykły, najlepsza wartość, cała seria hopów)."""
    q = [q for q in proby if q["liczona"] and q["noga"] == noga]
    x = [w["x"] for w in q]
    if typ in ("CMJ", "SLJ"):
        return [w["i"] for w in x], [w["i"] for w in x], []
    if typ == "SJ":
        return [w["x"]["i"] for w in q if w["id"] == naj], [], []
    if typ in ("HJ", "SLHJ"):
        s = _najlepsza_seria(proby, noga)
        return (s["x"]["top"], s["x"]["top"], [] if s["x"].get("zlaczone") else [s["x"]["i"]]) if s else ([], [], [])
    if typ == "DJ":
        x = sorted((w for w in x if w["rsi"] is not None), key=lambda w: -w["rsi"])
        return [w["i"] for w in x[:3]] if len(x) > 2 else [], [w["i"] for w in x], []
    if typ == "SQT":
        return [i for w in x for i in w.get("top", [])], [], []
    pole = "pfbw" if typ in ("RSAIP", "RSKIP") else "pfn"
    x = sorted((w for w in x if w[pole] is not None), key=lambda w: -w[pole])
    mocne = [w for w in x if w[pole] >= _ASH_RFD["udzial"] * x[0][pole]] if typ in _ASH else x[:4]
    return [w["i"] for w in x[:1]], [w["i"] for w in mocne], []


def _katalog(typ: str, t: pd.DataFrame, D: dict, test: dict, masy: dict) -> list:
    """Metryki testu z listy VALD: wynik każdego dnia (`v` albo `L` i `P`), zmiana od poprzedniego dnia
    i — przy dwóch platformach — asymetria `a`. Listy idą w kolejności dni testu."""
    te_same, dni, lp = test.pop("te_same", None), test["dni"], NAZWY[typ][2].endswith("_lp")

    def kol(n):
        x = pd.to_numeric(t[n], errors="coerce").to_numpy(float) if n in t.columns else np.full(len(t), np.nan)
        return np.where(np.isfinite(x), x, np.nan)

    kg = t["_dzien"].map(masy).to_numpy(float) if typ in _BEZ_MASY else None
    poz, X, A = [], [], []
    for grupa, metryki in METRYKI.items():
        for nazwa, j, dec, kier in metryki:
            x, l, p = kol(KOLUMNA.get(nazwa, nazwa)), kol(nazwa + " (L)"), kol(nazwa + " (R)")
            if nazwa in BEZ_ZNAKU:
                x, l, p = abs(x), abs(l), abs(p)
            if nazwa == "Force at Zero Velocity":     # import trzyma pod jej nagłówkiem N/kg (patrz _fzv_w_n)
                x = l + p
                for q in (q for proby in D.values() for q in proby if "f" in q):
                    x[q["x"]["i"]] = np.nan if q["f"]["FZV"] is None else q["f"]["FZV"]
            elif nazwa == "Force at Zero Velocity / BM":
                x = np.where(x > 100, np.nan, x)      # patrz _slj
            elif nazwa == "Landing Stiffness":        # ≤ 0 = nieudany pomiar
                x, l = np.where(x > 0, x, np.nan), np.where((l > 0) & (p > 0), l, np.nan)
            elif nazwa == "Contact Time" and typ == "DJ":
                x = x * 1000                          # s → ms
            elif kg is not None and nazwa.endswith((" / BM", " / BW")):     # VALD dzieli przez to, co leży na platformie
                x = kol(nazwa[:-5]) / (kg if nazwa.endswith(" / BM") else kg * G)
            if typ == "SJ" and kier:                  # patrz z_wyniku
                x = np.where(x > 0, x, np.nan)
            if np.isfinite(x).any():
                # procent VALD, jak na kaflach; przy czasie ma błąd skali, a przy wartościach ujemnych dzieli przez
                # mniejszą nogę, więc te liczę z L i P. Noga ≤ 0 = bez asymetrii, jak w `_asym`; w Squat może być 0
                wieksza, mniejsza = np.maximum(l, p), np.minimum(l, p)
                a = ((p - l) / np.where(wieksza > 0, wieksza, np.nan) * 100 if j in ("ms", "s") or nazwa in BEZ_ZNAKU
                     else kol(nazwa + " % (Asym) (%)"))
                poz.append((nazwa, j, dec, kier, grupa))
                X.append(x)
                A.append(np.where((wieksza > 0) & ((mniejsza >= 0) if typ == "SQT" else (mniejsza > 0)), a, np.nan))
    if not poz:
        return []
    X, A = np.column_stack(X), np.column_stack(A)
    kolejny = ~t["TrialId"].duplicated().to_numpy()   # pierwszy wiersz próby; dalsze to następne hopy
    seria = np.array([p[4] in ("Best Hop", "Mean of Hops", "Fatigue") for p in poz])
    if typ in ("HJ", "SLHJ"):
        seria |= ~np.isfinite(X[~kolejny]).any(axis=0)
    sila_serii = np.array([p[0] == "Mean Peak Force" for p in poz])
    naj = np.array([bool(_REGULY[typ][1]) and p[4] != "Landing" and (
        p[3] == 1 if typ not in _NAJLEPSZE else p[0].startswith(_NAJLEPSZE[typ])) for p in poz])

    def srednia(x):
        n = np.isfinite(x).sum(axis=0)
        return np.where(n > 0, np.nansum(x, axis=0) / np.maximum(n, 1), np.nan)

    def wynik(d, noga):
        zw, mx, se = _z_dnia(typ, D[d], noga, (test["naj"] or {}).get(d) if typ == "SJ" else None)
        v = srednia(X[zw])
        if mx:
            m = np.where(np.isfinite(X[mx]), X[mx], -np.inf).max(axis=0)
            v = np.where(naj, np.where(np.isfinite(m), m, np.nan), v)
        elif naj.any():
            v = np.where(naj, np.nan, v)
        if typ in ("HJ", "SLHJ"):
            v = np.where(seria, srednia(X[se]), v)
        if typ == "SLHJ":      # jak kafel Peak Force: średnia z serii dnia
            s = [q["x"]["i"] for q in D[d] if q["liczona"] and q["noga"] == noga and not q["x"].get("zlaczone")]
            v = np.where(sila_serii, srednia(X[s]), v)
        return v

    def asymetria(d):          # jak `_asym`: średnia z liczonych prób; Hop Test: ze wszystkich serii
        q = [q for q in D[d] if q["liczona"] or q["powod"] == "słabsza seria"]
        if typ == "SQT":
            return srednia(A[[i for w in q for i in w["x"].get("top", [])]])
        a = srednia(A[[w["x"]["i"] for w in q if not w["x"].get("zlaczone")]])
        if typ == "HJ":
            a = np.where(seria, a, srednia(A[_z_dnia(typ, D[d], "Both", None)[0]]))
        return a

    W = {s: np.array([wynik(d, noga) for d in dni]) for s, noga in
         ((("L", "Left"), ("P", "Right")) if lp else (("v", "Both"),))}
    AS = None if lp else np.array([asymetria(d) for d in dni])

    def lista(x):
        return [_fl(float(y)) if y is not None and math.isfinite(y) else None for y in x]

    out = []
    for i, (nazwa, j, dec, kier, grupa) in enumerate(poz):
        w = {s: lista(x[:, i]) for s, x in W.items()}
        if not any(_ok(x) for x in w.values()):
            continue
        reg = ("średnia z serii dnia" if typ == "SLHJ" and sila_serii[i] else
               "najlepsza seria" if typ in ("HJ", "SLHJ") and seria[i] else _REGULY[typ][int(naj[i])])
        if nazwa == "RSI-modified":
            reg += ", z czasu lotu"
        if typ == "SLJ" and grupa == "Landing":
            reg += ", suma obu platform"
        for s, x in list(w.items()):
            v = dict(zip(dni, x))
            z = _zmiany(v, dec, lambda a, b: v[a] >= 0 and v[b] > 0 and (te_same is None or te_same(a, b)))[0]
            w["zm" + ("" if s == "v" else s)] = [z.get(d) for d in dni]
        if lp:
            w["as"] = [_fl(_asy(l, p)) if None not in (l, p) and min(l, p) >= 0 else None for l, p in zip(w["L"], w["P"])]
        elif np.isfinite(AS[:, i]).any():
            w["a"] = lista(AS[:, i])
        out.append(dict(id=nazwa, j=j, dec=dec, kier=kier, gr=grupa, regula=reg, **w))
    return out


# ── kontrakt ──────────────────────────────────────────────────────────────────
def _policzony(t: dict) -> bool:
    """Test ma choć jeden wynik — albo nie ma go tylko dlatego, że próby odrzucił
    trener (zostaje, żeby decyzję dało się cofnąć)."""
    return (any(v is not None for w in t["wiersze"] for s in ("v", "L", "P")
                for v in (w.get(s) or {}).values())
            or any(q["powod"] for proby in t["proby"].values() for q in proby))


def _masa_dnia(x: pd.DataFrame) -> float | None:
    """Z pierwszego CMJ albo IMTP dnia, a bez nich — z pierwszego testu. Hamstring ISO
    i ASH się nie liczą: na platformie leży sama noga albo ręka."""
    mc = pd.to_numeric(x["BW [KG]"], errors="coerce")
    mc = mc[(mc > 0) & ~x["Test Type"].isin(_BEZ_MASY)]
    glowne = mc[x["Test Type"].isin(["CMJ", "IMTP"])]
    mc = glowne if len(glowne) else mc
    return _fl(float(mc.iloc[0]), 2) if len(mc) else None


def _masa_testow(df: pd.DataFrame, testy: dict, dni: list) -> None:
    """Dopisuje do testu `masa` (z jego ważenia) i `inna_masa` — dni, w których ważyło się
    coś innego niż zwykle: ≥ 1 kg od CMJ tego dnia (bez CMJ: od mediany testów dnia) albo
    ≥ 10 % od obu najbliższych dni osoby. To zwykle test innej osoby, nie wynik."""
    t = df.assign(_kg=pd.to_numeric(df["BW [KG]"], errors="coerce")).drop_duplicates("TestId")
    t = t[(t["_kg"] > 0) & ~t["Test Type"].isin(_BEZ_MASY)]
    cmj = t[t["Test Type"] == "CMJ"].groupby("_dzien")["_kg"].mean()
    odniesienie = t["_dzien"].map(cmj).fillna(t.groupby("_dzien")["_kg"].transform("median"))
    inne = set(zip(*(t.loc[(t["_kg"] - odniesienie).abs() >= _INNA_MASA["kg"], k]
                     for k in ("Test Type", "_dzien"))))
    masy = [(x["d"], x["masa"]) for x in dni if x["masa"]]
    for i, (d, kg) in enumerate(masy):
        od = max(0, min(i - 1, len(masy) - 3))
        obok = [m for dd, m in masy[od:od + 3] if dd != d]
        if obok and all(abs(kg / m - 1) >= _INNA_MASA["udzial"] for m in obok):
            inne |= {(typ, d) for typ in testy}
    pierwsza = t.drop_duplicates(["Test Type", "_dzien"]).set_index(["Test Type", "_dzien"])["_kg"]
    for typ, test in testy.items():
        if typ not in _ASH:        # ASH: masa, przez którą dzielona jest siła
            test["masa"] = {d: _fl(pierwsza.get((typ, d)), 2) for d in test["dni"]}
        test["inna_masa"] = [d for d in test["dni"] if (typ, d) in inne and test["masa"][d]]


_KONTRAKTY: dict = {}


def zbuduj(nazwa: str, *, strefy_rsi: list, strefy_eur: list, strefy_dsi: list | None = None,
           plec: str | None = None, notatki: dict | None = None) -> dict:
    """Kontrakt v1 osoby. Dopóki nie zmieni się biblioteka, pt_osoby.json, przebiegi
    osoby ani strefy, zwraca ten sam obiekt z pamięci — tylko do odczytu."""
    nazwa = _norm(nazwa)
    klucz = (str(library.LIBRARY_PATH), _odcisk(library.LIBRARY_PATH), _odcisk(_plik_osob()),
             repr(strefy_rsi), repr(strefy_eur), repr(strefy_dsi), plec, repr(notatki))
    gotowy = _KONTRAKTY.get(nazwa)
    if (gotowy and gotowy["klucz"] == klucz
            and all(_odcisk(p) == o for p, o in gotowy["przebiegi"].items())):
        return gotowy["dane"]

    wpis = _wpis(nazwa)
    df = _wczytaj(nazwa)
    df = df[df["Test Type"].isin(KOLUMNY) & ~_pominiete(df, wpis)]
    P = {typ: _proby(df, typ, wpis) for typ in KOLUMNY}
    for typ in _SILOWE:
        _bez_build_up(P[typ])
    for typ, pole in _ROZGRZEWKA.items():
        _rozgrzewka(P[typ], pole)

    skoki = [q for typ in ("CMJ", "SJ", "SLJ") for proby in P[typ].values() for q in proby]
    magazyn, odciski = _przebiegi(
        df.loc[df["Test Type"].isin(["CMJ", "SJ", "SLJ"]), "TestId"].unique())
    krzywe = {}
    for q in skoki:
        w = magazyn.get(q["tid"], {})
        q["x"]["dip"] = w.get("dip")
        if not w:
            continue
        q["k"] = "k_" + q["id"]
        krzywe[q["k"]] = {**{k: v for k, v in w.items() if k != "dip"},
                          "masa": _fl(q["x"]["mc"], 2)}
        if "S" not in w:
            lp = {f: q["lp"][m] for f, m in _FAZY.items() if m in q["lp"]}
            krzywe[q["k"]]["pct"] = {f: _fl(v[2]) for f, v in lp.items()}
            krzywe[q["k"]]["lp"] = {f: [_fl(v[0]), _fl(v[1])] for f, v in lp.items()}

    # ASH nie waży człowieka: masa z testu na stojąco tego dnia, a bez niego — z najbliższego
    wazenia = {d: m for d, x in df.groupby("_dzien") if (m := _masa_dnia(x))}

    def masa_ciala(typ):
        z = {d: min(wazenia, key=lambda c: (abs(pd.Timestamp(c) - pd.Timestamp(d)), c)) for d in P[typ] if wazenia}
        return {d: wazenia[c] for d, c in z.items()}

    def ash(typ):
        masy = masa_ciala(typ)
        return {**_ash(typ, P[typ], masy), "masa": {d: masy.get(d) for d in P[typ]}}

    lot_cmj = _max([q["x"]["lot"] for proby in P["CMJ"].values() for q in proby if q["liczona"]])
    testy = {
        "CMJ": _cmj(P["CMJ"], wpis.get("cmj_asym") or []),
        "SJ": _sj(P["SJ"], P["CMJ"]),
        "SLJ": _slj(P["SLJ"], _fzv_w_n() if P["SLJ"] else {}, lot_cmj),
        "HJ": _hj(P["HJ"], lot_cmj),
        "SLHJ": _slhj(P["SLHJ"], lot_cmj),
        "DJ": _dj(P["DJ"]),
        "IMTP": _imtp(P["IMTP"]),
        "SLHNTI": _slhnti(P["SLHNTI"]),
        "RSAIP": _iso("RSAIP", P["RSAIP"], plec),
        "RSKIP": _iso("RSKIP", P["RSKIP"], plec),
        **{typ: ash(typ) for typ in _ASH},
        "SQT": _sqt(P["SQT"]),
    }
    testy = {typ: t for typ, t in testy.items() if _policzony(t)}
    for typ, t in testy.items():
        t["katalog"] = _katalog(typ, df[df["Test Type"] == typ], P[typ], t, masa_ciala(typ))
    strefy = {"rsi": copy.deepcopy(strefy_rsi), "eur": copy.deepcopy(strefy_eur),
              "dsi": copy.deepcopy(strefy_dsi or []), "asym": copy.deepcopy(_STREFY_ASYM), "dip": _DIP_MAX}
    if any(typ in testy for typ in _ASH):
        strefy.update({typ: _strefy_ash(typ) for typ in _ASH})
    if "RSAIP" in testy and plec in NATERA:
        strefy["RSAIP"] = _strefy_natery(plec)
    # wskaźniki z dwóch testów, na dole przeglądu
    wskazniki = [w for w in testy.get("SJ", {}).get("wiersze", []) if w["id"] == "eur"]
    if "CMJ" in testy and "IMTP" in testy:
        wskazniki.append(_dsi(P["CMJ"], P["IMTP"]))
    wskazniki = [w for w in wskazniki if _ok(w["v"].values())]
    for w in [w for t in testy.values() for w in t["wiersze"]] + wskazniki:
        if "strefy" in w and w["typ"] == "lp":
            for s in "LP":
                w["strefa" + s] = {d: _strefa(x, strefy[w["strefy"]], w["dec"]) for d, x in w[s].items()}
        elif "strefy" in w:
            w["strefa"] = {d: _strefa(x, strefy[w["strefy"]], w["dec"]) for d, x in w["v"].items()}

    # najpierw testy z najświeższego dnia, w kolejności wykonania; potem starsze
    start = df.groupby(["Test Type", "_dzien"])["_start"].min()
    kolejnosc = sorted(testy, key=lambda t: start[t, testy[t]["dni"][-1]])
    kolejnosc.sort(key=lambda t: testy[t]["dni"][-1], reverse=True)
    litery = [t for t in _ASH if t in testy]          # ASH: I, Y, T obok siebie
    if litery:
        i = min(map(kolejnosc.index, litery))
        kolejnosc = kolejnosc[:i] + litery + [t for t in kolejnosc[i:] if t not in litery]
    dni = [{"d": d, "masa": _masa_dnia(df[df["_dzien"] == d]),
            "testy": [t for t in kolejnosc if d in testy[t]["dni"]]}
           for d in sorted({d for t in testy.values() for d in t["dni"]})]
    for x in dni:
        if (notatki or {}).get(x["d"]):
            x["nota"] = notatki[x["d"]]
    ostatni = next((x for x in reversed(dni) if x["masa"]), {})
    _masa_testow(df, testy, dni)

    dane = {
        "wersja": 1, "zrodlo": "biblioteka apki",
        "osoba": {"nazwa": nazwa, "plec": plec,
                  "masa": {"kg": ostatni.get("masa"), "dzien": ostatni.get("d")}},
        "dni": dni, "kolejnosc": kolejnosc, "testy": testy, "wskazniki": wskazniki,
        "krzywe": krzywe,
        "strefy": strefy, "kolory": copy.deepcopy(_KOLORY),
        "ukryte": list(wpis.get("ukryte") or []),
    }
    _KONTRAKTY[nazwa] = {"klucz": klucz, "przebiegi": odciski, "dane": dane}
    return dane


def do_wydruku(nazwa: str) -> tuple[set, dict]:
    """Dla „Drukuj PDF": (próby, których panel nie liczy decyzją trenera; {próba, z której
    jest wynik SJ: czy bez dipu, None = nie ma krzywej})."""
    wpis, df = _wpis(nazwa), _wczytaj(nazwa)
    nie = {t for t, v in (wpis.get("proby") or {}).items() if (v or {}).get("liczona") is False}
    sj = zbuduj(nazwa, strefy_rsi=[], strefy_eur=[])["testy"].get("SJ") or {}
    czysty = next((w["czysty"] for w in sj.get("wiersze") or [] if w["id"] == "jh"), {})
    naj = {i: czysty.get(d) for d, i in (sj.get("naj") or {}).items() if i}
    return (nie | set(df.loc[_pominiete(df, wpis), "TrialId"]),
            {t: naj[t[:8]] for t in df["TrialId"].unique() if t[:8] in naj})


def id_testow(nazwa: str) -> set:
    """TestId osoby w bibliotece — po imporcie widać, czy cokolwiek doszło."""
    return set(_wczytaj(nazwa)["TestId"])


def sygnatura(dane: dict) -> str:
    """Skrót treści kontraktu — panel rysuje się od nowa tylko, gdy się zmieni."""
    return hashlib.sha1(json.dumps(dane, sort_keys=True).encode()).hexdigest()


# ── decyzje o próbach ─────────────────────────────────────────────────────────
@contextlib.contextmanager
def _blokada():
    """Od odczytu do zapisu pt_osoby.json jeden proces naraz — dwie karty apki nie
    zgubią sobie decyzji."""
    katalog = os.open(library.LIBRARY_DIR, os.O_RDONLY)
    try:
        fcntl.flock(katalog, fcntl.LOCK_EX)
        yield
    finally:
        os.close(katalog)


def zmien_nazwe(stara: str, nowa: str) -> bool:
    """Po zmianie nazwiska w bibliotece wpis (decyzje o próbach) idzie za osobą.
    False: osoba nie miała wpisu albo nowe nazwisko już go ma."""
    with _blokada():
        stan = _czytaj_osoby()
        klucz = _klucz_osoby(stan, stara)
        if klucz is None or _klucz_osoby(stan, nowa) is not None:
            return False
        stan["osoby"] = {_norm(nowa) if k == klucz else k: w for k, w in stan["osoby"].items()}
        _zapisz_osoby(stan)
        return True


def ustaw_probe(nazwa: str, id8: str, liczona: bool) -> bool:
    """„Nie licz" (False) dopisuje decyzję o próbie, „licz" (True) usuwa dowolną, a w teście
    siłowym zapisuje, że próba się liczy mimo reguły rozgrzewki.
    True, gdy plik się zmienił. ValueError: `id8` nie wskazuje dokładnie jednej
    próby albo plik jest uszkodzony."""
    proby = _wczytaj(nazwa).drop_duplicates("TrialId")
    proby = proby[proby["TrialId"].str[:8] == id8]
    if len(proby) != 1:
        raise ValueError(f"próba {id8!r}: pasujących w bibliotece {len(proby)}, musi być 1")
    q = proby.iloc[0]
    with _blokada():
        stan = _czytaj_osoby()
        klucz = _klucz_osoby(stan, nazwa) or _norm(nazwa)
        wpis = stan["osoby"][klucz] = stan["osoby"].get(klucz) or {}
        decyzje = wpis.get("proby") or {}
        if liczona and q["Test Type"] in _SILOWE:
            if (decyzje.get(q["TrialId"]) or {}).get("liczona") is True:
                return False
            decyzje[q["TrialId"]] = {"liczona": True, "typ": q["Test Type"], "dzien": q["_dzien"], "nr": int(q["_nr"])}
        elif liczona:
            if q["TrialId"] not in decyzje:
                return False
            del decyzje[q["TrialId"]]
        else:
            if (decyzje.get(q["TrialId"]) or {}).get("liczona") is False:
                return False
            decyzje[q["TrialId"]] = {"liczona": False, "powod": "ręcznie",
                                     "typ": q["Test Type"], "dzien": q["_dzien"],
                                     "nr": int(q["_nr"])}
        wpis["proby"] = decyzje
        _zapisz_osoby(stan)
        return True


def ustaw_kafel(nazwa: str, kafel: str, ukryty: bool) -> bool:
    """Kafel Przeglądu ukryty albo przywrócony (`kafel` = jego id z panelu). True, gdy
    plik się zmienił."""
    if not re.fullmatch(r"[A-Za-z]{1,12}(:[a-z]{1,8})?", kafel):
        raise ValueError(f"nieznany kafel {kafel!r}")
    with _blokada():
        stan = _czytaj_osoby()
        klucz = _klucz_osoby(stan, nazwa) or _norm(nazwa)
        wpis = stan["osoby"][klucz] = stan["osoby"].get(klucz) or {}
        ukryte = wpis.pop("ukryte", [])
        if ukryty == (kafel in ukryte):
            return False
        ukryte = ukryte + [kafel] if ukryty else [k for k in ukryte if k != kafel]
        if ukryte:
            wpis["ukryte"] = ukryte
        _zapisz_osoby(stan)
        return True


def _zapisz_osoby(stan: dict) -> None:
    """Atomowo (temp + os.replace), z kopią dzienną i prawami dotychczasowego pliku."""
    p = _plik_osob()
    library.daily_backup(p)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(stan, f, ensure_ascii=False, indent=1)
        if p.exists():
            os.chmod(tmp, stat.S_IMODE(os.stat(p).st_mode))
        os.replace(tmp, p)
    except BaseException:
        os.unlink(tmp)
        raise


# ── nowsze testy w VALD ───────────────────────────────────────────────────────
def _czarna_lista() -> set:
    """Testy wykluczone z importu w całości (vald-api/data/blacklist_trials.json)."""
    try:
        d = json.loads((_PULLE / "blacklist_trials.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    return {x.get("testId") for x in d.get("excluded") or [] if x.get("no_repeats") is None}


def nowsze_w_vald(nazwa: str) -> str | None:
    """Dzień („RRRR-MM-DD") najnowszego testu, który jest w surowych pullach, a nie ma go
    w bibliotece. Liczę od ostatniego dnia osoby w bibliotece — inaczej dawno skasowany
    test wracałby jako nowy. Tylko nagłówki testów (tests.csv)."""
    wpis, df = _wpis(nazwa), _wczytaj(nazwa)
    moje, naj = set(df["TestId"]), None
    znane = moje | _czarna_lista()
    typy = set(KOLUMNY) - set(wpis.get("pomin_testy") or [])
    ostatni = df["_dzien"].max() if len(df) else ""
    pulle = list(_PULLE.glob("*/tests.csv"))
    # zaraz po pullu apka importuje sama; drugi zapis biblioteki naraz mógłby ją uszkodzić
    if pulle and time.time() - max(p.stat().st_mtime for p in pulle) < _PULL_W_TOKU_S:
        return None
    testy = [t for p in pulle for t in _testy_pulla(p, _odcisk(p))]
    # profil VALD osoby: z wpisu albo z testów, które już ma w bibliotece
    pidy = {wpis["pid"]} if wpis.get("pid") else {p for p, _, i, _ in testy if i in moje}
    for pid, typ, test, kiedy in testy:
        if pid not in pidy or typ not in typy or test in znane or not kiedy:
            continue
        dzien = (datetime.fromisoformat(kiedy[:19])
                 .replace(tzinfo=timezone.utc).astimezone(_WARSZAWA).strftime("%Y-%m-%d"))
        if dzien >= max(ostatni, naj or ""):
            naj = dzien
    return naj


@functools.lru_cache(maxsize=512)
def _testy_pulla(p: Path, odcisk) -> list:
    """Nagłówki testów z jednego pulla; `odcisk` pliku unieważnia pamięć."""
    with open(p, newline="", encoding="utf-8") as f:
        return [(t.get("profileId"), t.get("testType"), t.get("testId"), t.get("recordedDateUtc"))
                for t in csv.DictReader(f)]

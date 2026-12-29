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
- <LIBRARY_DIR>/przebiegi/<TestId>.json — krzywe siły, dip w SJ i spadek przed startem w testach siły (tools/pt_przebiegi.py).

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

from . import library, testy_reczne
from .krzywe import ISO, rozjazdy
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
    "przed": "Baseline Force",                          # tuż przed startem, patrz _zly_start
}
KOLUMNY = {
    "CMJ": {
        **_SKOK,
        "ci": "Concentric Impulse",
        "fzvL": "Force at Zero Velocity (L)",
        "fzvP": "Force at Zero Velocity (R)",
        "epf": "Eccentric Peak Force",
        "epfkg": "Eccentric Peak Force / BM",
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
    "IMTP": {**{k: _ISO[k] for k in ("pfn", "pfbw", "f100", "przed")}, "f200": "Force at 200ms"},
    **{typ: {                                           # ponad ciężar nogi na platformie
        "pfn": "Net Peak Vertical Force",
        "f50": "Net Force at 50ms",
        "f100": "Net Force at 100ms",
        "f150": "Net Force at 150ms",
        "f200": "Net Force at 200ms",
    } for typ in ("SLHNTI", "SLHNNI")},
    "RSAIP": _ISO,
    "RSKIP": _ISO,
    **{typ: {"pfn": "Peak Vertical Force", "rfd100": "RFD - 100ms"}
       for typ in ("SHLDISOI", "SHLDISOY", "SHLDISOT")},
    "SQT": {"glebokosc": "Squat Depth", "emf": "Eccentric Mean Force"},
    # rzadkie testy, na stronie razem w zakładce „More tests” (Filip 2026-12-25: każdy ma mieć wszystkie swoje testy)
    "PPU": {"puh": "Push Up Height (Flight Time)", "tpf": "Takeoff Peak Force"},
    "LAH": {"tts": "Time to Stabilisation", "pdl": "Peak Drop Landing Force"},
    "SLSQT": {"gl": "Squat Depth", "epv": "Eccentric Peak Velocity [m/s] ", "cpv": "Concentric Peak Velocity",
              "ei": "Eccentric Impulse", "ci": "Concentric Impulse"},
    "SLSB": {"cop": "Area of CoP Ellipse", "ml": "CoP Range - Medial-Lateral",
             "ap": "CoP Range - Anterior-Posterior", "vel": "Mean Velocity"},
    **{typ: {"pfn": "Peak Vertical Force", "f100": "Force at 100ms", "rfd100": "RFD - 100ms"}
       for typ in ("SEICR", "SLSEICR")},
}
KOLUMNY["ABCMJ"] = KOLUMNY["CMJ"]
_LOADED = ("LCMJ", "LSJ")                    # skoki z ciężarem: razem w zakładce „Loaded Jump” (Filip 2026-12-25)
KOLUMNY.update({typ: {**KOLUMNY["CMJ"], "kg": "Additional Load", "ppn": "Peak Power"} for typ in _LOADED})
KOLUMNY["SLSBZ"] = KOLUMNY["SLSB"]
KOLUMNY["SLDJ"], KOLUMNY["ISOSQT"] = KOLUMNY["DJ"], KOLUMNY["IMTP"]      # Filip 2026-12-26
_DJ = ("DJ", "SLDJ")
_W_DAL = ("BJ", "SLBJ")                       # mierzone taśmą, wpisywane ręcznie (Filip 2026-12-27)
KOLUMNY.update({typ: {"bj": testy_reczne.KOL} for typ in _W_DAL})
_JAK_CMJ = ("CMJ", "ABCMJ", *_LOADED)        # ten sam skok, więc ta sama strona, asymetrie i krzywa z fazami
Z_KRZYWA = (*_JAK_CMJ, "SJ", "SLJ", "DJ")
# Metryki z dwóch platform: kolumny „<metryka> (L)", „<metryka> (R)"
# i „<metryka> % (Asym) (%)" — procent VALD ma już nasz znak (minus = lewa).
# Zestaw i kolejność asymetrii w CMJ, SJ i SL CMJ: Filip 2026-12-23, Eccentric Impulse w CMJ: 2026-12-25.
_ECC = "Eccentric Impulse"
_ASYM = [
    ("Eccentric Braking Impulse", ""),
    (_ECC, "całe zejście w dół"),
    ("Eccentric Deceleration Impulse", ""),
    ("Eccentric Deceleration RFD", "jak szybko hamuje ekscentrykę"),
    ("Force at Zero Velocity", "najniższy moment zejścia\u00a0– przejście ecc w conc"),
    ("Concentric Impulse", ""),
    ("P1 Concentric Impulse", ""),
    ("P2 Concentric Impulse", ""),
    ("Peak Landing Force", ""),
]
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
    "CMJ": [m for m, _ in _ASYM],
    "SJ": _SJ_ASYM + _SJ_ASYM2,
    "HJ": ["Mean Peak Force"],
    "DJ": ["Peak Drop Landing Force", "Peak Drive-Off Force"],
    "IMTP": ["Peak Vertical Force", *_IMTP_ASYM2.values()],
    "SQT": [m for m, _ in _SQT_ASYM],
    "PPU": ["Eccentric Impulse", "Concentric Impulse", "Takeoff Peak Force", "Peak Landing Force"],
    "LAH": ["Peak Drop Landing Force"],
}
DWIE_PLATFORMY.update({typ: DWIE_PLATFORMY["CMJ"] for typ in ("ABCMJ", *_LOADED)})
DWIE_PLATFORMY["ISOSQT"] = DWIE_PLATFORMY["IMTP"]
# procent L/P w fazach skoku na krzywej: te same metryki, które stoją w tabeli obok niej
# (Filip 2026-12-25); SJ ma z nich tylko Concentric i Landing, SL CMJ nie ma impulsu całego zejścia
_FAZY = {
    "Eccentric": _ECC,
    "FZV": "Force at Zero Velocity",
    "Concentric": "Concentric Impulse",
    "Landing": "Peak Landing Force",
}
DWIE_PLATFORMY["DJ"] += list(_FAZY.values())   # tylko do faz na krzywej
_FAZY_SLJ = {"Eccentric": "edi", "Concentric": "ci"}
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
    "SLHJ": ("Single Leg Hop Test", "pogo jednonóż", "hop_lp", "SL Hop Test", "Seria"),
    "DJ": ("Drop Jump", "zeskok ze skrzyni", "hop", "Drop Jump", "Próba"),
    "SLDJ": ("Single Leg Drop Jump", "zeskok ze skrzyni na jedną nogę", "hop_lp", "SL Drop Jump", "Próba"),
    "BJ": ("Broad Jump", "skok w dal", "hop", "Broad Jump", "Próba"),
    "SLBJ": ("SL Broad Jump", "", "hop_lp", "SL Broad Jump", "Próba"),     # bez wyjaśniania skrótu (Filip 2026-12-27)
    "IMTP": ("IMTP", "izometryczny ciąg z połowy uda", "iso", "IMTP", "Próba"),
    "ISOSQT": ("Squat ISO", "izometryczny przysiad", "iso", "Squat ISO", "Próba"),
    "SLHNTI": ("Hamstring 90/20", "zginacze", "iso_lp", "Hamstring 90/20", "Próba"),
    "SLHNNI": ("Hamstring 90/90", "zginacze", "iso_lp", "Hamstring 90/90", "Próba"),
    "RSAIP": ("Run Specific Ankle ISO Push", "siłowo łydka", "iso_lp", "Ankle ISO push", "Próba"),
    "RSKIP": ("Run Specific Knee ISO Push", "siłowo czwórka", "iso_lp", "Knee ISO push", "Próba"),
    "SHLDISOI": ("ASH I", "bark, ramię 180°", "iso_lp", "ASH I", "Próba"),
    "SHLDISOY": ("ASH Y", "bark, ramię 135°", "iso_lp", "ASH Y", "Próba"),
    "SHLDISOT": ("ASH T", "bark, ramię 90°", "iso_lp", "ASH T", "Próba"),
    "SQT": ("Squat Assessment", "przysiad bez obciążenia", "asym", "Squat Assessment", "Powtórzenie"),
    "ABCMJ": ("Abalakov Jump", "CMJ z zamachem rąk", "skok", "Abalakov", "Skok"),
    "LCMJ": ("Loaded CMJ", "CMJ z obciążeniem", "skok", "Loaded CMJ", "Skok"),
    "LSJ": ("Loaded SJ", "SJ z obciążeniem", "skok", "Loaded SJ", "Skok"),
    "PPU": ("Plyometric Push Up", "pompka z wybiciem", "inny", "Push Up", "Próba"),
    "LAH": ("Land and Hold", "zeskok i utrzymanie pozycji", "inny", "Land and Hold", "Próba"),
    "SLSQT": ("Single Leg Squat", "przysiad na jednej nodze", "inny_lp", "SL Squat", "Seria"),
    "SLSB": ("Single Leg Stand", "stanie na jednej nodze, oczy otwarte", "inny_lp", "SL Stand", "Próba"),
    "SLSBZ": ("Single Leg Stand, Eyes Closed", "stanie na jednej nodze, oczy zamknięte", "inny_lp", "SL Stand, Eyes Closed", "Próba"),
    "SEICR": ("Seated Calf ISO", "łydka w siadzie, obunóż", "iso", "Seated Calf ISO", "Próba"),
    "SLSEICR": ("SL Seated Calf ISO", "łydka w siadzie, jednonóż", "iso_lp", "SL Seated Calf ISO", "Próba"),
}
# testy z zakładki „More tests”: rzadkie, więc na Przeglądzie ich nie ma (Filip 2026-12-25)
_INNE_TESTY = ("SQT", "SLSB", "SLSBZ", "ABCMJ", "PPU", "LAH", "SLSQT", "SEICR", "SLSEICR")
# zakładki, dni i Przegląd u każdego w tej samej kolejności (Filip 2026-12-25)
_KOLEJNOSC = ("CMJ", "SLJ", "SJ", *_LOADED, "HJ", "SLHJ", *_DJ, *_W_DAL, "IMTP", "ISOSQT", "RSAIP", "RSKIP",
              "SHLDISOI", "SHLDISOY", "SHLDISOT", "SLHNTI", "SLHNNI", *_INNE_TESTY)
# kafle schowane na Przeglądzie, dopóki ktoś ich nie włączy: asymetria IMTP (Filip 2026-12-25)
_UKRYTE_OD_RAZU = ("IMTP:as",)
# pole próby → nazwa kolumny na liście prób, jednostka, miejsca po przecinku
KOL_OPIS = {
    "bj": ("Odległość", "cm", 1),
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
    "f50": ("Force at 50 ms", "N", 0),
    "f100": ("Force at 100 ms", "N", 0),
    "f150": ("Force at 150 ms", "N", 0),
    "f200": ("Force at 200 ms", "N", 0),
    "kg": ("Obciążenie", "kg", 0),
    "ppn": ("Peak Power", "W", 0),
    "puh": ("Push Up Height", "cm", 1),
    "tpf": ("Takeoff Peak Force", "N", 0),
    "tts": ("Time to Stabilisation", "s", 2),
    "pdl": ("Peak Drop Landing Force", "N", 0),
    "gl": ("Squat Depth", "cm", 1),
    "cpv": ("Concentric Peak Velocity", "m/s", 2),
    "ei": ("Eccentric Impulse", "N·s", 0),
    "ci": ("Concentric Impulse", "N·s", 0),
    "cop": ("Area of CoP Ellipse", "mm²", 0),
    "ml": ("CoP Range ML", "mm", 0),
    "ap": ("CoP Range AP", "mm", 0),
    "vel": ("Mean Velocity", "mm/s", 1),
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
_CEL_RFD = 500                               # ASH, N/s (Filip)
# Jedna zasada wyboru prób we wszystkich testach siły (Filip 2026-12-26): Peak Force z najlepszej próby nogi albo ręki,
# a siła w 50–200 ms i RFD najwyższe z prób o sile ≥ 90 % najlepszej. ASH zostaje przy swoich 93 % (Filip 2026-12-26)
_MOCNA, _MOCNA_ASH = 0.9, 0.93
_MOCNA_T, _MOCNA_ASH_T = f"{_MOCNA * 100:.0f} %", f"{_MOCNA_ASH * 100:.0f} %"
_NAJ, _Z_MOCNYCH = "najlepsza próba", f"maks. z prób ≥ {_MOCNA_T} Peak Force"
_Z_MOCNYCH_ASH = _Z_MOCNYCH.replace(_MOCNA_T, _MOCNA_ASH_T)
SZYBKA = re.compile(r"(Net )?Force at \d+ms|RFD - \d")      # kolumny VALD, których ta zasada dotyczy
# Na stojąco próba ze złym startem daje tylko Peak Force. Siła tuż przed startem w × masy ciała: poniżej 0,9 VALD złapał
# start przy wchodzeniu na platformę, powyżej 1,5 pchanie ruszyło wcześniej i podnosi siłę w 100 ms. Górna granica jest
# robocza, z rozkładu prób w bibliotece; VALD zaleca napięcie do 100 N ponad masę, Natera 2,5 % masy
_START = (0.9, 1.5)
# To samo, gdy tuż przed startem siła spada o więcej niż 10 % masy ciała: złapanie luzu i szarpnięcie (Filip 2026-12-27).
# Próg z rozkładu prób w bibliotece, nie z publikacji; próba bez krzywej ma spadek nieznany i liczy się jak bez niego
_SPADEK = 10
# na platformie leży noga albo ręka, ktoś jest w podporze albo stoi ze sztangą: to nie jest masa ciała
_BEZ_MASY = ("SLHNTI", "SLHNNI", *_ASH, *_LOADED, "PPU", "SLSB", "SLSBZ", "SEICR", "SLSEICR")
_DIP_MAX = 5                                 # % masy ciała; większy spadek przed wybiciem = dip
_ROZGRZEWKA = {"CMJ": "jh", "SJ": "jh", "DJ": "rsi", "IMTP": "pfn", "ISOSQT": "pfn"}   # pole, po którym ją widać
# testy siłowe: podejście o Peak Force niższym o co najmniej 20 % od najlepszego tej samej
# nogi albo ręki to rozgrzewka przed właściwymi próbami i się nie liczy (Filip 2026-12-25)
# Hamstring 90/20 i 90/90: 20 % od średniej z trzech najlepszych (kolumna „średnia z 3"), bo od maksimum
# odpadały trzy próby nogi z pięciu, a rozgrzewką była jedna (Filip 2026-12-25)
_SILOWE, _BUILD_UP = ("RSKIP", "RSAIP", "IMTP", "ISOSQT", "SLHNTI", "SLHNNI", *_ASH, "SEICR", "SLSEICR"), 0.8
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
                if ({"L", "P"} <= set(w) or "S" in w) and ("start" in w or len(w["fazy"]) == 5):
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
    if "Bodyweight in Kilograms" in df.columns:      # −1 = test bez ważenia: VALD waży wtedy w każdej próbie
        kg = pd.to_numeric(df["BW [KG]"], errors="coerce")
        df["BW [KG]"] = kg.where(kg > 0, pd.to_numeric(df["Bodyweight in Kilograms"], errors="coerce"))
    if "Eyes Closed" in df.columns:                  # inne warunki to inny test, nie wspólna średnia (Filip 2026-12-25)
        df["Test Type"] = df["Test Type"].mask((df["Test Type"] == "SLSB") & (df["Eyes Closed"] == 1), "SLSBZ")
    if "Rep" not in df.columns:
        df["Rep"] = df.groupby("TrialId").cumcount()
    df = df.drop_duplicates(["TrialId", "Rep"], keep="last")
    df["_start"] = df.groupby("TestId")["Date"].transform("min")
    df["_proba"] = df.groupby("TrialId")["Date"].transform("min")
    # Drop Jump: wszystkie próby testu mają w VALD ten sam czas — kolejność z Drop Landing
    df["_ladowanie"] = df["Drop Landing"].where(df["Test Type"].isin(_DJ))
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
    if typ in _JAK_CMJ:
        # impuls całego zejścia VALD podaje w dwóch częściach. Procent wychodzi ten sam co z Eccentric
        # Mean Force. W SL CMJ impulsy są netto, więc na całym zejściu dają zero i nie ma czego porównać.
        ecc = [[None if None in c else sum(c) for c in zip(_liczby(t, f"Eccentric Unloading Impulse ({n})"),
                                                           _liczby(t, f"Eccentric Deceleration Impulse ({n})"))] for n in "LR"]
        lp[_ECC] = [(l, p, None if None in (l, p) else _asy(l, p)) for l, p in zip(*ecc)]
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


def _bez_build_up(D: dict, ile: int = 1) -> None:
    """Testy siłowe: podejścia rozgrzewkowe wypadają z wyników dnia. „Licz" trenera zostaje.
    `ile`: z tylu najlepszych prób nogi liczy się poziom odniesienia."""
    for proby in D.values():
        for noga in {q["noga"] for q in proby}:
            s = [q for q in proby if q["liczona"] and q["noga"] == noga and q["x"]["pfn"] is not None]
            naj = sorted(q["x"]["pfn"] for q in s)[-ile:]
            for q in s:
                if q["x"]["pfn"] <= _BUILD_UP * sum(naj) / len(naj) and not q["wymus"]:
                    q["liczona"], q["powod"] = False, "rozgrzewka"


def _liczone_dni(D: dict) -> dict:
    """Bez dni, w których nie liczy się żadna próba: na stronie ich nie ma (Filip 2026-12-25)."""
    return {d: proby for d, proby in D.items() if any(q["liczona"] for q in proby)}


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
        w["zmL"], w["zm0L"] = _zmiany(w["L"], dec, te_same)
        w["zmP"], w["zm0P"] = _zmiany(w["P"], dec, te_same)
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


def _test(typ: str, D: dict, pola: tuple, wiersze: list, kafel: list, bez_kolumny: tuple = (), **kw) -> dict:
    nazwa, pl, rodzina, skrot, proba_nazwa = NAZWY[typ]

    def pole(q, k):
        v = q["x"][k]
        return v if k == "n" else _fl(abs(v) if v is not None and k in ("cmd", "epv") else v)

    def proba(q, proby):
        p = {"nr": q["nr"], "id": q["id"], "noga": q["noga"],
             "liczona": q["liczona"], "powod": q["powod"],
             "w": {k: pole(q, k) for k in (*pola, *bez_kolumny)},
             "a": {m: _fl(v[2]) for m, v in q["lp"].items()} if typ in (*_JAK_CMJ, "SJ", "DJ") else {},
             "k": q.get("k")}
        if typ == "SLJ":
            p["f"] = {k: _fl(v) for k, v in q["f"].items()}
        if q.get("rozg"):
            p["rozg"] = True
        if typ in _SILOWE and q["liczona"] and (czemu := _tylko_pf(proby, q, _prog(typ))):
            p["pf"] = czemu
        return p

    jest = {w["id"] for w in wiersze}
    return dict(
        nazwa=nazwa, skrot=skrot, pl=pl, rodzina=rodzina, dni=list(D), wiersze=wiersze,
        proby={d: [proba(q, proby) for q in proby] for d, proby in D.items()} if pola else {},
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


def _cmj(D: dict, dodatkowe: list, typ: str = "CMJ", kg: float | None = None) -> dict:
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
    for x in (q["x"] for proby in D.values() for q in proby):
        x["cikg"] = x["ci"] / x["mc"] if x["ci"] is not None and x["mc"] else None
        x["fzvn"] = None if None in (x["fzvL"], x["fzvP"]) else x["fzvL"] + x["fzvP"]

    def na_kg(id_, nazwa, j, dec, n, jn="N"):
        """Najlepszy wynik dnia na kg, a obok ten sam skok bez dzielenia przez masę."""
        naj = {d: max((q["x"] for q in proby if q["liczona"] and q["x"][id_] is not None),
                      key=lambda x: x[id_], default={}) for d, proby in D.items()}
        return _w(id_, nazwa, j, dec, "wynik", 1, "najlepszy wynik dnia", jn=jn,
                  v={d: _fl(x.get(id_)) for d, x in naj.items()},
                  n={d: _fl(x.get(n)) for d, x in naj.items()})

    # zestaw i kolejność: Filip 2026-12-25; masę ciała dokłada na początek `zbuduj`
    wiecej = [
        _w("pp", "Peak Power / BM", "W/kg", 1, "wynik", 1, "najlepszy wynik dnia",
           v=_dzien(D, _max, "pp")),
        na_kg("cikg", "Concentric Impulse", "N·s/kg", 2, "ci", "N·s"),
        na_kg("fzvkg", "Force at Zero Velocity", "N/kg", 1, "fzvn"),
        na_kg("epfkg", "Eccentric Peak Force", "N/kg", 1, "epf"),
        _w("rfdkg", "Eccentric Deceleration RFD", "N/s/kg", 0, "wynik", 1, "najlepszy wynik dnia",
           v=_dzien(D, _max, "rfdkg")),
        *(w for w in wiersze if w["id"] in ("ct", "ed")),
        _w("conc", "Concentric Duration", "ms", 0, "strategia", 0, "średnia dnia",
           v=_dzien(D, _sr, "conc")),
    ]
    if typ in _LOADED:
        return _z_obciazeniem(typ, D, kg, wiersze, wiecej)
    # Abalakov: na kafelku sama wysokość (Filip 2026-12-02)
    return _test(typ, D, _POLA_SKOKU, wiersze, ["jh"] if typ == "ABCMJ" else ["jh", "rsimod"], wiecej=wiecej,
                 naj=_skok_dnia(D))


def _z_obciazeniem(typ: str, D: dict, kg: float | None, wiersze: list, wiecej: list) -> dict:
    """Strona CMJ z jednym ciężarem, bez wartości na kg: VALD dzieli raz przez masę ciała, a raz przez masę ze sztangą."""
    wiecej = [_w("ppn", "Peak Power", "W", 0, "wynik", 1, "najlepszy wynik dnia", v=_dzien(D, _max, "ppn"))] + [
        w for w in wiecej if w["id"] in ("ct", "ed", "conc")]
    # SJ nie ma zejścia: VALD wpisuje wtedy zero albo nic
    wiersze, wiecej = ([w for w in l if (_ok if w["typ"] == "asym" else any)(w["v"].values())] for l in (wiersze, wiecej))
    pola = [k for k in ("jh", "rsimod", *_POLA_SKOKU[2:-1], "ppn") if any(q["x"][k] for proby in D.values() for q in proby)]
    t = _test(typ, D, tuple(pola), wiersze, ["jh", "rsimod"], wiecej=wiecej, naj=_skok_dnia(D))
    if kg:
        t["nazwa"] = t["skrot"] = f"{t['nazwa']} · {kg:g} kg".replace(".", ",")
        return t
    for w in (w for w in wiersze + wiecej if "zm" in w):       # ciężar nie wpisany w VALD: nie wiadomo, czy ten sam
        w["zm"] = w["zm0"] = dict.fromkeys(D)
    return {**t, "te_same": lambda a, b: False}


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
    D = _liczone_dni(D)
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
    pary = {d: {f"{l['id']}|{p['id']}": {**{k: _fl(_asy(l["f"][_FAZY_SLJ.get(k, k)], p["f"][_FAZY_SLJ.get(k, k)])) for k in l["f"]},
                                         **{k: _fl(_asy(l["x"][k], p["x"][k])) for k in _POLA_SKOKU}}
                for l in proby if l["noga"] == "Left" for p in proby if p["noga"] == "Right"}
            for d, proby in D.items()}
    lewa, prawa = _skok_dnia(D, "Left"), _skok_dnia(D, "Right")
    wiecej = [_w_asym(nazwa, {d: _fl(_asy(srednia(d, k, "Left"), srednia(d, k, "Right"))) for d in D})
              for k, nazwa in (("Eccentric", "Eccentric Deceleration Mean Force"),
                               ("Concentric", "Concentric Mean Force"))]
    wiecej = [w for w in wiecej if _ok(w["v"].values())]        # jedna noga: bez asymetrii, więc i bez pustej zakładki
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
                      n=len(dobre), top=[h["i"] for h in top],
                      skok1=[_fl(top[0]["ctk"]), _fl(top[0]["jh"])] if top else None)


def _skok5(q: dict | None) -> list | None:
    """Czas kontaktu i wysokość: średnie z tych samych 5 hopów, co średnie RSI."""
    return [_fl(q["x"]["ctk"]), _fl(q["x"]["jh"])] if q and q["x"]["rsi5"] is not None else None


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
    seria = {d: next((q for q in proby if q["liczona"]), None) for d, proby in D.items()}
    wiersze = [
        _w("rsi", "RSI", "", 2, "wynik", 1, "najlepszy skok", v=_dzien(D, _max, "rsi"),
           strefy="rsi", skok={d: q and q["x"]["skok1"] for d, q in seria.items()}),   # kontakt i wysokość tych skoków
        _w("rsi5", "RSI", "", 2, "wynik", 1, "średnia z 5 najlepszych", v=_dzien(D, _max, "rsi5"),
           skok={d: _skok5(q) for d, q in seria.items()}),
        _w("jh", "Wysokość wyskoku", "cm", 1, "wynik", 1, "średnia z 5 najlepszych",
           v=_dzien(D, _max, "jh")),
        _w("ctk", "Czas kontaktu", "ms", 0, "strategia", 0, "średnia z 5 najlepszych",
           v=_dzien(D, _max, "ctk")),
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
        _w("rsi", "RSI", "", 2, "lp", 1, regula, **lp("rsi5"),
           skok={s: {d: _skok5(q) for d, q in v.items()} for s, v in naj.items()}),
        _w("ctk", "Czas kontaktu", "ms", 0, "lp", 0, regula, **lp("ctk")),
        _w("jh", "Wysokość wyskoku", "cm", 1, "lp", 1, regula, **lp("jh")),
        _w("pf", "Peak Force", "N", 0, "lp", 1, "średnia z prób dnia (po 5 najlepszych)",
           **_lp(D, _sr, "pf")),
    ]
    return _test("SLHJ", D, _POLA_SERII, wiersze, ["rsi"], naj=_naj_lp(D, "rsi5"))


def wpisana_skrzynia(wys: float | None, spad: float | None) -> float | None:
    """Wysokość skrzyni w cm albo None, gdy w teście nikt jej nie podał."""
    if (wys or 0) < 1:
        return None   # ułamki centymetra = nikt nie podał wysokości
    if spad is not None and abs(wys - spad) < 1e-6:
        return None   # nikt nie wpisał skrzyni: VALD powtarza tu Effective Drop każdej próby
    return wys


def _skrzynie(D: dict) -> tuple:
    """Czas kontaktu w ms, skrzynia dnia [najniższa, najwyższa] i czy dwa dni były z tej samej wysokości."""
    skrzynia = {}
    for d, proby in D.items():
        for q in proby:
            if q["x"]["ctk"] is not None:
                q["x"]["ctk"] *= 1000   # s → ms
            q["x"]["skrzynia"] = wpisana_skrzynia(q["x"]["skrzynia"], q["x"]["spad"])
        h = _ok(q["x"]["skrzynia"] for q in proby if q["liczona"])
        skrzynia[d] = [_rnd(min(h), 0), _rnd(max(h), 0)] if h else None

    def te_same(a, b):       # rozłączne zakresy skrzyni (25 i 30 cm) to inne warunki
        x, y = skrzynia[a], skrzynia[b]
        return x == y or bool(x and y and x[0] <= y[1] and y[0] <= x[1])

    return skrzynia, te_same


def _najszybsze(proby: list, noga: str) -> list:
    """Pola trzech liczonych prób nogi o najwyższym RSI, od najlepszej."""
    return sorted((q["x"] for q in proby if q["liczona"] and q["noga"] == noga and q["x"]["rsi"] is not None),
                  key=lambda x: -x["rsi"])[:3]


def _z_trzech(t: list, pole: str):
    return _fl(_sr([x[pole] for x in t])) if len(t) == 3 else None


def _sldj(D: dict) -> dict:
    """Jak Drop Jump, każda noga osobno (Filip 2026-12-26)."""
    skrzynia, te_same = _skrzynie(D)
    top3 = {s: {d: _najszybsze(proby, noga) for d, proby in D.items()} for s, noga in (("L", "Left"), ("P", "Right"))}

    def lp(f):
        return {s: {d: f(t) for d, t in v.items()} for s, v in top3.items()}

    wiersze = [
        _w("rsi", "RSI", "", 2, "lp", 1, "najlepsza próba", te_same=te_same, skrzynia=skrzynia, **lp(lambda t: _fl(t[0]["rsi"]) if t else None),
           skok=lp(lambda t: [_fl(t[0]["ctk"]), _fl(t[0]["jh"])] if t else None)),
        _w("ctk", "Czas kontaktu", "ms", 0, "lp", 0, "średnia z 3 najlepszych prób", te_same=te_same, **lp(lambda t: _z_trzech(t, "ctk"))),
        _w("jh", "Wysokość wyskoku", "cm", 1, "lp", 1, "średnia z 3 najlepszych prób", te_same=te_same, **lp(lambda t: _z_trzech(t, "jh"))),
    ]
    return _test("SLDJ", D, ("rsi", "ctk", "jh", "skrzynia"), wiersze, ["rsi"], naj=_naj_lp(D, "rsi"), te_same=te_same)


def _dj(D: dict) -> dict:
    skrzynia, te_same = _skrzynie(D)
    top3 = {d: _najszybsze(proby, "Both") for d, proby in D.items()}

    def srednia(pole):
        return {d: _z_trzech(t, pole) for d, t in top3.items()}

    wiersze = [
        _w("rsi", "RSI", "", 2, "wynik", 1, "najlepsza próba", v=_dzien(D, _max, "rsi"),
           strefy="rsi", skrzynia=skrzynia, te_same=te_same,
           skok={d: [_fl(t[0]["ctk"]), _fl(t[0]["jh"])] if t else None for d, t in top3.items()}),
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


def _dal(typ: str, D: dict) -> dict:
    """Skok w dal: dzień = najdłuższa próba (nogi)."""
    lp = typ == "SLBJ"
    wynik = _w("bj", "Odległość", "cm", 1, "lp" if lp else "wynik", 1, "najlepsza próba",
               **(_lp(D, _max, "bj") if lp else {"v": _dzien(D, _max, "bj")}))
    return _test(typ, D, ("bj",), [wynik], ["bj"], naj=(_naj_lp if lp else _naj)(D, "bj"))


def _najmocniejsze(proby: list, noga: str) -> list:
    """Pola liczonych prób nogi, od najwyższego Peak Force."""
    return sorted((q["x"] for q in proby
                   if q["liczona"] and q["noga"] == noga and q["x"]["pfn"] is not None),
                  key=lambda x: -x["pfn"])


def _zly_start(x: dict) -> str:
    """Co było nie tak tuż przed startem próby na stojąco; pusto, gdy start jest dobry."""
    ciezar = (x["bw"] or 0) * G
    if not ciezar or x.get("przed") is None:
        return ""
    r = x["przed"] / ciezar
    return ("start przy wejściu" if r < _START[0] else "napięcie przed startem" if r > _START[1]
            else "spadek siły przed startem" if (x.get("dip") or 0) > _SPADEK else "")


def _prog(typ: str) -> float:
    return _MOCNA_ASH if typ in _ASH else _MOCNA


def _szybkie(proby: list, noga: str, prog: float = _MOCNA) -> list:
    """Próby nogi, z których jest siła w 50–200 ms i RFD."""
    x = _najmocniejsze(proby, noga)
    return [q for q in x if q["pfn"] >= prog * x[0]["pfn"] and not _zly_start(q)]


def _tylko_pf(proby: list, q: dict, prog: float = _MOCNA) -> str:
    """Czemu z liczonej próby jest tylko Peak Force; pusto, gdy liczy się też jej siła w 50–200 ms i RFD."""
    if any(q["x"] is x for x in _szybkie(proby, q["noga"], prog)):
        return ""
    return _zly_start(q["x"]) or f"poniżej {prog * 100:.0f} %"


def _wynik_sily(D: dict, pole: str, noga: str = "Both", prog: float = _MOCNA) -> dict:
    """{dzień: wynik} testu siły wg jednej zasady."""
    ktore = (lambda proby: _najmocniejsze(proby, noga)[:1]) if pole.startswith("pf") else lambda proby: _szybkie(proby, noga, prog)
    return {d: _fl(_max([x[pole] for x in ktore(proby)])) for d, proby in D.items()}


def _sila_lp(D: dict, pole: str, prog: float = _MOCNA) -> dict:
    return {"L": _wynik_sily(D, pole, "Left", prog), "P": _wynik_sily(D, pole, "Right", prog)}


def _imtp(D: dict, typ: str = "IMTP") -> dict:
    for x in (q["x"] for proby in D.values() for q in proby):
        ciezar = (x["bw"] or 0) * G
        for k in ("f100", "f200"):
            x["x" + k] = x[k] / ciezar if ciezar and x[k] is not None else None

    def w_x(id_, nazwa, pole, n, regula=_Z_MOCNYCH):
        return _w(id_, nazwa, "× masa ciała", 2, "wynik", 1, regula, v=_wynik_sily(D, pole), n=_wynik_sily(D, n))

    def w_n(id_, nazwa, regula=_Z_MOCNYCH):
        return _w(id_, nazwa, "N", 0, "wynik", 1, regula, v=_wynik_sily(D, id_))

    def noga(i):      # siła lewej i prawej w N: średnia z tych samych prób, z których jest asymetria
        m = "Peak Vertical Force"
        return {d: _fl(_sr([q["lp"][m][i] for q in proby
                            if q["liczona"] and m in q["lp"] and min(q["lp"][m][:2]) > 0]))
                for d, proby in D.items()}

    wiersze = [
        w_x("pfbw", "Peak Force", "pfbw", "pfn", _NAJ),
        w_x("f100", "Force at 100 ms", "xf100", "f100"),
        w_x("f200", "Force at 200 ms", "xf200", "f200"),
        dict(_w_asym("Peak Force", _asym(D, "Peak Vertical Force")), L=noga(0), P=noga(1)),
    ]
    przeglad = [w_n("pfn", "Peak Force", _NAJ),
                _w("pfbw", "Peak Force / BW", "× masa ciała", 2, "wynik", 1, _NAJ, v=wiersze[0]["v"]),
                w_n("f100", "Force at 100 ms"), w_n("f200", "Force at 200 ms")]
    mocne = {d: [q for q in proby if q["liczona"] and not _tylko_pf(proby, q)] for d, proby in D.items()}
    return _test(typ, D, ("pfn", "pfbw", "f100", "f200"), wiersze, ["pfbw", "a:Peak Force"],
                 bez_kolumny=("xf100", "xf200"), przeglad=przeglad,
                 wiecej=[_w_asym(nazwa, _asym(mocne, m), regula=f"średnia z prób ≥ {_MOCNA_T} Peak Force")
                         for nazwa, m in _IMTP_ASYM2.items()],
                 naj=_naj(D, "pfn"))


def _slhnti(typ: str, D: dict) -> dict:
    """Siły netto, ponad ciężar nogi. 50 i 200 ms są w wierszach tylko do asymetrii (Filip 2026-12-26)."""
    wiersze = [_w("pfmax", "Peak Force netto", "N", 0, "lp", 1, _NAJ, **_sila_lp(D, "pfn"))] + [
        _w(f"f{ms}", f"Force at {ms} ms", "N", 0, "lp", 1, _Z_MOCNYCH, **_sila_lp(D, f"f{ms}"),
           **({"tylko": "asymetria"} if ms in (50, 200) else {})) for ms in (50, 100, 150, 200)]
    t = _test(typ, D, ("pfn", "f50", "f100", "f150", "f200"), wiersze, ["pfmax"], naj=_naj_lp(D, "pfn"))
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
        w = {d: (v, szybkosc(s, d)) for d, v in sila[s].items() if v is not None}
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
    a, b, c = NATERA[plec]
    return [dict(name="Poniżej", label=f"< {a:g}", color="#ef4444"),
            dict(name="Level 1", label=f"≥ {a:g}", prog=a, color="#f59e0b", plyo=list(PLYO_NATERY[1])),
            dict(name="Level 2", label=f"≥ {b:g}", prog=b, color="#22c55e", plyo=list(PLYO_NATERY[2])),
            dict(name="Level 3", label=f"Force at 100 ms ≥ {c:g}", prog=c, color="#06b6d4", plyo=list(PLYO_NATERY[3]))]


def _linie(strefy: list) -> list:
    """Progi rysowane na słupkach: każda linia ma nazwę (n) i kolor (k) strefy z tabeli testu, która się na niej
    zaczyna (Filip 2026-12-26). od: wynik, od którego próg jest osiągnięty; przy „> 1,85” sam próg jeszcze nie."""
    return [dict(v=z["prog"], od=z.get("lo", z["prog"]), n=z["name"], k=z["color"]) for z in strefy]


def podpisy_progow(w: dict, nazwy: bool = True) -> list:
    """Progi wiersza z gotowym podpisem (t) dla karty podopiecznego i linku: „Good 1,85”, „Level 1 ≥ 3×”;
    bez nazw stref „cel 3×”."""
    x = "×" if "masa ciała" in w["j"] else ""
    out = []
    for c in w.get("cele") or ([{"v": w["cel"], "od": w["cel"]}] if w.get("cel") else []):
        n = c.get("n") if nazwy else None
        ile = f"{c['v']:.{w['dec']}f}" if n and not x else f"{c['v']:g}{x}"
        out.append({**c, "t": f"{n or 'cel'}{' ≥' if n and x else ''} {ile}".replace(".", ",")})
    return out


def _iso(typ: str, D: dict, plec: str | None = None) -> dict:
    """RSAIP / RSKIP: siła w × masy ciała z testu, obok w N. Cel w RSAIP zależy od płci (Natera)."""
    natera = NATERA.get(plec) if typ == "RSAIP" else None
    poziomy = _strefy_natery(plec) if natera else []
    cel, cel100 = (natera[0], natera[2]) if natera else (_CEL.get(typ), None if typ == "RSAIP" else _CEL["f100"])
    for x in (q["x"] for proby in D.values() for q in proby):
        ciezar = (x["bw"] or 0) * G
        for k in ("f100", "f150"):
            x["x" + k] = x[k] / ciezar if ciezar > 0 and x[k] is not None else None
    wiersze = [
        _w("pfbw", "Peak Force", "× masa ciała", 2, "lp", 1, _NAJ, cel=cel, n=_sila_lp(D, "pfn"),
           **({"cele": _linie(poziomy[1:3])} if natera else {}), **_sila_lp(D, "pfbw")),
        _w("f100", "Force at 100 ms", "× masa ciała", 2, "lp", 1, _Z_MOCNYCH, cel=cel100, n=_sila_lp(D, "f100"),
           **({"cele": _linie(poziomy[3:])} if natera else {}), **_sila_lp(D, "xf100")),
        _w("f150", "Force at 150 ms", "× masa ciała", 2, "lp", 1, _Z_MOCNYCH, n=_sila_lp(D, "f150"), **_sila_lp(D, "xf150")),
    ]

    def udzial(s, d):                           # siła w 100 ms w % Peak Force nogi
        sto, f = (w["n"][s][d] for w in wiersze[:2])
        return f / sto * 100 if f is not None and sto else None

    if natera:                                  # poziom nogi; osoby: słabszej z nóg
        sila, szybkosc, nazwy = wiersze[0], wiersze[1], [z["name"] for z in poziomy]
        nogi = {s: {d: _poziom_natery(sila[s][d], szybkosc[s][d], natera) for d in D if sila[s][d] is not None} for s in "LP"}
        sila.update(poziom={d: min(n[d] for n in nogi.values() if d in n) for d in D if any(d in n for n in nogi.values())},
                    **{"strefa" + s: {d: nazwy[p] for d, p in n.items()} for s, n in nogi.items()})
    kw = _kwadrant(wiersze[0], udzial) if typ == "RSKIP" and plec == "M" else {}
    return _test(typ, D, ("pfn", "pfbw", "f100", "f150"), wiersze, ["pfbw"], bez_kolumny=("xf100", "xf150"),
                 naj=_naj_lp(D, "pfbw"), **({"kwadrant": kw} if kw else {}))


def _strefy_ash(typ: str) -> list:
    e, g, p = _ASH[typ]
    t = lambda x: f"{x:.2f}"
    return [dict(name=n, label=l, prog=x, lo=lo, hi=hi, color=k) for n, l, x, lo, hi, k in (
        ("Excellent", f"> {t(e)}", e, e + 0.005, None, "#06b6d4"),
        ("Good", f"> {t(g)}", g, g + 0.005, e + 0.005, "#22c55e"),
        ("Average", f"{t(p)} – {t(g)}", p, p, g + 0.005, "#f59e0b"),
        ("Poor", f"< {t(p)}", None, None, p, "#ef4444"))]


def _ash(typ: str, D: dict, masy: dict) -> dict:
    """Jedna litera testu ASH; Peak Force na kg masy z testu na stojąco. Kto nie ma żadnej masy, ma go w N i bez norm."""
    kg = any(masy.values())
    for d, proby in D.items():
        for q in proby:
            n = q["x"]["pfn"]
            q["x"]["pfkg"] = n if not kg else n / masy[d] if n is not None and masy.get(d) else None

    normy = dict(strefy=typ, cele=_linie(_strefy_ash(typ)[2::-1]), n=_sila_lp(D, "pfn")) if kg else {}
    wiersze = [
        _w("pfkg", "Peak Force", *(("N/kg", 2) if kg else ("N", 0)), "lp", 1, _NAJ, **normy, **_sila_lp(D, "pfkg")),
        _w("rfd100", "RFD 100 ms", "N/s", 0, "lp", 1, _Z_MOCNYCH_ASH, cel=_CEL_RFD, **_sila_lp(D, "rfd100", _MOCNA_ASH)),
    ]
    t = _test(typ, D, ("pfn", "pfkg", "rfd100") if kg else ("pfkg", "rfd100"), wiersze, ["pfkg", "rfd100"], naj=_naj_lp(D, "pfn"))
    if not kg:
        t["kolumny"][0].update(j="N", dec=0)
    return t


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


# rzadkie testy bez własnych reguł: co jest wynikiem dnia, metryki z domyślnej tabeli VALD (pole, kierunek), kafelek
_INNE = {
    "PPU": ("najlepszy wynik dnia", (("puh", 1), ("tpf", 1)), ["puh", "tpf"]),
    "LAH": ("średnia dnia", (("tts", 0), ("pdl", 0)), ["tts", "pdl"]),
    "SLSQT": ("średnia z powtórzeń dnia", (("gl", 0), ("epv", 0), ("cpv", 0), ("ei", 0), ("ci", 0)), ["gl", "epv"]),
    "SLSB": ("średnia dnia", (("cop", 0), ("ml", 0), ("ap", 0), ("vel", 0)), ["cop", "vel"]),
    "SEICR": (_NAJ, (("pfn", 1), ("f100", 1), ("rfd100", 1)), ["pfn", "f100"]),
    "SLSEICR": (_NAJ, (("pfn", 1), ("f100", 1), ("rfd100", 1)), ["pfn", "f100"]),
}

_INNE["SLSBZ"] = _INNE["SLSB"]


def _inny(typ: str, D: dict) -> dict:
    regula, pola, kafel = _INNE[typ]
    lp, f = NAZWY[typ][2].endswith("_lp"), _max if typ == "PPU" else _sr

    def zrodlo(proby, noga):         # wartości, z których jest wynik dnia
        q = [q for q in proby if q["liczona"] and q["noga"] == noga]
        return [p["x"] for q in q for p in q["powt"]]

    if "epv" in KOLUMNY[typ]:        # w VALD z minusem, bo ruch idzie w dół
        for x in (p["x"] for proby in D.values() for q in proby for p in q["powt"]):
            x["epv"] = None if x["epv"] is None else abs(x["epv"])

    def dni(pole, noga="Both"):
        if typ in _SILOWE:
            return _wynik_sily(D, pole, noga)
        return {d: _fl(f([x[pole] for x in zrodlo(proby, noga)])) for d, proby in D.items()}

    wiersze = [_w(k, *KOL_OPIS[k], "lp" if lp else "wynik" if kier else "strategia", kier,
                  _Z_MOCNYCH if typ in _SILOWE and k != "pfn" else regula,
                  **({"L": dni(k, "Left"), "P": dni(k, "Right")} if lp else {"v": dni(k)})) for k, kier in pola]
    if typ in ("SLSB", "SLSBZ"):     # progi asymetrii są dla sił i impulsów; dla wychyleń nie ma źródła, więc bez kolorów
        for w in wiersze:
            w["bez_stref"] = True
    wiersze += [_w_asym(m, _asym(D, m)) for m in DWIE_PLATFORMY.get(typ, [])]
    for q in (q for proby in D.values() for q in proby):       # seria przysiadów: na liście średnia z jej powtórzeń
        x = [p["x"] for p in q["powt"]]
        q["x"] = {**q["x"], **{k: _sr([p[k] for p in x]) for k, _ in pola}, "top": [p["i"] for p in x]}
    glowne = pola[0][0]
    naj = {} if regula.startswith("średnia") else _naj_lp(D, glowne) if lp else _naj(D, glowne)
    return _test(typ, D, tuple(k for k, _ in pola), wiersze, kafel, naj=naj)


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
# (spacja na końcu: „Concentric Impulse”, ale nie „Concentric Impulse-100ms”)
_NAJLEPSZE = {
    "CMJ": ("Jump Height (", "RSI-modified", "Peak Power", "Concentric Impulse ", "Concentric Mean Force", "Force at Zero Velocity",
            "Eccentric Peak Force", "Eccentric Deceleration RFD"),
    "SLJ": ("Jump Height (", "RSI-modified", "Peak Power"),
    "DJ": ("RSI (",), "SLDJ": ("RSI (",), "HJ": ("RSI (",),
    "PPU": ("Push Up Height", "Takeoff Peak Force"),
}
_NAJLEPSZE.update({typ: _NAJLEPSZE["CMJ"] for typ in ("ABCMJ", *_LOADED)})
# test → (reguła zwykła, reguła najlepszej wartości)
_REGULY = {
    "CMJ": ("średnia dnia", "najlepszy wynik dnia"),
    "SLJ": ("średnia dnia", "najlepszy wynik dnia"),
    "SJ": ("najwyższy skok bez dipu", ""),
    "DJ": ("średnia z 3 najlepszych prób", "najlepsza próba"),
    "HJ": ("średnia z 5 najlepszych skoków", "najlepszy skok"),
    "SLHJ": ("średnia z 5 najlepszych skoków", ""),
    "SQT": ("średnia z powtórzeń dnia", ""),
    **{typ: (regula, "") for typ, (regula, _, _) in _INNE.items()},
    "PPU": ("średnia dnia", "najlepszy wynik dnia"),
    **dict.fromkeys(_SILOWE, (_NAJ, _Z_MOCNYCH)), **dict.fromkeys(_ASH, (_NAJ, _Z_MOCNYCH_ASH)),
}
_REGULY.update({typ: _REGULY["CMJ"] for typ in ("ABCMJ", *_LOADED)})
_REGULY["SLDJ"] = _REGULY["DJ"]


def _z_dnia(typ: str, proby: list, noga: str, naj) -> tuple[list, list, list]:
    """Numery wierszy, z których powstaje wynik dnia: (zwykły, najlepsza wartość, cała seria hopów)."""
    q = [q for q in proby if q["liczona"] and q["noga"] == noga]
    x = [w["x"] for w in q]
    if typ in (*_JAK_CMJ, "SLJ", "PPU"):
        return [w["i"] for w in x], [w["i"] for w in x], []
    if typ == "SJ":
        return [w["x"]["i"] for w in q if w["id"] == naj], [], []
    if typ in ("HJ", "SLHJ"):
        s = _najlepsza_seria(proby, noga)
        return (s["x"]["top"], s["x"]["top"], [] if s["x"].get("zlaczone") else [s["x"]["i"]]) if s else ([], [], [])
    if typ in _DJ:
        x = sorted((w for w in x if w["rsi"] is not None), key=lambda w: -w["rsi"])
        return [w["i"] for w in x[:3]] if len(x) > 2 else [], [w["i"] for w in x], []
    if typ in ("SQT", "SLSQT", "LAH", "SLSB", "SLSBZ"):
        return [i for w in x for i in w.get("top", [])], [], []
    return [w["i"] for w in _najmocniejsze(proby, noga)[:1]], [w["i"] for w in _szybkie(proby, noga, _prog(typ))], []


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
                x = np.where(x > 100, np.nan, x) if kg is None else (      # patrz _slj; z obciążeniem: na kg ciała
                    kol(nazwa[:-5] + " (L)") + kol(nazwa[:-5] + " (R)")) / kg
            elif nazwa == "Landing Stiffness":        # ≤ 0 = nieudany pomiar
                x, l = np.where(x > 0, x, np.nan), np.where((l > 0) & (p > 0), l, np.nan)
            elif nazwa == "Contact Time" and typ in _DJ:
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
        p[3] == 1 and not p[0].startswith("Peak Vertical Force") if typ not in _NAJLEPSZE
        else (p[0] + " ").startswith(_NAJLEPSZE[typ])) for p in poz])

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
        if typ in _SILOWE:
            a = np.where(naj, srednia(A[_z_dnia(typ, D[d], "Both", None)[1]]), a)
        return a

    W = {s: np.array([wynik(d, noga) for d in dni]) for s, noga in
         ((("L", "Left"), ("P", "Right")) if lp else (("v", "Both"),))}
    # Seated Calf ISO stoi na jednej platformie: VALD wpisuje obu nogom po połowie, więc asymetrii nie ma
    AS = None if lp else np.array([asymetria(d) for d in dni]) if typ != "SEICR" else np.full((len(dni), len(poz)), np.nan)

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
    """Test ma choć jeden wynik — albo ma liczone próby obok odrzuconych, a wyników nie da się
    policzyć (ASH bez masy ciała)."""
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
        _bez_build_up(P[typ], 3 if typ in ("SLHNTI", "SLHNNI") else 1)
    for typ, pole in _ROZGRZEWKA.items():
        _rozgrzewka(P[typ], pole)
    P = {typ: _liczone_dni(D) for typ, D in P.items()}

    magazyn, odciski = _przebiegi(df.loc[df["Test Type"].isin(Z_KRZYWA + ISO), "TestId"].unique())
    krzywe, z_vald = {}, df.drop_duplicates("TrialId").set_index("TrialId")
    for typ, q in ((typ, q) for typ in Z_KRZYWA + ISO for proby in P[typ].values() for q in proby):
        w = magazyn.get(q["tid"], {})
        q["x"]["dip"] = w.get("dip")
        if not w:
            continue
        q["k"] = "k_" + q["id"]
        krzywe[q["k"]] = {k: v for k, v in w.items() if k not in ("dip", "start")}
        if typ in Z_KRZYWA:
            krzywe[q["k"]]["masa"] = _fl(q["x"].get("mc"), 2)
        if zle := rozjazdy(w, z_vald.loc[q["tid"]], typ):   # przy próbie stanie „!”
            krzywe[q["k"]].update(zgodna=False, rozjazd=zle)
        if "S" not in w:
            fazy = {**_FAZY, "Contact": "Peak Drop Landing Force"} if typ == "DJ" else _FAZY
            lp = {f: q["lp"][m] for f, m in fazy.items() if m in q["lp"]}
            krzywe[q["k"]]["pct"] = {f: _fl(v[2]) for f, v in lp.items()}
            krzywe[q["k"]]["lp"] = {f: [_fl(v[0]), _fl(v[1])] for f, v in lp.items()}

    # ASH nie waży człowieka: masa z testu na stojąco tego dnia, a bez niego — z najbliższego;
    # kto ma same ASH, ma masę podaną przez trenera (pole „masa” we wpisie osoby)
    wazenia = ({d: m for d, x in df.groupby("_dzien") if (m := _masa_dnia(x))}
               or ({df["_dzien"].min(): wpis["masa"]} if wpis.get("masa") else {}))

    def masa_ciala(typ):
        z = {d: min(wazenia, key=lambda c: (abs(pd.Timestamp(c) - pd.Timestamp(d)), c)) for d in P[typ] if wazenia}
        return {d: wazenia[c] for d, c in z.items()}

    def ash(typ):
        masy = masa_ciala(typ)
        return {**_ash(typ, P[typ], masy), "masa": {d: masy.get(d) for d in P[typ]}}

    for typ in (*_LOADED, "DJ"):
        for d, q in ((d, q) for d, proby in P[typ].items() for q in proby if q.get("k")):
            krzywe[q["k"]]["masa"] = masa_ciala(typ).get(d)

    lot_cmj = _max([q["x"]["lot"] for proby in P["CMJ"].values() for q in proby if q["liczona"]])
    testy = {
        "CMJ": _cmj(P["CMJ"], wpis.get("cmj_asym") or []),
        "SJ": _sj(P["SJ"], P["CMJ"]),
        "SLJ": _slj(P["SLJ"], _fzv_w_n() if P["SLJ"] else {}, lot_cmj),
        "HJ": _hj(P["HJ"], lot_cmj),
        "SLHJ": _slhj(P["SLHJ"], lot_cmj),
        "DJ": _dj(P["DJ"]),
        "SLDJ": _sldj(P["SLDJ"]),
        **{typ: _dal(typ, P[typ]) for typ in _W_DAL},
        "IMTP": _imtp(P["IMTP"]),
        "ISOSQT": _imtp(P["ISOSQT"], "ISOSQT"),
        **{typ: _slhnti(typ, P[typ]) for typ in ("SLHNTI", "SLHNNI")},
        "RSAIP": _iso("RSAIP", P["RSAIP"], plec),
        "RSKIP": _iso("RSKIP", P["RSKIP"], plec),
        **{typ: ash(typ) for typ in _ASH},
        "SQT": _sqt(P["SQT"]),
        "ABCMJ": _cmj(P["ABCMJ"], [], "ABCMJ"),
        **{typ: _inny(typ, P[typ]) for typ in _INNE},
    }
    typy = {typ: typ for typ in testy}                # klucz testu na stronie → typ w VALD
    for typ in _LOADED:                               # każdy ciężar to osobny test: 25 i 50 kg nie wchodzą do jednej średniej
        for kg in sorted({q["x"]["kg"] or 0 for proby in P[typ].values() for q in proby}):
            k = typ + (f"{kg:g}" if kg else "")
            P[k] = _liczone_dni({d: [q for q in proby if (q["x"]["kg"] or 0) == kg] for d, proby in P[typ].items()})
            testy[k], typy[k] = _cmj(P[k], [], typ, kg), typ
    testy = {k: t for k, t in testy.items() if _policzony(t)}
    for k, t in testy.items():
        t["katalog"] = _katalog(typy[k], df[df["Test Type"] == typy[k]], P[k], t, masa_ciala(k))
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

    kolejnosc = sorted(testy, key=lambda k: _KOLEJNOSC.index(typy[k]))
    dni = [{"d": d, "masa": _masa_dnia(df[df["_dzien"] == d]),
            "testy": [t for t in kolejnosc if d in testy[t]["dni"]]}
           for d in sorted({d for t in testy.values() for d in t["dni"]})]
    for x in dni:
        if (notatki or {}).get(x["d"]):
            x["nota"] = notatki[x["d"]]
    ostatni = next((x for x in reversed(dni) if x["masa"]), {})
    _masa_testow(df, testy, dni)
    if "CMJ" in testy:
        testy["CMJ"]["wiecej"].insert(0, _w("mc", "Masa ciała", "kg", 1, "strategia", 0, "", v=testy["CMJ"]["masa"]))

    loaded, inne = ([k for k in kolejnosc if typy[k] in typy_f] for typy_f in (_LOADED, _INNE_TESTY))
    dane = {
        "wersja": 1, "zrodlo": "biblioteka apki",
        "osoba": {"nazwa": nazwa, "plec": plec,
                  "masa": {"kg": ostatni.get("masa"), "dzien": ostatni.get("d")}},
        "dni": dni, "kolejnosc": kolejnosc, "testy": testy, "wskazniki": wskazniki,
        "poza": loaded + inne,                        # testy, których nie ma na Przeglądzie
        # Loaded Jump otwiera kafle, More tests rozwija listę testów
        "foldery": [{"id": id_, "nazwa": naz, "testy": t, "lista": id_ == "more"} for id_, naz, t in (
            ("loaded", "Loaded Jump", loaded), ("more", "More tests", inne)) if t],
        "krzywe": krzywe,
        "strefy": strefy, "kolory": copy.deepcopy(_KOLORY),
        "ukryte": list(wpis.get("ukryte") or []) + [
            k for k in _UKRYTE_OD_RAZU if k[:4] in testy and k not in (wpis.get("pokazane") or [])],
    }
    _KONTRAKTY[nazwa] = {"klucz": klucz, "przebiegi": odciski, "dane": dane}
    return dane


def do_wydruku(nazwa: str) -> tuple[set, dict, set]:
    """Dla „Drukuj PDF" i norm: (próby, których panel nie liczy: decyzją trenera, a w testach siły też
    rozgrzewka; {próba, z której jest wynik SJ: czy bez dipu, None = nie ma krzywej}; próby testów siły,
    z których jest tylko Peak Force)."""
    wpis, df = _wpis(nazwa), _wczytaj(nazwa)
    nie = {t for t, v in (wpis.get("proby") or {}).items() if (v or {}).get("liczona") is False}
    testy = zbuduj(nazwa, strefy_rsi=[], strefy_eur=[])["testy"]
    sj, trial = testy.get("SJ") or {}, df["TrialId"].unique()
    czysty = next((w["czysty"] for w in sj.get("wiersze") or [] if w["id"] == "jh"), {})
    naj = {i: czysty.get(d) for d, i in (sj.get("naj") or {}).items() if i}
    sila = [q for typ in _SILOWE for proby in (testy.get(typ) or {}).get("proby", {}).values() for q in proby]
    poza, tylko_pf = {q["id"] for q in sila if not q["liczona"]}, {q["id"] for q in sila if q.get("pf")}
    return (nie | set(df.loc[_pominiete(df, wpis), "TrialId"]) | {t for t in trial if t[:8] in poza},
            {t: naj[t[:8]] for t in trial if t[:8] in naj}, {t for t in trial if t[:8] in tylko_pf})


def bez_slabych(df: pd.DataFrame, tylko_pf: set) -> pd.DataFrame:
    """Te same próby, ale siła w 50–200 ms i RFD zostają tylko przy tych, z których się je bierze."""
    df = df.copy()
    df.loc[df["TrialId"].isin(tylko_pf), [k for k in df.columns if SZYBKA.match(str(k))]] = np.nan
    return df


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
        pole, na = ("pokazane", not ukryty) if kafel in _UKRYTE_OD_RAZU else ("ukryte", ukryty)
        lista = wpis.pop(pole, [])
        if na == (kafel in lista):
            return False
        lista = lista + [kafel] if na else [k for k in lista if k != kafel]
        if lista:
            wpis[pole] = lista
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


# ── próby do obejrzenia ───────────────────────────────────────────────────────
# Progi do pokazania palcem, nie do wyrzucania; z danych 10 osób z 25.12.2026: najlepsza próba dnia
# jest zwykle do 4 % przed drugą (CMJ, 77 dni; najwięcej 11 %), najlepszy hop do 6 % (62 serie; najwięcej
# 9 %), na jednej nodze do 17 %; wysokość z lotu mieści się 4 cm od tego, co jest zwykłe u danej osoby,
# a lądowanie w 99 na 100 skoków do 62 punktów od jej zwykłej asymetrii.
OBUNOZ, JEDNONOZ, LOT_CM, LADOWANIE, DZIEN = 1.10, 1.20, 4, 60, 1.20
GLOWNE = ("jh", "rsi", "pfn", "pfkg")


def _pl(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def odstaje(d: dict, wpis: dict, df) -> list[tuple]:
    """[(dzień, zdanie)] — próby, które robią wynik dnia, a nie pasują do reszty."""
    u = []
    wyrzucone = {q[:8] for q, v in (wpis.get("proby") or {}).items() if v.get("liczona") is False}
    for t, x in d["testy"].items():
        nazwy = {k["k"]: k["nazwa"] for k in x["kolumny"]}
        zestawy = []                                   # (dzień, noga, pole, [(wartość, która próba)])
        if t in ("HJ", "SLHJ"):
            for dz, proby in _proby(df[df["_dzien"].isin(x["dni"])], t, wpis).items():
                zestawy += [(dz, q["noga"], "rsi", [(h["x"]["rsi"], f"seria {q['nr']}, skok {i}")
                                                     for i, h in enumerate(q["powt"], 1)]) for q in proby]
        else:
            for dz, proby in x["proby"].items():
                zestawy += [(dz, noga, k, [(q["w"].get(k), f"próba {q['nr']}") for q in proby
                                           if q["noga"] == noga and (q["liczona"] or (
                                               # gdy jedna próba siły odjeżdża reszcie, reszta wypada jako rozgrzewka
                                               k in ("pfn", "pfkg") and q["powod"] == "rozgrzewka" and q["id"] not in wyrzucone))])
                            for noga in sorted({q["noga"] for q in proby}) for k in GLOWNE if k in nazwy
                            and not (k == "pfn" and "pfkg" in nazwy)]      # w ASH ta sama siła jest już na kg
        for dz, noga, k, w in zestawy:
            w = sorted((v for v in w if v[0]), reverse=True)
            if len(w) > 1 and w[0][0] > w[1][0] * (OBUNOZ if noga == "Both" else JEDNONOZ):
                strona = {"Left": ", lewa", "Right": ", prawa"}.get(noga, "")
                u.append((dz, f"{t} {dz}{strona}: {w[0][1]} odstaje — {nazwy[k]} {_pl(w[0][0])}, następna {_pl(w[1][0])}"))
        if t in ("CMJ", "SJ", "SLJ"):                  # nagranie: czy próba zgadza się sama ze sobą i z innymi tej osoby
            s = df[(df["Test Type"] == t) & df["_dzien"].isin(x["dni"])].drop_duplicates("TrialId")
            poza = {q for q, v in (wpis.get("proby") or {}).items() if v.get("liczona") is False}
            bledne = {q["id"] for proby in x["proby"].values() for q in proby if q["powod"] == "błąd rejestracji"}
            s = s[~s["TrialId"].isin(poza) & ~s["TrialId"].str[:8].isin(bledne)]
            lot = [None if None in p else p[0] - p[1] for p in zip(_liczby(s, "Jump Height (Flight Time)"),
                                                                   _liczby(s, "Jump Height (Imp-Mom) [cm] "))]
            lad = _liczby(s, "Peak Landing Force % (Asym) (%)") if t != "SLJ" else []
            for v, prog, co in ((lot, LOT_CM, "wysokość z lotu minus z impulsu, cm"), (lad, LADOWANIE, "asymetria lądowania, %")):
                q = [(dz, int(nr), a) for dz, nr, a in zip(s["_dzien"], s["_nr"], v) if a is not None]
                for dz in sorted({x[0] for x in q}):
                    # zwykłe liczę z testów do tego dnia: późniejszy test nie zdejmie z linku dnia, który już tam był
                    zwykle = statistics.median(a for dn, _, a in q if dn <= dz)
                    if w := [(nr, a) for dn, nr, a in q if dn == dz and abs(a - zwykle) > prog]:
                        u.append((dz, f"{t} {dz}: {'próby' if len(w) > 1 else 'próba'} {', '.join(str(nr) for nr, _ in w)} — {co}: "
                                      f"{', '.join(f'{a:.0f}' for _, a in w)} (zwykle {zwykle:.0f})"))
        w = x["wiersze"][0]
        for strona, v in ((", lewa", w["L"]), (", prawa", w["P"])) if w["typ"] == "lp" else (("", w["v"]),):
            dni = [dz for dz in x["dni"] if v.get(dz)]
            u += [(dz, f"{t} {dz}{strona}: {w['nazwa']} {_pl(v[dz])}, poprzednio {_pl(v[pop])} ({pop}) — na pewno ta osoba?")
                  for pop, dz in zip(dni, dni[1:]) if not 1 / DZIEN < v[dz] / v[pop] < DZIEN and t != "SQT"]
    return u


def do_sprawdzenia(nazwa: str, d: dict) -> set:
    """Dni z próbą, która odstaje, nowsze niż ostatni przegląd osoby (`przejrzane` w jej wpisie,
    stawia je tools/pt_osoba.py --nowe … --przejrzane). Na link zawodnika czekają na sprawdzenie."""
    wpis = _wpis(nazwa)
    return {dz for dz, _ in odstaje(d, wpis, _wczytaj(nazwa)) if dz > (wpis.get("przejrzane") or "")}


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

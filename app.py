"""
Athlete Testing Dashboard — Vald ForceDecks.

Uruchomienie:
    source .venv/bin/activate
    streamlit run app.py
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
import traceback
from pathlib import Path

import pandas as pd
import streamlit as st

from vald.metrics import (
    ASYM_GREEN,
    ASYM_YELLOW,
    METRICS_BY_TEST,
    match_column,
    resolve_metrics,
)
from vald.library import (
    LIBRARY_DIR,
    LIBRARY_PATH,
    blacklist_tests,
    delete_athlete,
    delete_athlete_test_day,
    delete_athlete_test_type,
    get_athlete_data,
    get_athlete_test_days,
    get_athlete_test_type_counts,
    get_athletes_summary,
    get_deleted_test_days,
    rename_athlete,
    save_to_library,
    unblacklist_test_day,
    vald_names,
)
from vald.profiles import (
    coach_of,
    delete_profile,
    get_profile,
    get_test_note,
    list_profile_names,
    load_profiles,
    podpiete,
    rename_profile,
    save_profile,
    save_test_note,
    set_hidden,
    zmien_vald,
)
from vald.shell import _all_names, _przepnij_osobe, dymek
from vald.training import get_all_plans
from vald.parser import (
    ATHLETE_CANDIDATES,
    DATE_CANDIDATES,
    PERFORMANCE_FROM_MAX_PATTERNS,
    detect_test_type_df,
    find_column,
)

# Aktywne typy testów na dashboardzie — inne (SJ, IMTP, DJ, SLHJ, SQT, RSAIP,
# ABCMJ, SLSEICR itp.) są w bazie ale ukrywane w UI. Dodaj "SJ" tu jak będziesz
# gotowy żeby też pokazywać Squat Jump.
ENABLED_TEST_TYPES: tuple[str, ...] = ("CMJ", "SLJ", "SJ", "HOP", "DJ", "IMTP", "RSAIP", "RSKIP")


TEST_LABELS = {
    "CMJ": "CMJ — Counter Movement Jump",
    "SJ": "SJ — Squat Jump",
    "IMTP": "IMTP / ISO Squat",
    "HOP": "10/5 Hop Test",
    "DJ": "DJ — Drop Jump",
    "RSAIP": "RSAIP — Run Specific Ankle Iso Push",
    "RSKIP": "RSKIP — Run Specific Knee Iso Push",
    "SLJ": "SL CMJ — Single Leg CMJ",
    "UNKNOWN": "Nierozpoznany typ",
}

SECTION_LABELS = {
    "performance": "PERFORMANCE",
    "strategy": "STRATEGY",
    "asymmetry": "ASYMMETRY",
}

TABLE_TAB_LABEL = "COMPARISON TABLE"

FLAG_EMOJI = {"green": "🟢", "orange": "🟡", "red": "🔴", "gray": "⚪"}

# Dodatkowe metryki pokazywane obok głównej w bannerze "All-time best".
ALL_TIME_BEST_SIDE_LABELS: dict[str, list[str]] = {
    "CMJ": ["RSI-mod"],
    "SJ": ["Concentric Peak Power / BM"],   # SJ nie ma RSI-mod w eksporcie
    "HOP": ["Mean RSI"],
    "DJ":  [],   # DJ overview card ma własną logikę (Best RSI + Mean RSI)
    # IMTP: relative force + early/mid F-T cross-sections, wszystkie z TEJ
    # SAMEJ próby z najwyższym Peak Force (best execution wg Comfort 2019).
    "IMTP": ["Peak Force / BM", "Force @ 100ms / BM", "Force @ 200ms / BM"],
    "RSAIP": [],  # RSAIP overview card ma własną logikę (L|R per metryka)
    "RSKIP": [],  # RSKIP analog RSAIP
}

# Strefy referencyjne RSI (Flight Time method) — wg Flanagan, E. (2025) @eamonn.flanagan
# Używane do klasyfikacji "Reactive Strength Profile" w karcie Athlete Profile.
# Source ma drobną nakładkę między "High" (3.3–3.7) a "World class" (>3.6) —
# zaokrąglam na rozłączne kubełki przez próg 3.7.
RSI_ZONES_MALE = [
    {
        "name": "Low",
        "krotko": "siła i plyometria o niskiej intensywności",
        "opis": "Zawodnik nieprzygotowany na plyometrię o średniej intensywności. Najpierw siła i technika plyometrii o niskiej intensywności.",
        "label": "< 2.4",
        "lo": None, "hi": 2.4,
        "summary": "Low reactive strength ability",
        "desc": "Athlete unprepared for moderate intensity plyometrics. "
                "Strength development & low-level plyometric techniques "
                "should be targeted.",
        "color": "#ef4444",   # red
    },
    {
        "name": "Moderate",
        "krotko": "plyometria o średniej intensywności, RSI do poprawy",
        "opis": "Zawodnik przygotowany na plyometrię o średniej intensywności. Siła reaktywna to obszar do poprawy.",
        "label": "2.4 – 2.9",
        "lo": 2.4, "hi": 2.9,
        "summary": "Moderate reactive strength ability",
        "desc": "Athlete prepared for moderate intensity plyometrics. "
                "Reactive strength is an area for performance enhancement.",
        "color": "#f59e0b",   # orange
    },
    {
        "name": "Well established",
        "krotko": "plyometria intensywna",
        "opis": "Plyometria intensywna jest odpowiednia.",
        "label": "2.9 – 3.3",
        "lo": 2.9, "hi": 3.3,
        "summary": "Well established reactive strength ability",
        "desc": "Intensive plyometrics are appropriate.",
        "color": "#22c55e",   # green
    },
    {
        "name": "High",
        "krotko": "coraz mniejszy zysk z treningu; czy wyższy RSI coś da?",
        "opis": "U części zawodników trening daje tu coraz mniejszy zysk. Warto ocenić, czy wyższa siła reaktywna poprawi wynik sportowy.",
        "label": "3.3 – 3.7",
        "lo": 3.3, "hi": 3.7,
        "summary": "High level of reactive strength",
        "desc": "Diminishing training returns for some athletes in this range. "
                "Critical analysis: will greater reactive strength levels "
                "improve performance?",
        "color": "#06b6d4",   # cyan
    },
    {
        "name": "World class",
        "krotko": "mały zapas do poprawy",
        "opis": "Ograniczone możliwości dalszej poprawy siły reaktywnej.",
        "label": "> 3.7",
        "lo": 3.7, "hi": None,
        "summary": "World class reactive strength levels",
        "desc": "Limited capacity for further improvements in reactive strength.",
        "color": "#a855f7",   # purple
    },
]

# Strefy referencyjne RSI dla kobiet (Flight Time method)
#
# UWAGA — TE PROGI NIE MAJĄ PUBLIKACJI. Powstały przez przesunięcie tabeli
# Flanagana w dół (faktycznie o 0,2 / 0,3 / 0,4 / 0,5 — nie „~0,2", jak
# mówił poprzedni komentarz). Dopóki nie ma źródła dla kobiet, tabela jest
# oznaczona w interfejsie jako orientacyjna i NIE wolno jej podpisywać
# nazwiskiem Flanagana (Filip 2026-09-04).
RSI_ZONES_FEMALE = [
    {
        "name": "Low",
        "krotko": "siła i plyometria o niskiej intensywności",
        "opis": "Zawodnik nieprzygotowany na plyometrię o średniej intensywności. Najpierw siła i technika plyometrii o niskiej intensywności.",
        "label": "< 2.2",
        "lo": None, "hi": 2.2,
        "summary": "Low reactive strength ability",
        "desc": "Athlete unprepared for moderate intensity plyometrics. "
                "Strength development & low-level plyometric techniques "
                "should be targeted.",
        "color": "#ef4444",
    },
    {
        "name": "Moderate",
        "krotko": "plyometria o średniej intensywności, RSI do poprawy",
        "opis": "Zawodnik przygotowany na plyometrię o średniej intensywności. Siła reaktywna to obszar do poprawy.",
        "label": "2.2 – 2.6",
        "lo": 2.2, "hi": 2.6,
        "summary": "Moderate reactive strength ability",
        "desc": "Athlete prepared for moderate intensity plyometrics. "
                "Reactive strength is an area for performance enhancement.",
        "color": "#f59e0b",
    },
    {
        "name": "Well established",
        "krotko": "plyometria intensywna",
        "opis": "Plyometria intensywna jest odpowiednia.",
        "label": "2.6 – 2.9",
        "lo": 2.6, "hi": 2.9,
        "summary": "Well established reactive strength ability",
        "desc": "Intensive plyometrics are appropriate.",
        "color": "#22c55e",
    },
    {
        "name": "High",
        "krotko": "coraz mniejszy zysk z treningu; czy wyższy RSI coś da?",
        "opis": "U części zawodników trening daje tu coraz mniejszy zysk. Warto ocenić, czy wyższa siła reaktywna poprawi wynik sportowy.",
        "label": "2.9 – 3.2",
        "lo": 2.9, "hi": 3.2,
        "summary": "High level of reactive strength",
        "desc": "Diminishing training returns for some athletes in this range. "
                "Critical analysis: will greater reactive strength levels "
                "improve performance?",
        "color": "#06b6d4",
    },
    {
        "name": "World class",
        "krotko": "mały zapas do poprawy",
        "opis": "Ograniczone możliwości dalszej poprawy siły reaktywnej.",
        "label": "> 3.2",
        "lo": 3.2, "hi": None,
        "summary": "World class reactive strength levels",
        "desc": "Limited capacity for further improvements in reactive strength.",
        "color": "#a855f7",
    },
]


# ─────────────────────────────────────────────────────────────────────────────
# Profile neuromięśniowe atletek (CMJ) — McLean Performance
# Źródło: 192 zawodniczek uniwersyteckich, 5 sportów, force plates + CMJ.
# 3 klastry: STRONG & FAST (target), WEAK & FAST, WEAK & SLOW.
# Wartości = centroidy profili. Klasyfikacja: nearest-centroid po normalizacji
# (range across profiles), metryki z NAJLEPSZEJ CMJ w historii zawodniczki
# (max JH Imp-Mom — spójna kinematyka jednego skoku).
# ─────────────────────────────────────────────────────────────────────────────
FEMALE_CMJ_PROFILES: list[dict] = [
    {
        "key": "strong_fast",
        "name": "STRONG & FAST",
        "emoji": "💪",
        "color": "#22c55e",
        "target": True,
        "desc": "Profil docelowy — wysoka siła względna i szybka strategia skoku. "
                "Utrzymanie: mixed-methods (siła + plyo wysokiej intensywności).",
        "values": {
            "jh": 29.8, "pp": 47.6, "bp": 17.5,
            "ct": 0.82, "stiff": 111.9, "conc": 22.3, "ecc": 25.9,
        },
    },
    {
        "key": "weak_fast",
        "name": "WEAK & FAST",
        "emoji": "⚡",
        "color": "#f59e0b",
        "target": False,
        "desc": "Szybka strategia (krótki CT, wysoka sztywność), ale deficyt siły "
                "względnej. Priorytet: maksymalna siła (squat/IMTP progres), "
                "plyo podtrzymująco.",
        "values": {
            "jh": 23.8, "pp": 41.9, "bp": 12.1,
            "ct": 0.81, "stiff": 111.8, "conc": 20.1, "ecc": 24.0,
        },
    },
    {
        "key": "weak_slow",
        "name": "WEAK & SLOW",
        "emoji": "🔻",
        "color": "#ef4444",
        "target": False,
        "desc": "Deficyt siły i wolna strategia (długi CT, niska sztywność). "
                "Priorytet: budowa siły bazowej + technika skoku, plyo niskiej "
                "intensywności na start.",
        "values": {
            "jh": 23.3, "pp": 39.5, "bp": 12.8,
            "ct": 0.94, "stiff": 73.5, "conc": 20.3, "ecc": 24.7,
        },
    },
]

# Metryki profilu: (key, label, unit, decimals, higher_better)
# CT: niżej = szybciej (higher_better=False) — tylko do strzałek/kolorów w UI.
FEMALE_PROFILE_METRICS: list[tuple[str, str, str, int, bool]] = [
    ("jh",    "CMJ Height",            "cm",     1, True),
    ("pp",    "Peak Power / BM",       "W/kg",   1, True),
    ("bp",    "Braking Power / BM",    "W/kg",   1, True),
    ("ct",    "Contraction Time",      "s",      2, False),
    ("stiff", "Lower-Limb Stiffness",  "N/m/kg", 1, True),
    ("conc",  "Max Concentric Force",  "N/kg",   1, True),
    ("ecc",   "Max Eccentric Force",   "N/kg",   1, True),
]


def _female_profile_metrics_from_best_cmj(cmj_df: pd.DataFrame) -> dict | None:
    """Wyciągnij metryki profilu z NAJLEPSZEJ CMJ w historii (max JH Imp-Mom).
    Wszystkie wartości z TEGO SAMEGO repa — spójna kinematyka jednego skoku.
    Zwraca dict {key: value} + '_date' (timestamp skoku) lub None gdy brak danych."""
    JH_COL = "Jump Height (Imp-Mom) [cm] "
    if JH_COL not in cmj_df.columns:
        # Fallback na flight time JH gdy Imp-Mom nieobecne
        JH_COL = "Jump Height (Flight Time)"
        if JH_COL not in cmj_df.columns:
            return None
    jh_vals = pd.to_numeric(cmj_df[JH_COL], errors="coerce")
    if jh_vals.isna().all():
        return None
    best_idx = jh_vals.idxmax()
    row = cmj_df.loc[best_idx]

    def _num(col: str) -> float:
        v = pd.to_numeric(pd.Series([row.get(col)]), errors="coerce").iloc[0]
        return float(v) if pd.notna(v) else float("nan")

    out: dict = {
        "jh":   _num(JH_COL),
        "pp":   _num("Peak Power / BM [W/kg] "),
        "bp":   _num("Eccentric Deceleration Mean Power / BM"),
        "conc": _num("Concentric Peak Force / BM"),
        "ecc":  _num("Eccentric Peak Force / BM"),
    }
    # Contraction Time: VALD eksportuje ms → s (profile w sekundach)
    ct_ms = _num("Contraction Time [ms] ")
    out["ct"] = ct_ms / 1000.0 if pd.notna(ct_ms) else float("nan")
    # Stiffness: VALD absolutna (N/m) → względna (N/m/kg) przez bodyweight
    stiff_abs = _num("Lower-Limb Stiffness")
    bw_kg = _num("Bodyweight in Kilograms")
    out["stiff"] = (
        stiff_abs / bw_kg
        if pd.notna(stiff_abs) and pd.notna(bw_kg) and bw_kg > 0
        else float("nan")
    )
    # Metadane skoku
    ts = pd.to_datetime(row.get("Date"), errors="coerce")
    out["_date"] = ts if pd.notna(ts) else None
    return out


def _classify_female_cmj_profile(athlete_vals: dict) -> list[dict]:
    """Nearest-centroid: dystans znormalizowany range'm metryki across 3 profile.
    Zwraca listę [{profile, distance, similarity_pct}] sortowaną od najbliższego.
    Metryki z NaN u zawodniczki są pomijane (dystans liczony na dostępnych)."""
    results = []
    for prof in FEMALE_CMJ_PROFILES:
        sq_sum, n_used = 0.0, 0
        for key, *_ in FEMALE_PROFILE_METRICS:
            av = athlete_vals.get(key)
            if av is None or pd.isna(av):
                continue
            prof_vals = [p["values"][key] for p in FEMALE_CMJ_PROFILES]
            rng = max(prof_vals) - min(prof_vals)
            if rng <= 0:
                rng = abs(max(prof_vals)) or 1.0
            z = (av - prof["values"][key]) / rng
            sq_sum += z * z
            n_used += 1
        if n_used == 0:
            continue
        dist = (sq_sum / n_used) ** 0.5
        results.append({"profile": prof, "distance": dist, "n_used": n_used})
    if not results:
        return []
    results.sort(key=lambda r: r["distance"])
    # Similarity % — softmax-like z inverse distance (czytelna proporcja w UI)
    inv = [1.0 / (r["distance"] + 0.05) for r in results]
    total = sum(inv)
    for r, w in zip(results, inv):
        r["similarity_pct"] = round(w / total * 100)
    return results


def _get_rsi_zones(sex: str = "") -> list[dict]:
    """Zwróć tabelę RSI zgodną z płcią. Default: male (gdy płeć nieustawiona)."""
    return RSI_ZONES_FEMALE if (sex or "").lower() == "female" else RSI_ZONES_MALE


def _rsi_zone(rsi: float, sex: str = "") -> dict | None:
    if pd.isna(rsi):
        return None
    for z in _get_rsi_zones(sex):
        lo, hi = z["lo"], z["hi"]
        if lo is None and rsi < hi:
            return z
        if hi is None and rsi >= lo:
            return z
        if lo is not None and hi is not None and lo <= rsi < hi:
            return z
    return None


def _current_athlete_sex() -> str:
    """Płeć aktywnego zawodnika z profilu (do doboru norm). Pusta gdy brak."""
    name = st.session_state.get("loaded_from_library")
    if not name:
        return ""
    return (get_profile(name) or {}).get("sex", "") or ""


# ─────────────────────────────────────────────────────────────────────────────
# EUR — Eccentric Utilization Ratio (McGuigan et al., 2006)
# EUR = best CMJ Jump Height / best SJ Jump Height
# Normy: VALD Data Lakehouse — NFL i NCAA Football (2024/25)
# ─────────────────────────────────────────────────────────────────────────────

# Tabela decyzyjna EUR — progi, klasyfikacja, focus treningowy i test uzupełniający.
# Strefy dostosowane do praktyki S&C: < 1.00 inwersja, 1.00–1.09 poniżej normy,
# 1.10–1.25 norma (McGuigan 2006), > 1.25 weryfikacja jakości SJ.
EUR_ZONES = [
    {
        "name": "Inwersja / brak SSC",
        "krotko": "plyometria ekstensywna, mechanika SSC; bez ciężkiej siły",
        "label": "< 1.00",
        "sub_label": "SJ ≥ CMJ",
        "lo": None, "hi": 1.00,
        "desc": "Brak korzyści z odruchu rozciągowego.",
        "focus": "Plyometria ekstensywna, nauka mechaniki SSC, fundament "
                 "reaktywności. Bez ciężkiej siły maksymalnej.",
        "next_test": "DJ → RSI",
        "color": "#E24B4A",
    },
    {
        "name": "Poniżej normy",
        "krotko": "plyometria fast i slow SSC, speed-strength; siła w tle",
        "label": "1.00 – 1.09",
        "sub_label": "CMJ 0–9% > SJ",
        "lo": 1.00, "hi": 1.10,
        "desc": "Sub-optymalna utylizacja CM.",
        "focus": "Plyometria (fast i slow SSC), speed-strength. Siła jako "
                 "tło, nie priorytet.",
        "next_test": "DJ → RSI (dobór intensywności plyo)",
        "color": "#BA7517",
    },
    {
        "name": "Norma",
        "krotko": "siła maksymalna, ballistic; plyometria na podtrzymanie",
        "label": "1.10 – 1.25",
        "sub_label": "CMJ 10–25% > SJ",
        "lo": 1.10, "hi": 1.255,      # pokazane 1,25 to jeszcze norma
        "desc": "Efektywne wykorzystanie slow SSC. McGuigan 2006.",
        "focus": "Siła maksymalna, ballistic, strength-speed. Plyometria "
                 "jako utrzymanie.",
        "next_test": "FVP lub IMTP",
        "color": "#639922",
    },
    {
        "name": "Wysoki – weryfikacja",
        "krotko": "sprawdź SJ na krzywej; czysty → siła maks. + RFD",
        "label": "> 1.25",
        "sub_label": "CMJ > 25% > SJ",
        "lo": 1.255, "hi": None,
        "desc": "Możliwy artefakt słabego SJ (RFD, muscle slack).",
        "focus": "Najpierw weryfikacja jakości SJ (force-time). Jeśli SJ "
                 "czysty → siła maksymalna + RFD koncentryczne.",
        "next_test": "IMTP + re-test SJ",
        "color": "#378ADD",
    },
]

# Normy z VALD Data Lakehouse — pomocne tylko przy populacjach football-pokrewnych.
# Dla innych dyscyplin traktuj z dystansem.
EUR_NORMS = {
    "NFL": {"10th": 0.92, "25th": 1.00, "50th": 1.07, "75th": 1.16, "99th": 1.26},
    "NCAA": {"10th": 0.99, "25th": 1.03, "50th": 1.13, "75th": 1.19, "99th": 1.24},
}


def _eur_zone(eur: float) -> dict | None:
    if pd.isna(eur):
        return None
    for z in EUR_ZONES:
        lo, hi = z["lo"], z["hi"]
        if lo is None and eur < hi:
            return z
        if hi is None and eur >= lo:
            return z
        if lo is not None and hi is not None and lo <= eur < hi:
            return z
    return None


# ─────────────────────────────────────────────────────────────────────────────
# DSI — Dynamic Strength Index
# DSI = best CMJ Concentric Peak Force [N] / best IMTP Peak Force [N]
# Wartości ABSOLUTNE (N, bez normalizacji do BM).
# Sheppard 2011, Comfort 2018, Suchomel 2020.
# ─────────────────────────────────────────────────────────────────────────────

DSI_ZONES = [
    {
        "name": "Ballistic deficit",
        "krotko": "plyometria reaktywna, jump squats 30–40 % 1RM, high pull",
        "label": "< 0.60",
        "sub_label": "CMJ < 60% IMTP",
        "lo": None, "hi": 0.60,
        "desc": "Wykorzystanie <60% siły max w CMJ. Sheppard 2011.",
        "focus": "Plyometria reaktywna, jump squats 30–40% 1RM, OL derivatives "
                 "(high pull, hang clean). Niskie obciążenie, max intencja prędkości.",
        "next_test": "DJ → RSI",
        "color": "#BA7517",  # amber — deficit po stronie balistycznej, nie patologia
    },
    {
        "name": "Zbalansowany",
        "krotko": "ciężko 5–8RM + ballistic, trening kontrastowy",
        "label": "0.60 – 0.80",
        "sub_label": "CMJ 60–80% IMTP",
        "lo": 0.60, "hi": 0.80,
        "desc": "Optymalna utylizacja 60–80%. Strefa celu dla sportów drużynowych. Comfort 2018.",
        "focus": "Concurrent: heavy resistance 5–8RM (squat, deadlift, RDL) + "
                 "ballistic (jump squats, throws) + trening kontrastowy.",
        "next_test": "FVP, IMTP F200",
        "color": "#639922",  # green
    },
    {
        "name": "Strength deficit",
        "krotko": "siła maks.: squat, deadlift 80–95 % 1RM, 3–6 powt.",
        "label": "> 0.80",
        "sub_label": "CMJ > 80% IMTP",
        "lo": 0.80, "hi": 1.00,
        "desc": "Pełna ekspresja niskiego potencjału siłowego. Sufit power ograniczony siłą max. Suchomel 2020.",
        "focus": "Siła maksymalna: back squat, trap bar / conventional deadlift "
                 "80–95% 1RM, 3–6 powt. Bilateralne compound.",
        "next_test": "IMTP relative PF, 1RM squat",
        "color": "#378ADD",  # blue
    },
    {
        "name": "Invalid",
        "krotko": "powtórz IMTP po familiaryzacji",
        "label": "> 1.00",
        "sub_label": "CMJ PF > IMTP PF",
        "lo": 1.00, "hi": None,
        "desc": "CMJ PF > IMTP PF — fizjologicznie niemożliwe. Błąd protokołu IMTP lub sztywne CMJ.",
        "focus": "Brak rekomendacji — powtórz test po familiaryzacji IMTP "
                 "(kąt 145°, „fast and hard”).",
        "next_test": "Re-test IMTP",
        "color": "#E24B4A",  # red — error
    },
]


def _dsi_zone(dsi: float) -> dict | None:
    if pd.isna(dsi):
        return None
    for z in DSI_ZONES:
        lo, hi = z["lo"], z["hi"]
        if lo is None and dsi < hi:
            return z
        if hi is None and dsi >= lo:
            return z
        if lo is not None and hi is not None and lo <= dsi < hi:
            return z
    return None


# Metryki rysowane na dużym wykresie trendów (różne linie, jeden wykres).
# Bierzemy je z najlepszych skoków per dzień (gdzie "najlepszy" = max Jump Height).
KEY_TIMELINE_METRICS: dict[str, list[str]] = {
    "CMJ": [
        "Jump Height",
        "RSI-mod",
        "Ecc. Peak Velocity",
        "CM Depth",
        "Ecc. Duration",
        "Contraction Time",
    ],
    "SJ": [
        "Jump Height",
        "Concentric Peak Power / BM",
        "Concentric Peak Force",
        "Concentric RFD 100",
    ],
    "HOP": [
        "Best RSI",
        "Mean RSI",
        "Best Jump Height",
        "Best Contact Time",
        "Mean Contact Time",
    ],
    "IMTP": [
        "Peak Force",
        "Peak Force / BM",
        "Force @ 100ms / BM",
        "Force @ 200ms / BM",
    ],
}


st.set_page_config(
    page_title="Athletic Performance Hub",
    page_icon="🏋️",
    layout="wide",
)

from vald import wyglad as _wyglad
st.html(_wyglad.kolory())
st.markdown(
    """
    <style>
      @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
      @import url('https://fonts.googleapis.com/css2?family=Archivo:wght@400;500;700&family=Archivo+Black&display=swap');

      /* ── Globalna typografia (bez !important żeby nie zabić ikon) ─── */
      html, body, .stApp {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont,
                     'Segoe UI', sans-serif;
        font-feature-settings: 'cv11', 'ss01';
      }
      /* Material Icons / Symbols — chroń własną czcionkę ikon Streamlita */
      .material-icons,
      .material-symbols-outlined,
      .material-symbols-rounded,
      [class*="material-symbols"],
      span[data-testid*="icon"] {
        font-family: 'Material Symbols Outlined', 'Material Icons' !important;
      }

      /* AGRESYWNY upward shift — wszystkie wrapper'y Streamlit z 0 top padding */
      html, body, .stApp,
      [data-testid="stAppViewContainer"],
      [data-testid="stMain"],
      [data-testid="stMainBlockContainer"],
      [data-testid="block-container"],
      section.main,
      .main,
      .main .block-container {
        padding-top: 0 !important;
        margin-top: 0 !important;
      }
      .main .block-container,
      [data-testid="stMainBlockContainer"],
      [data-testid="block-container"] {
        /* 1.4→0.6 rem: ekran zaczynał się nisko, a nad paskiem „← Start"
           nie ma żadnej treści do oddzielenia (Filip 2026-09-04) */
        padding-top: 0.6rem !important;
        max-width: 1750px !important;
        padding-left: 2rem !important;
        padding-right: 2rem !important;
        margin-left: auto !important;
        margin-right: auto !important;
      }
      /* Ukryj wszystkie Streamlit chrome na górze + zeruj wysokość */
      [data-testid="stHeader"],
      [data-testid="stToolbar"],
      [data-testid="stDecoration"],
      [data-testid="stStatusWidget"],
      header[data-testid="stHeader"],
      .stApp > header {
        display: none !important;
        height: 0 !important;
        min-height: 0 !important;
        visibility: hidden !important;
      }
      /* Czasami Streamlit dorzuca empty spacer div jako pierwsze dziecko */
      .stApp > div:first-child:not([data-testid]):empty {
        display: none !important;
      }
      /* Kontenery z samym <style> (wstrzyknięcia CSS) zabierają slot w
         flex-gapie pionowego bloku (16px każdy) → ~110px pustej przestrzeni
         na górze nad logo/searchem. Wyrzucamy je z layoutu. */
      [data-testid="stElementContainer"]:has(style) {
        display: none !important;
      }
      /* Pierwszy element wewnątrz block-container ma czasem nadmiarowy margin */
      [data-testid="block-container"] > div:first-child,
      .main .block-container > div:first-child {
        margin-top: 0 !important;
        padding-top: 0 !important;
      }

      /* ── Bazowe tła z subtelnym gradientem ──────────────────────────── */
      .stApp {
        background: var(--aph-page);
      }
      [data-testid="stSidebar"] {
        background: var(--aph-panel);
        border-right: 1px solid var(--aph-line);
      }
      [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
        padding-top: 1.5rem;
      }

      /* ── Logo — Athletic Performance Hub (stencil A-mark + wordmark) ──── */
      /* Tokens: ink=#0E0E10, bg=#161618, bone=#F2EFE8, accent=#B54A32 */
      .aph-logo-bar {
        background: transparent;
        padding: 0;
        margin: 0 0 24px 0;
        display: flex;
        align-items: center;
      }
      .aph-logo {
        display: inline-flex;
        align-items: center;
        gap: 16px;
        margin: 0;
      }
      .aph-mark-frame {
        background: #0E0E10;
        padding: 7px;
        border-radius: 10px;
        display: grid;
        place-items: center;
        flex-shrink: 0;
        box-shadow: 0 6px 14px -10px rgba(14, 14, 16, .3);
      }
      .aph-logo svg {
        width: 44px; height: 44px;
        display: block;
        flex-shrink: 0;
      }
      .aph-wordmark { line-height: 1; }
      .aph-word-1 {
        font-family: 'Archivo Black', 'Archivo', sans-serif;
        font-size: 1.5rem;
        letter-spacing: -0.02em;
        text-transform: uppercase;
        color: #0E0E10;
      }
      .aph-word-2 {
        font-family: 'Archivo', sans-serif;
        font-weight: 500;
        font-size: 0.62rem;
        letter-spacing: 0.34em;
        margin-top: 5px;
        text-transform: uppercase;
        color: #5E5E64;
      }
      /* Header Streamlita transparentny — żeby tytuł nie był odcięty */
      [data-testid="stHeader"] {
        background: transparent;
      }

      /* ── Banner z imieniem zawodnika ───────────────────────────────── */
      .athlete-name-banner {
        font-size: 2.1rem; font-weight: 700; color: #f1f5f9;
        margin: 0.4rem 0 0.2rem 0; line-height: 1.1;
        letter-spacing: -0.02em;
      }
      .athlete-name-banner .icon {
        margin-right: 0.5rem; opacity: 0.85;
      }
      .athlete-count-banner {
        font-size: 1.15rem; font-weight: 600; color: #cbd5e1;
        margin: 0.5rem 0;
      }

      /* ── Karta profilu pod imieniem — minimalistyczna, "ala metryka" ── */
      .profile-card {
        display: flex; flex-wrap: wrap; gap: 1.6rem;
        margin: 0.3rem 0 1rem 0;
      }
      .profile-field {
        display: flex; flex-direction: column; gap: 0.15rem;
        min-width: 0;
      }
      .profile-field .pf-label {
        font-size: 0.68rem;
        color: #64748b;
        text-transform: uppercase;
        letter-spacing: 0.08em;
        font-weight: 600;
      }
      .profile-field .pf-value {
        font-size: 1rem;
        color: #f1f5f9;
        font-weight: 500;
        line-height: 1.35;
      }

      /* ── Stat pills u góry ─────────────────────────────────────────── */
      .stat-pills {
        display: flex; flex-wrap: wrap; gap: 0.6rem;
        margin: 0.4rem 0 1.25rem 0;
      }
      .stat-pill {
        background: linear-gradient(180deg, #0e131a 0%, #0b1015 100%);
        border: 1px solid rgba(255, 255, 255, 0.05);
        border-radius: 10px;
        padding: 0.55rem 0.95rem;
        display: flex; align-items: baseline; gap: 0.45rem;
        line-height: 1.1;
        transition: border-color 150ms ease;
      }
      .stat-pill:hover {
        border-color: rgba(255, 255, 255, 0.1);
      }
      .stat-pill .num {
        font-size: 1.05rem; font-weight: 700; color: #f1f5f9;
        font-variant-numeric: tabular-nums;
      }
      .stat-pill .lbl {
        font-size: 0.72rem; color: #64748b;
        text-transform: uppercase; letter-spacing: 0.06em;
        font-weight: 500;
      }

      /* ── All-time best — hero card ─────────────────────────────────── */
      .abest-card {
        position: relative;
        background:
          radial-gradient(circle at 0% 0%, rgba(234, 179, 8, 0.08), transparent 50%),
          linear-gradient(135deg, #131822 0%, #0a0f15 100%);
        border: 1px solid rgba(234, 179, 8, 0.25);
        border-left: 3px solid #eab308;
        border-radius: 14px;
        padding: 1.1rem 1.4rem;
        margin: 0.75rem 0 1.5rem 0;
        box-shadow:
          0 0 40px rgba(234, 179, 8, 0.04),
          0 1px 0 rgba(255, 255, 255, 0.04) inset;
      }
      .abest-header {
        display: flex; align-items: center; gap: 0.6rem;
        margin-bottom: 0.3rem;
      }
      .abest-trophy { font-size: 1.3rem; }
      .abest-title {
        font-size: 0.72rem; font-weight: 700;
        color: #eab308; letter-spacing: 0.18em;
      }
      .abest-date {
        margin-left: auto;
        color: #64748b; font-size: 0.8rem; font-weight: 500;
      }
      .abest-jump {
        font-size: 3rem; font-weight: 800;
        color: #f1f5f9; line-height: 1; margin: 0.2rem 0 0.7rem 0;
        letter-spacing: -0.03em; font-variant-numeric: tabular-nums;
      }
      .abest-jump-unit {
        font-size: 1.05rem; color: #64748b; font-weight: 500;
        margin-left: 0.2rem; letter-spacing: 0;
      }
      .abest-metrics {
        color: #cbd5e1; font-size: 0.88rem;
        display: flex; flex-wrap: wrap; gap: 0.85rem 1.3rem;
      }
      .abest-metric { white-space: nowrap; }
      .abest-metric-label { color: #64748b; font-weight: 500; }
      .abest-metric-value {
        color: #f1f5f9; font-weight: 700; margin-left: 0.3rem;
        font-variant-numeric: tabular-nums;
      }

      /* ── Kafelki metryk — wycentrowane dla spójnego wyglądu ───────── */
      .tile {
        padding: 0.6rem 0.5rem 0.5rem 0.5rem;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        text-align: center;
        min-height: 110px;
      }
      .tile.tile-asym {
        border-left: 3px solid var(--flag, #475569);
        padding-left: 0.8rem;
      }
      .tile-label {
        font-size: 0.68rem; text-transform: uppercase; color: #64748b;
        letter-spacing: 0.08em; margin-bottom: 0.6rem; font-weight: 600;
        line-height: 1.2;
      }
      .tile-value {
        font-size: 1.6rem; font-weight: 700; color: #f1f5f9; line-height: 1.1;
        letter-spacing: -0.02em; font-variant-numeric: tabular-nums;
        display: flex; flex-wrap: wrap; align-items: baseline;
        justify-content: center; gap: 0.15rem 0.35rem;
      }
      .tile-value .unit {
        font-size: 0.78rem; color: #64748b; font-weight: 500;
        letter-spacing: 0;
      }
      /* Side jako inline kolorowy suffix obok wartości (VALD style "13% P").
         L = ocean blue (lewa), R/P = amber (prawa). */
      .side-letter-inline {
        font-family: var(--aph-display);
        font-size: 1.0rem;
        font-weight: 700;
        letter-spacing: -0.01em;
        margin-left: 0.25rem;
        vertical-align: baseline;
      }
      .stApp .side-letter-inline.side-L {
        color: #3B6FB0 !important;
      }
      .stApp .side-letter-inline.side-R {
        color: #E08A2B !important;
      }
      .tile-delta {
        font-size: 0.74rem; margin-top: 0.5rem; font-weight: 600;
        font-variant-numeric: tabular-nums;
        text-align: center;
      }
      .delta-up { color: var(--aph-good); }
      .delta-down { color: var(--aph-bad); }
      .delta-neutral { color: #64748b; }

      /* ── Container border (st.container(border=True)) ─────────────── */
      [data-testid="stVerticalBlockBorderWrapper"] {
        border-color: rgba(255, 255, 255, 0.05) !important;
        background: linear-gradient(180deg, #0e131a 0%, #0a0f15 100%);
        border-radius: 12px !important;
      }

      /* ── Tabs — refined underline style ────────────────────────────── */
      .stTabs [data-baseweb="tab-list"] {
        gap: 0.25rem;
        border-bottom: 1px solid rgba(255, 255, 255, 0.05);
        background: transparent;
      }
      .stTabs [data-baseweb="tab"] {
        background: transparent !important;
        border: none !important;
        border-radius: 0 !important;
        padding: 0.55rem 1rem !important;
        color: #64748b !important;
        font-weight: 500 !important;
        transition: color 150ms ease;
      }
      .stTabs [data-baseweb="tab"]:hover {
        color: #cbd5e1 !important;
      }
      .stTabs [aria-selected="true"] {
        color: #f1f5f9 !important;
        font-weight: 600 !important;
      }
      .stTabs [data-baseweb="tab-highlight"] {
        background: #22c55e !important;
        height: 2px !important;
      }
      .stTabs [data-baseweb="tab-list"] button [data-testid="stMarkdownContainer"] p {
        font-size: 0.95rem;
        font-weight: inherit;
        letter-spacing: 0.01em;
      }

      /* ── Metric (st.metric) refinement ─────────────────────────────── */
      [data-testid="stMetric"] {
        background: linear-gradient(180deg, #0e131a 0%, #0a0f15 100%);
        border: 1px solid rgba(255, 255, 255, 0.05);
        border-radius: 10px;
        padding: 0.85rem 0.95rem;
      }
      [data-testid="stMetricLabel"] {
        color: #64748b !important;
        font-size: 0.72rem !important;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        font-weight: 600 !important;
      }
      [data-testid="stMetricValue"] {
        color: #f1f5f9 !important;
        font-variant-numeric: tabular-nums;
        font-weight: 700 !important;
        letter-spacing: -0.02em;
      }

      /* ── Expander odświeżony ──────────────────────────────────────── */
      .streamlit-expanderHeader,
      [data-testid="stExpander"] summary {
        background: transparent !important;
        border: 1px solid rgba(255, 255, 255, 0.05) !important;
        border-radius: 8px !important;
        color: #cbd5e1 !important;
        font-weight: 500 !important;
        transition: border-color 150ms ease, background 150ms ease;
      }
      [data-testid="stExpander"] summary:hover {
        border-color: rgba(255, 255, 255, 0.1) !important;
        background: rgba(255, 255, 255, 0.01) !important;
      }

      /* ── Buttons refinement ────────────────────────────────────────── */
      .stButton button {
        border: 1px solid rgba(255, 255, 255, 0.08);
        background: linear-gradient(180deg, #0e131a 0%, #0a0f15 100%);
        color: #cbd5e1;
        font-weight: 500;
        transition: all 150ms ease;
      }
      .stButton button:hover {
        border-color: rgba(34, 197, 94, 0.4);
        color: #f1f5f9;
      }
      .stButton button[kind="primary"] {
        background: var(--aph-ink) !important;
        border-color: var(--aph-ink) !important;
        color: var(--aph-bone) !important;
        font-weight: 600 !important;
        box-shadow: var(--aph-shadow) !important;
      }

      /* ── NORMS chip — slim height matching tabs ─────────────────────── */
      /* Target via has(): any stButton whose label contains "NORMS" */
      .stButton:has(p:is(*)) button[kind="secondary"]:where(:has([data-testid="stMarkdownContainer"])) {
        /* fallback dla browserów bez :has() — generic secondary buttons stay default */
      }
      .stButton button[aria-label*="NORMS"],
      .stButton button:has(p:where(*)):where([kind="secondary"]) {
        /* no-op selector — actual rule below targets via key wrapper */
      }
      /* Precyzyjny target: button w ostatniej kolumnie horizontal block,
         tylko gdy ma label "NORMS" — Streamlit zapisuje label w button textContent.
         Używamy :has() które jest dostępne we wszystkich nowych przeglądarkach. */
      [data-testid="stHorizontalBlock"]
        > [data-testid="column"]:last-child
        .stButton button[kind="secondary"]:has(p) {
        padding: 0.35rem 0.55rem !important;
        font-size: 0.85rem !important;
        min-height: unset !important;
        line-height: 1.2 !important;
        font-weight: 600 !important;
        border-color: var(--aph-line) !important;
        color: var(--aph-ink) !important;
        background: var(--aph-card) !important;
      }
      [data-testid="stHorizontalBlock"]
        > [data-testid="column"]:last-child
        .stButton button[kind="secondary"]:hover {
        border-color: var(--aph-ink) !important;
        background: var(--aph-tint) !important;
      }

      /* ── Selectbox + radio refinement ─────────────────────────────── */
      .stSelectbox [data-baseweb="select"] > div,
      .stRadio [role="radiogroup"] {
        background: #0e131a !important;
        border-color: rgba(255, 255, 255, 0.06) !important;
      }

      /* ── File uploader subtle ─────────────────────────────────────── */
      [data-testid="stFileUploader"] section {
        background: rgba(255, 255, 255, 0.01) !important;
        border: 1px dashed rgba(255, 255, 255, 0.1) !important;
        border-radius: 10px !important;
      }
      /* Ukryj "Drag and drop files here" + "Limit 50MB per file • CSV" */
      [data-testid="stFileUploaderDropzoneInstructions"] {
        display: none !important;
      }

      /* ── Tooltipy ── */
      [data-baseweb="tooltip"] {
        font-size: 0.8rem !important;
        background: #0e131a !important;
        border: 1px solid rgba(255, 255, 255, 0.08) !important;
      }

      /* ── Scrollbar refinement ──────────────────────────────────────── */
      ::-webkit-scrollbar { width: 8px; height: 8px; }
      ::-webkit-scrollbar-track { background: transparent; }
      ::-webkit-scrollbar-thumb {
        background: rgba(255, 255, 255, 0.08);
        border-radius: 4px;
      }
      ::-webkit-scrollbar-thumb:hover {
        background: rgba(255, 255, 255, 0.15);
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# APH v2 — Athletic Performance Hub redesign (bone/cream canvas, black ink,
# selective red accent). Wstawione jako oddzielny blok PO starym CSS żeby
# istniejące klasy działały podczas stopniowej migracji komponentów.
# Pełny spec: docs/design/redesign-spec.md
# Referencja React: docs/design/react-reference.md
# Mockup: docs/design/cmj-mockup.png
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
      @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Archivo:wght@400;500;600;700;900&display=swap');

      :root {
        /* surfaces — paleta wspólna z powłoką (views/app_shell/index.html),
           żeby Performance testing nie odstawał chłodnym błękitem od reszty
           aplikacji (Filip 2026-09-03). Nazwy zmiennych zostają, zmieniają
           się tylko wartości — reszta arkusza działa bez zmian. */
        --aph-page:    #fbfbf9;
        --aph-panel:   #FFFFFF;
        --aph-card:    #FFFFFF;
        --aph-ink:     #1c1b18;
        --aph-ink-2:   #3c3a33;
        --aph-line:    #e6e3db;
        --aph-line-2:  #f2f1ec;
        --aph-dim:     #6f6b61;
        --aph-mute:    #8a867c;
        --aph-bone:    #f8f7f4;
        --aph-tint:    #f2f1ec;
        --aph-line-h:  #d8d5cc;
        --aph-shadow:  0 1px 3px rgba(28,27,24,.06);
        --aph-cien:    0 1px 2px rgba(28,27,24,.05), 0 9px 16px -11px rgba(28,27,24,.3);
        --aph-hov:     #f4f3ef;
        --aph-hair:    #eeece6;
        --aph-faint:   #b8b4aa;
        /* listy rozwijane i małe okna: ciemny tryb (vald/wyglad.py) podmienia same zmienne */
        --aph-pop-ink: #0E0E10;
        --aph-pop-bg:  #FFFFFF;
        --aph-pop-hov: rgba(14, 14, 16, 0.08);

        /* brand + state */
        --aph-accent:        oklch(0.56 0.15 248);  /* blue — używaj oszczędnie */
        --aph-accent-deep:   oklch(0.48 0.15 248);
        --aph-good:          oklch(0.64 0.15 162);
        --aph-bad:           oklch(0.58 0.18 25);

        /* type */
        --aph-display: "Archivo Black", "Archivo", system-ui, sans-serif;
        --aph-text:    "Archivo", system-ui, sans-serif;
        --aph-mono:    "JetBrains Mono", ui-monospace, "SF Mono", monospace;

        /* radii */
        --aph-r-card:  13px;
        --aph-r-pill:  999px;
        --aph-r-md:    12px;
      }

      /* Globalne tło + tekst — bone canvas, ink text, Archivo font.
         !important żeby pobić stary dark gradient na .stApp. */
      html, body,
      .stApp,
      [data-testid="stAppViewContainer"],
      [data-testid="stMain"],
      .main {
        background: var(--aph-page) !important;
        color: var(--aph-ink) !important;
      }
      html, body, .stApp {
        font-family: var(--aph-text) !important;
      }
      /* mniej pustego pasa nad treścią — więcej widać na ekranie
         (Filip 2026-09-01) */
      .stApp .block-container { padding-top: 1.2rem !important; }
      /* niewidoczne ramki skryptów (hasło, ikonka) bez odstępu: część znika po pierwszym
         kliknięciu i cała strona podskakiwała o 32 px */
      .stApp .block-container [data-testid="stElementContainer"]:has(> iframe[title="st.iframe"][scrolling="no"]:not([height])) { position: absolute; }
      .stApp::before { content: none !important; }   /* zabija ewentualne pseudo-bg */

      /* Sidebar (gdyby był używany) — panel cream */
      [data-testid="stSidebar"] {
        background: var(--aph-panel) !important;
        border-right: 1px solid var(--aph-line) !important;
      }

      /* Streamlit header transparent (pozostawiamy strukturę, ukryjemy chrome
         w fazie 2 gdy własny hero będzie gotowy) */
      [data-testid="stHeader"] { background: transparent !important; }

      /* ── Override starych klas które miały jasny tekst na ciemnym tle ──
         Po Fazie 1 te elementy są na bone bg, więc muszą mieć ink color. */
      .athlete-name-banner,
      .athlete-count-banner,
      .profile-field .pf-value,
      .stat-pill .num,
      .abest-jump,
      .abest-metric-value,
      .tile-value {
        color: var(--aph-ink) !important;
      }
      .profile-field .pf-label,
      .stat-pill .lbl,
      .abest-metric-label,
      .abest-date,
      .tile-label {
        color: var(--aph-dim) !important;
      }

      /* Stare kontenery (st.container border, stat-pill, metric, expander)
         muszą zmienić tła z ciemnego gradientu na białe karty żeby były czytelne */
      [data-testid="stVerticalBlockBorderWrapper"] {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
        border-radius: var(--aph-r-card) !important;
      }
      .stat-pill {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
      }
      [data-testid="stMetric"] {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
      }
      [data-testid="stMetricLabel"] { color: var(--aph-dim) !important; }
      [data-testid="stMetricValue"] { color: var(--aph-ink) !important; }
      .streamlit-expanderHeader,
      [data-testid="stExpander"] summary {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
        color: var(--aph-ink) !important;
      }

      /* Buttons — w fazie 5 zrobimy własne pill components.
         Na razie: białe tło + ink text żeby były czytelne. */
      .stButton button {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
        color: var(--aph-ink) !important;
      }
      .stButton button:hover {
        border-color: var(--aph-ink) !important;
        color: var(--aph-ink) !important;
      }

      /* Selectbox + radio — białe tła */
      .stSelectbox [data-baseweb="select"] > div,
      .stRadio [role="radiogroup"] {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
      }

      /* All-time best card — tymczasowo na białej karcie żeby było czytelne.
         Faza 5 przebuduje to na primary KPI card. */
      .abest-card {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
        border-left-color: var(--aph-accent) !important;
      }
      .abest-title { color: var(--aph-accent) !important; }

      /* Tabs — w Fazie 3 przebudujemy na styl mockupu.
         Na razie: ink color + dim dla nieaktywnych, accent na underline. */
      .stTabs [data-baseweb="tab-list"] {
        border-bottom: 1px solid var(--aph-line) !important;
      }
      .stTabs [data-baseweb="tab"] {
        color: var(--aph-dim) !important;
      }
      .stTabs [data-baseweb="tab"]:hover {
        color: var(--aph-ink) !important;
      }
      .stTabs [aria-selected="true"] {
        color: var(--aph-ink) !important;
      }
      .stTabs [data-baseweb="tab-highlight"] {
        background: var(--aph-accent) !important;
        height: 3px !important;
      }

      /* Tooltipy */
      [data-baseweb="tooltip"] {
        background: var(--aph-ink) !important;
        border: 1px solid var(--aph-line) !important;
        color: var(--aph-bone) !important;
      }

      /* Scrollbar — ciemniejszy na bone bg */
      ::-webkit-scrollbar-thumb {
        background: rgba(14, 14, 16, 0.15) !important;
      }
      ::-webkit-scrollbar-thumb:hover {
        background: rgba(14, 14, 16, 0.28) !important;
      }

      /* ── Utility classes ── */
      .aph-mono {
        font-family: var(--aph-mono);
        letter-spacing: 0.18em;
        text-transform: uppercase;
      }
      .aph-display {
        font-family: var(--aph-display);
        letter-spacing: -0.02em;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# Faza 2: CSS — Hero atlety (utility row + avatar + identity + actions)
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
      /* ── Hero container ─────────────────────────────────────────────── */
      /* Karta hero — realny kontener Streamlit (.st-key-aph_hero), nie
         auto-domykany div z markdownu. Ramka + oddech od tabów pod spodem. */
      .stApp .st-key-aph_hero {
        padding: 14px 20px;
        background: var(--aph-panel);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-card);
        box-shadow: var(--aph-shadow);
        margin: 0 0 18px 0;
      }
      .aph-v2-hero {
        padding: 12px 20px 14px;
        background: var(--aph-panel);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-card);
        margin: 0 0 10px 0;
      }

      /* Utility row (logo+breadcrumb LEFT / status+bell+coach RIGHT) */
      .aph-v2-util {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 22px;
      }
      .aph-v2-brand {
        display: flex;
        align-items: center;
        gap: 14px;
      }
      .aph-v2-brand-mark {
        width: 44px;
        height: 44px;
        border-radius: 12px;
        background: var(--aph-ink);
        display: grid;
        place-items: center;
        flex-shrink: 0;
      }
      .aph-v2-brand-text { line-height: 1; }
      .aph-v2-brand-title {
        font-family: var(--aph-display);
        font-size: 13px;
        letter-spacing: 0.02em;
        text-transform: uppercase;
        color: var(--aph-ink);
      }
      .aph-v2-breadcrumb {
        font-family: var(--aph-mono);
        font-size: 10px;
        letter-spacing: 0.24em;
        color: var(--aph-mute);
        margin-top: 5px;
        text-transform: uppercase;
      }
      .aph-v2-breadcrumb .crumb-active {
        color: var(--aph-ink);
      }
      .aph-v2-util-right {
        display: flex;
        align-items: center;
        gap: 10px;
      }
      .aph-v2-status-pill {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 8px 14px;
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-pill);
        font-family: var(--aph-mono);
        font-size: 11px;
        letter-spacing: 0.06em;
        color: var(--aph-ink);
        text-transform: uppercase;
      }
      .aph-v2-status-dot {
        width: 8px;
        height: 8px;
        border-radius: 50%;
        background: var(--aph-good);
      }
      .aph-v2-icon-btn {
        width: 38px;
        height: 38px;
        border-radius: var(--aph-r-pill);
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        display: grid;
        place-items: center;
        cursor: pointer;
      }
      .aph-v2-icon-btn svg { color: var(--aph-ink); }
      .aph-v2-coach-pill {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 5px 14px 5px 5px;
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-pill);
        font-family: var(--aph-text);
        font-size: 13px;
        font-weight: 600;
        color: var(--aph-ink);
      }
      .aph-v2-coach-avatar {
        width: 28px;
        height: 28px;
        border-radius: 50%;
        background: var(--aph-accent);
        color: var(--aph-bone);
        display: grid;
        place-items: center;
        font-family: var(--aph-display);
        font-size: 11px;
        letter-spacing: 0;
      }

      /* Hero row (back + avatar + identity + actions) */
      .aph-v2-hero-row {
        display: flex;
        align-items: center;
        gap: 24px;
      }
      .aph-v2-back {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        font-family: var(--aph-text);
        font-size: 13px;
        font-weight: 500;
        color: var(--aph-dim);
        text-decoration: none;
        white-space: nowrap;
      }
      /* Wszystkie standard st.button → oval pill (mockup style spójny APH v2).
         Faza 1 base button styling dorzuca background + border, tu dodajemy
         border-radius i większy padding. */
      .stApp .stButton > button {
        border-radius: 999px !important;
      }
      .aph-v2-avatar {
        width: 46px;
        height: 46px;
        border-radius: 13px;
        background: var(--aph-ink);
        position: relative;
        display: grid;
        place-items: center;
        flex-shrink: 0;
        box-shadow: 0 8px 18px -10px rgba(15,23,40,.35),
                    0 0 0 2px color-mix(in oklab, var(--aph-accent) 30%, transparent);
        overflow: hidden;
      }
      .aph-v2-avatar-initials {
        font-family: var(--aph-display);
        font-size: 17px;
        color: var(--aph-bone);
        letter-spacing: -0.02em;
        position: relative;
        z-index: 2;
      }
      .aph-v2-avatar-mark {
        position: absolute;
        inset: 0;
        width: 100%;
        height: 100%;
        opacity: 0.12;
        z-index: 1;
        pointer-events: none;
      }
      .aph-v2-avatar-dot {
        position: absolute;
        top: 6px;
        right: 6px;
        width: 12px;
        height: 12px;
        border-radius: 50%;
        background: var(--aph-good);
        border: 2.5px solid var(--aph-ink);
        z-index: 3;
      }
      .aph-v2-avatar-dot.stale {
        background: oklch(0.78 0.16 80);    /* amber for 14-30d */
      }
      .aph-v2-avatar-dot.overdue {
        background: var(--aph-bad);
      }

      .aph-v2-identity {
        flex: 1;
        min-width: 0;
      }
      .aph-v2-badges {
        display: flex;
        align-items: center;
        gap: 10px;
        margin-bottom: 6px;
        flex-wrap: wrap;
      }
      .aph-v2-badge-active {
        font-family: var(--aph-text);
        font-size: 12px;
        font-weight: 600;
        letter-spacing: 0;
        text-transform: none;
        color: var(--aph-good);
        padding: 4px 10px 4px 9px;
        border-radius: 999px;
        background: color-mix(in oklab, var(--aph-good) 12%, transparent);
        border: 1px solid color-mix(in oklab, var(--aph-good) 28%, transparent);
        display: inline-flex;
        align-items: center;
        gap: 4px;
      }
      .aph-v2-badge-active.stale {
        color: oklch(0.55 0.12 80);
        background: color-mix(in oklab, oklch(0.78 0.16 80) 12%, transparent);
        border-color: color-mix(in oklab, oklch(0.78 0.16 80) 22%, transparent);
      }
      .aph-v2-badge-code {
        font-family: var(--aph-mono);
        font-size: 10px;
        color: var(--aph-mute);
        letter-spacing: 0.16em;
        text-transform: uppercase;
      }
      .aph-v2-name-row {
        display: flex;
        align-items: center;
        gap: 14px;
        flex-wrap: wrap;
      }
      .aph-v2-name {
        font-family: var(--aph-display);
        /* 32→24 px: nazwisko zajmowało pół karty, a jest tylko etykietą
           tego, czyje dane oglądam (Filip 2026-09-04) */
        font-size: 24px;
        margin: 0;
        letter-spacing: -0.025em;
        line-height: 1;
        color: var(--aph-ink);
      }
      .aph-v2-meta {
        margin: 8px 0 0 0;
        padding: 0;
        display: flex;
        gap: 18px;
        flex-wrap: wrap;
      }
      /* Hero meta: label inline LEFT + value RIGHT (mockup style "Sport Basketball") */
      .aph-v2-meta-item {
        display: inline-flex;
        align-items: baseline;
        gap: 6px;
        min-width: 0;
      }
      .aph-v2-meta-label {
        font-family: var(--aph-text);
        font-size: 13px;
        color: var(--aph-mute);
        letter-spacing: 0;
        text-transform: none;
        margin: 0;
        font-weight: 500;
      }
      .aph-v2-meta-value {
        margin: 0;
        font-family: var(--aph-text);
        font-weight: 600;
        font-size: 13px;
        color: var(--aph-ink);
      }

      /* Etykieta przycisku Streamlita to <p> w stMarkdownContainer, a nie
         tekst samego <button>. Globalna reguła koloru na tym kontenerze
         wygrywała z kolorem dziedziczonym z przycisku, więc napis „Edit"
         był czarny na czarnym tle (Filip 2026-09-03). Kolor i font trzeba
         ustawiać na <p>, inaczej Streamlit narzuca własne. */
      .stApp .st-key-aph_hero_actions [data-testid="stHorizontalBlock"]
        > [data-testid="stColumn"]:first-child .stButton button
        [data-testid="stMarkdownContainer"] p,
      .stApp .st-key-aph_hero_actions [data-testid="stHorizontalBlock"]
        > [data-testid="stColumn"]:first-child .stButton button p {
        color: var(--aph-bone) !important;
        font-family: var(--aph-text) !important;
        font-size: 13px !important;
        font-weight: 600 !important;
      }
      /* to samo dla każdego przycisku z ciemnym tłem na tym ekranie */
      .stApp [data-testid="stBaseButton-primary"] [data-testid="stMarkdownContainer"] p {
        color: #fff !important;
      }

      /* Actions w hero — realny kontener (.st-key-aph_hero_actions).
         Edit = solid ink pill (primary wg handoffu), "⋯" = ghost. */
      .stApp .st-key-aph_hero_actions [data-testid="stHorizontalBlock"]
        > [data-testid="stColumn"]:first-child .stButton button,
      .stApp .st-key-aph_hero_actions [data-testid="stHorizontalBlock"]
        > [data-testid="column"]:first-child .stButton button {
        background: var(--aph-ink) !important;
        color: var(--aph-bone) !important;
        border: none !important;
        border-radius: var(--aph-r-pill) !important;
        padding: 10px 18px !important;
        font-family: var(--aph-text) !important;
        font-weight: 600 !important;
        font-size: 13px !important;
        box-shadow: 0 1px 0 rgba(0,0,0,.06), 0 8px 24px -10px rgba(14,14,16,.45) !important;
      }
      .stApp .st-key-aph_hero_actions [data-testid="stHorizontalBlock"]
        > [data-testid="stColumn"]:first-child .stButton button:hover,
      .stApp .st-key-aph_hero_actions [data-testid="stHorizontalBlock"]
        > [data-testid="column"]:first-child .stButton button:hover {
        background: var(--aph-ink-2) !important;
        color: var(--aph-bone) !important;
      }
      /* Sekundarne pill (Norms/Edit/Delete) */
      .aph-v2-actions-row .stButton button {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        color: var(--aph-ink) !important;
        border-radius: var(--aph-r-pill) !important;
        padding: 8px 14px !important;
        font-family: var(--aph-text) !important;
        font-weight: 600 !important;
        font-size: 12px !important;
      }
      .aph-v2-actions-row .stButton button:hover {
        border-color: var(--aph-ink) !important;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# Globalne wymuszenie ink color na całym tekście (faza 1 hot-fix)
# Stary CSS miał kolory dla dark mode (#f1f5f9, #cbd5e1, #94a3b8) które przebijały
# się mimo override .stApp. Tutaj mocniejszy global — z wyjątkami dla aph-v2-*
# elementów które muszą zostać mute/accent.
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
      /* Wszystkie native tekstowe elementy Streamlit → ink (czarny) */
      .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6,
      .stApp p, .stApp label, .stApp li, .stApp dt, .stApp dd,
      .stApp [data-testid="stMarkdownContainer"],
      .stApp [data-testid="stMarkdownContainer"] *,
      .stApp [data-testid="stText"],
      .stApp [data-testid="stCaptionContainer"],
      .stApp .stMarkdown *,
      .stApp .stCaption,
      .stApp [data-baseweb="select"] *,
      .stApp [data-baseweb="input"] *,
      .stApp [data-baseweb="textarea"] *,
      .stApp [data-testid="stSelectbox"] *,
      .stApp [data-testid="stTextInput"] *,
      .stApp [data-testid="stTextArea"] *,
      .stApp [data-testid="stRadio"] *,
      .stApp [data-testid="stCheckbox"] * {
        color: var(--aph-ink) !important;
      }

      /* Wyjątki — elementy które MUSZĄ zostać mute/dim/accent */
      .stApp .aph-v2-breadcrumb,
      .stApp .aph-v2-breadcrumb *:not(.crumb-active),
      .stApp .aph-v2-meta-label,
      .stApp .aph-v2-badge-code,
      .stApp .aph-v2-back,
      .stApp .aph-mono.dim,
      .stApp .pf-label,
      .stApp .tile-label,
      .stApp .stat-pill .lbl,
      .stApp .abest-date,
      .stApp .abest-metric-label,
      .stApp [data-testid="stMetricLabel"] {
        color: var(--aph-mute) !important;
      }

      /* Active badge: zielony (good); stale: amber; overdue: red */
      .stApp .aph-v2-badge-active:not(.stale):not(.overdue) {
        color: var(--aph-good) !important;
      }
      .stApp .aph-v2-badge-active.stale {
        color: oklch(0.55 0.12 80) !important;
      }
      .stApp .aph-v2-badge-active.overdue {
        color: var(--aph-bad) !important;
      }
      .stApp .abest-title {
        color: var(--aph-accent) !important;
      }

      /* Crumb active — czarny (nie mute) */
      .stApp .aph-v2-breadcrumb .crumb-active {
        color: var(--aph-ink) !important;
      }

      /* Delta colors w starych tiles */
      .stApp .delta-up { color: var(--aph-good) !important; }
      .stApp .delta-down { color: var(--aph-bad) !important; }
      .stApp .delta-neutral { color: var(--aph-mute) !important; }

      /* Nazwisko: reguła .aph-v2-name (0,1,0) przegrywała z regułą emotion
         Streamlita na h1 (0,1,1) i nazwisko wychodziło 44 px zamiast
         zadeklarowanych. Prefiks .stApp podbija specyficzność. */
      .stApp h1.aph-v2-name {
        font-size: 24px !important;
        line-height: 1.1 !important;
        margin: 0 !important;
      }

      /* Hero white text — avatar initials i status pill text MUSZĄ zostać jasne */
      .stApp .aph-v2-avatar-initials {
        color: var(--aph-bone) !important;
      }
      .stApp .aph-v2-coach-avatar {
        color: var(--aph-bone) !important;
      }
      /* Mini avatar na empty state cards (inicjały zawodnika) — białe na czarnym */
      .stApp .aph-v2-athlete-mini-avatar,
      .stApp .aph-v2-athlete-mini-avatar * {
        color: var(--aph-bone) !important;
      }
      /* Primary button text (czarny pill) — bone */
      .stApp .aph-v2-actions [data-testid="stHorizontalBlock"]
        > [data-testid="column"]:first-child .stButton button,
      .stApp .aph-v2-actions [data-testid="stHorizontalBlock"]
        > [data-testid="column"]:first-child .stButton button * {
        color: var(--aph-bone) !important;
      }
      /* Wszystkie primary buttons (solid ink pill) → bone text/label.
         Wyższa specyficzność + ostatni blok = bije globalny ink force powyżej. */
      .stApp .stButton button[kind="primary"],
      .stApp .stButton button[kind="primary"] *,
      .stApp .stButton button[kind="primary"] [data-testid="stMarkdownContainer"] p {
        color: var(--aph-bone) !important;
      }
      /* Logo button (target przez st-key — stabilny; marker :has() nie łapał
         przez wrapper stMarkdown w tej wersji Streamlita). A-mark + wordmark. */
      .stApp .st-key-btn_logo_home button {
        border: none !important;
        background: transparent !important;
        box-shadow: none !important;
        padding: 6px 8px !important;
        justify-content: flex-start !important;
        min-height: 44px !important;
        border-radius: 10px !important;
      }
      .stApp .st-key-btn_logo_home button:hover {
        background: var(--aph-tint) !important;
      }
      .stApp .st-key-btn_logo_home button p {
        display: inline-flex !important;
        align-items: center !important;
        gap: 12px !important;
        font-family: var(--aph-display) !important;
        font-size: 12.5px !important;
        font-weight: 800 !important;
        letter-spacing: 0.06em !important;   /* 0.10em ucinało "HUB" w kolumnie */
        text-transform: uppercase !important;
        color: var(--aph-ink) !important;
        margin: 0 !important;
        white-space: nowrap !important;
      }
      .stApp .st-key-btn_logo_home button p::before {
        content: "";
        display: inline-block;
        width: 36px; height: 36px;
        flex-shrink: 0;
        background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='24' fill='%230F1722'/%3E%3Cpolygon points='50,12 86,90 71,90 50,44 29,90 14,90' fill='%23EEF3F8'/%3E%3Crect x='32' y='74' width='36' height='6' fill='%230F1722'/%3E%3Crect x='32' y='74' width='36' height='2.4' fill='%232F6BD8'/%3E%3C/svg%3E");
        background-size: contain;
        background-repeat: no-repeat;
      }

      /* Karta zawodnika klikalna w całości (tryb przeglądania): niewidzialny
         "open" button rozciągnięty na całą kartę. Marker .aph-card-open-mode
         jest tylko w trybie przeglądania → w trybie Manage brak overlaya,
         Edit/Delete klikalne normalnie. (st.container(border=True) renderuje się
         jako stVerticalBlock w tej wersji Streamlita.) */
      /* Przyciski na kafelku (tryb „Edycja”) */
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-v2-athlete-card-head)
        .stButton button {
        padding: 6px 10px !important;
        min-height: 0 !important;
        font-size: 12.5px !important;
      }
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-card-open-mode) {
        position: relative;
        cursor: pointer;
      }
      /* Kontener "open" buttona = absolutny overlay na całą kartę */
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-card-open-mode)
        > [data-testid="stElementContainer"]:has(.stButton) {
        position: absolute !important;
        inset: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
        z-index: 4 !important;
      }
      /* Pośredni div .stButton + sam button wypełniają overlay */
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-card-open-mode)
        > [data-testid="stElementContainer"]:has(.stButton) .stButton {
        height: 100% !important;
        width: 100% !important;
      }
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-card-open-mode)
        .stButton button {
        width: 100% !important;
        height: 100% !important;
        min-height: 0 !important;
        opacity: 0 !important;
        padding: 0 !important;
        margin: 0 !important;
        border: none !important;
        background: transparent !important;
        box-shadow: none !important;
        cursor: pointer !important;
      }

      /* ── Session picker — panel (dni + wiersze skoków) ────────────────── */
      .aph-sp-day {
        display: flex; align-items: center; gap: 8px;
        padding: 8px 12px; border-radius: 8px;
        border-left: 3px solid transparent;
      }
      .aph-sp-day.sel {
        background: var(--aph-card);
        border-left: 3px solid var(--aph-accent);
        box-shadow: var(--aph-shadow);
      }
      .aph-sp-day-main { flex: 1; min-width: 0; }
      .aph-sp-day-date { font-family: var(--aph-display); font-size: 14px;
        color: var(--aph-ink); letter-spacing: -0.01em; }
      .aph-sp-day-sub { font-family: var(--aph-text); font-size: 12px;
        color: var(--aph-mute); margin-top: 1px; }

      /* Klikalne wiersze pickera: markdown + niewidzialny button-overlay */
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-sp-rowmark) {
        position: relative;
      }
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-sp-rowmark)
        > [data-testid="stElementContainer"]:has(.stButton) {
        position: absolute !important; inset: 0 !important;
        margin: 0 !important; padding: 0 !important; z-index: 4 !important;
      }
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-sp-rowmark)
        > [data-testid="stElementContainer"]:has(.stButton) .stButton {
        height: 100% !important; width: 100% !important;
      }
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-sp-rowmark)
        .stButton button {
        width: 100% !important; height: 100% !important; min-height: 0 !important;
        opacity: 0 !important; padding: 0 !important; margin: 0 !important;
        border: none !important; background: transparent !important;
        box-shadow: none !important; cursor: pointer !important;
      }
      /* Ciasne odstępy między wierszami w kolumnach pickera */
      [data-testid="stVerticalBlock"]:has(.aph-sp-rowmark) { gap: 4px !important; }

      /* Otwarty picker → popover: JEDNA reguła, niżej w pliku (blok
         "SESSION PICKER jako POPOVER", scope przez pill-marker). Wcześniej
         były DWIE konkurujące (:has(.aph-sp-head) 600px vs min-width:720px)
         — 720 wygrywało z max-width:88vw i popover wystawał poza viewport. */

      /* Back link "← Athletes" — ghost (bez ramki/tła), jak w mockupie */
      .stApp .st-key-btn_back_to_grid button {
        background: transparent !important;
        border: none !important;
        box-shadow: none !important;
        color: var(--aph-dim) !important;
        padding: 4px 2px !important;
        font-weight: 600 !important;
      }
      .stApp .st-key-btn_back_to_grid button:hover {
        color: var(--aph-ink) !important;
        background: transparent !important;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# Faza 3: tabs (Overview / CMJ / HOP) — mono uppercase z czerwonym underline
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
      /* Tabs container — odstęp i border-bottom */
      .stTabs [data-baseweb="tab-list"] {
        gap: 2rem !important;
        border-bottom: 1px solid var(--aph-line) !important;
        padding: 0 4px;
        background: transparent !important;
      }
      /* Każdy tab button */
      .stTabs [data-baseweb="tab"] {
        background: transparent !important;
        border: none !important;
        border-radius: 0 !important;
        padding: 14px 4px 16px !important;
        color: var(--aph-dim) !important;
        font-family: var(--aph-display) !important;
        font-weight: 700 !important;
      }
      .stTabs [data-baseweb="tab"] p {
        font-family: var(--aph-text) !important;
        font-weight: 600 !important;
        font-size: 15px !important;
        letter-spacing: -0.01em !important;
        text-transform: none !important;
        margin: 0 !important;
      }
      .stTabs [aria-selected="true"] p {
        font-weight: 700 !important;
      }
      .stTabs [data-baseweb="tab"]:hover,
      .stTabs [data-baseweb="tab"]:hover p {
        color: var(--aph-ink) !important;
      }
      /* Aktywna tab */
      .stTabs [aria-selected="true"],
      .stTabs [aria-selected="true"] p {
        color: var(--aph-ink) !important;
      }
      /* Underline pod aktywną — niebieski accent 3px (Slate) */
      .stTabs [data-baseweb="tab-highlight"] {
        background: var(--aph-accent) !important;
        height: 3px !important;
        border-radius: 2px !important;
      }
      /* Border-bottom paskiem tab-list zostaje, highlight nad nim */
      .stTabs [data-baseweb="tab-border"] {
        background: transparent !important;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# Faza 4: session pill (expander) + stats row + note pill
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
      /* ── Stats row → mockup-style: label MIXED CASE nad bigger Archivo Black value.
         Bez tła (transparent), gęsty layout z gap. */
      .stApp .stat-pills {
        display: flex !important;
        gap: 24px !important;
        background: transparent !important;
        padding: 4px 0 !important;
        border: none !important;
        margin: 0 0 10px !important;
        align-items: flex-start !important;
        flex-wrap: wrap !important;
        justify-content: flex-start !important;
      }
      .stApp .stat-pill {
        background: transparent !important;
        border: none !important;
        padding: 0 !important;
        flex-direction: column !important;
        align-items: flex-start !important;
        gap: 3px !important;
        line-height: 1 !important;
        min-width: 0 !important;
      }
      .stApp .stat-pill:hover {
        border: none !important;
      }
      .stApp .stat-pill .lbl {
        font-family: var(--aph-text) !important;
        font-size: 11px !important;
        font-weight: 500 !important;
        letter-spacing: 0 !important;
        color: var(--aph-mute) !important;
        text-transform: none !important;
        line-height: 1.2 !important;
      }
      .stApp .stat-pill .num {
        font-family: var(--aph-display) !important;
        font-size: 20px !important;
        font-weight: 700 !important;
        letter-spacing: -0.02em !important;
        color: var(--aph-ink) !important;
        line-height: 1 !important;
      }

      /* ── Session picker pill → mockup-style oval (mockup-aligned) ────── */
      /* Marker `.aph-v2-session-pill-marker` jest tuż przed expanderem session
         pickera. Cross-stElementContainer :has() jest niezawodne w nowszych
         wersjach Streamlit — używamy bardziej brute-force approach: każdy
         expander summary ma `width: fit-content` (dopasowuje się do treści,
         nie rozciąga na pełną szerokość). Session pill ma długi label
         "18 May 2026 · 7 jumps · 12:40" → ~360px. Performance/Strategy ma
         krótkie ("PERFORMANCE") → ~180px. Każdy auto-fit. */
      .stApp [data-testid="stExpander"] summary {
        width: fit-content !important;
        max-width: 100% !important;
      }
      /* Marker invisible */
      .aph-v2-session-pill-marker {
        display: none;
      }
      /* Pozostałe expander summary (Performance/Strategy/Asymmetry/Comparison
         Table) — full width, ale w stylu APH (białe BG, ink text) */
      .stApp [data-testid="stExpander"] summary {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: 12px !important;
        padding: 12px 16px !important;
      }
      .stApp [data-testid="stExpander"] summary p {
        font-family: var(--aph-text) !important;
        font-size: 14px !important;
        font-weight: 600 !important;
        letter-spacing: -0.005em !important;
        text-transform: none !important;
        color: var(--aph-ink) !important;
      }
      .stApp [data-testid="stExpander"] summary:hover {
        border-color: var(--aph-ink) !important;
        background: var(--aph-card) !important;
      }
      /* Expander content (selectboxes) */
      .stApp [data-testid="stExpander"] [data-testid="stExpanderDetails"] {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-top: none !important;
        border-radius: 0 0 var(--aph-r-md) var(--aph-r-md) !important;
        padding: 14px 16px !important;
      }

      /* ── SESSION PICKER — kontrolowany popover (sp_wrap/sp_toggle/sp_panel).
         st.expander nie dawał się zamknąć programowo → po wyborze skoku panel
         wisiał nad kartami Key metrics ("rozjeżdżanie" — Filip). Teraz stan
         open/close w session_state; wybór skoku/Apply zamyka panel. */
      .stApp [class*="st-key-sp_wrap_"] {
        position: relative !important;
      }
      /* Toggle-pill — wygląd dawnego summary (karta + chevron w labelu) */
      .stApp [class*="st-key-sp_toggle_"] button {
        width: 100% !important;
        justify-content: flex-start !important;
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: 12px !important;
        padding: 11px 14px !important;
        box-shadow: var(--aph-shadow) !important;
        font-family: var(--aph-text) !important;
        font-weight: 600 !important;
        font-size: 13.5px !important;
        color: var(--aph-ink) !important;
      }
      /* Taby-przyciski (własne, zamiast st.tabs) — ghost z podkreśleniem */
      .stApp [class*="st-key-tabbtn_"] button {
        background: transparent !important;
        border: none !important;
        box-shadow: inset 0 -3px 0 transparent !important;
        border-radius: 0 !important;
        padding: 10px 2px 12px !important;
        min-height: 0 !important;
        width: 100% !important;
        font-family: var(--aph-text) !important;
        font-size: 14px !important;
        font-weight: 600 !important;
        color: var(--aph-dim) !important;
        white-space: nowrap !important;
      }
      .stApp [class*="st-key-tabbtn_"] button:hover {
        color: var(--aph-ink) !important;
        background: transparent !important;
      }
      /* Tabbar: kontener key JEST vertical-blockiem — przestawiamy na RZĄD */
      .stApp .st-key-aph_tabbar {
        flex-direction: row !important;
        gap: 1.6rem !important;
        align-items: flex-end !important;
        border-bottom: 1px solid var(--aph-line);
        flex-wrap: nowrap !important;
        overflow-x: auto;
      }
      .stApp .st-key-aph_tabbar [data-testid="stElementContainer"] {
        width: auto !important;
        /* bez ściskania: na telefonie zakładki nachodziły na siebie,
           teraz pasek przewija się w bok (2026-10-25) */
        flex: 0 0 auto !important;
      }
      .stApp [class*="st-key-tabbtn_"] button {
        width: auto !important;
      }
      /* Kafelki trybu Key metrics (Selected jump | Mean of top N) */
      .stApp [class*="st-key-km_tile_"] button {
        width: 100% !important;
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: 10px !important;
        padding: 8px 10px !important;
        box-shadow: none !important;
        font-family: var(--aph-text) !important;
        font-size: 12px !important;
        font-weight: 600 !important;
        color: var(--aph-mute) !important;
        min-height: 0 !important;
        white-space: nowrap !important;
      }
      .stApp [class*="st-key-km_tile_"] button:hover {
        border-color: var(--aph-accent) !important;
        color: var(--aph-ink) !important;
        background: var(--aph-card) !important;
      }
      /* Wiersze skoków/triali — natywne przyciski, lewe wyrównanie, mono */
      .stApp [class*="st-key-sp_jump_"] button,
      .stApp [class*="st-key-sp_trial_"] button {
        width: 100% !important;
        justify-content: flex-start !important;
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: 10px !important;
        padding: 9px 12px !important;
        box-shadow: none !important;
        font-family: var(--aph-mono) !important;
        font-size: 12.5px !important;
        color: var(--aph-ink) !important;
        min-height: 0 !important;
      }
      .stApp [class*="st-key-sp_jump_"] button:hover,
      .stApp [class*="st-key-sp_trial_"] button:hover {
        border-color: var(--aph-accent) !important;
        background: var(--aph-card) !important;
      }
      /* Best skoku dnia — po prawej w wierszu dnia */
      .aph-sp-day-best {
        font-family: var(--aph-mono);
        font-size: 13px;
        font-weight: 700;
        color: var(--aph-ink);
        white-space: nowrap;
        margin-left: auto;
        padding-left: 10px;
      }
      .aph-sp-day-best .u {
        font-size: 10px;
        font-weight: 400;
        color: var(--aph-mute);
      }
      .stApp [class*="st-key-sp_toggle_"] button:hover {
        border-color: var(--aph-line-h) !important;
        background: var(--aph-card) !important;
      }
      /* Single metric explorer jako karta — kontrolki + wykres w jednej ramie */
      .stApp [class*="st-key-explorer_"] {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: 14px !important;
        box-shadow: var(--aph-shadow) !important;
        padding: 14px 16px 6px !important;
        margin-top: 6px;
      }
      /* Panel pickera = karta FULL-WIDTH w flow (push-down) — spycha treść
         w dół zamiast ją zakrywać (Filip: overlay "najeżdżał" na karty). */
      .stApp [class*="st-key-sp_panelslot_"]:has(.aph-sp-day) {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: 14px !important;
        box-shadow: var(--aph-shadow) !important;
        padding: 14px 16px !important;
        margin: 8px 0 14px !important;
      }

      /* ── "Test session" label nad session pill (mockup style) ────────── */
      .aph-v2-session-label {
        font-family: var(--aph-text);
        font-size: 13px;
        color: var(--aph-mute);
        font-weight: 500;
        margin: 0 0 6px;
        letter-spacing: 0;
      }

      /* ── Note pill (z _render_test_day_notes) ────────────────────────── */
      /* Wrapper diva który ma "📝 Notatka:" / "Brak notatki" */
      .stApp [data-testid="stHorizontalBlock"]:has(button[aria-label*="Notatka"]) {
        margin: 0 0 14px !important;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# Faza 5: KPI cards (Key Metrics section)
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
      /* Section heading "Key metrics" — large Archivo Black mixed case + subtitle caption */
      .aph-v2-kpi-section-head {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        margin: 18px 0 14px;
        flex-wrap: wrap;
        gap: 12px;
      }
      .aph-v2-kpi-section-title {
        font-family: var(--aph-display);
        font-size: 30px;
        letter-spacing: -0.025em;
        line-height: 1;
        color: var(--aph-ink);
      }
      .aph-v2-kpi-section-caption {
        font-family: var(--aph-text);
        font-size: 13px;
        color: var(--aph-mute);
        font-weight: 500;
      }

      /* KPI card — wspólne. Stała wysokość żeby wszystkie kafle w wierszu
         były równe (Streamlit columns nie wyrównuje automatycznie). */
      .aph-v2-kpi-card {
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-card);
        padding: 12px 14px;
        display: flex;
        flex-direction: column;
        gap: 6px;
        position: relative;
        overflow: hidden;
        /* 200→132 px: przy sześciu kafelkach w rzędzie to była ściana
           pustego miejsca między wartością a stopką (Filip 2026-09-04) */
        min-height: 132px;
        height: 100%;
        box-sizing: border-box;
        box-shadow: 0 1px 2px rgba(14,14,16,0.03),
                    0 6px 16px -10px rgba(14,14,16,0.08);
        transition: box-shadow .18s ease, border-color .18s ease,
                    transform .18s ease;
      }
      .aph-v2-kpi-card:hover {
        box-shadow: 0 2px 4px rgba(14,14,16,0.04),
                    0 14px 28px -12px rgba(14,14,16,0.16);
        border-color: rgba(14,14,16,0.16);
        transform: translateY(-2px);
      }
      /* Każda kolumna w wierszu KPI ma stretch — żeby karty wewnątrz wyrównały
         się wysokością do najwyższej */
      .stApp [data-testid="stHorizontalBlock"]:has(.aph-v2-kpi-card)
        [data-testid="column"] {
        display: flex !important;
        flex-direction: column !important;
      }
      .stApp [data-testid="stHorizontalBlock"]:has(.aph-v2-kpi-card)
        [data-testid="column"] > div {
        flex: 1 !important;
        display: flex !important;
      }
      .stApp [data-testid="stHorizontalBlock"]:has(.aph-v2-kpi-card)
        [data-testid="column"] > div > div {
        flex: 1 !important;
        width: 100%;
      }
      /* Primary KPI card (Jump Height): solid czarne tło + cream text,
         większa wartość, sparkline w cream. Mockup-style. */
      /* Primary card — JASNE tło jak reszta kafelków (Filip: czarny tekst na
         czarnym tle był nieczytelny). Wyróżnienie przez mocniejszą ramkę (ink)
         + większy value + cień, nie przez ciemne tło. */
      /* Primary KPI card — BIAŁA jak pozostałe (Filip: czarne tło nieczytelne).
         Wyróżnienie tylko nieco większą wartością, nie ciemnym tłem. */
      .aph-v2-kpi-card.primary {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        box-shadow: var(--aph-shadow) !important;
      }
      .aph-v2-kpi-card.primary .aph-v2-kpi-label {
        color: var(--aph-dim) !important;
      }
      .aph-v2-kpi-card.primary .aph-v2-kpi-value {
        color: var(--aph-ink) !important;
      }
      .aph-v2-kpi-card.primary .aph-v2-kpi-unit {
        color: var(--aph-mute) !important;
      }
      .aph-v2-kpi-card.primary .aph-v2-kpi-footer {
        border-top: 1px solid var(--aph-line) !important;
      }
      .aph-v2-kpi-card.primary .aph-v2-kpi-vs-label {
        color: var(--aph-mute) !important;
      }

      /* Header row — rezerwuje 2 linie wysokości żeby kafelki były równe
         niezależnie od długości label'a. Bez tego "Ecc. Peak Velocity"
         wraps i robi kafelek wyższym od reszty. */
      .aph-v2-kpi-header {
        display: flex;
        justify-content: space-between;
        align-items: flex-start;
        min-height: 2.6em;
      }
      .aph-v2-kpi-label {
        font-family: var(--aph-text);
        font-size: 12px;
        line-height: 1.25;
        color: var(--aph-dim);
        letter-spacing: 0;
        text-transform: none;
        font-weight: 600;
        white-space: normal;
        overflow-wrap: anywhere;
      }
      .aph-v2-kpi-card .aph-v2-kpi-label {
        color: var(--aph-dim);
      }
      /* Niebieska kropka akcentu przed każdą etykietą KPI (Slate) */
      .aph-v2-kpi-label::before {
        content: "";
        display: inline-block;
        width: 6px;
        height: 6px;
        border-radius: 50%;
        background: var(--aph-accent);
        margin-right: 7px;
        vertical-align: middle;
        position: relative;
        top: -1px;
      }
      .aph-v2-kpi-index {
        font-family: var(--aph-mono);
        font-size: 10px;
        color: var(--aph-mute);
        letter-spacing: 0.1em;
      }
      .aph-v2-kpi-primary-badge {
        font-family: var(--aph-mono);
        font-size: 9px;
        letter-spacing: 0.22em;
        text-transform: uppercase;
        padding: 3px 7px;
        border-radius: 4px;
        color: var(--aph-accent);
        background: color-mix(in oklab, var(--aph-accent) 22%, transparent);
        font-weight: 600;
      }

      /* Value row */
      .aph-v2-kpi-value-row {
        display: flex;
        align-items: baseline;
        gap: 6px;
        flex-wrap: nowrap;
        min-width: 0;
      }
      .aph-v2-kpi-value {
        font-family: var(--aph-display);
        font-size: 32px;
        letter-spacing: -0.03em;
        line-height: 1;
        color: var(--aph-ink);
        min-width: 0;
        white-space: nowrap;
        overflow: visible;
      }
      .aph-v2-kpi-card.primary .aph-v2-kpi-value {
        font-size: 38px;
      }
      .aph-v2-kpi-unit {
        font-family: var(--aph-mono);
        font-size: 13px;
        color: var(--aph-mute);
        letter-spacing: 0;
        flex-shrink: 0;
        white-space: nowrap;
        padding-right: 4px;
      }

      /* Sparkline container */
      .aph-v2-kpi-spark {
        margin: 2px 0 4px;
      }

      /* Sparkline hover tooltip — natychmiastowy (CSS hover), bez 700ms delay
         native browser tooltip. Każdy <g.aph-spark-hover-group> ma 4 elementy:
         hot-zone (transparent r=10), highlight kropka, value text, date text. */
      .aph-spark-hover-group .aph-spark-hot {
        cursor: crosshair;
      }
      .aph-spark-hover-group .aph-spark-hl,
      .aph-spark-hover-group .aph-spark-val,
      .aph-spark-hover-group .aph-spark-date {
        pointer-events: none;
        transition: opacity 80ms ease-out;
      }
      .aph-spark-hover-group:hover .aph-spark-hl {
        opacity: 1 !important;
      }
      .aph-spark-hover-group:hover .aph-spark-val {
        opacity: 1 !important;
      }
      .aph-spark-hover-group:hover .aph-spark-date {
        opacity: 0.7 !important;
      }
      .aph-spark-val {
        font-family: var(--aph-mono);
        font-size: 11px;
        font-weight: 600;
        fill: var(--aph-ink);
        paint-order: stroke;
        stroke: var(--aph-card);
        stroke-width: 3px;
        stroke-linejoin: round;
      }
      .aph-spark-date {
        font-family: var(--aph-mono);
        font-size: 8px;
        letter-spacing: 0.1em;
        fill: var(--aph-mute);
        paint-order: stroke;
        stroke: var(--aph-card);
        stroke-width: 2px;
        stroke-linejoin: round;
      }

      /* Footer row */
      .aph-v2-kpi-footer {
        display: flex;
        justify-content: space-between;
        align-items: center;
        border-top: 1px solid var(--aph-line-2);
        padding-top: 10px;
        margin-top: auto;
        gap: 8px;
      }
      .aph-v2-kpi-pb {
        font-family: var(--aph-mono);
        font-size: 10px;
        color: var(--aph-mute);
        letter-spacing: 0.06em;
        white-space: nowrap;
      }
      .aph-v2-kpi-vs-label {
        font-family: var(--aph-text);
        font-size: 11px;
        color: var(--aph-mute);
        font-weight: 500;
        margin-left: auto;
      }

      /* Delta pill */
      .aph-v2-delta-pill {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        font-family: var(--aph-mono);
        font-size: 11px;
        font-weight: 600;
        padding: 3px 8px;
        border-radius: var(--aph-r-pill);
        letter-spacing: 0.04em;
      }
      .aph-v2-delta-pill.up {
        color: var(--aph-good);
        background: color-mix(in oklab, var(--aph-good) 14%, transparent);
        border: 1px solid color-mix(in oklab, var(--aph-good) 30%, transparent);
      }
      .aph-v2-delta-pill.down {
        color: var(--aph-bad);
        background: color-mix(in oklab, var(--aph-bad) 14%, transparent);
        border: 1px solid color-mix(in oklab, var(--aph-bad) 30%, transparent);
      }
      .aph-v2-delta-pill.neutral {
        color: var(--aph-mute);
        background: transparent;
        border: 1px solid var(--aph-line);
      }
      /* More metrics heading nad expanders */
      .aph-v2-more-metrics-head {
        font-family: var(--aph-display);
        font-size: 18px;
        letter-spacing: -0.01em;
        text-transform: uppercase;
        color: var(--aph-ink);
        margin: 18px 0 10px;
      }
      .aph-v2-more-metrics-sub {
        font-family: var(--aph-mono);
        font-size: 11px;
        letter-spacing: 0.14em;
        color: var(--aph-mute);
        margin-left: 6px;
        text-transform: uppercase;
      }

      /* Overview chart header (nad timeline plotly) */
      .aph-v2-overview-head {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        gap: 12px;
        margin: 14px 0 8px;
        flex-wrap: wrap;
      }
      .aph-v2-overview-title {
        font-family: var(--aph-display);
        font-size: 16px;
        letter-spacing: -0.01em;
        text-transform: uppercase;
        color: var(--aph-ink);
      }
      .aph-v2-overview-subtitle {
        font-family: var(--aph-mono);
        font-size: 11px;
        letter-spacing: 0.14em;
        color: var(--aph-mute);
        margin-left: 6px;
        text-transform: uppercase;
      }
      .aph-v2-overview-actions {
        display: inline-flex;
        gap: 8px;
      }
      .aph-v2-pill-ghost {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 6px 12px;
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-pill);
        font-family: var(--aph-text);
        font-size: 12px;
        font-weight: 600;
        color: var(--aph-ink);
        cursor: default;
      }
      .aph-v2-pill-ghost:hover {
        border-color: var(--aph-ink);
      }

      /* Primary card delta pills — karta jest ciemna (navy), więc neutral pill
         w odcieniach bone żeby był czytelny. up/down (green/red) czytelne na navy. */
      .aph-v2-kpi-card.primary .aph-v2-delta-pill.neutral {
        color: var(--aph-mute);
        border-color: var(--aph-line);
      }

      /* Top bar search — selectbox stylized as oval pill search (mockup).
         Wide enough żeby cała placeholder się mieścił i nie był ucinany. */
      .stApp [data-baseweb="select"]:has(input[aria-label="Search"]),
      .stApp [data-baseweb="select"]:has(input[aria-label="Search"]) > div {
        min-height: 48px !important;
      }
      .stApp [data-baseweb="select"]:has(input[aria-label="Search"]) > div {
        background: var(--aph-card) !important;
        border-radius: 999px !important;
        border: 1px solid var(--aph-line) !important;
        padding: 6px 22px !important;
      }
      .stApp [data-baseweb="select"]:has(input[aria-label="Search"]) [data-baseweb="tag"],
      .stApp [data-baseweb="select"]:has(input[aria-label="Search"]) [data-baseweb="select"] > div > div {
        white-space: nowrap !important;
        overflow: visible !important;
        text-overflow: clip !important;
      }
      /* Fallback selector dla starszych Streamlit wersji */
      .stApp .stSelectbox [data-baseweb="select"] > div {
        min-height: 44px !important;
      }
      /* Coach profile pill (top right) */
      .aph-v2-coach-pill {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 4px 14px 4px 4px;
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        border-radius: 999px;
        font-family: var(--aph-text);
        font-size: 13px;
        font-weight: 600;
        color: var(--aph-ink);
        cursor: pointer;
      }
      .aph-v2-coach-avatar {
        width: 32px;
        height: 32px;
        border-radius: 50%;
        background: var(--aph-accent);
        color: var(--aph-bone);
        display: grid;
        place-items: center;
        font-family: var(--aph-display);
        font-size: 11px;
        flex-shrink: 0;
      }
      .stApp .aph-v2-coach-avatar,
      .stApp .aph-v2-coach-avatar * {
        color: var(--aph-bone) !important;
      }
      .aph-v2-coach-name {
        white-space: nowrap;
      }
      .aph-v2-coach-chevron {
        color: var(--aph-mute);
        font-size: 10px;
        margin-left: 2px;
      }
      /* Refresh icon button mały (40x40) — top bar */
      .stApp .stColumn:has(button[aria-label*="Refresh"]) .stButton button,
      .stApp button[data-testid="baseButton-secondary"][aria-label*="Refresh"] {
        padding: 8px !important;
        min-height: 40px !important;
        border-radius: 12px !important;
      }

      /* Last API sync card — mały kafelek obok przycisku refresh */
      .aph-v2-sync-card {
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-md);
        padding: 10px 14px;
        display: flex;
        flex-direction: column;
        gap: 3px;
        min-width: 0;
      }
      .aph-v2-sync-card.empty {
        opacity: 0.7;
      }
      .aph-v2-sync-label {
        font-family: var(--aph-mono);
        font-size: 9px;
        letter-spacing: 0.22em;
        text-transform: uppercase;
        color: var(--aph-mute);
        line-height: 1;
      }
      .aph-v2-sync-stamp {
        font-family: var(--aph-mono);
        font-size: 12px;
        font-weight: 600;
        color: var(--aph-ink);
        letter-spacing: 0.06em;
        line-height: 1.2;
      }
      .aph-v2-sync-rel {
        font-family: var(--aph-text);
        font-size: 11px;
        color: var(--aph-dim);
        font-weight: 500;
        line-height: 1;
      }

      /* Phase summary cards (Eccentric / Concentric / Landing) — APH v2 */
      .aph-v2-phase-card {
        background: var(--aph-card);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-card);
        padding: 16px 18px;
        display: flex;
        flex-direction: column;
        gap: 12px;
        box-shadow: 0 1px 0 rgba(14, 14, 16, 0.02),
                    0 6px 18px -10px rgba(14, 14, 16, 0.10);
      }
      .aph-v2-phase-header {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: 10px;
      }
      .aph-v2-phase-name {
        font-family: var(--aph-display);
        font-size: 18px;
        letter-spacing: -0.015em;
        color: var(--aph-ink);
      }
      .aph-v2-phase-total {
        font-family: var(--aph-mono);
        font-size: 10px;
        letter-spacing: 0.18em;
        text-transform: uppercase;
        color: var(--aph-mute);
      }
      .aph-v2-phase-chips {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
      }
      .aph-v2-phase-chip {
        font-family: var(--aph-mono);
        font-size: 11px;
        font-weight: 600;
        letter-spacing: 0.04em;
        padding: 4px 10px;
        border-radius: var(--aph-r-pill);
        line-height: 1.2;
        text-transform: lowercase;
      }
      .aph-v2-phase-chip.green {
        background: color-mix(in oklab, var(--aph-good) 18%, transparent);
        color: oklch(0.40 0.16 152);
        border: 1px solid color-mix(in oklab, var(--aph-good) 38%, transparent);
      }
      .aph-v2-phase-chip.amber {
        background: color-mix(in oklab, oklch(0.78 0.16 80) 18%, transparent);
        color: oklch(0.45 0.14 75);
        border: 1px solid color-mix(in oklab, oklch(0.78 0.16 80) 38%, transparent);
      }
      .aph-v2-phase-chip.red {
        background: color-mix(in oklab, var(--aph-bad) 14%, transparent);
        color: oklch(0.48 0.18 28);
        border: 1px solid color-mix(in oklab, var(--aph-bad) 34%, transparent);
      }
      .aph-v2-phase-chip.muted {
        background: transparent;
        color: var(--aph-mute);
        border: 1px solid var(--aph-line);
      }
      /* Override fazy 1 global ink color — phase chips zachowują kolor wg statusu */
      .stApp .aph-v2-phase-chip.green { color: oklch(0.40 0.16 152) !important; }
      .stApp .aph-v2-phase-chip.amber { color: oklch(0.45 0.14 75) !important; }
      .stApp .aph-v2-phase-chip.red { color: oklch(0.48 0.18 28) !important; }
      .stApp .aph-v2-phase-chip.muted { color: var(--aph-mute) !important; }

      /* Cienka linia separator — jak border-bottom tabs (1px line var, nie
         pełna szerokość okna). Używany w empty state pod top bar. */
      .aph-v2-thin-divider {
        border: none !important;
        border-top: 1px solid var(--aph-line) !important;
        margin: 14px 0 18px 0 !important;
        padding: 0 !important;
        background: none !important;
        height: 0 !important;
      }
      /* Default Streamlit HR + wszystkie inne hr — zerujemy "rounded" look */
      .stApp hr {
        border: none !important;
        border-top: 1px solid var(--aph-line) !important;
        background: none !important;
        height: 0 !important;
        margin: 14px 0 !important;
      }
      /* Add athlete button right-aligned (bez pustych column spacers) */
      .aph-v2-add-athlete-row {
        display: flex;
        justify-content: flex-end;
        margin: 6px 0 8px;
      }
      .aph-v2-add-athlete-row + div .stButton button,
      .aph-v2-add-athlete-row ~ div .stButton button[key="empty_add_athlete"] {
        max-width: 220px;
      }
      /* Top bar divider — taka sama cienka kreska jak pod tabs (CMJ/HOP),
         między top bar (logo + search + coach) a hero/content. */
      .aph-v2-topbar-divider {
        border: none !important;
        border-top: 1px solid var(--aph-line) !important;
        margin: 10px 0 12px 0 !important;
        padding: 0 !important;
        background: none !important;
        height: 0 !important;
      }
      /* Logo bar margin-bottom redukcja — divider daje wystarczający separator */
      .aph-logo-bar {
        margin-bottom: 0 !important;
      }

      /* Logo button — wygląda jak logo, klikalny → reset do home.
         Marker `.aph-logo-btn-marker` (invisible div) jest TUŻ przed buttonem
         logo. Scope CSS przez :has() na rodzeństwo aby nie psuć innych buttonów. */
      .aph-logo-btn-marker { display: none; }
      [data-testid="stElementContainer"]:has(> .aph-logo-btn-marker)
        + [data-testid="stElementContainer"] [data-testid="stButton"] button {
        border: none !important;
        background: transparent !important;
        padding: 8px 12px !important;
        text-align: left !important;
        justify-content: flex-start !important;
        font-family: var(--aph-display) !important;
        font-size: 17px !important;
        font-weight: 800 !important;
        letter-spacing: -0.02em !important;
        color: var(--aph-ink) !important;
        border-radius: 10px !important;
        box-shadow: none !important;
        white-space: nowrap !important;
        min-height: 40px !important;
        height: auto !important;
        line-height: 1.1 !important;
      }
      [data-testid="stElementContainer"]:has(> .aph-logo-btn-marker)
        + [data-testid="stElementContainer"] [data-testid="stButton"] button:hover {
        background: rgba(14, 14, 16, 0.05) !important;
        color: var(--aph-ink) !important;
      }
      [data-testid="stElementContainer"]:has(> .aph-logo-btn-marker)
        + [data-testid="stElementContainer"] [data-testid="stButton"] button p {
        font-family: var(--aph-display) !important;
        font-size: 17px !important;
        font-weight: 800 !important;
        color: var(--aph-ink) !important;
        margin: 0 !important;
      }

      /* ── Roster title bar (Athletes + count + subtitle) ─────────────── */
      .aph-roster-title {
        font-family: var(--aph-display);
        font-size: 30px;
        color: var(--aph-ink);
        letter-spacing: -0.02em;
        line-height: 1;
      }
      .aph-roster-count {
        font-family: var(--aph-mono);
        font-size: 15px;
        color: var(--aph-mute);
        margin-left: 8px;
      }
      .aph-roster-sub {
        font-family: var(--aph-text);
        font-size: 13px;
        color: var(--aph-dim);
        margin-top: 4px;
      }

      /* Kafelki zawodników w jednym rzędzie mają mieć równą wysokość —
         bez tego karta bez sportu jest o 28 px niższa i rząd się rozjeżdża
         (Filip 2026-09-03). Streamlit opakowuje kartę w kilka divów, więc
         flex musi przejść przez cały łańcuch, inaczej height:100% nie ma
         się do czego odnieść. Przyciski dosunięte do dołu karty. */
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        > [data-testid="stColumn"],
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        > [data-testid="stColumn"] > div,
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        [data-testid="stVerticalBlockBorderWrapper"],
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        [data-testid="stVerticalBlockBorderWrapper"] > div {
        display: flex !important;
        flex-direction: column !important;
      }
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        > [data-testid="stColumn"] > div,
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        [data-testid="stVerticalBlockBorderWrapper"],
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        [data-testid="stVerticalBlockBorderWrapper"] > div,
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        [data-testid="stLayoutWrapper"]:has(.aph-v2-athlete-card-head),
      [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)
        [data-testid="stVerticalBlock"]:has(.aph-v2-athlete-card-head) {
        flex: 1 1 auto !important;
      }
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-v2-athlete-card-head)
        > [data-testid="stElementContainer"]:has(.stButton),
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-v2-athlete-card-head)
        > [data-testid="stHorizontalBlock"] {
        margin-top: auto !important;
      }

      /* Edit / Delete w trybie Manage — drobne akcje porządkowe, nie mają
         ważyć tyle co „Testy" (Filip 2026-09-03) */
      .stApp [class*="st-key-edit_"] button,
      .stApp [class*="st-key-del_"] button,
      .stApp [class*="st-key-del_yes_"] button {
        min-height: 28px !important;
        height: 28px !important;
        padding: 0 10px !important;
        font-size: 11.5px !important;
        font-weight: 600 !important;
        border-radius: 8px !important;
      }

      /* ── Empty state — karty atletów w stylu APH v2 ─────────────────── */
      .aph-v2-athlete-card-head {
        display: flex;
        align-items: center;
        gap: 14px;
        margin-bottom: 8px;
      }
      .aph-v2-athlete-chevron {
        margin-left: auto;
        color: var(--aph-mute);
        font-size: 22px;
        line-height: 1;
      }
      .aph-v2-athlete-mini-avatar {
        width: 52px;
        height: 52px;
        border-radius: 12px;
        background: var(--aph-ink);
        color: var(--aph-bone);
        display: grid;
        place-items: center;
        font-family: var(--aph-display);
        font-size: 18px;
        letter-spacing: -0.02em;
        flex-shrink: 0;
        box-shadow: 0 0 0 3px color-mix(in oklab, var(--aph-accent) 22%, transparent);
      }
      .aph-v2-athlete-name {
        font-family: var(--aph-display);
        font-size: 17px;
        color: var(--aph-ink);
        letter-spacing: -0.02em;
        line-height: 1.1;
        min-width: 0;
        white-space: pre-line;
      }
      /* wąskie okno (1024 z panelem Streamlit): 4 kafle po ~160 px, a obok
         inicjałów zostawało 64 px na nazwisko, łamane w środku słowa
         (audyt 2026-09-28) — nazwisko pod inicjałami */
      @media (max-width: 1150px) {
        .aph-v2-athlete-card-head { flex-direction: column; align-items: flex-start; gap: 8px; }
        .aph-v2-athlete-name { font-size: 15px; }
      }
      .aph-v2-athlete-meta {
        display: flex;
        flex-direction: column;
        gap: 1px;
        margin-bottom: 8px;
      }
      .aph-v2-athlete-meta .aph-v2-meta-label {
        font-family: var(--aph-mono);
        font-size: 9px;
        letter-spacing: 0.22em;
        text-transform: uppercase;
        color: var(--aph-mute);
      }
      .aph-v2-athlete-meta .aph-v2-meta-value {
        font-family: var(--aph-text);
        font-weight: 600;
        font-size: 13px;
        color: var(--aph-ink);
      }
      .aph-v2-athlete-sport {
        display: flex;
        align-items: center;
        gap: 7px;
        font-family: var(--aph-text);
        font-size: 13px;
        color: var(--aph-dim);
        margin-bottom: 8px;
      }
      .aph-v2-sport-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: var(--aph-accent);
        flex-shrink: 0;
      }
      .aph-v2-athlete-tests {
        display: inline-flex;
        align-items: baseline;
        gap: 6px;
        padding: 6px 12px;
        background: color-mix(in oklab, var(--aph-ink) 6%, transparent);
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-pill);
        margin-bottom: 12px;
      }
      .aph-v2-athlete-tests .num {
        font-family: var(--aph-display);
        font-size: 14px;
        color: var(--aph-ink);
        letter-spacing: -0.02em;
      }
      .aph-v2-athlete-tests .lbl {
        font-family: var(--aph-mono);
        font-size: 9px;
        color: var(--aph-mute);
        letter-spacing: 0.22em;
        text-transform: uppercase;
      }
      .aph-v2-athlete-tag.pending {
        display: inline-block;
        font-family: var(--aph-mono);
        font-size: 10px;
        letter-spacing: 0.18em;
        text-transform: uppercase;
        padding: 4px 10px;
        border-radius: 4px;
        color: oklch(0.55 0.14 70);
        background: color-mix(in oklab, oklch(0.78 0.16 70) 14%, transparent);
        border: 1px solid color-mix(in oklab, oklch(0.78 0.16 70) 28%, transparent);
        margin-bottom: 12px;
      }
      /* ── Faza 8: kompleksowy audit — wszystkie baseweb popovery,
         dialogi, dropdowns, tooltipy, alerty na light theme APH ───────── */

      /* Selectbox dropdown / autocomplete menu (BaseWeb popover) — POPOVER JEST
         RENDEROWANY W PORTALU (body root), więc selector BEZ .stApp prefix!
         Plus mocny override na wszystkich descendants. */
      body [data-baseweb="popover"],
      body [data-baseweb="popover"] *,
      body [data-baseweb="menu"],
      body [data-baseweb="menu"] *,
      body [data-baseweb="list"],
      body [data-baseweb="list"] * {
        color: var(--aph-pop-ink) !important;
      }
      body [data-baseweb="popover"],
      body [data-baseweb="popover"] [role="listbox"],
      body [data-baseweb="popover"] > div,
      body [data-baseweb="popover"] > div > div,
      body [data-baseweb="menu"],
      body [data-baseweb="list"] {
        background: var(--aph-pop-bg) !important;
        border: 1px solid rgba(14, 14, 16, 0.08) !important;
        border-radius: 12px !important;
        box-shadow: 0 12px 32px -16px rgba(14, 14, 16, 0.28) !important;
      }
      /* Dropdown popover ma prawo rozrosnąć się horyzontalnie żeby zmieścić
         pełne opcje. Na każdym poziomie kontenera popovera force min-width:
         max-content. Bez :has() — działa we wszystkich przypadkach. */
      body [data-baseweb="popover"],
      body [data-baseweb="popover"] > div,
      body [data-baseweb="popover"] > div > div,
      body [data-baseweb="popover"] [role="listbox"],
      body [data-baseweb="popover"] [role="listbox"] > ul,
      body [data-baseweb="menu"],
      body [data-baseweb="menu"] > ul {
        min-width: max-content !important;
        max-width: min(560px, 92vw) !important;
      }
      body [data-baseweb="popover"] [role="option"],
      body [data-baseweb="menu"] [role="option"],
      body [data-baseweb="menu"] li,
      body [data-baseweb="list"] li {
        background: var(--aph-pop-bg) !important;
        background-color: var(--aph-pop-bg) !important;
        color: var(--aph-pop-ink) !important;
        font-family: "Archivo", sans-serif !important;
        /* Cały tekst widoczny — bez ellipsis '...' */
        white-space: nowrap !important;
        overflow: visible !important;
        text-overflow: clip !important;
        width: auto !important;
      }
      body [data-baseweb="popover"] [role="option"] *,
      body [data-baseweb="menu"] [role="option"] *,
      body [data-baseweb="menu"] li *,
      body [data-baseweb="list"] li * {
        white-space: nowrap !important;
        overflow: visible !important;
        text-overflow: clip !important;
        color: var(--aph-pop-ink) !important;
        background: transparent !important;
        background-color: transparent !important;
      }
      /* Hover state — light grey tinted, NIE czarny (default BaseWeb dark theme) */
      body [data-baseweb="popover"] [role="option"]:hover,
      body [data-baseweb="popover"] [role="option"][aria-selected="true"],
      body [data-baseweb="popover"] [role="option"]:focus,
      body [data-baseweb="popover"] [role="option"][data-focusvisible="true"],
      body [data-baseweb="menu"] [role="option"]:hover,
      body [data-baseweb="menu"] [role="option"][aria-selected="true"],
      body [data-baseweb="menu"] [role="option"]:focus,
      body [data-baseweb="menu"] li:hover {
        background: var(--aph-pop-hov) !important;
        background-color: var(--aph-pop-hov) !important;
        color: var(--aph-pop-ink) !important;
      }
      /* Hover children — żeby nie nadpisali parenta */
      body [data-baseweb="popover"] [role="option"]:hover *,
      body [data-baseweb="popover"] [role="option"][aria-selected="true"] *,
      body [data-baseweb="menu"] [role="option"]:hover *,
      body [data-baseweb="menu"] [role="option"][aria-selected="true"] * {
        background: transparent !important;
        background-color: transparent !important;
        color: var(--aph-pop-ink) !important;
      }
      /* Fallback: any role=listbox renderowany w body root */
      body div[role="listbox"],
      body ul[role="listbox"],
      body div[role="listbox"] *,
      body ul[role="listbox"] * {
        background: var(--aph-pop-bg) !important;
        color: var(--aph-pop-ink) !important;
      }
      body div[role="listbox"] [role="option"]:hover,
      body ul[role="listbox"] [role="option"]:hover,
      body [role="listbox"] [aria-selected="true"] {
        background: var(--aph-pop-hov) !important;
        background-color: var(--aph-pop-hov) !important;
      }
      /* ─── DEFENSIVE SWEEP: BaseWeb dropdown options ───────────────────
         BaseWeb steruje hover/keyboard-focus przez ATTRIBUTES (data-highlighted,
         data-focusvisible, aria-selected) — nie tylko :hover. Jeśli któryś
         z nich zostawi dark bg, label imienia atlety znika na czarnym tle.
         Pokrywam wszystkie + force light bg + ink text na każdym descendant. */
      body [role="listbox"] [role="option"],
      body [role="listbox"] [role="option"] *,
      body [data-baseweb="select-dropdown"] [role="option"],
      body [data-baseweb="select-dropdown"] [role="option"] * {
        color: var(--aph-pop-ink) !important;
      }
      body [role="listbox"] [role="option"]:hover,
      body [role="listbox"] [role="option"][aria-selected="true"],
      body [role="listbox"] [role="option"][data-highlighted="true"],
      body [role="listbox"] [role="option"][data-focusvisible="true"],
      body [data-baseweb="select-dropdown"] [role="option"]:hover,
      body [data-baseweb="select-dropdown"] [role="option"][aria-selected="true"],
      body [data-baseweb="select-dropdown"] [role="option"][data-highlighted="true"] {
        background: var(--aph-pop-hov) !important;
        background-color: var(--aph-pop-hov) !important;
        color: var(--aph-pop-ink) !important;
      }
      /* Children — żeby nie pomalowały się na dark przez własne BaseWeb style */
      body [role="listbox"] [role="option"]:hover *,
      body [role="listbox"] [role="option"][aria-selected="true"] *,
      body [role="listbox"] [role="option"][data-highlighted="true"] *,
      body [role="listbox"] [role="option"][data-focusvisible="true"] *,
      body [data-baseweb="select-dropdown"] [role="option"]:hover *,
      body [data-baseweb="select-dropdown"] [role="option"][aria-selected="true"] *,
      body [data-baseweb="select-dropdown"] [role="option"][data-highlighted="true"] * {
        background: transparent !important;
        background-color: transparent !important;
        color: var(--aph-pop-ink) !important;
      }
      /* Popover (st.popover "More" menu w hero) — tło białe, ink text */
      body [data-testid="stPopover"],
      body [data-testid="stPopover"] *,
      body div[role="dialog"][aria-modal="false"],
      body div[role="dialog"][aria-modal="false"] * {
        color: var(--aph-pop-ink) !important;
      }
      body [data-testid="stPopover"] > div,
      body div[role="dialog"][aria-modal="false"] > div {
        background: var(--aph-pop-bg) !important;
        border: 1px solid rgba(14, 14, 16, 0.10) !important;
        border-radius: 12px !important;
        box-shadow: 0 12px 32px -12px rgba(14, 14, 16, 0.28) !important;
      }

      /* Selectbox input field + value */
      .stSelectbox [data-baseweb="select"],
      .stSelectbox [data-baseweb="select"] > div,
      [data-baseweb="select"] [data-baseweb="select-control"] {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
        color: var(--aph-ink) !important;
      }
      [data-baseweb="select"] input,
      [data-baseweb="select"] [data-baseweb="tag"] {
        color: var(--aph-ink) !important;
      }
      [data-baseweb="select"] svg { color: var(--aph-dim) !important; }

      /* Text input / textarea */
      .stTextInput input,
      .stTextArea textarea,
      [data-baseweb="input"] input,
      [data-baseweb="textarea"] textarea {
        background: var(--aph-card) !important;
        border-color: var(--aph-line) !important;
        color: var(--aph-ink) !important;
      }
      [data-baseweb="input"]:focus-within,
      [data-baseweb="textarea"]:focus-within {
        border-color: var(--aph-ink) !important;
      }

      /* Radio / checkbox */
      [data-baseweb="radio"] *,
      [data-baseweb="checkbox"] * {
        color: var(--aph-ink) !important;
      }

      /* Dialog / Modal (st.dialog NORMS, profile, test note) */
      [data-testid="stDialog"],
      [data-testid="stModal"],
      [data-baseweb="modal"],
      [data-baseweb="dialog"],
      [role="dialog"] {
        background: var(--aph-page) !important;
        color: var(--aph-ink) !important;
      }
      [data-baseweb="modal"] > div,
      [role="dialog"] > div {
        background: var(--aph-page) !important;
      }
      [data-testid="stDialog"] *,
      [data-baseweb="modal"] *,
      [role="dialog"] *:not([data-baseweb="popover"]):not([data-baseweb="menu"]):not(.material-symbols-outlined):not([class*="material-symbols"]) {
        color: var(--aph-ink);
      }
      /* Wyjątek: markdown-label w primary button (np. "💾 Zapisz") ma
         ciemne tło — tekst musi być bone, nie ink-na-ink. */
      [role="dialog"] button[data-testid="stBaseButton-primary"] *,
      [data-testid="stDialog"] button[data-testid="stBaseButton-primary"] *,
      .stApp button[data-testid="stBaseButton-primary"] p {
        color: var(--aph-bone) !important;
      }
      /* Wewnątrz dialogu zachowaj mute dla labels */
      [role="dialog"] .pf-label,
      [role="dialog"] [data-testid="stMetricLabel"],
      [role="dialog"] .stCaption,
      [role="dialog"] [data-testid="stCaptionContainer"] {
        color: var(--aph-mute) !important;
      }
      /* Dialog tytuł — Archivo Black */
      [role="dialog"] h1,
      [role="dialog"] h2,
      [role="dialog"] h3 {
        font-family: var(--aph-display) !important;
        color: var(--aph-ink) !important;
      }
      /* jedno pismo także w oknach (Streamlit wstawia w nie Source Sans) */
      [data-testid="stDialog"] :is([data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] p,
        input, textarea, [data-baseweb="select"] div, [data-baseweb="tag"] span) {
        font-family: var(--aph-text) !important;
      }
      /* Dialog backdrop (overlay) */
      [data-baseweb="modal"] [aria-label="modal-overlay"] {
        background: rgba(15, 23, 40, 0.40) !important;
      }

      /* NORMS dialog — personal-best mini-karty (spójne z KPI na stronie) */
      [role="dialog"] .aph-pb-tile {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line);
        border-radius: var(--aph-r-md);
        padding: 12px 14px;
        box-shadow: var(--aph-shadow);
      }
      [role="dialog"] .aph-pb-label {
        font-family: var(--aph-mono) !important;
        font-size: 10px;
        letter-spacing: 0.16em;
        text-transform: uppercase;
        color: var(--aph-dim) !important;
        margin-bottom: 6px;
        display: block;
      }
      [role="dialog"] .aph-pb-label::before {
        content: "";
        display: inline-block;
        width: 5px; height: 5px;
        border-radius: 50%;
        background: var(--aph-accent);
        margin-right: 6px;
        vertical-align: middle;
        position: relative; top: -1px;
      }
      [role="dialog"] .aph-pb-value {
        font-family: var(--aph-display) !important;
        font-size: 28px;
        color: var(--aph-ink) !important;
        line-height: 1;
        letter-spacing: -0.02em;
      }
      [role="dialog"] .aph-pb-unit {
        font-family: var(--aph-text) !important;
        font-size: 13px;
        font-weight: 500;
        color: var(--aph-dim) !important;
        margin-left: 3px;
      }

      /* Tooltipy (BaseWeb) — light theme */
      [data-baseweb="tooltip"] {
        background: var(--aph-ink) !important;
        color: var(--aph-bone) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: 8px !important;
      }
      [data-baseweb="tooltip"] * {
        color: var(--aph-bone) !important;
      }

      /* Alerts (st.info / st.warning / st.success / st.error) — adapt kolory */
      [data-testid="stAlert"] {
        border-radius: var(--aph-r-md) !important;
        border: 1px solid var(--aph-line) !important;
      }
      [data-testid="stAlert"][data-baseweb*="notification"] {
        background: var(--aph-card) !important;
      }
      /* Info alert (niebieski) → bone bg + ink text */
      [data-testid="stAlert"]:has(svg[fill*="#3b82f6"]),
      [data-testid="stAlert"]:has([class*="info"]) {
        background: color-mix(in oklab, var(--aph-ink) 4%, transparent) !important;
        border-color: var(--aph-line) !important;
      }
      [data-testid="stAlert"] * {
        color: var(--aph-ink) !important;
      }

      /* Toast (st.success) — adapt */
      [data-testid="stToast"] {
        background: var(--aph-ink) !important;
        color: var(--aph-bone) !important;
        border-radius: var(--aph-r-md) !important;
      }
      [data-testid="stToast"] * {
        color: var(--aph-bone) !important;
      }

      /* Caption / help text */
      .stCaption,
      [data-testid="stCaptionContainer"],
      [data-testid="stCaption"],
      small {
        color: var(--aph-mute) !important;
        font-family: var(--aph-text) !important;
      }

      /* Slider — clean light */
      [data-baseweb="slider"] [role="slider"] {
        background: var(--aph-ink) !important;
      }
      [data-baseweb="slider"] div[data-testid] {
        background: var(--aph-line) !important;
      }

      /* File uploader dropzone */
      [data-testid="stFileUploader"] section,
      [data-testid="stFileUploaderDropzone"] {
        background: var(--aph-card) !important;
        border: 1px dashed var(--aph-line) !important;
        color: var(--aph-ink) !important;
      }

      /* Dataframe — light theme */
      [data-testid="stDataFrame"],
      [data-testid="stDataFrame"] * {
        color: var(--aph-ink) !important;
      }
      [data-testid="stDataFrame"] [role="row"]:hover {
        background: color-mix(in oklab, var(--aph-ink) 4%, transparent) !important;
      }

      /* Expander hover state — subtle */
      [data-testid="stExpander"] summary:hover {
        background: color-mix(in oklab, var(--aph-ink) 3%, transparent) !important;
      }

      /* Spinner */
      .stSpinner > div {
        color: var(--aph-ink) !important;
      }

      /* Progress bar */
      [data-testid="stProgress"] > div > div > div > div {
        background: var(--aph-ink) !important;
      }

      /* Container border wrapper — neutralizuj 'border' atrybut na containerach
         które NIE mają athlete-card-head (te mają już gradient border).
         Plus subtle box-shadow żeby karty wyróżniały się od bone bg strony. */
      [data-testid="stVerticalBlockBorderWrapper"]:not(:has(.aph-v2-athlete-card-head)) {
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: var(--aph-r-card) !important;
        box-shadow: 0 1px 0 rgba(14, 14, 16, 0.02),
                    0 4px 16px -8px rgba(14, 14, 16, 0.08) !important;
      }

      /* Padding karty atlety większy + spójny z mockup KPI cards */
      /* Gradient border via double-background trick: solid card fill na padding-box,
         lekki diagonal gradient na border-box. Ink → accent → ink dla subtelnego
         akcentu bez przytłaczania.
         Stała min-height + flex column żeby wszystkie kafle miały TĘ SAMĄ wysokość
         (przyciski wyrównane na dole, niezależnie od długości meta). */
      /* JEDNA karta na kafel: styl tylko na NAJBLIŻSZYM bloku z headem.
         Wcześniej selektor łapał też zewnętrzny BorderWrapper → karta w karcie
         (podwójna ramka na rosterze, screenshot audytu 2026-07-03). */
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-v2-athlete-card-head) {
        padding: 16px !important;
        background: var(--aph-card) !important;
        border: 1px solid var(--aph-line) !important;
        border-radius: var(--aph-r-card) !important;
        transition: transform 150ms ease, box-shadow 150ms ease, border-color 150ms ease;
        min-height: 92px !important;
        display: flex !important;
        flex-direction: column !important;
        box-shadow: var(--aph-shadow) !important;
      }
      /* Zewnętrzny wrapper kontenera = przezroczysty przekaźnik */
      [data-testid="stVerticalBlockBorderWrapper"]:has(.aph-v2-athlete-card-head) {
        background: transparent !important;
        border: none !important;
        box-shadow: none !important;
        padding: 0 !important;
      }
      [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .aph-v2-athlete-card-head):hover {
        transform: translateY(-2px);
        border-color: var(--aph-accent) !important;
        box-shadow: 0 1px 2px rgba(15,23,40,.05),
                    0 18px 40px -16px rgba(15,23,40,.30) !important;
      }
      /* Wewnętrzny vertical block w karcie atlety: column z space-between żeby
         buttons (Otwórz/Edit/Delete) wisiały na dole nawet gdy meta puste */
      [data-testid="stVerticalBlockBorderWrapper"]:has(.aph-v2-athlete-card-head)
        > [data-testid="stVerticalBlock"] {
        display: flex !important;
        flex-direction: column !important;
        flex: 1 !important;
        gap: 0 !important;
      }
      /* Spacer: ostatni element przed buttonami (zwykle st.markdown z meta lub
         pusty placeholder) — push buttons w dół */
      [data-testid="stVerticalBlockBorderWrapper"]:has(.aph-v2-athlete-card-head)
        > [data-testid="stVerticalBlock"]
        > [data-testid="stHorizontalBlock"]:last-child {
        margin-top: auto !important;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# Główny entrypoint
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# Dialog: dodaj / edytuj zawodnika
# ─────────────────────────────────────────────────────────────────────────────

# Pull infra (R/valdr) — wykryj w obu znanych lokalizacjach. Bez tego przyciski
# refresh znikają gdy folder leży w ~/Desktop/Pulpit/vald-api zamiast ~/Desktop/vald-api
# (przycisk pokazuje się tylko gdy _VALD_API_ROOT.exists()).
_VALD_API_CANDIDATES = [
    # infra pull'a leży WEWNĄTRZ projektu (obok app.py) — preferowana ścieżka
    Path(__file__).resolve().parent / "vald-api",
    Path.home() / "Desktop" / "vald-forcedecks" / "vald-api",
    Path.home() / "Desktop" / "vald-api",
    Path.home() / "Desktop" / "Pulpit" / "vald-api",
    Path.home() / "Pulpit" / "vald-api",
]
_VALD_API_ROOT = next(
    (p for p in _VALD_API_CANDIDATES if p.exists()), _VALD_API_CANDIDATES[0]
)
_VALD_API_DATA_DIR = _VALD_API_ROOT / "data"


@st.dialog("VALD API pull log", width="large")
def _pull_log_dialog(log: str) -> None:
    """Modal z logiem ostatniego pull'a — używany po failure (zamiast inline
    expandera który rozsuwał layout strony)."""
    st.markdown(
        "<div style='color:var(--aph-bad); font-weight:600; margin-bottom:8px;'>"
        "❌ Pull nieudany</div>",
        unsafe_allow_html=True,
    )
    st.code(log or "(brak outputu)", language="text")


def _last_api_pull_at() -> "pd.Timestamp | None":
    """Najnowszy folder pull w ~/Desktop/vald-api/data/ — kiedy ostatnio strona
    pobrała dane z VALD API. Format folderu: YYYY-MM-DD lub YYYY-MM-DD_HHMM.
    Zwraca None gdy brak folderów."""
    if not _VALD_API_DATA_DIR.exists():
        return None
    candidates: list[tuple[pd.Timestamp, Path]] = []
    for p in _VALD_API_DATA_DIR.iterdir():
        if not p.is_dir() or not p.name[:1].isdigit():
            continue
        # Parsuj nazwę folderu na timestamp + fallback do mtime
        try:
            ts = pd.to_datetime(p.name.replace("_", " "), format="%Y-%m-%d %H%M", errors="coerce")
            if pd.isna(ts):
                ts = pd.to_datetime(p.name[:10], errors="coerce")
            if pd.isna(ts):
                continue
            # Jeśli folder ma tylko datę (bez HHMM), dodaj mtime aby porównanie było stabilne
            if len(p.name) == 10:
                ts = ts + pd.Timedelta(seconds=int(p.stat().st_mtime % 86400))
            candidates.append((ts, p))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][0]


def _humanize_since(ts: "pd.Timestamp") -> str:
    """Krótki opis 'ile czasu temu' (PL)."""
    try:
        delta = pd.Timestamp.now() - ts
    except Exception:
        return ""
    secs = int(delta.total_seconds())
    if secs < 60:
        return "przed chwilą"
    if secs < 3600:
        m = secs // 60
        return f"{m} min temu"
    if secs < 86400:
        h = secs // 3600
        return f"{h} h temu"
    d = secs // 86400
    if d == 1:
        return "wczoraj"
    if d < 30:
        return f"{d} dni temu"
    months = d // 30
    return f"{months} mies. temu"
_VALD_FORCEDECKS_ROOT = Path(__file__).resolve().parent


# Jeden pull naraz — chroni przed kolizją ręcznego przycisku z auto-refreshem
# w tle (dwa równoległe Rscripty piszące do tych samych CSV = korupcja delty).
# W cache_resource, bo app.py wykonuje się od nowa przy każdym odświeżeniu strony
# i zwykła zmienna dawała za każdym razem nową, wolną blokadę.
@st.cache_resource(show_spinner=False)
def _refresh_lock():
    return threading.Lock()


_REFRESH_LOCK = _refresh_lock()


def _rscript_path() -> str | None:
    """Pełna ścieżka Rscript. Streamlit odpalany przez AthleteLab.app
    (launchd) dostaje minimalny PATH bez /usr/local/bin — goły 'Rscript'
    kończył się '❌ nie znaleziony w PATH' mimo zainstalowanego R."""
    import shutil
    found = shutil.which("Rscript")
    if found:
        return found
    for cand in (
        "/usr/local/bin/Rscript",
        "/opt/homebrew/bin/Rscript",
        "/Library/Frameworks/R.framework/Resources/bin/Rscript",
    ):
        if Path(cand).exists():
            return cand
    return None


def _run_vald_api_refresh(*, full: bool = False) -> tuple[bool, str]:
    """Uruchom pipeline pull z VALD API:
    1. Rscript scripts/04_weekly_pull.R (default — incremental tests/trials
       + świeży snapshot profiles + result_definitions)
       lub scripts/03_initial_pull.R (full=True — pełen pull od początku roku)
    2. python tools/api_to_dashboard.py (CSV → format dashboardu)
    Zwraca (success, combined_log).

    Quick (weekly) wystarcza na codzienną pracę — pulluje też nowych atletów
    przez snapshot profiles. Full używaj tylko gdy podejrzewasz że stara baza
    ma braki / rebuild from scratch."""
    if not _REFRESH_LOCK.acquire(blocking=False):
        return False, (
            "⏳ Refresh już trwa (ręczny lub automatyczny w tle) — "
            "poczekaj aż się skończy i spróbuj ponownie."
        )
    try:
        return _run_vald_api_refresh_inner(full=full)
    finally:
        _REFRESH_LOCK.release()


def _run_vald_api_refresh_inner(*, full: bool = False) -> tuple[bool, str]:
    log_parts: list[str] = []

    if not _VALD_API_ROOT.exists():
        return False, f"❌ Brak {_VALD_API_ROOT} — działa tylko lokalnie."

    # Krok 1: R pull
    script_name = "03_initial_pull.R" if full else "04_weekly_pull.R"
    r_script = _VALD_API_ROOT / "scripts" / script_name
    if not r_script.exists():
        return False, f"❌ Brak {r_script}"
    rscript = _rscript_path()
    if not rscript:
        return False, (
            "❌ Rscript nie znaleziony (PATH ani standardowe lokalizacje). "
            "Zainstaluj R albo dodaj Rscript do PATH."
        )
    try:
        r = subprocess.run(
            [rscript, str(r_script)],
            cwd=_VALD_API_ROOT,
            capture_output=True, text=True,
            timeout=600 if full else 300,
        )
        log_parts.append(f"=== Rscript {script_name} (rc={r.returncode}) ===")
        if r.stdout:
            log_parts.append(r.stdout.strip())
        if r.stderr:
            log_parts.append(f"[stderr]\n{r.stderr.strip()}")
        if r.returncode != 0:
            return False, "\n".join(log_parts)
    except FileNotFoundError:
        return False, "❌ `Rscript` nie znaleziony w PATH. Zainstaluj R."
    except subprocess.TimeoutExpired:
        return False, "❌ Rscript timeout (>5 min)."

    # Krok 2: Python pivot — tylko osoby, które są w Performance testing (Filip 2026-12-23)
    osoby = [a["name"] for a in get_athletes_summary()]
    if not osoby:
        return True, "\n".join(log_parts)
    py_script = _VALD_FORCEDECKS_ROOT / "tools" / "api_to_dashboard.py"
    venv_py = _VALD_FORCEDECKS_ROOT / ".venv" / "bin" / "python"
    py_bin = str(venv_py) if venv_py.exists() else "python"
    try:
        p = subprocess.run(
            [py_bin, str(py_script), "--osoby", *osoby],
            cwd=_VALD_FORCEDECKS_ROOT,
            capture_output=True, text=True, timeout=180,
        )
        log_parts.append(f"\n=== api_to_dashboard.py (rc={p.returncode}) ===")
        if p.stdout:
            log_parts.append(p.stdout.strip())
        if p.stderr:
            log_parts.append(f"[stderr]\n{p.stderr.strip()}")
        if p.returncode != 0:
            return False, "\n".join(log_parts)
    except subprocess.TimeoutExpired:
        return False, "❌ api_to_dashboard.py timeout (>3 min)."

    # Krok 3: Auto-import wygenerowanych CSV do library.parquet
    _do_auto_import_csv(log_parts)

    return True, "\n".join(log_parts)


def _do_auto_import_csv(log_parts: list[str], osoba: str | None = None) -> None:
    """Wczytaj wszystkie CSV z dashboard_csv/ (albo tylko jednej osoby) i zapisz
    do library.parquet (z dedupe po Name+Date). Modyfikuje log_parts in-place."""
    dashboard_csv_dir = _VALD_API_DATA_DIR / "dashboard_csv"
    if not dashboard_csv_dir.exists():
        return
    csvs = sorted(dashboard_csv_dir.glob("*.csv"))
    if osoba:
        csvs = [p for p in csvs if p.stem == _nazwa_csv(osoba)]
    log_parts.append(f"\n=== Auto-import do library.parquet ({len(csvs)} CSV) ===")
    try:
        frames = []
        for csv_path in csvs:
            try:
                frames.append(pd.read_csv(csv_path, low_memory=False))
            except Exception as e:
                log_parts.append(f"⚠️  {csv_path.name}: {e}")
        if frames:
            merged = pd.concat(frames, ignore_index=True, sort=False)
            if "Date" in merged.columns:
                merged["Date"] = pd.to_datetime(merged["Date"], errors="coerce")
            stats = save_to_library(merged)
            log_parts.append(
                f"✅ Library: +{stats.get('added', 0)} nowych, "
                f"{stats.get('replaced', 0)} nadpisało duplikaty, "
                f"total {stats.get('total', 0)} wierszy."
            )
        else:
            log_parts.append("⚠️  Brak CSV do importu.")
    except Exception as e:
        log_parts.append(f"❌ Auto-import error: {e}")


def _run_pivot_and_import(osoba: str) -> tuple[bool, str]:
    """Szybki pipeline — tylko Python pivot + auto-import (bez R API pulla), tylko tej osoby.
    Używane po dodaniu nowego zawodnika żeby pobrać jego HISTORYCZNE testy
    z istniejących plików ~/Desktop/vald-api/data/. ~10s zamiast 2 min."""
    log_parts: list[str] = []
    if not _VALD_API_ROOT.exists():
        return False, f"❌ Brak {_VALD_API_ROOT} — działa tylko lokalnie."
    if not _REFRESH_LOCK.acquire(timeout=300):     # trwa pobieranie w tle: poczekaj, aż skończy
        return False, "⏳ Pobieranie z VALD dalej trwa — spróbuj za chwilę."
    try:
        return _run_pivot_and_import_inner(osoba, log_parts)
    finally:
        _REFRESH_LOCK.release()


def _run_pivot_and_import_inner(osoba: str, log_parts: list[str]) -> tuple[bool, str]:
    py_script = _VALD_FORCEDECKS_ROOT / "tools" / "api_to_dashboard.py"
    venv_py = _VALD_FORCEDECKS_ROOT / ".venv" / "bin" / "python"
    py_bin = str(venv_py) if venv_py.exists() else "python"
    try:
        p = subprocess.run(
            [py_bin, str(py_script), "--osoby", osoba],
            cwd=_VALD_FORCEDECKS_ROOT,
            capture_output=True, text=True, timeout=180,
        )
        log_parts.append(f"=== api_to_dashboard.py (rc={p.returncode}) ===")
        if p.stdout:
            log_parts.append(p.stdout.strip())
        if p.stderr:
            log_parts.append(f"[stderr]\n{p.stderr.strip()}")
        if p.returncode != 0:
            return False, "\n".join(log_parts)
    except subprocess.TimeoutExpired:
        return False, "❌ api_to_dashboard.py timeout (>3 min)."

    _do_auto_import_csv(log_parts, osoba)
    return True, "\n".join(log_parts)


def _get_vald_profile_options() -> list[tuple[str, str]]:
    """Zwróć listę zawodników z VALD API (najnowszy folder z profiles.csv):
    [(display_label, normalized_name), ...]. Bez osób, które są już w Performance
    testing, także pod innym nazwiskiem niż w VALD (dodane drugi raz zabrałyby
    sobie testy); kto ma tylko profil (np. z planów), jest na liście.
    Pusta lista gdy brak pullu (np. Streamlit Cloud bez lokalnego folderu vald-api)."""
    if not _VALD_API_DATA_DIR.exists():
        return []
    # Najnowszy folder ZAWIERAJĄCY profiles.csv — incremental pulle
    # (04_weekly_pull.R) tworzą foldery tylko z tests/trials, bez profiles.
    pulls_with_profiles = sorted(
        (p for p in _VALD_API_DATA_DIR.iterdir()
         if p.is_dir() and p.name[:1].isdigit()
         and (p / "profiles.csv").exists()),
        reverse=True,
    )
    if not pulls_with_profiles:
        return []
    profiles_csv = pulls_with_profiles[0] / "profiles.csv"
    try:
        prof = pd.read_csv(profiles_csv)
    except Exception:
        return []
    # prof.get("col", "") zwraca SKALAR "" gdy kolumny brak → "".fillna() rzuca
    # AttributeError POZA try/except i wywala dialog dodawania. Bierzemy kolumnę
    # tylko gdy istnieje, inaczej pustą Series (graceful → []).
    def _name_col(col: str) -> pd.Series:
        return prof[col] if col in prof.columns else pd.Series("", index=prof.index)
    prof["full_name"] = (
        _name_col("givenName").fillna("").astype(str).str.strip() + " "
        + _name_col("familyName").fillna("").astype(str).str.strip()
    ).str.strip()
    prof["full_name"] = prof["full_name"].map(lambda s: " ".join(s.split()))
    prof = prof[prof["full_name"] != ""].copy()

    w_apce = vald_names()
    prof = prof[~prof["full_name"].isin({*w_apce, *w_apce.values()})]
    prof = prof.sort_values("full_name").reset_index(drop=True)

    return [(name, name) for name in prof["full_name"].tolist()]


# ─────────────────────────────────────────────────────────────────────────────
# Tryb treningowy (Plany / Baza ćwiczeń / Siłownia / widok zawodnika)
# wydzielony do vald/ui_training.py — patrz tamtejszy docstring.
# ─────────────────────────────────────────────────────────────────────────────
from vald.ui_training import (  # noqa: E402
    _render_athlete_mode,
    _render_gym_mode,
)

# Hexy akcentów testów do PDF (matplotlib nie zna oklch z TEST_ACCENT)
_PDF_TEST_ACCENT: dict[str, str] = {
    "CMJ": "#2F6BD8", "SJ": "#7C6FF0", "HOP": "#3BA776",
    "DJ": "#E58C3A", "IMTP": "#5B7BA6", "RSAIP": "#14B8A6", "RSKIP": "#D97706",
}

# Metryki liniowe testów specjalnych (bez MetricDef) — (label, kolumna, unit)
_REPORT_DJ_METRICS = [
    ("RSI (FT/CT)", "RSI (Flight Time/Contact Time)", ""),
    ("Jump Height", "Jump Height (Flight Time)", "cm"),
    ("Contact Time", "Contact Time [ms] ", "ms"),
]


def _report_line_options(sub: pd.DataFrame, tt: str) -> list[str]:
    """Etykiety metryk trendu dostępnych w danych dla danego testu."""
    if tt == "DJ":
        return [lbl for lbl, col, _u in _REPORT_DJ_METRICS if col in sub.columns]
    if tt in ("RSAIP", "RSKIP"):
        return [lbl for _c, lbl, _u, _d in RSAIP_TILE_METRICS if _c in sub.columns]
    out = []
    for m in METRICS_BY_TEST.get(tt, []):
        if m.asymmetry:
            continue
        if match_column(sub, m):
            out.append(m.label)
    return out


def _report_asym_options(sub: pd.DataFrame, tt: str) -> list[str]:
    if tt in ("RSAIP", "RSKIP"):
        return ["Peak Force (L/R)"] if "Peak Vertical Force" in sub.columns else []
    if tt in ("DJ", "HOP"):
        return []
    return [m.label for m, _c in resolve_metrics(sub, tt, section="asymmetry")]


def _report_day_best_series(
    sub: pd.DataFrame, tt: str, col: str, date_col: str,
    by_col: str | None = None,
) -> "pd.Series":
    """Wartość `col` per dzień z repa o najwyższym `by_col` (domyślnie: col).
    Spójna kinematyka: wszystkie metryki dnia z TEGO SAMEGO najlepszego repa."""
    d = sub[[date_col, col] + ([by_col] if by_col and by_col != col else [])].copy()
    d["_day"] = pd.to_datetime(d[date_col], errors="coerce").dt.date
    d[col] = pd.to_numeric(d[col], errors="coerce")
    rank_col = by_col if by_col else col
    d[rank_col] = pd.to_numeric(d[rank_col], errors="coerce")
    d = d.dropna(subset=["_day", rank_col])
    if d.empty:
        return pd.Series(dtype=float)
    idx = d.groupby("_day")[rank_col].idxmax()
    out = d.loc[idx].set_index("_day")[col].dropna().sort_index()
    out.index = pd.to_datetime(out.index)
    return out


# PDF „Testy” (styl zaakceptowany przez Filipa 24.10.2026, skill testy-pdf):
# tytuły po polsku tylko tam, gdzie Filip je spolszczył; domyślny zestaw
# CMJ = wysokość + RSI-mod i cztery asymetrie z PDF-ów.
_TESTY_PL = {
    "Jump Height": "Wysokość wyskoku",
    "Ecc. Duration": "Eccentric Duration",
    "Ecc. Peak Velocity": "Eccentric Peak Velocity",
    "CM Depth": "Countermovement Depth",
    "Contact Time": "Czas kontaktu",
    "Best RSI": "RSI",
    "Mean RSI": "RSI · średnia 5 najlepszych",
    "Best Jump Height": "Wysokość wyskoku · najlepszy hop",
    "Best Contact Time": "Czas kontaktu · najlepszy hop",
    "Mean Contact Time": "Czas kontaktu",
}
_TESTY_LINE_DEFAULT = {"CMJ": ["Jump Height", "RSI-mod"], "SJ": ["Jump Height"]}
_TESTY_ASYM_DEFAULT = {
    "CMJ": ["Ecc. Mean Force", "Conc. Mean Force", "F@V=0 Asym", "Ecc. Decel RFD"],
}
_REPORT_META_COLS = {"Date", "Time", "Name", "TestId", "TrialId", "Test Type", "TrialLimb",
                     "Rep", "Reps", "Tags", "ExternalId", "Bodyweight in Kilograms", "BW [KG]"}


def _report_extra_columns(sub: pd.DataFrame, taken: set[str]) -> dict[str, str]:
    """Inne metryki do PDF-u: liczbowe kolumny testu z pełnym pokryciem u tego
    zawodnika (≥ 99 % prób), bez asymetrii, stron L/R i ratio (":" — pułapka
    Contraction Time 42 ms). Etykieta = dokładna nazwa kolumny."""
    out: dict[str, str] = {}
    n = len(sub)
    if not n:
        return out
    for c in sub.columns:
        cs = str(c)
        low = cs.lower()
        if (cs in taken or cs.strip() in _REPORT_META_COLS or cs.startswith("__")
                or "asym" in low or ":" in cs or cs.rstrip().endswith(("(L)", "(R)"))
                or "inches" in low):
            continue
        if not pd.api.types.is_numeric_dtype(sub[c]):
            continue
        v = pd.to_numeric(sub[c], errors="coerce")
        if v.notna().sum() / n >= 0.99 and v.abs().sum() > 0:
            out[" ".join(cs.split())] = cs
    return out


def _report_day_value_series(sub: pd.DataFrame, col: str, date_col: str,
                             how: str) -> "pd.Series":
    """Wartość dnia jak w PDF-ach „Testy”: max (wynik), min (wynik, gdzie
    niżej = lepiej) albo średnia wszystkich prób (strategia)."""
    d = pd.DataFrame({
        "_day": pd.to_datetime(sub[date_col], errors="coerce").dt.date,
        "v": pd.to_numeric(sub[col], errors="coerce"),
    }).dropna()
    if d.empty:
        return pd.Series(dtype=float)
    g = d.groupby("_day")["v"]
    out = (g.max() if how == "max" else g.min() if how == "min" else g.mean()).sort_index()
    out.index = pd.to_datetime(out.index)
    return out


@st.dialog("Drukuj PDF", width="large")
def _report_dialog(name: str) -> None:
    """Wybór testów + metryk → PDF „Testy” w stylu zaakceptowanym przez
    Filipa (bez imienia na stronie, krzywe, asymetrie w słupkach)."""
    from vald import pt_dane, testy_pdf as _tp
    if st.session_state.get("_rpt_for") != name:   # plik poprzedniego zawodnika
        for k in ("_rpt_pdf", "_rpt_html", "_rpt_fname", "_rpt_sig", "_rpt_druk"):
            st.session_state.pop(k, None)
        st.session_state["_rpt_for"] = name
    df = st.session_state.get("data")
    if df is None or df.empty:
        st.info("Brak danych zawodnika.")
        return
    date_col = "Date" if "Date" in df.columns else None
    if not date_col:
        st.info("Brak dat w danych.")
        return
    nie, sj_naj, tylko_pf = set(), {}, set()
    if "TrialId" in df.columns:        # wydruk liczy te same próby co ekran
        try:
            nie, sj_naj, tylko_pf = pt_dane.do_wydruku(name)
        except Exception:
            logging.getLogger("vald.pt").exception("wydruk: %s", name)
            st.error("Nie udało się przygotować wydruku.")
            return
    pelne = detect_test_type_df(df)    # lista metryk ze wszystkich prób, wartości bez „nie licz”
    if nie:
        df = df[~df["TrialId"].isin(nie)]
    if tylko_pf:
        df = pt_dane.bez_slabych(df, tylko_pf)
    # ta sama detekcja co zakładki strony (w bibliotece hop ma Test Type „HJ”,
    # porównanie z „HOP” gubiło 10/5 Hop Test — przegląd 2026-10-25);
    # SL CMJ bez wydruku (L/P z jednego dnia, inny układ)
    _wykryte = detect_test_type_df(df)
    splits = {tt: _wykryte[tt] for tt in ENABLED_TEST_TYPES
              if tt != "SLJ" and tt in _wykryte and not _wykryte[tt].empty}
    if not splits:
        st.info("Brak testów do raportu.")
        return

    st.caption(f"**{name}**")
    sel_tests = st.multiselect(
        "Testy",
        options=list(splits.keys()),
        default=[t for t in ("CMJ",) if t in splits] or list(splits.keys())[:1],
        key="rpt_tests",
    )

    selections: dict[str, dict] = {}
    for tt in sel_tests:
        sub = splits[tt]
        line_opts = _report_line_options(sub, tt)
        extras: dict[str, str] = {}
        if tt in ("CMJ", "SJ"):
            taken = {match_column(sub, m) for m in METRICS_BY_TEST.get(tt, []) if not m.asymmetry}
            extras = {k: v for k, v in _report_extra_columns(pelne[tt], taken).items()
                      if k not in line_opts}
        asym_opts = _report_asym_options(sub, tt)
        st.markdown(
            f"<div style='font-family:var(--aph-text); font-size:12px; "
            f"font-weight:700; color:var(--aph-pdf-test, {_PDF_TEST_ACCENT.get(tt, '#2F6BD8')}); "
            f"margin:10px 0 2px;'>{tt}</div>",
            unsafe_allow_html=True,
        )
        dom = [x for x in _TESTY_LINE_DEFAULT.get(tt, []) if x in line_opts] or line_opts[:2]
        sel_lines = st.multiselect(
            "Metryki",
            options=line_opts + sorted(extras),
            default=dom,
            key=f"rpt_lines_{tt}",
            help="Najpierw metryki ze strony, niżej wszystkie inne kolumny testu.",
        )
        sel_asym: list[str] = []
        if asym_opts:
            if st.checkbox("Asymetrie", value=True, key=f"rpt_asym_on_{tt}"):
                dom_a = ([x for x in _TESTY_ASYM_DEFAULT.get(tt, []) if x in asym_opts]
                         or asym_opts[:4])
                sel_asym = st.multiselect(
                    "Asymetrie — słupki L/P",
                    options=asym_opts,
                    default=dom_a,
                    key=f"rpt_asym_{tt}",
                )
        selections[tt] = {"lines": sel_lines, "asym": sel_asym, "extras": extras}

    if not any(v["lines"] or v["asym"] for v in selections.values()):
        st.caption("Wybierz przynajmniej jedną metrykę.")
        return

    # dzień z nieudanym pomiarem można pominąć tylko w wydruku (jak --exclude
    # w skillu testy-pdf), bez kasowania prób w apce
    dni_testow = sorted({
        d for tt in selections
        for d in pd.to_datetime(splits[tt][date_col], errors="coerce").dt.date.dropna()
    })
    pomin = set(st.multiselect(
        "Pomiń dni", options=dni_testow, default=[], placeholder="brak",
        format_func=lambda d: d.strftime("%d.%m.%Y"), key="rpt_skip_days",
    ))

    # podpis wyboru: plik/wydruk pokazujemy tylko dla zestawu, z którego powstał
    # (przegląd 2026-10-25: po zmianie metryk albo „Pomiń dni” zostawał stary PDF)
    sig = repr((name, sel_tests, {t: (v["lines"], v["asym"]) for t, v in selections.items()},
                sorted(pomin), sorted(nie), sorted(sj_naj.items()), sorted(tylko_pf), st.session_state.get("_pt_odcisk")))
    if st.button("Drukuj PDF", type="primary", key="rpt_generate",
                 use_container_width=True):
        with st.spinner("Buduję PDF…"):
            sections: list[dict] = []
            for tt, sel in selections.items():
                sub = splits[tt]
                if pomin:
                    sub = sub[~pd.to_datetime(sub[date_col], errors="coerce").dt.date.isin(pomin)]
                lines: list[dict] = []
                lrs: list[dict] = []
                asyms: list[dict] = []
                primary_col = None
                if tt in ("CMJ", "SJ"):
                    primary_col = "Jump Height (Imp-Mom) [cm] "
                elif tt == "HOP":
                    primary_col = "RSI (Flight/Contact Time)"
                elif tt == "IMTP":
                    primary_col = "Peak Vertical Force"
                srednie: list[str] = []
                z_mocnych: list[str] = []      # siła w 50–200 ms i RFD: nie z próby o najwyższym Peak Force, patrz pt_dane._MOCNA

                for lbl in sel["lines"]:
                    if tt == "DJ":
                        col, unit = next(
                            (c, u) for l, c, u in _REPORT_DJ_METRICS if l == lbl
                        )
                        for hv, gsub in _dj_height_groups(sub):
                            s = _report_day_best_series(
                                gsub, tt, col, date_col,
                                by_col="RSI (Flight Time/Contact Time)",
                            )
                            if not s.empty:
                                # VALD eksportuje Contact Time dla DJ
                                # w SEKUNDACH, mimo nazwy kolumny „[ms]"
                                # (Filip 2026-09-04) — ten sam auto-detect co w widoku DJ.
                                if col.strip().startswith("Contact Time"):
                                    _mx = pd.to_numeric(s, errors="coerce").max()
                                    if pd.notna(_mx) and _mx < 5:
                                        s = s * 1000
                                lines.append({
                                    "title": f"{_TESTY_PL.get(lbl, lbl)} · drop {_dj_height_label(hv)}",
                                    "unit": unit, "s": s, "neutral": "Contact" in lbl,
                                })
                    elif tt in ("RSAIP", "RSKIP"):
                        col, unit, _dec = next(
                            (c, u, d) for c, l, u, d in RSAIP_TILE_METRICS
                            if l == lbl
                        )
                        szybka = bool(pt_dane.SZYBKA.match(col))
                        z_mocnych += [lbl] * szybka
                        sl = _report_day_best_series(
                            sub[sub.get("TrialLimb") == "Left"], tt, col,
                            date_col, by_col=None if szybka else "Peak Vertical Force",
                        )
                        sr = _report_day_best_series(
                            sub[sub.get("TrialLimb") == "Right"], tt, col,
                            date_col, by_col=None if szybka else "Peak Vertical Force",
                        )
                        lrs.append({"title": lbl, "unit": unit, "dec": _dec, "l": sl, "r": sr})
                    elif lbl in sel["extras"]:
                        col = sel["extras"][lbl]
                        unit = col[col.find("[") + 1:col.find("]")] if "[" in col else ""
                        s = _report_day_value_series(sub, col, date_col, "mean")
                        if not s.empty:
                            lines.append({"title": lbl, "unit": unit, "s": s, "neutral": True})
                            srednie.append(lbl)
                    else:
                        m = next(
                            (m for m in METRICS_BY_TEST.get(tt, [])
                             if m.label == lbl and not m.asymmetry), None,
                        )
                        mcol = match_column(sub, m) if m else None
                        if not mcol:
                            continue
                        warunki = None
                        if tt in ("CMJ", "SJ"):
                            # reguły PDF-ów „Testy”: wynik = najlepszy dnia,
                            # strategia (metryki bez kierunku) = średnia dnia
                            how = ("mean" if m.neutral_direction
                                   else "max" if m.higher_better else "min")
                            skoki = sub
                            if tt == "SJ" and sj_naj and how != "mean":
                                skoki = sub[sub["TrialId"].isin(list(sj_naj))]
                                warunki = {d: None if sj_naj[t] is None else sj_naj[t] <= pt_dane._DIP_MAX    # niesprawdzony, bez dipu, z dipem
                                           for d, t in zip(pd.to_datetime(skoki[date_col]).dt.normalize(), skoki["TrialId"])}
                            s = _report_day_value_series(skoki, mcol, date_col, how)
                            if warunki is not None:
                                s = s[s > 0]        # RFD ≤ 0 to nie wynik (tak samo panel)
                            if lbl in ("Ecc. Peak Velocity", "CM Depth"):
                                s = s.abs()         # w VALD ujemne; bez minusa, jak na stronie: więcej = szybciej, głębiej
                            if how == "mean":
                                srednie.append(_TESTY_PL.get(lbl, lbl))
                        else:
                            szybka = tt == "IMTP" and bool(pt_dane.SZYBKA.match(mcol))
                            z_mocnych += [lbl] * szybka
                            s = _report_day_best_series(
                                sub, tt, mcol, date_col, by_col=primary_col
                                if primary_col in sub.columns and not szybka else None,
                            )
                        if not s.empty:
                            lines.append({
                                "title": _TESTY_PL.get(lbl, lbl),
                                "desc": _tp.RSI_MOD_DESC if lbl == "RSI-mod" else "",
                                "unit": m.unit or "", "s": s,
                                "neutral": m.neutral_direction, "warunki": warunki,
                            })

                for lbl in sel["asym"]:
                    if tt in ("RSAIP", "RSKIP"):
                        sl = _report_day_best_series(
                            sub[sub.get("TrialLimb") == "Left"], tt,
                            "Peak Vertical Force", date_col,
                        )
                        sr = _report_day_best_series(
                            sub[sub.get("TrialLimb") == "Right"], tt,
                            "Peak Vertical Force", date_col,
                        )
                        both = pd.concat({"L": sl, "R": sr}, axis=1).dropna()
                        if not both.empty:
                            signed = (both["R"] - both["L"]) / both.max(axis=1) * 100.0
                            asyms.append({"title": "Peak Force Asymmetry", "s": signed})
                    else:
                        pair = next(
                            ((m, c) for m, c in resolve_metrics(
                                sub, tt, section="asymmetry")
                             if m.label == lbl), None,
                        )
                        if not pair:
                            continue
                        signed = _signed_asym_mean_per_day(sub, pair[1], date_col)
                        if not signed.empty:
                            asyms.append({"title": pair[0].name, "s": signed, "sub": f"z prób ≥ {pt_dane._MOCNA_T} Peak Force"
                                          if tt == "IMTP" and pt_dane.SZYBKA.match(pair[1]) else ""})

                if lines or lrs or asyms:
                    if tt in ("CMJ", "SJ"):
                        opis = "najlepszy skok dnia"
                        if tt == "SJ" and sj_naj:            # dip widać dopiero na krzywej z Huba
                            w = sub[sub["TrialId"].isin(list(sj_naj))]
                            dip = {d: sj_naj[t] for d, t in zip(pd.to_datetime(w[date_col]).dt.date, w["TrialId"])}
                            bez = [f"{d:%d.%m}" for d in sorted(dip) if dip[d] is None]
                            opis = ("najwyższy skok dnia · dip niesprawdzony" if len(bez) == len(dip)
                                    else "najwyższy skok bez dipu albo z najmniejszym dipem"
                                    + (" · dip niesprawdzony: " + ", ".join(bez) if bez else ""))
                        if srednie:
                            opis += " · " + ", ".join(srednie) + ": średnia dnia"
                    else:
                        opis = "najlepsza próba dnia"
                        if z_mocnych:
                            opis += f" · {', '.join(z_mocnych)}: {pt_dane._Z_MOCNYCH}"
                    asym_sub = ("średnia ze skoków dnia" if tt in ("CMJ", "SJ")
                                else "najlepsza próba każdej nogi" if tt in ("RSAIP", "RSKIP")
                                else "średnia prób dnia")
                    sections.append({
                        # „Counter Movement Jump” jak w zaakceptowanych PDF-ach (bez „CMJ — ”)
                        "title": TEST_LABELS.get(tt, tt).split(" — ")[-1], "sub": opis,
                        "lines": lines, "lr": lrs, "asyms": asyms, "asym_sub": asym_sub,
                    })

            dni = [d for sec in sections
                   for x in sec["lines"] + sec["asyms"] for d in x["s"].index]
            dni += [d for sec in sections for x in sec["lr"] for d in (*x["l"].index, *x["r"].index)]
            if not dni:
                st.warning("Brak danych dla wybranych metryk.")
                return
            period = f"{min(dni):%d.%m.%Y} – {max(dni):%d.%m.%Y}"
            html = _tp.build_report_html(
                period, sections,
                header=sections[0]["title"] if len(sections) == 1 else "",
            )
            st.session_state["_rpt_html"] = html
            st.session_state["_rpt_pdf"] = _tp.render_pdf(html)
            st.session_state["_rpt_fname"] = f"Testy {name}.pdf"
            st.session_state["_rpt_sig"] = sig
            st.session_state["_rpt_druk"] = True

    aktualny = st.session_state.get("_rpt_sig") == sig
    if aktualny and st.session_state.get("_rpt_pdf"):
        st.download_button(
            "⬇ Pobierz PDF",
            data=st.session_state["_rpt_pdf"],
            file_name=st.session_state.get("_rpt_fname", "Testy.pdf"),
            mime="application/pdf",
            use_container_width=True,
            key="rpt_download",
        )
    elif aktualny and st.session_state.get("_rpt_html") and st.session_state.pop("_rpt_druk", False):
        # bez Chromium (Streamlit Cloud): ten sam wydruk z okna druku przeglądarki;
        # tylko raz, zaraz po kliknięciu — ponowne otwarcie okna nie drukuje
        # starego raportu samo (przegląd 2026-10-25)
        import streamlit.components.v1 as _components
        st.caption("Otworzy się okno druku — wybierz „Zapisz jako PDF”.")
        _components.html(_tp.print_page(st.session_state["_rpt_html"]),
                         height=720, scrolling=True)


@st.dialog("Profil zawodnika")
def _athlete_profile_dialog(prefill_name: str = "") -> None:
    """Modal z formularzem profilu. Jeśli prefill_name istnieje — edycja
    (nawet gdy profil jeszcze pusty, tj. zawodnik ma tylko testy bez metadanych)."""
    existing = get_profile(prefill_name) if prefill_name else {}
    is_edit = bool(prefill_name)

    if is_edit:
        name = st.text_input(
            "Imię i nazwisko *",
            value=prefill_name,
            help="Zmiana imienia przepnie wszystkie testy i plany tego zawodnika.",
            key="dlg_name_input",
        )
    else:
        try:
            vald_options, w_apce = _get_vald_profile_options(), vald_names()
        except ValueError as e:
            st.error(f"Nie dodam zawodnika: {e}")
            return
        # Toggle: pick z VALD vs wpisz ręcznie (gdy zawodnik świeżo dodany w VALD
        # i nie jest jeszcze w lokalnym profiles.csv — incremental pull go pomija).
        manual_entry = st.toggle(
            "Wpisz nazwisko ręcznie",
            value=not vald_options,
            key="dlg_manual_entry",
        )

        if manual_entry:
            name = st.text_input(
                "Imię i nazwisko *",
                value="",
                placeholder="Jan Kowalski",
                key="dlg_manual_name_input",
                help="Dokładnie jak w VALD (diakrytyki, spacje).",
            )
        elif not vald_options:
            st.warning("Brak danych z VALD API w `~/Desktop/vald-api/data/`. "
                       "Zrób pull (**🔄**) albo zaznacz **Wpisz nazwisko ręcznie**.")
            name = ""
        else:
            displays = ["— wybierz —"] + [d for d, _ in vald_options]
            picked = st.selectbox(
                f"Zawodnik z VALD ({len(vald_options)} dostępnych)",
                options=displays,
                key="dlg_vald_picker",
            )
            if picked != "— wybierz —":
                name = next(n for d, n in vald_options if d == picked)
            else:
                name = ""

    SEX_OPTIONS = [("", "— wybierz —"), ("male", "Mężczyzna"), ("female", "Kobieta")]
    existing_sex = (existing.get("sex") or "").lower()
    sex_idx = next(
        (i for i, (k, _) in enumerate(SEX_OPTIONS) if k == existing_sex), 0,
    )
    sex_label = st.selectbox(
        "Płeć *",
        options=[lbl for _, lbl in SEX_OPTIONS],
        index=sex_idx,
        key="dlg_sex_input",
    )
    sex = next((k for k, lbl in SEX_OPTIONS if lbl == sex_label), "")

    sport = st.text_input(
        "Sport / dyscyplina",
        value=existing.get("sport", ""),
        key="dlg_sport_input",
    )
    injury = st.text_area(
        "Urazy / kontuzje",
        value=existing.get("injury", ""),
        height=80,
        key="dlg_injury_input",
    )
    goals = st.text_area(
        "Cele treningowe",
        value=existing.get("goals", ""),
        height=80,
        key="dlg_goals_input",
    )
    notes = st.text_area(
        "Dodatkowe notatki",
        value=existing.get("notes", ""),
        height=70,
        key="dlg_notes_input",
    )

    # ── Usuwanie testów per typ + per dzień (tylko w edycji) ──
    if is_edit:
        type_counts = get_athlete_test_type_counts(prefill_name)
        if type_counts:
            st.markdown("---")
            st.caption("**Testy w bazie**")
            for ttype in sorted(type_counts.keys()):
                n = type_counts[ttype]
                label = TEST_LABELS.get(ttype, ttype)
                confirm_key = f"confirm_del_tests_{prefill_name}_{ttype}"
                row = st.container()
                with row:
                    cols = st.columns([4, 2])
                    cols[0].markdown(f"**{label}** · {n} rep'ów łącznie")
                    if st.session_state.get(confirm_key):
                        if cols[1].button(
                            f"✅ Potwierdź usuń ({n})",
                            use_container_width=True,
                            type="primary",
                            key=f"btn_confirm_del_{ttype}",
                        ):
                            removed = _skasuj_testy(prefill_name, ttype)
                            if removed is not None:
                                st.session_state.pop(confirm_key, None)
                                for k in ("data", "data_max", "data_avg"):
                                    st.session_state.pop(k, None)
                                st.success(f"Usunięto {removed} rep'ów {ttype}")
                                st.rerun()
                    else:
                        if cols[1].button(
                            "🗑️ Usuń wszystko",
                            use_container_width=True,
                            key=f"btn_del_{ttype}",
                            help=f"Usuń całą historię {ttype} ({n} rep'ów) z bazy",
                        ):
                            st.session_state[confirm_key] = True
                            st.rerun()

                # Per-day expander — wybierz konkretny dzień do usunięcia
                days = get_athlete_test_days(prefill_name, ttype)
                if days:
                    with st.expander(
                        f"📅 Usuń pojedynczy dzień ({len(days)} sesji)",
                        expanded=False,
                    ):
                        for day_str, day_n in days:
                            day_confirm_key = (
                                f"confirm_del_day_{prefill_name}_{ttype}_{day_str}"
                            )
                            day_cols = st.columns([4, 2])
                            day_cols[0].markdown(
                                f"📅 **{day_str}** · {day_n} rep"
                                f"{'a' if day_n in (2,3,4) else 'ów' if day_n != 1 else ''}"
                            )
                            if st.session_state.get(day_confirm_key):
                                if day_cols[1].button(
                                    f"✅ Potwierdź ({day_n})",
                                    use_container_width=True,
                                    type="primary",
                                    key=f"btn_confirm_del_day_{ttype}_{day_str}",
                                ):
                                    removed = _skasuj_testy(prefill_name, ttype, day_str)
                                    if removed is not None:
                                        st.session_state.pop(day_confirm_key, None)
                                        for k in ("data", "data_max", "data_avg"):
                                            st.session_state.pop(k, None)
                                        st.success(
                                            f"Usunięto sesję {ttype} z {day_str} "
                                            f"({removed} rep'ów)"
                                        )
                                        st.rerun()
                            else:
                                if day_cols[1].button(
                                    "🗑️",
                                    use_container_width=True,
                                    key=f"btn_del_day_{ttype}_{day_str}",
                                    help=f"Usuń sesję {ttype} z {day_str} ({day_n} rep'ów)",
                                ):
                                    st.session_state[day_confirm_key] = True
                                    st.rerun()
            st.markdown("---")

    col_save, col_cancel = st.columns([1, 1])
    if col_save.button("💾 Zapisz", type="primary", use_container_width=True,
                       key="dlg_save_btn"):
        new_name = " ".join(name.split())
        if not new_name:
            st.error("Imię i nazwisko jest wymagane")
            return

        if not sex:
            st.error("Wybór płci jest wymagany.")
            return

        if not is_edit and w_apce.get(new_name, new_name) != new_name:
            st.error(f"⚠️ **{new_name}** jest już w apce jako **{w_apce[new_name]}**.")
            return

        old_name = " ".join(prefill_name.split()) if prefill_name else ""
        is_rename = is_edit and old_name and new_name != old_name

        if is_rename:
            # Kolizja z istniejącym zawodnikiem — nie scalamy automatycznie
            existing_athletes = {a["name"] for a in get_athletes_summary()}
            existing_athletes |= set(list_profile_names())
            if new_name in existing_athletes:
                st.error(
                    f"⚠️ Zawodnik **{new_name}** już istnieje w bazie."
                )
                return
            # Przepnij testy + profil + plany pod nową nazwę
            try:
                get_all_plans()      # brak sieci wychodzi tutaj, zanim cokolwiek ruszone
                n_moved = rename_athlete(old_name, new_name)
            except (ValueError, OSError, RuntimeError) as e:
                st.error(f"Nie zmieniłem nazwiska: {e}")
                return
            try:           # nowy widok testów i decyzje o próbach idą za osobą
                from vald import pt_dane
                pt_dane.zmien_nazwe(old_name, new_name)
            except Exception:
                import logging
                logging.getLogger("vald.pt").exception("zmiana nazwiska: %s", new_name)
            # KRYTYCZNE: usuń stary per-athlete CSV (Name=old wbity w każdy wiersz).
            # Bez tego przy następnym refreshu _do_auto_import_csv wczytuje WSZYSTKIE
            # *.csv — stary plik (old) + nowy (new) mają różny Name dla tych samych
            # TestId → dedupe ich nie scala → zawodnik "zmartwychwstaje" pod starą
            # nazwą i rename się cofa. (delete robi to samo przez _delete_athlete_csv.)
            _delete_athlete_csv(old_name)
            # Zsynchronizuj selektor sidebaru (żeby selectbox nie wrócił do
            # "— wybierz zawodnika —" po rerunie)
            if st.session_state.get("loaded_from_library") == old_name:
                st.session_state["loaded_from_library"] = new_name
                st.session_state["library_picker"] = new_name
                # Przeładuj świeże dane z biblioteki — bez tego banner i kafelki
                # pokazują DataFrame z poprzedniego renderu (stara nazwa w kol. Name).
                fresh = get_athlete_data(new_name)
                st.session_state["data"] = (
                    fresh if fresh is not None and not fresh.empty else None
                )
                # Surowe MAX/AVG z poprzedniego uploadu już nie pasują —
                # zawierają starą nazwę i sprawiłyby błąd w tabeli porównawczej.
                st.session_state["data_max"] = None
                st.session_state["data_avg"] = None
            # profil i plany są we wspólnym magazynie — na końcu, żeby zerwana sieć
            # nie zostawiła w połowie tego, co wyżej
            rename_profile(old_name, new_name)
            zmien_vald(old_name, new_name)
            _przepnij_osobe(old_name, new_name)     # plany (też w koszu), „Do rozpisania”, wyniki na linku

        # dodawany ma już profil z planów: puste pola formularza go nie czyszczą
        byl = {} if is_edit else get_profile(new_name) or {}
        save_profile(
            new_name,
            sport=sport or byl.get("sport", ""), injury=injury or byl.get("injury", ""),
            goals=goals or byl.get("goals", ""), notes=notes or byl.get("notes", ""), sex=sex,
        )
        if not is_edit:
            set_hidden(new_name, False)     # dodany od nowa wraca też do Podopiecznych
        st.session_state["profile_just_saved"] = new_name
        # Dla NOWEGO zawodnika (nie edycji) — flaga do auto-pivotu po rerunie,
        # żeby pobrać jego historyczne testy z VALD CSV bez klikania Quick refresh.
        if not is_edit and _VALD_API_ROOT.exists():
            st.session_state["_pending_pivot_for"] = new_name
        st.rerun()
    if col_cancel.button("Anuluj", use_container_width=True, key="dlg_cancel_btn"):
        st.rerun()


_APH_LOGO_HTML = """
<div class='aph-logo-bar'>
  <div class='aph-logo'>
    <div class='aph-mark-frame'>
      <svg viewBox='0 0 200 200' aria-label='Athletic Performance Hub'>
        <defs>
          <clipPath id='aph-aclip'>
            <polygon points='100,18 188,182 152,182 100,80 48,182 12,182' />
          </clipPath>
        </defs>
        <g clip-path='url(#aph-aclip)'>
          <rect x='0' y='0' width='200' height='200' fill='#F2EFE8' />
          <rect x='0' y='130' width='200' height='8' fill='#0E0E10' />
          <rect x='0' y='152' width='200' height='8' fill='#0E0E10' />
          <rect x='0' y='174' width='200' height='8' fill='#0E0E10' />
          <rect x='0' y='141' width='200' height='5' fill='#B54A32' />
        </g>
      </svg>
    </div>
    <div class='aph-wordmark'>
      <div class='aph-word-1'>Athletic</div>
      <div class='aph-word-2'>Performance Hub</div>
    </div>
  </div>
</div>
"""


# ─────────────────────────────────────────────────────────────────────────────
# Auto-refresh VALD API — raz w tygodniu, w tle (bez klikania)
# ─────────────────────────────────────────────────────────────────────────────

_AUTO_REFRESH_MAX_AGE_DAYS = 7
_AUTO_REFRESH_CHECK_EVERY_S = 6 * 3600   # sprawdzaj wiek pulla co 6 h
_AUTO_REFRESH_LOG = Path.home() / "Library" / "Logs" / "athletelab-autorefresh.log"


def _auto_refresh_loop() -> None:
    """Pętla daemona: gdy ostatni pull starszy niż tydzień → Quick refresh.
    Pierwszy check od razu po starcie serwera (świeże dane po reboocie),
    potem co 6 h. Lock w _run_vald_api_refresh chroni przed kolizją
    z ręcznym przyciskiem."""
    while True:
        try:
            if _VALD_API_ROOT.exists():
                last = _last_api_pull_at()
                stale = (
                    last is None
                    or (pd.Timestamp.now() - last)
                    > pd.Timedelta(days=_AUTO_REFRESH_MAX_AGE_DAYS)
                )
                if stale:
                    ok, log = _run_vald_api_refresh(full=False)
                    try:
                        with open(_AUTO_REFRESH_LOG, "a", encoding="utf-8") as f:
                            f.write(
                                f"\n===== auto-refresh {pd.Timestamp.now():%Y-%m-%d %H:%M:%S} "
                                f"ok={ok} =====\n{log}\n"
                            )
                    except OSError:
                        pass
        except Exception:
            # Daemon nie może położyć appki — każdy błąd tylko logujemy pętlą dalej
            pass
        time.sleep(_AUTO_REFRESH_CHECK_EVERY_S)


@st.cache_resource
def _start_auto_refresh_daemon() -> bool:
    """Jeden wątek per proces serwera (cache_resource = singleton).
    APH_DISABLE_AUTOREFRESH=1 wyłącza (testy, deployed bez R/API)."""
    if os.environ.get("APH_DISABLE_AUTOREFRESH"):
        return False
    t = threading.Thread(
        target=_auto_refresh_loop, daemon=True, name="aph-auto-refresh",
    )
    t.start()
    return True


def _wyniki_na_linkach_loop() -> None:
    """Wyniki testów na linkach zawodników odświeżają się same (Filip 2026-12-26: „natywnie dodajesz
    testy każdej osoby, tylko zmienia się plan”). Import w pętli: po zmianie kodu bierze nowy."""
    while True:
        co_ile = 20
        try:
            from vald import testy_link
            testy_link.dopilnuj()
        except Exception as e:      # brak sieci: spróbuję za 5 minut
            co_ile = 300
            try:
                with open(_AUTO_REFRESH_LOG, "a", encoding="utf-8") as f:
                    f.write(f"\n{pd.Timestamp.now():%Y-%m-%d %H:%M:%S} wyniki na linkach: {e!r}\n")
            except OSError:
                pass
        time.sleep(co_ile)


def _start_wyniki_na_linkach() -> None:
    """Jeden wątek na proces serwera, także po przeładowaniu kodu. Bez testów i stanowisk (jak pull z VALD)."""
    if os.environ.get("APH_DISABLE_AUTOREFRESH") or any(
            t.name == "aph-wyniki-linki" for t in threading.enumerate()):
        return
    threading.Thread(target=_wyniki_na_linkach_loop, daemon=True, name="aph-wyniki-linki").start()


def _ikonka_trenera(nazwa: str = "APH training app", manifest: bool = True) -> None:
    """Ikonka „APH" na ekranie początkowym telefonu (Safari → Udostępnij →
    „Do ekranu początkowego"), nazwa „APH training app” (Filip 2026-10-03).
    Link zawodnika BEZ manifestu — jego start_url to Start apki trenera. Logika w vald/ikonka.py (wspólna
    z athlete_app.py)."""
    from vald.ikonka import wstaw
    wstaw(nazwa, manifest)


def main() -> None:
    if len(str(st.query_params.get("plan") or "")) >= 20:
        _ikonka_trenera(manifest=False)   # link zawodnika na ekranie początkowym
    else:
        # cała apka na ekranie początkowym iPhone'a, nie tylko tryb trenera
        # (Filip 2026-09-30: „chcę całą aplikację na pulpicie")
        _ikonka_trenera()
    from vald import wyglad
    st.html(wyglad.css(rama=False))     # przed bramą: logowanie, link zawodnika i tryb siłowni też są ciemne
    # Publiczny adres instancji gościa — bez hasła wszedłby każdy, kto zna
    # link (Streamlit Cloud: jedna zamknięta apka na konto). Bez sekretu
    # `haslo` ta funkcja zwraca True od razu, więc u Filipa nic się nie zmienia.
    from vald.shell import rozgrzej_magazyn
    rozgrzej_magazyn()
    from vald.brama import sprawdz_haslo, zapamietaj_logowanie
    if not sprawdz_haslo():
        return
    zapamietaj_logowanie()
    _start_auto_refresh_daemon()
    _start_wyniki_na_linkach()

    # Deep-link: ?athlete=Imię+Nazwisko otwiera profil od razu (np. link
    # wysłany treneowi / zakładka). Konsumowany raz — potem nawigacja normalna.
    qp_athlete = st.query_params.get("athlete")
    if qp_athlete and not st.session_state.get("_qp_athlete_consumed"):
        st.session_state["_qp_athlete_consumed"] = True
        st.session_state["_pending_athlete_open"] = " ".join(str(qp_athlete).split())
        st.session_state["app_mode"] = "tests"      # bez tego link zostawał na Starcie
        try:
            del st.query_params["athlete"]
        except Exception:
            pass
    qp_mode = st.query_params.get("mode")
    if (qp_mode in ("training", "gym")
            and not st.session_state.get("_qp_mode_consumed")):
        st.session_state["_qp_mode_consumed"] = True
        st.session_state["app_mode"] = qp_mode
        # tryb trenera zostaje w adresie — odświeżenie telefonu wraca do niego
        if qp_mode != "gym":
            try:
                del st.query_params["mode"]
            except Exception:
                pass

    # Sekretny link zawodnika: ?plan=<token> — TYLKO ten jeden plan
    qp_tok = st.query_params.get("plan")
    if qp_tok:
        st.session_state["_athlete_token"] = str(qp_tok)
        qp_ws = str(st.query_params.get("ws") or "").strip()
        if qp_ws:
            from vald import store as _vs
            _vs.set_workspace(qp_ws)
    if st.session_state.get("_athlete_token"):
        try:
            _render_athlete_mode(st.session_state["_athlete_token"])
        except RuntimeError:
            # zawodnik na telefonie ma zobaczyć zdanie, nie traceback
            from vald.ui_training import _zaw_bez_magazynu
            _zaw_bez_magazynu()
        return

    # Tryb SIŁOWNIA (telefon): pełny ekran bez top baru i sidebara
    if st.session_state.get("app_mode") == "gym":
        _render_gym_mode()
        return
    if st.session_state.get("app_mode") == "tests":
        st.html(wyglad.css(rama=True))
    qp_tab_main = str(st.query_params.get("tab") or "").upper()
    if qp_tab_main and not st.session_state.get("_qp_tab_consumed"):
        st.session_state["_qp_tab_consumed"] = True
        st.session_state["_pending_tab"] = qp_tab_main
        try:
            del st.query_params["tab"]
        except Exception:
            pass
    _mode_top = st.session_state.get("app_mode", "home")
    # komunikaty sprzed st.rerun() (vald.shell.dymek) — na każdym ekranie i raz
    for _d in st.session_state.pop("_dymek", []):
        st.toast(**_d)
    # Start / Training Plans / Baza ćwiczeń: powłoka z paczki Claude Design
    # (views/app_shell) — jeden komponent rysuje sidebar i strony,
    # Python podaje dane i obsługuje akcje. Performance testing zostaje
    # w dotychczasowym widoku (Filip 2026-09-02).
    if _mode_top in ("home", "training", "exlib", "athletes", "help", "brak_pt"):
        from vald.shell import render_shell
        try:
            render_shell()
            from vald import store as _s
            _s.kopia_dnia()            # raz dziennie, na dysk
        except RuntimeError as e:
            # magazyn niedostępny (sieć/TLS/Supabase) — komunikat zamiast
            # ściany traceballa na ekranie trenera (Filip 2026-09-20)
            st.error(f"Nie mogę połączyć się z magazynem planów. {e}")
            st.caption("Nic nie zostało zapisane.")
            if st.button("Spróbuj ponownie", type="primary"):
                from vald import store as _s
                _s.invalidate()
                st.rerun()
        return
    # ── Sidebar w stylu konsoli trenera: sekcje, pozycje z podtytułem,
    #    aktywna podświetlona obwódką (wzór: screeny AthleteHub, 2026-08-30;
    #    bez emotek — decyzja Filipa) ──────────────────────────────────────
    import vald.store as _store
    mode = st.session_state.setdefault("app_mode", "home")
    if mode == "tests" and _store.tylko_plany():
        mode = st.session_state["app_mode"] = "home"
    # Menu musi mieć te same pozycje co powłoka — inaczej po wejściu
    # w Performance testing znikają „Baza ćwiczeń" i „Podopieczni"
    # i nie da się do nich wrócić inaczej niż przez Start (Filip 2026-09-03).
    _trening = [("training", "Training Plans", ""),
                ("exlib", "Baza ćwiczeń", "")]
    if not _store.tylko_plany():
        _trening.append(("tests", "Performance testing", ""))
    _NAV = [("WORKSPACE", [("home", "Start", "")]),
            ("TRENING", _trening),
            ("ZAWODNICY", [("athletes", "Podopieczni", "")])]
    with st.sidebar:
        # wygląd menu: vald/wyglad.py (taki sam jak w powłoce)
        st.html(wyglad.menu(mode, bool(st.session_state.get("navtools_otw"))))
        if st.button("**Athletic**\n\n**Performance Hub**", key="marka", use_container_width=True):
            st.session_state["app_mode"] = "home"
            st.rerun()
        for _sekcja, _pozycje in _NAV:
            st.markdown(f"<div class='rsek'>{_sekcja}</div>", unsafe_allow_html=True)
            for _m, _tytul, _pod in _pozycje:
                if st.button(f"**{_tytul}**\n\n{_pod}", key=f"nav_{_m}",
                             use_container_width=True):
                    # klik w moduł wraca tam, gdzie w nim byłem (Filip
                    # 2026-09-05: „zostajesz w tym samym momencie") — otwarty
                    # plan zamyka dopiero „← Plany" na jego ekranie. Podopieczni
                    # zawsze od listy (Filip 2026-12-23)
                    if _m == "athletes":
                        st.session_state.pop("profil_osoby", None)
                    st.session_state["app_mode"] = _m
                    st.rerun()
            # TOOLS zaraz pod Podopiecznymi, przed Pomocą — jak w powłoce
            # (Filip 2026-10-16: na dole długiej strony trzeba było przewijać);
            # rozwijana lista, start zwinięta (Filip 2026-10-17: będzie ich więcej)
            if _sekcja == "ZAWODNICY":
                from vald.shell import _narzedzia, _sciaga_duza
                _tools = _narzedzia()
                if _tools:
                    _otw = bool(st.session_state.get("navtools_otw"))
                    if st.button("Tools", key="navtools_tog",
                                 use_container_width=True):
                        st.session_state["navtools_otw"] = not _otw
                        st.rerun()
                    for _n in (_tools if _otw else []):
                        # ten sam format etykiety co reszta menu (pogrubiona nazwa)
                        if st.button(f"**{_n['tytul']}**\n\n", key=f"nav_tool_{_n['id']}",
                                     use_container_width=True):
                            _sciaga_duza(_n["id"])

    # Jeśli ostatni pull się nie powiódł — pokaż dialog z logiem (zamiast
    # rozszerzonego st.expander który rozsuwał layout)
    if st.session_state.pop("_last_pull_failed", False):
        log = st.session_state.get("_last_pull_log", "(brak outputu)")
        _pull_log_dialog(log)

    # Otwarcie zawodnika z gridu empty_state — ustawiamy session_state przed renderem.
    if "_pending_athlete_open" in st.session_state:
        st.session_state["loaded_from_library"] = st.session_state.pop("_pending_athlete_open")
        st.session_state.pop("_pt_odcisk", None)

    # Toast po zapisie profilu (z dialogu dodawania/edycji)
    if "profile_just_saved" in st.session_state:
        saved_name = st.session_state.pop("profile_just_saved")
        st.success(f"✅ Profil **{saved_name}** zapisany")

    # Auto-pivot dla nowo dodanego zawodnika — pobiera jego historyczne testy
    # z VALD CSV bez ręcznego klikania Quick refresh.
    if "_pending_pivot_for" in st.session_state:
        pivot_name = st.session_state.pop("_pending_pivot_for")
        with st.spinner(
            f"Pobieram testy {pivot_name} z VALD…"
        ):
            success, log = _run_pivot_and_import(pivot_name)
        if success:
            # Po imporcie — od razu otwórz dashboard zawodnika
            st.session_state["_pending_athlete_open"] = pivot_name
            st.success(f"✅ Pobrałem testy {pivot_name}. Otwieram dashboard…")
            st.rerun()
        elif "brak kandydatów w VALD" in log:       # nowa osoba, której na platformach jeszcze nie było: od razu jej ekran
            st.session_state["_pending_athlete_open"] = st.session_state["_poza_vald"] = pivot_name
            st.rerun()
        else:
            st.error(f"❌ Auto-import testów {pivot_name} nieudany.")
            with st.expander("Log", expanded=True):
                st.code(log or "(brak outputu)", language="text")

    # biblioteka zmienia się też pod otwartym profilem („Sync teraz”, import w tle, druga karta)
    if st.session_state.get("loaded_from_library"):
        odcisk = (st.session_state["loaded_from_library"],
                  LIBRARY_PATH.stat().st_mtime_ns if LIBRARY_PATH.exists() else None)
        if st.session_state.get("_pt_odcisk") != odcisk:
            data = get_athlete_data(odcisk[0])
            st.session_state["data"] = data if data is not None and not data.empty else None
            st.session_state["_pt_odcisk"] = odcisk
    df: pd.DataFrame | None = st.session_state.get("data")
    if df is None or df.empty:
        selected_name = st.session_state.get("loaded_from_library")
        if selected_name:
            _render_profile_only_state(selected_name)
        else:
            _show_empty_state()
        return

    _render(df)


def _render_profile_only_state(name: str) -> None:
    """Widok zawodnika który ma profil ale jeszcze nie ma testów.
    Spójny z głównym widokiem athlete — używa nowy hero (jak po dodaniu testów)."""
    # Hero z avatar/identity (taki sam jak dla zawodników z testami)
    _render_athlete_hero(name, df=None, athlete_col=None, splits=None)
    if _testy_z_planu(name):
        st.rerun()
    st.info("Brak testów." + (f" W VALD nie ma osoby „{name}”." if st.session_state.get("_poza_vald") == name else ""))
    if st.button("Wpisz test", key="btn_wpisz_test"):
        _otworz_wpisz_test(name)


_PER_ATHLETE_STATE_PREFIXES = (
    "selected_day_", "selected_series_", "selected_skok_",  # picker state per test type
    "asym_day_",  # stary asymmetry day picker (removed), prefix kept dla cleanup
    "asym_section_day_picker_",  # NEW: selectbox dnia w sekcji Asymmetry
    "confirm_del_top_", "confirm_delete_", "empty_confirm_del_",
    "confirm_del_hero_",  # 2-step delete w nowym hero (APH v2)
    "_profile_dialog_",  # NORMS dialog content cache
)

_PER_ATHLETE_STATE_KEYS = (
    "data", "loaded_from_library", "data_max", "data_avg",
    "uploaded_max", "uploaded_avg",
)


def _clear_per_athlete_state() -> None:
    """Usuń ze session_state wszystkie klucze powiązane z aktualnym zawodnikiem.
    Bez tego selectboxy w pickerze i confirmacje delete'a wyciekają między widokami."""
    prefixed = [
        k for k in list(st.session_state.keys())
        if k.startswith(_PER_ATHLETE_STATE_PREFIXES)
    ]
    for k in prefixed + list(_PER_ATHLETE_STATE_KEYS):
        st.session_state.pop(k, None)


def _nazwa_csv(name: str) -> str:
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in str(name))


def _delete_athlete_csv(name: str) -> None:
    """Usuń CSV zawodnika z ~/Desktop/vald-api/data/dashboard_csv/.
    Bez tego przy następnym auto-imporcie CSV wraca do library jako zombie.
    Nazwa pliku MUSI być sanitizowana TAK SAMO jak w api_to_dashboard.py
    (znaki spoza [alnum, spacja, -, _] → '_'), inaczej unlink mija plik dla
    imion z np. ':' lub '/'. Próbujemy też raw name (legacy pliki)."""
    csv_dir = _VALD_API_DATA_DIR / "dashboard_csv"
    if not csv_dir.exists():
        return
    for fname in {f"{_nazwa_csv(name)}.csv", f"{name}.csv"}:
        candidate = csv_dir / fname
        if candidate.exists():
            try:
                candidate.unlink()
            except OSError:
                pass


def _vald_sync_menu(relative: str) -> None:
    """Sync z VALD API (data ostatniej synchronizacji, Sync teraz, Full re-pull,
    log) — w górnym pasku listy zawodników i w nagłówku profilu."""
    st.caption(f"Ostatnia synchronizacja VALD: {relative}")
    if st.button(
        "⟳ Sync teraz",
        key="btn_refresh_vald_api",
        use_container_width=True,
    ):
        with st.spinner("Sync z VALD API…"):
            success, log = _run_vald_api_refresh(full=False)
        st.session_state["_last_pull_log"] = log
        if success:
            dymek("Sync OK", icon="✅")
        else:
            st.session_state["_last_pull_failed"] = True
        st.rerun()
    if st.button(
        "Full re-pull (historia, ~1–5 min)",
        key="btn_full_sync_vald_api",
        use_container_width=True,
    ):
        with st.spinner("Full re-pull VALD… ~1–5 min."):
            success, log = _run_vald_api_refresh(full=True)
        st.session_state["_last_pull_log"] = log
        if success:
            dymek("Full re-pull OK", icon="✅")
        else:
            st.session_state["_last_pull_failed"] = True
        st.rerun()
    if st.session_state.get("_last_pull_log"):
        if st.button("Pokaż log ostatniego pulla",
                     key="btn_show_pull_log",
                     use_container_width=True):
            _pull_log_dialog(st.session_state["_last_pull_log"])


def _render_back_button() -> None:
    """← do gridu wszystkich zawodników. Kompaktowy, bez rozpychania banera."""
    if st.button(":material/arrow_back:", key="btn_back_to_grid", help="Zawodnicy",
                 type="tertiary"):
        _clear_per_athlete_state()
        st.rerun()


# ─────────────────────────────────────────────────────────────────────────────
# APH v2 — Hero atlety (Faza 2 redesign)
# ─────────────────────────────────────────────────────────────────────────────

_APH_AMARK_INLINE_SVG = """
<svg viewBox='0 0 200 200' width='28' height='28' aria-hidden='true'>
  <polygon points='100,18 188,182 152,182 100,80 48,182 12,182' fill='#F2EFE8'/>
  <rect x='56' y='128' width='88' height='14' fill='#0E0E10'/>
  <rect x='56' y='128' width='88' height='4' fill='#B54A32'/>
</svg>
"""


def _get_initials(name: str) -> str:
    """'Filip Dąbrowski' → 'FD'. Bezpieczne dla single-name i pustych."""
    parts = [p for p in (name or "").strip().split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _athlete_activity_status(
    df: pd.DataFrame | None,
) -> tuple[str, int | None]:
    """Status atlety na podstawie dni od ostatniego testu.
    active: ≤14d, stale: 15-30d, overdue: >30d. Zwraca (status, days_since)."""
    if df is None or df.empty:
        return "unknown", None
    date_col = next((c for c in DATE_CANDIDATES if c in df.columns), None)
    if not date_col:
        return "unknown", None
    try:
        last = pd.to_datetime(df[date_col], errors="coerce").max()
        if pd.isna(last):
            return "unknown", None
        days = int((pd.Timestamp.now().normalize() - last.normalize()).days)
    except Exception:
        return "unknown", None
    if days <= 14:
        return "active", days
    if days <= 30:
        return "stale", days
    return "overdue", days


def _profil_w_podopiecznych(name: str) -> str | None:
    """Nazwa, pod którą osoba z testów stoi na liście Podopiecznych; None, gdy jej tam nie ma (np. ukryta)."""
    profil = podpiete(load_profiles()).get(name, name)
    return profil if profil in _all_names() else None


def _render_athlete_hero(
    name: str,
    df: pd.DataFrame | None,
    athlete_col: str | None = None,
    splits: dict | None = None,
):
    """Hero atlety w stylu mockupu (docs/design/cmj-mockup.png).
    Utility row (brand + breadcrumb + status) + hero row (back + avatar +
    identity + actions). Reużywa istniejących callbacków (back, edit, delete,
    norms). Brakujące pola profilu (age/height/weight/squad/code) pomija
    — pokażemy tylko to co mamy w danych."""
    profile = get_profile(name) or {}
    initials = _get_initials(name)
    sport = (profile.get("sport") or "").strip()
    status, days_since = _athlete_activity_status(df)
    status_label_map = {
        "active": "Active",
        "stale": f"Stale · {days_since}d" if days_since is not None else "Stale",
        "overdue": f"Overdue · {days_since}d" if days_since is not None else "Overdue",
        "unknown": "—",
    }
    status_label = status_label_map[status]

    # Minimalistyczny nagłówek (Filip 2026-10-25): mały avatar z kropką
    # statusu, imię i sport w jednej linii, akcje jako ikony. Status „Active”
    # to sama zielona kropka; przy zaległym teście krótki szary dopisek.
    meta = [sport] if sport else []
    for k_, suf in (("age", " lat"), ("height_cm", " cm"), ("weight_kg", " kg")):
        v_ = profile.get(k_) or profile.get(k_.split("_")[0])
        if v_:
            meta.append(f"{v_}{suf}")
    zaleglosc = ""
    if status in ("stale", "overdue") and days_since is not None:
        zaleglosc = f"ostatni test {days_since} dni temu"
    st.markdown(
        "<style>"
        ".stApp .aphx{display:flex;align-items:center;gap:14px;min-width:0}"
        ".stApp .aphx-id{display:flex;flex-direction:column;gap:3px;min-width:0}"
        # więcej miejsca w nagłówku (Filip 2026-10-26: „jest za mało przestrzeni”)
        ".stApp .st-key-aph_hero{padding:14px 20px !important;margin-bottom:0 !important;"
        "box-shadow:var(--aph-cien) !important}"
        # ujemny margines Streamlita ucinał awatar i podpis na dole karty
        ".stApp .st-key-aph_hero [data-testid='stMarkdownContainer']{margin-bottom:0 !important}"
        # grupy ikon zajmowały po 266 px (flex 1 1 128px na wrapperze) i spychały
        # imię na środek — wrappery tylko na szerokość ikon, imię bierze resztę
        ".stApp .st-key-aph_hero>[data-testid='stLayoutWrapper']{flex:0 0 auto !important;"
        "width:auto !important}"
        ".stApp .st-key-aph_hero>[data-testid='stLayoutWrapper']:has(.st-key-aph_hero_actions)"
        "{margin-left:auto !important}"
        ".stApp .st-key-aph_hero>[data-testid='stElementContainer']{flex:0 1 auto !important;"
        "min-width:0 !important;width:auto !important}"
        ".stApp .st-key-aph_hero_trener,.stApp .st-key-aph_hero_trener>*{width:auto !important}"
        ".stApp .st-key-aph_hero_trener button{min-height:36px !important;padding:0 14px !important;"
        "border-radius:10px !important;white-space:nowrap}"
        ".stApp .st-key-aph_hero_trener button p{font-size:13.5px !important;font-weight:600 !important}"
        # żółty jak kafelek „Performance testing” na profilu: ta sama droga w drugą stronę
        ".stApp .st-key-btn_do_profilu button{border-color:color-mix(in srgb,#f2c230 48%,var(--aph-line)) !important;"
        "background:color-mix(in srgb,#f2c230 13%,var(--aph-card)) !important}"
        ".stApp .st-key-btn_do_profilu button:hover{border-color:#f2c230 !important;"
        "background:color-mix(in srgb,#f2c230 20%,var(--aph-card)) !important}"
        ".stApp .st-key-aph_hero_nav{gap:2px !important}"
        ".stApp .st-key-aph_hero_actions{gap:8px !important}"
        ".stApp .aphx-av{position:relative;width:44px;height:44px;border-radius:13px;"
        "background:var(--aph-ini);color:var(--aph-ini-t) !important;display:grid;place-items:center;"
        "font-family:var(--aph-text);font-weight:700;font-size:15px;flex:0 0 44px}"
        ".stApp .aphx-dot{position:absolute;right:-3px;top:-3px;width:12px;height:12px;"
        "border-radius:99px;border:2px solid var(--aph-card);background:#3BA776}"
        ".stApp .aphx-dot.stale,.stApp .aphx-dot.overdue{background:var(--aph-faint)}"
        ".stApp .aphx-dot.unknown{display:none}"
        ".stApp .aphx-name{font-family:var(--aph-text);font-weight:800;font-size:28px;letter-spacing:-0.015em;"
        "color:var(--aph-ink) !important;line-height:1.1}"
        ".stApp .aphx-meta{font-size:12.5px;color:var(--aph-dim) !important}"
        "@media (max-width:900px){.stApp .aphx-name{font-size:22px}}"
        "@media (max-width:640px){"
        ".stApp .aphx-av{width:38px;height:38px;flex-basis:38px}"
        # telefon: ikony w jednym rzędzie, pod nimi imię
        ".stApp .st-key-aph_hero>[data-testid='stElementContainer']{order:3;flex:1 1 100% !important}"
        ".stApp .st-key-aph_hero>[data-testid='stLayoutWrapper']:has(.st-key-aph_hero_trener){order:4}}"
        ".stApp .st-key-aph_hero_nav button,.stApp .st-key-aph_hero_actions button{width:36px !important;"
        "height:36px !important;min-height:0 !important;padding:0 !important;justify-content:center !important;"
        "border-radius:10px !important;border:1px solid var(--aph-line) !important;"
        "background:transparent !important;box-shadow:none !important}"
        ".stApp .st-key-aph_hero_nav button{border-color:transparent !important}"
        ".stApp .st-key-aph_hero_nav button:hover,.stApp .st-key-aph_hero_actions button:hover{"
        "background:var(--aph-tint) !important;border-color:var(--aph-line-h) !important}"
        ".stApp .st-key-aph_hero_actions [data-testid='stPopover']>div{border:0 !important;"
        "background:transparent !important;box-shadow:none !important}"
        ".stApp .st-key-aph_hero_actions [data-testid='stPopoverButton']>div:last-child:not(:first-child)"
        "{display:none}"
        # kontener nie przyjmuje width="content" — szerokość grup z CSS
        ".stApp .st-key-aph_hero_actions,.stApp .st-key-aph_hero_nav{flex:0 0 auto !important;"
        "width:auto !important;flex-wrap:nowrap !important}"
        ".stApp .st-key-aph_hero_actions{margin-left:auto !important}"
        "</style>",
        unsafe_allow_html=True,
    )
    # jeden elastyczny rząd: nawigacja | imię | ikony — przy wąskim ekranie
    # ikony przechodzą całą grupą pod imię zamiast łamać się po dwie
    # (Filip 2026-10-25: „rozjeżdża się”)
    with st.container(key="aph_hero", horizontal=True, vertical_alignment="center", gap="small"):
        with st.container(key="aph_hero_nav", horizontal=True,
                          vertical_alignment="center", gap="small"):
            if st.button(":material/home:", key="pt_back_home", help="Start",
                         type="tertiary"):
                st.session_state["app_mode"] = "home"
                st.rerun()
            _render_back_button()
        # treść osobno: kontener z <style> apka chowa (:has(style))
        st.markdown(
            f"<div class='aphx'><span class='aphx-av'>{initials}"
            f"<i class='aphx-dot {status}' title='{status_label}'></i></span>"
            f"<span class='aphx-id'><span class='aphx-name'>{name}</span>"
            f"<span class='aphx-meta'>{' · '.join(meta + ([zaleglosc] if zaleglosc else []))}</span></span>"
            "</div>",
            unsafe_allow_html=True, width="stretch",
        )
        with st.container(key="aph_hero_trener"):       # przycisk wstawia _pt_widok, gdy z testów wychodzą zalecenia
            trener = st.container(horizontal=True, gap="small")
            # do profilu z planami bez szukania osoby w Podopiecznych (Filip 2026-12-29)
            profil = _profil_w_podopiecznych(name)
            if profil and trener.button("Profil i plany →", key="btn_do_profilu"):
                if st.session_state.get("profil_osoby") != profil:      # inna osoba niż ostatnio: od przeglądu, jak z listy
                    (st.session_state.get("shell_exview") or {}).pop("profTab", None)
                st.session_state["profil_osoby"] = profil
                st.session_state["app_mode"] = "athletes"
                st.rerun()
        with st.container(key="aph_hero_actions", horizontal=True,
                          vertical_alignment="center", gap="small"):
            if st.button(":material/edit:", key=f"btn_edit_hero_{name}", help="Edytuj profil"):
                _athlete_profile_dialog(name)
            if st.button(":material/print:", key=f"btn_report_hero_{name}", help="Drukuj PDF"):
                _report_dialog(name)
            if _VALD_API_ROOT.exists():
                with st.popover(":material/sync:", help="Synchronizacja VALD"):
                    _ls = _last_api_pull_at()
                    _vald_sync_menu(_humanize_since(_ls) if _ls is not None else "brak pulla")
            # wybrana pozycja zamyka menu: przesunięte o jeden element to dla Streamlita nowe menu
            if any(st.session_state.get(k) for k in ("btn_normy", "btn_wpisz_test_menu", "btn_notatka", "btn_usun_dzien")):
                st.session_state["_menu_nr"] = st.session_state.get("_menu_nr", 0) + 1
            if st.session_state.get("_menu_nr", 0) % 2:
                st.empty()
            with st.popover(":material/more_horiz:", help="Więcej"):
                sekcje = _normy_sekcje(splits or {})
                if sekcje and st.button("Normy", key="btn_normy", use_container_width=True):
                    st.session_state["_profile_dialog_splits"] = _normy_proby(name, splits)
                    _athlete_profile_view_dialog(sekcje)
                if splits:
                    if st.button("Wpisz test", key="btn_wpisz_test_menu", use_container_width=True):
                        _otworz_wpisz_test(name)
                    if st.button("Notatka", key="btn_notatka", use_container_width=True):
                        _test_note_dialog(name, splits)
                # także bez testów: ostatni skasowany dzień przywraca się w tym samym oknie
                if st.button("Usuń dzień testowy", key="btn_usun_dzien", use_container_width=True):
                    _usun_dzien_dialog(name, splits or {})
                _render_hero_delete_button(name)
    return trener


def _pt_nowsze(name: str) -> str | None:
    """Dzień testów, które są w pullach VALD, a nie ma ich w bibliotece."""
    from vald import pt_dane
    try:
        return pt_dane.nowsze_w_vald(name)
    except Exception:                  # np. pull właśnie się zapisuje — panel rysuję i tak
        logging.getLogger("vald.pt").exception("nowsze testy w VALD: %s", name)
        return None


def _pt_czeka(name: str, dane: dict) -> list:
    """Dni z próbą, która odstaje: na link podopiecznego wchodzą dopiero po przeglądzie na czacie
    (tools/pt_osoba.py --nowe … --przejrzane). Bez tej informacji nikt by nie wiedział, że czekają."""
    from vald import library, pt_dane
    try:
        return sorted(pt_dane.do_sprawdzenia(name, dane)) if library.LIBRARY_DIR == library._LOCAL_DIR else []
    except Exception:                  # panel rysuję i tak
        logging.getLogger("vald.pt").exception("dni do sprawdzenia: %s", name)
        return []


_PROB_RECZNIE = 5       # pól na próby w jednym wierszu okna „Wpisz test”; dzień z większą liczbą prób ma ich tyle, ile trzeba


def _testy_z_planu(name: str) -> int:
    """Testy, które podopieczny wpisał w planie na telefonie, wchodzą do biblioteki. Zwraca liczbę nowych prób."""
    from vald import testy_reczne
    try:
        return testy_reczne.z_planu(name, get_all_plans())
    except Exception:               # bez sieci zostaje to, co już jest w bibliotece
        logging.getLogger("vald.pt").exception("testy z planu: %s", name)
        return 0


@st.dialog("Wpisz test", width="large")
def _okno_wpisz_test(name: str) -> None:
    """Skok w dal, próba po próbie. Data z zapisanym już testem wczytuje jego próby do poprawienia."""
    from vald import testy_reczne
    dzien = st.session_state.get("wpisz_test_data", pd.Timestamp.now().date())
    dzien = dzien.isoformat() if dzien else ""
    byly, pola = testy_reczne.dni(name).get(dzien) or {}, {}
    # wpisane, a niezapisane próby zostają przy zmianie daty na dzień bez testu
    robocze = st.session_state.setdefault("_wpisz_test_robocze", {})
    wiersze = (("BJ", "", "Broad Jump"), ("SLBJ", "L", "SL Broad Jump · lewa"), ("SLBJ", "P", "SL Broad Jump · prawa"))
    sa = {(typ, noga): [f"{x:g}".replace(".", ",") for x in ((byly.get(typ) or {}).get(noga) if noga else byly.get(typ)) or []]
          for typ, noga, _ in wiersze} if byly else robocze
    ile_prob = max([_PROB_RECZNIE, *map(len, sa.values())])
    uklad = [2] + [1] * ile_prob
    for k, i in zip(st.columns(uklad)[1:], range(1, ile_prob + 1)):
        k.markdown(f"Próba {i}")
    for typ, noga, nazwa in wiersze:
        cm = [*(sa.get((typ, noga)) or []), *[""] * ile_prob]
        kol = st.columns(uklad, vertical_alignment="center")
        kol[0].markdown(nazwa)
        pola[typ, noga] = [k.text_input(f"{nazwa}, próba {i + 1}", value=cm[i], placeholder="cm", label_visibility="collapsed",
                                        key=f"wpisz_test_{dzien}_{typ}{noga}_{i}") for i, k in enumerate(kol[1:])]
    if not byly:
        robocze.update(pola)
    # data na górze okna, w kodzie strony za próbami: okno ustawia kursor w pierwszym polu, a z datą rozwijało kalendarz na próby
    st.html('<style>[role="dialog"] .st-key-wpisz_test_data{order:-1}</style>')
    st.date_input("Data testu", value="today", max_value="today", format="DD.MM.YYYY", key="wpisz_test_data")
    if not dzien:
        return
    if st.button("Zapisz", type="primary", key="wpisz_test_zapisz"):
        try:
            ile = testy_reczne.wpisz(name, dzien, {"BJ": pola["BJ", ""], "SLBJ": {n: pola["SLBJ", n] for n in "LP"}})
        except (ValueError, OSError) as e:
            st.error(f"Nie zapisałem: {e}")
        else:
            if ile or byly:                 # wyczyszczone pola usuwają test z tego dnia
                robocze.clear()
                st.rerun()
            st.error("Wpisz choć jedną próbę.")


def _otworz_wpisz_test(name: str) -> None:
    st.session_state.pop("_wpisz_test_robocze", None)       # liczby z poprzedniego otwarcia, może innej osoby
    _okno_wpisz_test(name)


def _pt_widok(name: str, trener) -> None:
    """Testy zawodnika (views/pt_panel) — jedyny widok wyników (Filip 2026-12-23)."""
    from vald import pt_dane, testy_reczne, wyglad, zalecenia
    from views.pt_panel import pt_panel
    if _testy_z_planu(name):
        st.rerun()                      # nagłówek strony ma już datę nowego testu
    reczne = bool(testy_reczne.dni(name))
    try:
        sex = _current_athlete_sex()
        dane = pt_dane.zbuduj(
            name, strefy_rsi=_get_rsi_zones(sex), strefy_eur=EUR_ZONES,
            strefy_dsi=DSI_ZONES, plec={"male": "M", "female": "K"}.get(sex.lower()),
            notatki=(get_profile(name) or {}).get("test_notes"),
        )
        dane = {**dane, "trener": zalecenia.dla_trenera(dane)}
        sygnatura = pt_dane.sygnatura(dane)
    except Exception:
        logging.getLogger("vald.pt").exception("widok testów: %s", name)
        st.error("Nie udało się pokazać testów.")
        with st.expander("Log"):
            st.code(traceback.format_exc(), language="text")
        return

    nowsze = _pt_nowsze(name)
    # import testu nie dał (np. na czarnej liście) — do następnego pulla nie pytać w kółko
    wczytane, pull = st.session_state.setdefault("_pt_wczytane", {}), (nowsze, _last_api_pull_at())
    if nowsze and wczytane.get(name) != pull:
        with st.container(key="pt_wczytaj", horizontal=True,
                          vertical_alignment="center", gap="small"):
            st.markdown(f"W VALD: testy z {nowsze[8:10]}.{nowsze[5:7]}", width="content")
            wczytaj = st.button("Wczytaj", key="btn_pt_wczytaj")
        if wczytaj:
            przed = pt_dane.id_testow(name)
            with st.spinner("Wczytuję testy z VALD…"):
                ok, log = _run_pivot_and_import(name)
            if ok and "❌ Auto-import error" not in log:
                zostalo = _pt_nowsze(name)
                if zostalo == nowsze:
                    wczytane[name] = pull
                if zostalo != nowsze or pt_dane.id_testow(name) - przed:      # testy naprawdę doszły
                    st.session_state["_pending_athlete_open"] = name
                    st.rerun()
            st.error("Nie udało się wczytać testów.")
            with st.expander("Log"):
                st.code(log or "(brak outputu)", language="text")

    if czeka := _pt_czeka(name, dane):
        with st.container(key="pt_czeka"):
            st.markdown("Do sprawdzenia na czacie: testy z " + ", ".join(f"{d[8:10]}.{d[5:7]}" for d in czeka)
                        + ". Na linku jeszcze ich nie ma.")

    if not dane["testy"]:
        st.info("Brak testów.")
        return
    # ?tab=CMJ (skonsumowane w main) → trasa startowa panelu
    tab = st.session_state.pop("_pending_tab", None)
    tab = {"HOP": "HJ"}.get(tab, tab)
    if tab in dane["testy"]:
        st.session_state["_pt_start"] = (name, f"#/test/{tab}/wyniki", str(time.time_ns()))
    # zalecenia z testów: przycisk obok imienia i nazwiska (Filip 2026-12-25)
    if any(dane["trener"].values()) and trener.button("Dla trenera", key="btn_dla_trenera"):
        st.session_state["_pt_start"] = (name, "#/trener", str(time.time_ns()))
    if reczne and trener.button("Wpisz test", key="btn_wpisz_test"):
        _otworz_wpisz_test(name)
    start = st.session_state.get("_pt_start") or ("", None, "")
    start = start if start[0] == name else ("", None, "")
    # pasek przewijania zawsze na miejscu: gdy raz był, a raz nie, panel przy oknie ~880 px przełączał układ w kółko
    st.html('<style>.stApp [data-testid="stMain"]{overflow-y:scroll}</style>')
    ev = pt_panel(dane, sygnatura=sygnatura, start=start[1], nonce=start[2], tryb=wyglad.tryb(),
                  key="pt_panel_" + re.sub(r"\W+", "_", name))
    # komponent zwraca ostatnią akcję przy każdym przebiegu — wykonać raz na seq
    if (ev and ev.get("akcja") in ("proba", "kafel")
            and ev.get("seq") != st.session_state.get("_pt_seq")):
        st.session_state["_pt_seq"] = ev.get("seq")
        try:
            if ev["akcja"] == "kafel":
                pt_dane.ustaw_kafel(name, str(ev.get("id")), bool(ev.get("ukryty")))
            else:
                pt_dane.ustaw_probe(name, str(ev.get("id")), bool(ev.get("liczona")))
        except (ValueError, OSError) as e:
            st.error(f"Nie zapisałem: {e}")
        else:
            st.rerun()


def _render_hero_delete_button(name: str) -> None:
    """2-step delete dla atlety w hero. Wyodrębnione żeby logika nie duplikowała się."""
    confirm_key = f"confirm_del_hero_{name}"
    if st.session_state.get(confirm_key):
        if st.button(
            "✓ Tak", key=f"btn_del_confirm_hero_{name}",
            use_container_width=True, type="primary",
        ):
            delete_athlete(name)
            delete_profile(name)
            _delete_athlete_csv(name)
            _clear_per_athlete_state()
            st.rerun()
    else:
        if st.button(
            "Usuń zawodnika", key=f"btn_del_hero_{name}",
            use_container_width=True,
            help="Usuń zawodnika (kliknij 2× aby potwierdzić)",
        ):
            st.session_state[confirm_key] = True
            st.rerun()


def _show_empty_state() -> None:
    """Główny ekran startowy — grid kafelków zawodników z opcjami zarządzania."""
    # Performance testing to ekran WYNIKÓW: pokazuje wyłącznie osoby, które
    # mają choć jeden test na platformie (Filip 2026-09-02 — „nawet jak jeden
    # to jest ich profil i testy"). Profile bez testów żyją w Training Plans,
    # który jest główną kategorią strony.
    # Każdy trener widzi tylko swoich zawodników — tak jak w bazie planów
    # (Filip 2026-09-06). Profil bez znacznika trenera należy do Filipa:
    # to dane sprzed rozdzielenia paneli.
    from vald import coaches as _coaches_pt
    _akt_trener = _coaches_pt.current()
    all_athletes = [a for a in get_athletes_summary()
                    if int(a.get("n_tests") or 0) > 0
                    and (coach_of(a["name"]) or "filip") == _akt_trener]

    if not all_athletes:
        # rozróżniamy pustą bazę od „baza pełna, ale nie moi zawodnicy" —
        # inaczej drugi trener dostawał radę, żeby zsynchronizować VALD
        _sa_inni = any(int(a.get("n_tests") or 0) > 0
                       for a in get_athletes_summary())
        if _sa_inni:
            st.info(f"**{_coaches_pt.name(_akt_trener)}** — brak zawodników z testami.")
        else:
            st.info("Brak zawodników w bazie.")
        if st.button("Dodaj zawodnika", type="primary", key="empty_add_athlete_only"):
            _athlete_profile_dialog()
        return

    manage_mode = st.session_state.get("roster_manage_mode", False)
    with st.container(key="aph_lista", horizontal=True, vertical_alignment="center", gap="small"):
        if st.button(":material/home:", key="pt_lista_start", help="Start", type="tertiary"):
            st.session_state["app_mode"] = "home"
            st.rerun()
        st.markdown("<div class='aph-roster-title'>Performance testing</div>",
                    unsafe_allow_html=True, width="content")
        if st.button("\\+ Dodaj zawodnika", type="primary", key="empty_add_athlete"):
            _athlete_profile_dialog()
        if st.button("Gotowe" if manage_mode else "Edycja", key="roster_manage_toggle",
                     type="primary" if manage_mode else "secondary"):
            st.session_state["roster_manage_mode"] = not manage_mode
            # Wyczyść ewentualne wiszące potwierdzenia usunięcia
            for k in [kk for kk in st.session_state
                      if kk.startswith("empty_confirm_del_")]:
                st.session_state.pop(k, None)
            st.rerun()
        if _VALD_API_ROOT.exists():
            with st.popover(":material/sync:", help="Synchronizacja VALD"):
                _ls = _last_api_pull_at()
                _vald_sync_menu(_humanize_since(_ls) if _ls is not None else "brak pulla")

    # Grid 4 kolumny — bardziej zwarty layout (Filip preferuje mniejsze kafle)
    n_cols = 4
    for row_idx in range(-(-len(all_athletes) // n_cols)):
        cols = st.columns(n_cols)
        for c in range(n_cols):
            idx = row_idx * n_cols + c
            if idx >= len(all_athletes):
                continue
            a = all_athletes[idx]
            name = a["name"]
            with cols[c]:
                with st.container(border=True):
                    sport = (get_profile(name) or {}).get("sport") or ""
                    st.markdown(
                        f"<div class='aph-v2-athlete-card-head{'' if manage_mode else ' aph-card-open-mode'}'>"
                        f"<div class='aph-v2-athlete-mini-avatar'>{_get_initials(name)}</div>"
                        f"<div class='aph-v2-athlete-name'>{name}{f'<small>{sport}</small>' if sport else ''}</div>"
                        f"{'' if manage_mode else '<span class=aph-v2-athlete-chevron>›</span>'}</div>",
                        unsafe_allow_html=True,
                    )

                    # Jedno wejście per osoba: Testy. Rozpiski otwiera się
                    # z Training Plans, a nie stąd (Filip 2026-09-02).
                    # Przycisk leży niewidoczny na całym kafelku.
                    # W trybie Manage: Edit + Delete jak dotąd.
                    if not manage_mode:
                        if st.button("Testy", key=f"open_{name}",
                                     use_container_width=True):
                            st.session_state["app_mode"] = "tests"
                            st.session_state["_pending_athlete_open"] = name
                            st.rerun()
                    else:
                        btn_edit, btn_del = st.columns(2)
                        if btn_edit.button("Edytuj", key=f"edit_{name}",
                                           use_container_width=True):
                            _athlete_profile_dialog(name)

                        confirm_key = f"empty_confirm_del_{name}"
                        if st.session_state.get(confirm_key):
                            if btn_del.button("Potwierdź", key=f"del_yes_{name}",
                                              use_container_width=True,
                                              help="Potwierdź usunięcie",
                                              type="primary"):
                                delete_athlete(name)
                                delete_profile(name)
                                _delete_athlete_csv(name)
                                st.session_state.pop(confirm_key, None)
                                st.rerun()
                        else:
                            if btn_del.button("Usuń", key=f"del_{name}",
                                              use_container_width=True,
                                              help="Usuń zawodnika (kliknij 2× żeby potwierdzić)"):
                                st.session_state[confirm_key] = True
                                st.rerun()


def _render(df: pd.DataFrame) -> None:
    athlete_col = find_column(df, ATHLETE_CANDIDATES)
    date_col = find_column(df, DATE_CANDIDATES)
    # Profil wyników węższy niż reszta apki — na szerokim ekranie 1750 px
    # kafelki i wykresy były rozciągnięte (Filip 2026-10-25).
    st.markdown(
        "<style>.main .block-container,[data-testid='stMainBlockContainer'],"
        "[data-testid='block-container']{max-width:1240px !important;}</style>",
        unsafe_allow_html=True,
    )

    # Pojedynczy zawodnik na widok — bez sklejania/porównywania osób.
    # Jeśli wybrany jest profil z biblioteki, filtruj do niego;
    # w przeciwnym razie (np. świeży upload z >1 osobami) pokaż selectbox.
    if athlete_col and athlete_col in df.columns:
        all_names = sorted({
            " ".join(str(n).split())
            for n in df[athlete_col].dropna().astype(str).unique()
            if str(n).strip()
        })
        loaded_name = st.session_state.get("loaded_from_library")
        if loaded_name and loaded_name in all_names:
            chosen_athlete = loaded_name
        elif len(all_names) == 1:
            chosen_athlete = all_names[0]
        elif len(all_names) > 1:
            chosen_athlete = st.selectbox(
                "Zawodnik do podglądu",
                options=all_names,
                key="athlete_focus",
            )
        else:
            chosen_athlete = None
        if chosen_athlete:
            mask = (
                df[athlete_col].astype(str).map(lambda s: " ".join(s.split()))
                == chosen_athlete
            )
            df = df[mask].reset_index(drop=True)

    splits = {k: v for k, v in detect_test_type_df(df).items() if not v.empty}
    if not splits:
        st.warning("Nie udało się rozpoznać typu testu.")
        st.dataframe(df.head(20), use_container_width=True)
        return

    loaded_name = st.session_state.get("loaded_from_library") or (
        " ".join(df[athlete_col].iloc[0].split())
        if athlete_col and athlete_col in df.columns and not df.empty
        else ""
    )
    trener = _render_athlete_hero(
        loaded_name, df=df, athlete_col=athlete_col, splits=splits,
    )
    _render_data_status_banner()

    _pt_widok(loaded_name, trener)

    # Deep-link ?norms=1 — otwórz dialog NORMS od razu (audyt/screeny,
    # linki). Konsumowane raz.
    if (st.query_params.get("norms")
            and not st.session_state.get("_qp_norms_consumed")):
        st.session_state["_qp_norms_consumed"] = True
        try:
            del st.query_params["norms"]
        except Exception:
            pass
        sekcje = _normy_sekcje(splits)
        if sekcje:
            st.session_state["_profile_dialog_splits"] = _normy_proby(loaded_name, splits)
            _athlete_profile_view_dialog(sekcje)


# ─────────────────────────────────────────────────────────────────────────────
# Notatki coacha do testu z konkretnego dnia (per athlete + day)
# ─────────────────────────────────────────────────────────────────────────────

def _dni_testowe(splits: dict[str, pd.DataFrame]) -> list:
    """Dni testowe osoby, najnowszy pierwszy (dzień jak w bibliotece)."""
    return sorted({d for sub in splits.values() if "Date" in sub.columns
                   for d in pd.to_datetime(sub["Date"], errors="coerce").dropna().dt.date}, reverse=True)


@st.dialog("Notatka do dnia testowego", width="medium")
def _test_note_dialog(athlete: str, splits: dict[str, pd.DataFrame]) -> None:
    """Notatka coacha do dnia testowego; pusta po zapisie = usunięta."""
    day = st.selectbox("Dzień", _dni_testowe(splits), format_func=lambda d: f"{d:%d.%m.%Y}",
                       key="dlg_nota_dzien")
    note = st.text_area("Notatka", value=get_test_note(athlete, day), height=160,
                        key=f"dlg_nota_{day}")
    if st.button("Zapisz", type="primary", use_container_width=True, key="dlg_nota_zapisz"):
        save_test_note(athlete, day, note)
        st.rerun()


def _skasuj_testy(name: str, typ: str, dzien: str | None = None) -> int | None:
    """Kasuje testy (jeden dzień albo cały typ) razem z CSV, z którego czyta import.
    None: nic nie skasowane, powód jest na ekranie."""
    try:
        ile = delete_athlete_test_day(name, typ, dzien) if dzien else delete_athlete_test_type(name, typ)
    except (ValueError, OSError) as e:
        st.error(f"Nie usunąłem: {e}")
        return None
    _delete_athlete_csv(name)
    return ile


def _przywroc_dzien(name: str, typ: str, dzien: str) -> tuple[bool, str]:
    """Skasowany dzień wczytuje się z pulli od nowa. Czego import nie oddał, zostaje na liście skasowanych."""
    from vald import pt_dane
    wpisy, log = unblacklist_test_day(name, typ, dzien), ""
    try:
        _, log = _run_pivot_and_import(name)
    finally:
        sa = pt_dane.id_testow(name)
        brak = [w for w in wpisy if w["testId"] not in sa]
        blacklist_tests(brak)
    return not brak, log


@st.dialog("Usuń dzień testowy", width="medium")
def _usun_dzien_dialog(name: str, splits: dict[str, pd.DataFrame]) -> None:
    """Usuwa z biblioteki jeden test z jednego dnia i przywraca skasowane. Pojedynczą próbę wyłącza „nie licz” na wykresie."""
    from vald.pt_dane import NAZWY
    from vald.testy_reczne import TYPY as RECZNE

    def nazwa(t: str) -> str:
        return TEST_LABELS[t].split(" — ")[0] if t in TEST_LABELS else NAZWY[t][3] if t in NAZWY else t

    # reszta testów (ASH, Hamstring, skoki w dal…) siedzi w splits razem, pod „UNKNOWN”
    splits = {**{t: s for t, s in splits.items() if t != "UNKNOWN"},
              **{str(t): s for t, s in (splits["UNKNOWN"].groupby("Test Type") if "UNKNOWN" in splits else ())}}
    typy = sorted((t for t in splits if not splits[t].empty),
                  key=lambda t: ([*ENABLED_TEST_TYPES, *NAZWY].index(t) if t in (*ENABLED_TEST_TYPES, *NAZWY) else 99, t))
    if typy:
        k1, k2 = st.columns(2)
        typ = k1.selectbox("Test", typy, format_func=nazwa, key="dlg_usun_typ")
        day = k2.selectbox("Dzień", _dni_testowe({typ: splits[typ]}), format_func=lambda d: f"{d:%d.%m.%Y}",
                           key=f"dlg_usun_dzien_{typ}")
        if st.button(f"Usuń {nazwa(typ)} z {day:%d.%m.%Y}", type="primary",
                     use_container_width=True, key="dlg_usun_tak"):
            ile = _skasuj_testy(name, typ, day.isoformat())
            if ile is not None:
                dymek(f"Usunięto {day:%d.%m.%Y} ({ile} prób)", icon="✅")
                st.rerun()
    else:
        st.info("Brak testów.")

    try:
        # skoków w dal nie ma w VALD, więc nie ma skąd ich przywrócić: wpisuje się je od nowa w „Wpisz test”
        skasowane = [x for x in get_deleted_test_days(name) if x[1] not in RECZNE]
    except ValueError as e:
        st.error(f"Nie pokażę skasowanych: {e}")
        return
    if skasowane:
        st.caption("Skasowane")
    for dzien, typ in skasowane:
        kiedy = f"{pd.Timestamp(dzien):%d.%m.%Y}"
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"{nazwa(typ)} · {kiedy}")
            przywroc = st.button("Przywróć", key=f"dlg_przywroc_{typ}_{dzien}")
        if przywroc:
            with st.spinner("Przywracam…"):
                wrocil, log = _przywroc_dzien(name, typ, dzien)
            if wrocil:
                dymek(f"Przywrócono {kiedy}", icon="✅")
                st.rerun()
            st.error("Nie udało się przywrócić.")
            with st.expander("Log"):
                st.code(log or "(brak outputu)", language="text")


def _signed_asym_mean_per_day(
    sub: pd.DataFrame, mcol: str, date_col: str | None,
) -> pd.Series:
    """Mean SIGNED asymetrii per dzień (bez abs() — żeby widać L/P direction).
    Używane dla asymmetry_bipolar_trend chart w expander trendów."""
    if not date_col or date_col not in sub.columns or mcol not in sub.columns:
        return pd.Series(dtype=float)
    d = sub[[date_col, mcol]].copy()
    d[mcol] = pd.to_numeric(d[mcol], errors="coerce")
    if pd.api.types.is_datetime64_any_dtype(d[date_col]):
        d["_day"] = d[date_col].dt.date
    else:
        d["_day"] = pd.to_datetime(d[date_col], errors="coerce").dt.date
    d = d.dropna(subset=["_day", mcol])
    if d.empty:
        return pd.Series(dtype=float)
    per_day = d.groupby("_day")[mcol].mean().sort_index()
    per_day.index = pd.to_datetime(per_day.index)
    return per_day


DJ_DROP_HEIGHT_COL = "Drop Height"


def _dj_height_series(df: pd.DataFrame) -> pd.Series:
    """Wysokość spadania DJ w cm — kolumna 'Drop Height' wpisywana w VALD
    przy teście. Wartości <5 to błędne wpisy (metry zamiast cm / brak) → NaN.
    RSI z różnych wysokości NIE jest porównywalne — stąd grupowanie."""
    if DJ_DROP_HEIGHT_COL not in df.columns:
        return pd.Series(index=df.index, dtype=float)
    from vald import pt_dane                    # ta sama reguła co w panelu
    s = pd.Series([pt_dane.wpisana_skrzynia(h, spad) for h, spad in zip(
        pt_dane._liczby(df, DJ_DROP_HEIGHT_COL), pt_dane._liczby(df, "Effective Drop"))], index=df.index, dtype=float)
    return s.where(s >= 5).round()


def _dj_height_label(h) -> str:
    """'30 cm' / '? cm' (gdy wysokość nie była wpisana w VALD)."""
    return f"{int(h)} cm" if pd.notna(h) else "? cm"


def _dj_height_groups(df: pd.DataFrame) -> list[tuple[object, pd.DataFrame]]:
    """Grupy (wysokość, sub_df) sortowane rosnąco po wysokości; NaN (niewpisana)
    na końcu jako osobna grupa."""
    h = _dj_height_series(df)
    groups: list[tuple[object, pd.DataFrame]] = []
    for hv in sorted(h.dropna().unique()):
        groups.append((hv, df[h == hv]))
    if h.isna().any():
        groups.append((float("nan"), df[h.isna()]))
    return groups


# Metryki RSAIP — te same co IMTP performance, ale każda pokazywana per noga
# (L|R obok siebie). Format: (col_name, label, unit, decimals)
RSAIP_TILE_METRICS: list[tuple[str, str, str, int]] = [
    ("Peak Vertical Force",       "Peak Force",          "N",     0),
    ("Peak Vertical Force / BW",  "Peak Force / BW",     "× BW",  2),
    ("Force at 100ms / BM",       "Force @ 100ms / BM",  "N/kg",  1),
    ("Force at 200ms / BM",       "Force @ 200ms / BM",  "N/kg",  1),
    ("RFD - 100ms",               "RFD @ 100ms",         "N/s",   0),
    ("RFD - 200ms",               "RFD @ 200ms",         "N/s",   0),
]


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _render_data_status_banner() -> None:
    """Mała informacja co zostało wczytane — MAX / AVG / oba (tylko świeży upload)."""
    has_max = bool(st.session_state.get("uploaded_max"))
    has_avg = bool(st.session_state.get("uploaded_avg"))

    if has_max and has_avg:
        st.success(
            "✅ Wczytane: **MAX** (Performance) **+** **AVG** (Strategy / Asymmetry)."
        )
    elif has_avg and not has_max:
        st.warning(
            "📌 Wczytany tylko **AVG** — wartości performance (Jump Height, RSI-mod, "
            "Peak Power…) są **uśrednione** i zaniżone vs peak."
        )
    elif has_max and not has_avg:
        st.warning(
            "📌 Wczytany tylko **MAX** — metryki strategy (Contraction Time, "
            "CM Depth…) i asymetrie pokazują skrajne wartości, mogą być "
            "**niereprezentatywne**."
        )


def _best_pb_for(
    splits: dict[str, pd.DataFrame], test_type: str, label: str,
) -> tuple[float, str] | None:
    """Najlepsza (peak) wartość metryki danego test_type ze wszystkich sesji."""
    sub = splits.get(test_type)
    if sub is None or sub.empty:
        return None
    all_metrics = METRICS_BY_TEST.get(test_type, [])
    m = next((x for x in all_metrics if x.label == label), None)
    if m is None:
        return None
    col = match_column(sub, m)
    if not col:
        return None
    vals = pd.to_numeric(sub[col], errors="coerce").dropna()
    if vals.empty:
        return None
    best = float(vals.max()) if m.higher_better else float(vals.min())
    return best, m.unit


def _render_pb_tiles(pbs: list[tuple[str, float, str, int]]) -> None:
    if not pbs:
        return
    cols = st.columns(len(pbs))
    for col_ui, (label, val, unit, decimals) in zip(cols, pbs):
        unit_str = f"{unit}" if unit else ""
        with col_ui:
            st.markdown(
                f"<div class='aph-pb-tile'>"
                f"<span class='aph-pb-label'>{label}</span>"
                f"<div class='aph-pb-value'>{val:.{decimals}f}"
                f"<span class='aph-pb-unit'>{unit_str}</span></div>"
                f"</div>",
                unsafe_allow_html=True,
            )


def _render_rsi_zone_table(
    best_rsi: float, mean_rsi: float,
    mean_label: str = "Best Mean RSI (top 5/test)",
) -> None:
    """Tabela referencyjna RSI z osadzonymi Best RSI i Mean RSI w odpowiednich strefach.
    Strefy dobierane wg płci aktywnego zawodnika (default: male).
    `mean_label` — etykieta dla Mean RSI w info-bar (HOP używa 'top 5/test',
    DJ używa 'top 3/dzień')."""
    sex = _current_athlete_sex()
    zones = _get_rsi_zones(sex)
    best_zone = _rsi_zone(best_rsi, sex) if not pd.isna(best_rsi) else None
    mean_zone = _rsi_zone(mean_rsi, sex) if not pd.isna(mean_rsi) else None

    info_bits = []
    if not pd.isna(best_rsi):
        info_bits.append(
            f"Best RSI (peak rep) = <b style='color:var(--aph-ink);'>{best_rsi:.2f}</b>"
        )
    if not pd.isna(mean_rsi):
        info_bits.append(
            f"{mean_label} = <b style='color:var(--aph-dim);'>{mean_rsi:.2f}</b>"
        )
    st.markdown(
        "<div style='font-size:0.8rem; color:var(--aph-dim); margin:0.4rem 0 0.6rem 0;'>"
        f"<b>Reactive Strength Profile</b> · {' · '.join(info_bits)} "
        "(Flight Time method)"
        "</div>",
        unsafe_allow_html=True,
    )

    rows_html: list[str] = []
    for z in zones:
        is_best = best_zone is not None and z["name"] == best_zone["name"]
        is_mean = mean_zone is not None and z["name"] == mean_zone["name"]
        is_active = is_best or is_mean

        bg = f"{z['color']}22" if is_active else "rgba(15,23,42,0.05)"
        border = (
            f"1px solid {z['color']}" if is_active
            else "1px solid rgba(15,23,42,0.10)"
        )

        badges = ""
        if is_best:
            badges += (
                f"<span style='background:{z['color']}; color:#0E0E10; "
                f"font-size:0.6rem; font-weight:700; padding:0.1rem 0.4rem; "
                f"border-radius:3px; margin-left:0.4rem; letter-spacing:0.05em; "
                f"text-transform:uppercase;'>Peak rep</span>"
            )
        if is_mean:
            badges += (
                f"<span style='background:transparent; color:{z['color']}; "
                f"border:1px solid {z['color']}; "
                f"font-size:0.6rem; font-weight:700; padding:0.05rem 0.35rem; "
                f"border-radius:3px; margin-left:0.4rem; letter-spacing:0.05em; "
                f"text-transform:uppercase;'>Best mean</span>"
            )

        rows_html.append(
            f"<div style='display:grid; grid-template-columns:160px 1fr 90px; "
            f"gap:0.8rem; padding:0.55rem 0.75rem; background:{bg}; "
            f"border:{border}; border-radius:6px; margin-bottom:0.3rem; "
            f"align-items:center;'>"
            f"<div><span style='color:{z['color']}; font-weight:700; "
            f"font-size:0.85rem;'>{z['name']}</span>{badges}</div>"
            f"<div style='font-size:0.78rem; color:var(--aph-ink-2);'>"
            f"<b>{z['summary']}</b><br>"
            f"<span style='color:var(--aph-dim);'>{z['desc']}</span></div>"
            f"<div style='font-family:ui-monospace,monospace; "
            f"font-size:0.85rem; color:var(--aph-ink); text-align:right; "
            f"font-weight:600;'>{z['label']}</div>"
            f"</div>"
        )
    st.markdown("".join(rows_html), unsafe_allow_html=True)
    if sex == "female":
        # Tabela kobieca to przesunięte progi męskie — nie ma dla niej
        # publikacji, więc nie podpisujemy jej cudzym źródłem.
        st.caption(
            "Progi orientacyjne — brak opublikowanych norm RSI dla kobiet. "
            "Powstały przez przesunięcie tabeli męskiej w dół; traktuj jako "
            "punkt odniesienia, nie jako normę."
        )
    else:
        st.caption("Źródło: Flanagan, E. (2025) via Instagram @eamonn.flanagan")


def _render_female_cmj_profile_match(cmj_df: pd.DataFrame) -> None:
    """Dopasowanie zawodniczki do 1 z 3 profili neuromięśniowych (McLean
    Performance, n=192 atletek uniwersyteckich). Metryki z najlepszej CMJ
    w historii (max JH). Pokazywane TYLKO dla kobiet (gate w caller)."""
    athlete_vals = _female_profile_metrics_from_best_cmj(cmj_df)
    if not athlete_vals:
        return
    ranking = _classify_female_cmj_profile(athlete_vals)
    if not ranking:
        return

    best = ranking[0]
    prof = best["profile"]
    sim_by_key = {r["profile"]["key"]: r["similarity_pct"] for r in ranking}
    date_str = (
        athlete_vals["_date"].strftime("%Y-%m-%d")
        if athlete_vals.get("_date") is not None else "—"
    )
    meta = {k: (lbl, unit, dec, hb) for k, lbl, unit, dec, hb in FEMALE_PROFILE_METRICS}
    # Grupowanie metryk w sekcje — jak na kartach McLean (Instagram)
    tile_sections = [
        ("PERFORMANCE", ["jh", "pp", "bp"]),
        ("TIMING & STRATEGY", ["ct", "stiff"]),
        ("LEG STRENGTH", ["conc", "ecc"]),
    ]
    target_prof = next(
        (p for p in FEMALE_CMJ_PROFILES if p.get("target")), FEMALE_CMJ_PROFILES[0],
    )

    st.markdown("---")
    st.markdown(
        "<div style='font-family:var(--aph-mono); font-size:11px; "
        "letter-spacing:0.16em; text-transform:uppercase; color:var(--aph-mute); "
        "margin-bottom:10px;'>🧬 Profil neuromięśniowy (atletki) — normy McLean</div>",
        unsafe_allow_html=True,
    )

    # ── 3 KAFELKI PROFILI obok siebie ───────────────────────────────────
    # Dopasowany: kolorowa ramka + badge "TWÓJ PROFIL". Pozostałe przygaszone.
    cards_html = []
    for p in FEMALE_CMJ_PROFILES:
        is_match = p["key"] == prof["key"]
        sim = sim_by_key.get(p["key"], 0)
        target_tag = (
            "<div style='font-family:var(--aph-mono); font-size:8.5px; "
            "letter-spacing:0.1em; color:#22c55e; margin-top:2px;'>"
            "TARGET PROFILE ✓</div>"
            if p["target"] else ""
        )
        if is_match:
            match_badge = (
                f"<div style='font-family:var(--aph-mono); font-size:10px; "
                f"letter-spacing:0.08em; background:{p['color']}; color:#fff; "
                f"padding:4px 10px; border-radius:99px; font-weight:700; "
                f"white-space:nowrap;'>TWÓJ PROFIL · {sim}%</div>"
            )
        else:
            match_badge = (
                f"<div style='font-family:var(--aph-mono); font-size:10px; "
                f"color:var(--aph-mute); white-space:nowrap;'>{sim}%</div>"
            )
        secs_html = []
        for sec_name, keys in tile_sections:
            rows = []
            for k in keys:
                lbl, unit, dec, _hb = meta[k]
                pv_txt = f"{p['values'][k]:.{dec}f}".replace(".", ",")
                rows.append(
                    f"<div style='display:flex; justify-content:space-between; "
                    f"align-items:baseline; gap:8px; padding:2.5px 0;'>"
                    f"<span style='font-family:var(--aph-text); font-size:11.5px; "
                    f"color:var(--aph-dim);'>{lbl}</span>"
                    f"<span style='font-family:var(--aph-mono); font-size:12.5px; "
                    f"font-weight:700; color:var(--aph-ink); white-space:nowrap;'>"
                    f"{pv_txt} <span style='font-size:9.5px; font-weight:400; "
                    f"color:var(--aph-mute);'>{unit}</span></span>"
                    f"</div>"
                )
            secs_html.append(
                f"<div style='border-top:1px solid var(--aph-line); "
                f"margin-top:8px; padding-top:7px;'>"
                f"<div style='font-family:var(--aph-mono); font-size:8.5px; "
                f"letter-spacing:0.14em; color:{p['color']}; "
                f"margin-bottom:3px;'>{sec_name}</div>"
                f"{''.join(rows)}</div>"
            )
        border = (
            f"2px solid {p['color']}" if is_match
            else "1px solid var(--aph-line)"
        )
        bg = (
            f"linear-gradient(160deg, {p['color']}0f, transparent 55%)"
            if is_match else "var(--aph-card)"
        )
        shadow = (
            f"0 10px 28px -14px {p['color']}66" if is_match
            else "0 1px 2px rgba(14,14,16,0.04)"
        )
        opacity = "1" if is_match else "0.72"
        cards_html.append(
            f"<div style='flex:1 1 0; min-width:215px; border:{border}; "
            f"border-radius:14px; padding:14px 16px; background:{bg}; "
            f"box-shadow:{shadow}; opacity:{opacity}; box-sizing:border-box;'>"
            f"<div style='display:flex; justify-content:space-between; "
            f"align-items:flex-start; gap:8px;'>"
            f"<div><div style='font-size:21px; line-height:1.2;'>{p['emoji']}</div>"
            f"<div style='font-family:var(--aph-display); font-size:16.5px; "
            f"letter-spacing:-0.01em; color:var(--aph-ink); margin-top:3px; "
            f"white-space:nowrap;'>{p['name']}</div>{target_tag}</div>"
            f"{match_badge}</div>"
            f"{''.join(secs_html)}</div>"
        )
    st.markdown(
        f"<div style='display:flex; gap:12px; flex-wrap:wrap; "
        f"align-items:stretch; margin-bottom:16px;'>{''.join(cards_html)}</div>",
        unsafe_allow_html=True,
    )

    # ── WYNIKI ZAWODNICZKI — osadzenie z najlepszej CMJ + przypisanie ───
    result_tiles = []
    for key, lbl, unit, dec, hb in FEMALE_PROFILE_METRICS:
        av = athlete_vals.get(key)
        has_val = av is not None and pd.notna(av)
        tv = target_prof["values"][key]
        tv_txt = f"{tv:.{dec}f}".replace(".", ",")
        goal_sign = "≥" if hb else "≤"
        if has_val:
            av_txt = f"{av:.{dec}f}".replace(".", ",")
            # Kierunkowo: dla CT (hb=False) niższy czas = lepszy → 0,60 ≤ 0,82 = ✓
            meets = (av >= tv) if hb else (av <= tv)
            v_color = "#22c55e" if meets else "#e58c3a"
            badge = (
                "<span style='font-size:12px; font-weight:700;'>✓</span>"
                if meets else
                f"<span style='font-size:12px; font-weight:700;'>{'↑' if hb else '↓'}</span>"
            )
        else:
            av_txt, v_color, badge = "—", "var(--aph-mute)", ""
        result_tiles.append(
            f"<div style='background:var(--aph-card); border:1px solid var(--aph-line); "
            f"border-radius:10px; padding:9px 11px;'>"
            f"<div style='font-family:var(--aph-mono); font-size:8.5px; "
            f"letter-spacing:0.1em; text-transform:uppercase; "
            f"color:var(--aph-mute); margin-bottom:3px; white-space:nowrap; "
            f"overflow:hidden; text-overflow:ellipsis;'>{lbl}</div>"
            f"<div style='display:flex; align-items:baseline; gap:5px; "
            f"color:{v_color};'>"
            f"<span style='font-family:var(--aph-mono); font-size:19px; "
            f"font-weight:800;'>{av_txt}</span>"
            f"<span style='font-size:9.5px; color:var(--aph-mute);'>{unit}</span>"
            f"{badge}</div>"
            f"<div style='font-family:var(--aph-mono); font-size:9px; "
            f"color:var(--aph-mute); margin-top:2px;'>cel {goal_sign} {tv_txt}</div>"
            f"</div>"
        )
    st.markdown(
        f"""
        <div style="border:1px solid var(--aph-line); border-radius:14px;
                    padding:14px 16px; background:var(--aph-card);">
          <div style="display:flex; justify-content:space-between; align-items:center;
                      gap:10px; flex-wrap:wrap; margin-bottom:10px;">
            <div style="font-family:var(--aph-mono); font-size:10px;
                        letter-spacing:0.14em; text-transform:uppercase;
                        color:var(--aph-mute);">
              Wyniki — najlepsza CMJ ({date_str})
            </div>
            <div style="font-family:var(--aph-mono); font-size:11px; font-weight:700;
                        color:{prof['color']}; white-space:nowrap;">
              → {prof['emoji']} {prof['name']} ({best['similarity_pct']}%)
            </div>
          </div>
          <div style="display:grid;
                      grid-template-columns:repeat(auto-fit, minmax(128px, 1fr));
                      gap:8px;">{''.join(result_tiles)}</div>
          <div style="font-family:var(--aph-text); font-size:12.5px;
                      color:var(--aph-dim); margin-top:12px; line-height:1.5;
                      border-top:1px solid var(--aph-line); padding-top:10px;">
            {prof['desc']}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.caption(
        "✓ zielone = osiąga profil docelowy STRONG & FAST · ↑/↓ pomarańczowe = "
        "kierunek poprawy do celu. Contraction Time: krótszy = lepszy "
        "(np. 0,60 s lepsze niż 0,82 s), stąd cel ≤. "
        "Wszystkie wartości z JEDNEGO skoku — najlepszej CMJ w historii (max JH). "
        "Klasyfikacja: nearest-centroid (dystans znormalizowany do 3 profili). "
        "Źródło norm: McLean Performance — 192 atletki uniwersyteckie, 5 sportów "
        "(via Instagram @mccleanperformance). Braking Power = Ecc. Deceleration "
        "Mean Power / BM; Stiffness = Lower-Limb Stiffness / masa ciała."
    )


def _render_profile_pb_section(
    splits: dict[str, pd.DataFrame], test_type: str,
) -> None:
    """Sekcja personal bests dla jednego typu testu — wewnątrz dialogu profilu."""
    if test_type == "CMJ":
        pbs: list[tuple[str, float, str, int]] = []
        jh = _best_pb_for(splits, "CMJ", "Jump Height")
        if jh:
            pbs.append(("Jump Height (peak)", jh[0], jh[1], 1))
        mrsi = _best_pb_for(splits, "CMJ", "RSI-mod")
        if mrsi:
            pbs.append(("RSI-mod (peak)", mrsi[0], mrsi[1], 2))
        if not pbs:
            st.info("Brak dopasowanych metryk dla tego typu testu.")
            return
        _render_pb_tiles(pbs)

        # 🧬 Profil neuromięśniowy atletki (McLean) — tylko dla kobiet.
        # Gdy płeć nieustawiona — pokaż hint jak aktywować.
        sex = _current_athlete_sex()
        if sex == "female":
            _render_female_cmj_profile_match(splits["CMJ"])
        elif not sex:
            st.caption("💡 Ustaw płeć w profilu (✏ Edit).")

    elif test_type == "HOP":
        # Per-rep dane: Best RSI = peak single rep, Best Mean RSI = top 5 z testu
        # (zgodnie ze standardową interpretacją 10/5 Hop Test).
        hop_df = splits["HOP"]
        RSI_COL = "RSI (Flight/Contact Time)"
        JH_COL  = "Jump Height (Flight Time)"
        CT_COL  = "Contact Time [ms] "
        TOP_N = 5

        rsi_vals = pd.to_numeric(hop_df.get(RSI_COL, pd.Series(dtype=float)),
                                  errors="coerce")
        jh_vals  = pd.to_numeric(hop_df.get(JH_COL, pd.Series(dtype=float)),
                                  errors="coerce")
        ct_vals  = pd.to_numeric(hop_df.get(CT_COL, pd.Series(dtype=float)),
                                  errors="coerce")

        pbs = []
        best_rsi_val = float("nan")
        mean_rsi_val = float("nan")

        # Best RSI (peak single rep)
        if rsi_vals.notna().any():
            bi = rsi_vals.idxmax()
            best_rsi_val = float(rsi_vals.loc[bi])
            pbs.append(("Best RSI (peak rep)", best_rsi_val, "", 2))
            if jh_vals.notna().any():
                pbs.append(("JH @ Best", float(jh_vals.loc[bi]), "cm", 1))
            if ct_vals.notna().any():
                pbs.append(("CT @ Best", float(ct_vals.loc[bi]), "ms", 0))

        # Best Mean RSI (top 5 per test) — najlepszy test po mean RSI
        if "TestId" in hop_df.columns and rsi_vals.notna().any():
            per_test = []
            for test_id, grp in hop_df.groupby("TestId"):
                rsi_g = pd.to_numeric(grp.get(RSI_COL), errors="coerce").dropna()
                if rsi_g.empty:
                    continue
                top_idx = rsi_g.sort_values(ascending=False).head(TOP_N).index
                jh_g = pd.to_numeric(grp.loc[top_idx].get(JH_COL), errors="coerce")
                ct_g = pd.to_numeric(grp.loc[top_idx].get(CT_COL), errors="coerce")
                per_test.append({
                    "mean_rsi": float(rsi_g.loc[top_idx].mean()),
                    "mean_jh":  float(jh_g.mean()) if jh_g.notna().any() else None,
                    "mean_ct":  float(ct_g.mean()) if ct_g.notna().any() else None,
                })
            if per_test:
                best_t = max(per_test, key=lambda r: r["mean_rsi"])
                mean_rsi_val = best_t["mean_rsi"]
                pbs.append(("Best Mean RSI (top 5/test)", mean_rsi_val, "", 2))
                if best_t["mean_jh"] is not None and not pd.isna(best_t["mean_jh"]):
                    pbs.append(("Mean JH (top 5)", best_t["mean_jh"], "cm", 1))
                if best_t["mean_ct"] is not None and not pd.isna(best_t["mean_ct"]):
                    pbs.append(("Mean CT (top 5)", best_t["mean_ct"], "ms", 0))

        if not pbs and pd.isna(best_rsi_val) and pd.isna(mean_rsi_val):
            st.info("Brak dopasowanych metryk dla tego typu testu.")
            return

        _render_pb_tiles(pbs)
        if not (pd.isna(best_rsi_val) and pd.isna(mean_rsi_val)):
            st.markdown("---")
            _render_rsi_zone_table(best_rsi_val, mean_rsi_val)

    elif test_type == "DJ":
        # Analogicznie do HOP, ale:
        # - TOP_N = 3 (3 drop jumpy)
        # - Grupowanie per DZIEŃ (VALD DJ = 1 rep/test, więc per-test top 3 = top 1)
        # - Inna nazwa kolumny RSI ('RSI (Flight Time/Contact Time)' z 'Time' w środku)
        # - CT scale fix (sek → ms) — VALD eksportuje DJ CT w sekundach
        dj_df = splits["DJ"].copy()
        RSI_COL = "RSI (Flight Time/Contact Time)"
        JH_COL  = "Jump Height (Flight Time)"
        CT_COL  = "Contact Time [ms] "
        TOP_N = 3

        # Auto-konwersja CT z sekund na ms gdy max < 5
        if CT_COL in dj_df.columns:
            ct_raw = pd.to_numeric(dj_df[CT_COL], errors="coerce")
            if ct_raw.notna().any() and ct_raw.dropna().max() < 5:
                dj_df[CT_COL] = ct_raw * 1000

        # PB liczone OSOBNO per wysokość spadania (Drop Height z VALD) —
        # RSI z 30 cm i 40 cm to inne zadania, wspólny ranking by kłamał.
        overall_best_rsi = float("nan")
        overall_mean_rsi = float("nan")
        any_rendered = False
        for hv, sub in _dj_height_groups(dj_df):
            rsi_vals = pd.to_numeric(sub.get(RSI_COL, pd.Series(dtype=float)),
                                      errors="coerce")
            jh_vals  = pd.to_numeric(sub.get(JH_COL, pd.Series(dtype=float)),
                                      errors="coerce")
            ct_vals  = pd.to_numeric(sub.get(CT_COL, pd.Series(dtype=float)),
                                      errors="coerce")
            if rsi_vals.isna().all():
                continue
            h_lbl = _dj_height_label(hv)
            pbs = []

            # Best RSI tej wysokości (peak single rep)
            bi = rsi_vals.idxmax()
            best_rsi_val = float(rsi_vals.loc[bi])
            pbs.append((f"Best RSI ⬇{h_lbl}", best_rsi_val, "", 2))
            if bi in jh_vals.index and pd.notna(jh_vals.loc[bi]):
                pbs.append(("JH @ Best", float(jh_vals.loc[bi]), "cm", 1))
            if bi in ct_vals.index and pd.notna(ct_vals.loc[bi]):
                pbs.append(("CT @ Best", float(ct_vals.loc[bi]), "ms", 0))

            # Best Mean RSI tej wysokości (top 3 per dzień; najlepszy dzień)
            mean_rsi_val = float("nan")
            if "Date" in sub.columns:
                days = pd.to_datetime(sub["Date"], errors="coerce").dt.date
                per_day = []
                for day, grp in sub.groupby(days):
                    rsi_g = pd.to_numeric(grp.get(RSI_COL), errors="coerce").dropna()
                    if rsi_g.empty:
                        continue
                    top_idx = rsi_g.sort_values(ascending=False).head(TOP_N).index
                    jh_g = pd.to_numeric(grp.loc[top_idx].get(JH_COL), errors="coerce")
                    ct_g = pd.to_numeric(grp.loc[top_idx].get(CT_COL), errors="coerce")
                    per_day.append({
                        "mean_rsi": float(rsi_g.loc[top_idx].mean()),
                        "mean_jh":  float(jh_g.mean()) if jh_g.notna().any() else None,
                        "mean_ct":  float(ct_g.mean()) if ct_g.notna().any() else None,
                    })
                if per_day:
                    best_d = max(per_day, key=lambda r: r["mean_rsi"])
                    mean_rsi_val = best_d["mean_rsi"]
                    pbs.append((f"Best Mean RSI (top 3/dzień)", mean_rsi_val, "", 2))
                    if best_d["mean_jh"] is not None and not pd.isna(best_d["mean_jh"]):
                        pbs.append(("Mean JH (top 3)", best_d["mean_jh"], "cm", 1))
                    if best_d["mean_ct"] is not None and not pd.isna(best_d["mean_ct"]):
                        pbs.append(("Mean CT (top 3)", best_d["mean_ct"], "ms", 0))

            st.markdown(
                f"<div style='display:inline-flex; align-items:center; gap:6px; "
                f"font-family:ui-monospace,monospace; font-size:0.72rem; "
                f"font-weight:700; letter-spacing:0.1em; text-transform:uppercase; "
                f"color:var(--aph-ink); background:rgba(14,14,16,0.06); "
                f"border-radius:99px; padding:3px 12px; margin:8px 0 4px;'>"
                f"⬇ drop z {h_lbl} <span style='font-weight:400; "
                f"color:var(--aph-mute); text-transform:none; letter-spacing:0;'>"
                f"· {int(rsi_vals.notna().sum())} skok(ów)</span></div>",
                unsafe_allow_html=True,
            )
            _render_pb_tiles(pbs)
            any_rendered = True
            # Globalny best (do tabeli stref RSI) — z najwyższej wartości
            # niezależnie od wysokości (strefy Flanagana to ogólna referencja).
            if pd.isna(overall_best_rsi) or best_rsi_val > overall_best_rsi:
                overall_best_rsi = best_rsi_val
            if not pd.isna(mean_rsi_val) and (
                pd.isna(overall_mean_rsi) or mean_rsi_val > overall_mean_rsi
            ):
                overall_mean_rsi = mean_rsi_val

        if not any_rendered:
            st.info("Brak dopasowanych metryk dla tego typu testu.")
            return

        # Te same strefy RSI (Flight Time method) — wspólne dla HOP i DJ
        if not (pd.isna(overall_best_rsi) and pd.isna(overall_mean_rsi)):
            st.markdown("---")
            _render_rsi_zone_table(
                overall_best_rsi, overall_mean_rsi,
                mean_label="Best Mean RSI (top 3/dzień)",
            )

    else:
        # Fallback dla SJ/IMTP/UNKNOWN — pokaż wszystkie performance metryki tego typu
        pbs = []
        for m in METRICS_BY_TEST.get(test_type, []):
            if m.section != "performance":
                continue
            res = _best_pb_for(splits, test_type, m.label)
            if res is not None:
                pbs.append((f"{m.label} (peak)", res[0], res[1], 2))
        if not pbs:
            st.info("Brak dopasowanych metryk dla tego typu testu.")
            return
        _render_pb_tiles(pbs)


def _render_eur_section(splits: dict[str, pd.DataFrame]) -> None:
    """Sekcja EUR (Eccentric Utilization Ratio) — wymaga CMJ i SJ w bazie.
    EUR = best CMJ Jump Height / best SJ Jump Height (McGuigan et al. 2006)."""
    cmj_jh = _best_pb_for(splits, "CMJ", "Jump Height")
    sj_jh = _best_pb_for(splits, "SJ", "Jump Height")
    if not cmj_jh or not sj_jh:
        st.info("EUR wymaga **CMJ i SJ**.")
        return
    cmj_val = cmj_jh[0]
    sj_val = sj_jh[0]
    if sj_val <= 0:
        st.warning("Best SJ Jump Height = 0 — nie da się policzyć EUR.")
        return
    eur = cmj_val / sj_val
    zone = _eur_zone(eur)

    st.markdown(
        "<div style='font-size:0.85rem; font-weight:600; "
        "letter-spacing:0.08em; text-transform:uppercase; "
        "color:var(--aph-dim); margin-bottom:0.6rem;'>"
        "Eccentric Utilization Ratio"
        "</div>",
        unsafe_allow_html=True,
    )

    # Główny wskaźnik + komponenty
    cols = st.columns([1.2, 1, 1])
    zone_color = zone["color"] if zone else "#5E5E64"  # mute dim
    zone_name = zone["name"] if zone else "—"
    with cols[0]:
        st.markdown(
            f"<div style='font-size:0.72rem; color:var(--aph-mute); "
            f"text-transform:uppercase; letter-spacing:0.05em; "
            f"margin-bottom:0.1rem;'>EUR (CMJ ÷ SJ)</div>"
            f"<div style='font-size:2.2rem; font-weight:800; "
            f"color:{zone_color}; line-height:1;'>{eur:.2f}</div>"
            f"<div style='font-size:0.8rem; color:{zone_color}; "
            f"font-weight:600; margin-top:0.15rem;'>{zone_name}</div>",
            unsafe_allow_html=True,
        )
    with cols[1]:
        st.markdown(
            "<div style='font-size:0.72rem; color:var(--aph-mute); "
            "text-transform:uppercase; letter-spacing:0.05em; "
            "margin-bottom:0.1rem;'>Best CMJ JH</div>"
            f"<div style='font-size:1.55rem; font-weight:700; "
            f"color:var(--aph-ink); line-height:1.1;'>{cmj_val:.1f}"
            "<span style='font-size:0.85rem; font-weight:500; "
            "color:var(--aph-dim); margin-left:0.2rem;'>cm</span></div>",
            unsafe_allow_html=True,
        )
    with cols[2]:
        st.markdown(
            "<div style='font-size:0.72rem; color:var(--aph-mute); "
            "text-transform:uppercase; letter-spacing:0.05em; "
            "margin-bottom:0.1rem;'>Best SJ JH</div>"
            f"<div style='font-size:1.55rem; font-weight:700; "
            f"color:var(--aph-ink); line-height:1.1;'>{sj_val:.1f}"
            "<span style='font-size:0.85rem; font-weight:500; "
            "color:var(--aph-dim); margin-left:0.2rem;'>cm</span></div>",
            unsafe_allow_html=True,
        )

    # Tabela decyzyjna EUR — 4 kolumny zgodnie z eur_decision_table_v2_pl.html
    st.markdown(
        "<div style='font-size:0.78rem; color:var(--aph-dim); "
        "margin:1.1rem 0 0.5rem 0;'><b>Tabela decyzyjna</b></div>",
        unsafe_allow_html=True,
    )

    # Nagłówek tabeli
    header_html = (
        "<div style='display:grid; grid-template-columns:130px 1fr 1.2fr 150px; "
        "gap:0; font-size:0.7rem; font-weight:600; "
        "letter-spacing:0.08em; text-transform:uppercase; color:var(--aph-dim); "
        "border:1px solid rgba(14,14,16,0.10); border-bottom:none; "
        "border-top-left-radius:8px; border-top-right-radius:8px; "
        "background:rgba(14,14,16,0.04);'>"
        "<div style='padding:0.55rem 0.75rem; border-right:1px solid rgba(14,14,16,0.06);'>Zakres EUR</div>"
        "<div style='padding:0.55rem 0.75rem; border-right:1px solid rgba(14,14,16,0.06);'>Klasyfikacja</div>"
        "<div style='padding:0.55rem 0.75rem; border-right:1px solid rgba(14,14,16,0.06);'>Główny focus treningu</div>"
        "<div style='padding:0.55rem 0.75rem;'>Test uzupełniający</div>"
        "</div>"
    )

    rows_html: list[str] = []
    last_idx = len(EUR_ZONES) - 1
    for i, z in enumerate(EUR_ZONES):
        is_active = zone is not None and z["name"] == zone["name"]
        bg = f"{z['color']}1f" if is_active else "rgba(15,23,42,0.03)"
        border_bottom = (
            "border-bottom:1px solid rgba(15,23,42,0.10);"
            if i < last_idx else ""
        )
        radius = (
            "border-bottom-left-radius:8px; border-bottom-right-radius:8px;"
            if i == last_idx else ""
        )
        badge = (
            f"<span style='background:{z['color']}; color:#0E0E10; "
            f"font-size:0.58rem; font-weight:700; padding:0.1rem 0.4rem; "
            f"border-radius:3px; margin-left:0.4rem; letter-spacing:0.05em; "
            f"text-transform:uppercase;'>YOU</span>"
            if is_active else ""
        )

        rows_html.append(
            f"<div style='display:grid; grid-template-columns:130px 1fr 1.2fr 150px; "
            f"gap:0; background:{bg}; border-left:1px solid rgba(15,23,42,0.10); "
            f"border-right:1px solid rgba(15,23,42,0.10); {border_bottom} {radius}'>"
            # Kolumna 1: Zakres EUR z lewym paskiem koloru
            f"<div style='padding:0.7rem 0.75rem; border-left:4px solid {z['color']}; "
            f"border-right:1px solid rgba(15,23,42,0.05); "
            f"display:flex; flex-direction:column; gap:3px;'>"
            f"<div style='font-family:ui-monospace,monospace; font-size:0.9rem; "
            f"font-weight:600; color:var(--aph-ink);'>{z['label']}</div>"
            f"<div style='font-size:0.68rem; color:var(--aph-mute);'>{z['sub_label']}</div>"
            f"</div>"
            # Kolumna 2: Klasyfikacja + krótki opis
            f"<div style='padding:0.7rem 0.75rem; border-right:1px solid rgba(15,23,42,0.05); "
            f"font-size:0.78rem; line-height:1.4;'>"
            f"<div style='font-weight:600; color:{z['color']}; margin-bottom:3px;'>"
            f"{z['name']}{badge}</div>"
            f"<div style='color:var(--aph-dim); font-size:0.72rem;'>{z['desc']}</div>"
            f"</div>"
            # Kolumna 3: Focus treningu
            f"<div style='padding:0.7rem 0.75rem; border-right:1px solid rgba(15,23,42,0.05); "
            f"font-size:0.76rem; line-height:1.45; color:var(--aph-ink-2);'>{z['focus']}</div>"
            # Kolumna 4: Test uzupełniający
            f"<div style='padding:0.7rem 0.75rem; font-size:0.74rem; "
            f"line-height:1.45; color:var(--aph-dim);'>{z['next_test']}</div>"
            f"</div>"
        )
    st.markdown(header_html + "".join(rows_html), unsafe_allow_html=True)

    st.caption(
        "⚠️ EUR interpretuj razem z absolutnymi wartościami CMJ i SJ."
    )
    st.caption("Wzór: McGuigan et al. (2006)")


def _best_cmj_peak_force_n(cmj_df: pd.DataFrame) -> tuple[float, str] | None:
    """Best CMJ Peak Force (Concentric Peak Force) w N + data tego rep'a.
    UWAGA: w CMJ_PERFORMANCE nie ma dedicated MetricDef dla 'Concentric Peak Force'
    bo to nie jest key tile — fetch'ujemy ad-hoc po nazwie kolumny."""
    if cmj_df is None or cmj_df.empty:
        return None
    col = "Concentric Peak Force"
    if col not in cmj_df.columns:
        return None
    vals = pd.to_numeric(cmj_df[col], errors="coerce")
    if not vals.notna().any():
        return None
    bi = vals.idxmax()
    val = float(vals.loc[bi])
    date_str = "—"
    if "Date" in cmj_df.columns:
        try:
            date_str = pd.to_datetime(cmj_df.loc[bi, "Date"]).strftime("%-d %b · %H:%M")
        except Exception:
            pass
    return val, date_str


def _best_imtp_peak_force_n(imtp_df: pd.DataFrame) -> tuple[float, str] | None:
    """Best IMTP Peak Vertical Force w N + data."""
    if imtp_df is None or imtp_df.empty:
        return None
    col = "Peak Vertical Force"
    if col not in imtp_df.columns:
        return None
    vals = pd.to_numeric(imtp_df[col], errors="coerce")
    if not vals.notna().any():
        return None
    bi = vals.idxmax()
    val = float(vals.loc[bi])
    date_str = "—"
    if "Date" in imtp_df.columns:
        try:
            date_str = pd.to_datetime(imtp_df.loc[bi, "Date"]).strftime("%-d %b · %H:%M")
        except Exception:
            pass
    return val, date_str


def _render_dsi_section(splits: dict[str, pd.DataFrame]) -> None:
    """Sekcja DSI (Dynamic Strength Index) — wymaga CMJ i IMTP w bazie.
    DSI = best CMJ Concentric Peak Force [N] / best IMTP Peak Force [N].
    Wartości absolutne (N), bez normalizacji do BM. Sheppard 2011."""
    cmj_pf = _best_cmj_peak_force_n(splits.get("CMJ", pd.DataFrame()))
    imtp_pf = _best_imtp_peak_force_n(splits.get("IMTP", pd.DataFrame()))
    if not cmj_pf or not imtp_pf:
        missing = []
        if not cmj_pf:
            missing.append("CMJ")
        if not imtp_pf:
            missing.append("IMTP")
        st.info(
            f"Brakuje testów: **{', '.join(missing)}**."
        )
        return
    cmj_val, cmj_date = cmj_pf
    imtp_val, imtp_date = imtp_pf
    if imtp_val <= 0:
        st.warning("Best IMTP Peak Force = 0 — nie da się policzyć DSI.")
        return
    dsi = cmj_val / imtp_val
    zone = _dsi_zone(dsi)

    st.markdown(
        "<div style='font-size:0.85rem; font-weight:600; "
        "letter-spacing:0.08em; text-transform:uppercase; "
        "color:var(--aph-dim); margin-bottom:0.6rem;'>"
        "Dynamic Strength Index"
        "</div>",
        unsafe_allow_html=True,
    )

    cols = st.columns([1.2, 1, 1])
    zone_color = zone["color"] if zone else "#5E5E64"
    zone_name = zone["name"] if zone else "—"
    with cols[0]:
        st.markdown(
            f"<div style='font-size:0.72rem; color:var(--aph-mute); "
            f"text-transform:uppercase; letter-spacing:0.05em; "
            f"margin-bottom:0.1rem;'>DSI (CMJ ÷ IMTP)</div>"
            f"<div style='font-size:2.2rem; font-weight:800; "
            f"color:{zone_color}; line-height:1;'>{dsi:.2f}</div>"
            f"<div style='font-size:0.8rem; color:{zone_color}; "
            f"font-weight:600; margin-top:0.15rem;'>{zone_name}</div>",
            unsafe_allow_html=True,
        )
    with cols[1]:
        st.markdown(
            "<div style='font-size:0.72rem; color:var(--aph-mute); "
            "text-transform:uppercase; letter-spacing:0.05em; "
            "margin-bottom:0.1rem;'>Best CMJ Peak Force</div>"
            f"<div style='font-size:1.55rem; font-weight:700; "
            f"color:var(--aph-ink); line-height:1.1;'>{cmj_val:.0f}"
            "<span style='font-size:0.85rem; font-weight:500; "
            "color:var(--aph-dim); margin-left:0.2rem;'>N</span></div>"
            f"<div style='font-size:0.65rem; color:var(--aph-mute); "
            f"margin-top:0.15rem;'>📅 {cmj_date}</div>",
            unsafe_allow_html=True,
        )
    with cols[2]:
        st.markdown(
            "<div style='font-size:0.72rem; color:var(--aph-mute); "
            "text-transform:uppercase; letter-spacing:0.05em; "
            "margin-bottom:0.1rem;'>Best IMTP Peak Force</div>"
            f"<div style='font-size:1.55rem; font-weight:700; "
            f"color:var(--aph-ink); line-height:1.1;'>{imtp_val:.0f}"
            "<span style='font-size:0.85rem; font-weight:500; "
            "color:var(--aph-dim); margin-left:0.2rem;'>N</span></div>"
            f"<div style='font-size:0.65rem; color:var(--aph-mute); "
            f"margin-top:0.15rem;'>📅 {imtp_date}</div>",
            unsafe_allow_html=True,
        )

    # Tabela decyzyjna DSI (identyczna struktura jak EUR)
    st.markdown(
        "<div style='font-size:0.78rem; color:var(--aph-dim); "
        "margin:1.1rem 0 0.5rem 0;'><b>Tabela decyzyjna</b></div>",
        unsafe_allow_html=True,
    )

    header_html = (
        "<div style='display:grid; grid-template-columns:130px 1fr 1.2fr 150px; "
        "gap:0; font-size:0.7rem; font-weight:600; "
        "letter-spacing:0.08em; text-transform:uppercase; color:var(--aph-dim); "
        "border:1px solid rgba(14,14,16,0.10); border-bottom:none; "
        "border-top-left-radius:8px; border-top-right-radius:8px; "
        "background:rgba(14,14,16,0.04);'>"
        "<div style='padding:0.55rem 0.75rem; border-right:1px solid rgba(14,14,16,0.06);'>Zakres DSI</div>"
        "<div style='padding:0.55rem 0.75rem; border-right:1px solid rgba(14,14,16,0.06);'>Klasyfikacja</div>"
        "<div style='padding:0.55rem 0.75rem; border-right:1px solid rgba(14,14,16,0.06);'>Główny focus treningu</div>"
        "<div style='padding:0.55rem 0.75rem;'>Test uzupełniający</div>"
        "</div>"
    )

    rows_html: list[str] = []
    last_idx = len(DSI_ZONES) - 1
    for i, z in enumerate(DSI_ZONES):
        is_active = zone is not None and z["name"] == zone["name"]
        bg = f"{z['color']}1f" if is_active else "rgba(15,23,42,0.03)"
        border_bottom = (
            "border-bottom:1px solid rgba(15,23,42,0.10);"
            if i < last_idx else ""
        )
        radius = (
            "border-bottom-left-radius:8px; border-bottom-right-radius:8px;"
            if i == last_idx else ""
        )
        badge = (
            f"<span style='background:{z['color']}; color:#0E0E10; "
            f"font-size:0.58rem; font-weight:700; padding:0.1rem 0.4rem; "
            f"border-radius:3px; margin-left:0.4rem; letter-spacing:0.05em; "
            f"text-transform:uppercase;'>YOU</span>"
            if is_active else ""
        )

        rows_html.append(
            f"<div style='display:grid; grid-template-columns:130px 1fr 1.2fr 150px; "
            f"gap:0; background:{bg}; border-left:1px solid rgba(15,23,42,0.10); "
            f"border-right:1px solid rgba(15,23,42,0.10); {border_bottom} {radius}'>"
            f"<div style='padding:0.7rem 0.75rem; border-left:4px solid {z['color']}; "
            f"border-right:1px solid rgba(15,23,42,0.05); "
            f"display:flex; flex-direction:column; gap:3px;'>"
            f"<div style='font-family:ui-monospace,monospace; font-size:0.9rem; "
            f"font-weight:600; color:var(--aph-ink);'>{z['label']}</div>"
            f"<div style='font-size:0.68rem; color:var(--aph-mute);'>{z['sub_label']}</div>"
            f"</div>"
            f"<div style='padding:0.7rem 0.75rem; border-right:1px solid rgba(15,23,42,0.05); "
            f"font-size:0.78rem; line-height:1.4;'>"
            f"<div style='font-weight:600; color:{z['color']}; margin-bottom:3px;'>"
            f"{z['name']}{badge}</div>"
            f"<div style='color:var(--aph-dim); font-size:0.72rem;'>{z['desc']}</div>"
            f"</div>"
            f"<div style='padding:0.7rem 0.75rem; border-right:1px solid rgba(15,23,42,0.05); "
            f"font-size:0.76rem; line-height:1.45; color:var(--aph-ink-2);'>{z['focus']}</div>"
            f"<div style='padding:0.7rem 0.75rem; font-size:0.74rem; "
            f"line-height:1.45; color:var(--aph-dim);'>{z['next_test']}</div>"
            f"</div>"
        )
    st.markdown(header_html + "".join(rows_html), unsafe_allow_html=True)

    st.caption(
        "⚠️ DSI to RATIO — interpretuj razem z absolutnymi wartościami."
    )
    st.caption("Wzór: Sheppard et al. (2011), Comfort et al. (2018), Suchomel et al. (2020)")


@st.dialog("Normy", width="large")
def _athlete_profile_view_dialog(sections: list[str]) -> None:
    """Dialog z profilem zawodnika — personal bests per typ testu + EUR jako osobna zakładka."""
    splits = st.session_state.get("_profile_dialog_splits", {})
    if not splits or not sections:
        st.info("Brak testów do pokazania.")
        return

    def _label_for(section: str) -> str:
        # Krótkie etykiety — pełne nazwy ("CMJ — Counter Movement Jump",
        # "RSAIP — Run Specific Ankle Iso Push") rozpychały pasek zakładek
        # i wymuszały scroll w bok. Sam skrót wystarcza.
        if section == "HOP":
            return "10/5 HOP"
        return section  # CMJ / SJ / DJ / IMTP / RSAIP / RSKIP / EUR / DSI

    def _render_section(section: str) -> None:
        if section == "EUR":
            _render_eur_section(_wspolny_dzien(splits, "CMJ", "SJ"))
        elif section == "DSI":
            _render_dsi_section(_wspolny_dzien(splits, "CMJ", "IMTP"))
        else:
            _render_profile_pb_section(splits, section)

    if len(sections) == 1:
        only = sections[0]
        st.markdown(f"### {_label_for(only)}")
        _render_section(only)
    else:
        tabs = st.tabs([_label_for(s) for s in sections])
        for tab, s in zip(tabs, sections):
            with tab:
                _render_section(s)


def _normy_proby(name: str, splits: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Próby, które liczy panel: bez „nie licz” i rozgrzewki, SJ według reguły dipu, z Hop Test najlepsza seria dnia."""
    from vald import pt_dane
    try:
        nie, sj, tylko_pf = pt_dane.do_wydruku(name)
        hj = pt_dane.zbuduj(name, strefy_rsi=[], strefy_eur=[])["testy"].get("HJ")
    except Exception:
        logging.getLogger("vald.pt").exception("normy: %s", name)
        return splits
    w = {t: pt_dane.bez_slabych(d[~d["TrialId"].isin(nie)], tylko_pf) if "TrialId" in d.columns else d for t, d in splits.items()}
    if sj and "TrialId" in w.get("SJ", pd.DataFrame()).columns:
        w["SJ"] = w["SJ"][w["SJ"]["TrialId"].isin(sj)]
    if hj and "TrialId" in w.get("HOP", pd.DataFrame()).columns:
        w["HOP"] = w["HOP"][w["HOP"]["TrialId"].str[:8].isin(set(hj["naj"].values()))]
        # hop dłużej w powietrzu niż najlepszy CMJ to dwa hopy złączone w nagraniu (pt_dane._serie)
        lot = pd.to_numeric(w["CMJ"]["Flight Time"], errors="coerce").max() if "Flight Time" in w.get("CMJ", pd.DataFrame()).columns else None
        if pd.notna(lot):
            w["HOP"] = w["HOP"][pd.to_numeric(w["HOP"]["Flight Time"], errors="coerce") <= lot]
    return w


def _wspolny_dzien(splits: dict[str, pd.DataFrame], *testy: str) -> dict[str, pd.DataFrame]:
    """EUR i DSI jak w panelu: oba testy z ostatniego dnia, w którym były razem; DSI bez
    wspólnego dnia: ostatni IMTP i CMJ z dnia najbliższego temu IMTP."""
    dni = {t: pd.to_datetime(splits[t]["Date"], errors="coerce").dt.date
           for t in testy if t in splits and "Date" in splits[t].columns}
    wspolne = set.intersection(*(set(d.dropna()) for d in dni.values())) if len(dni) == len(testy) else set()
    if "IMTP" in testy and len(dni) == len(testy) and all(len(d.dropna()) for d in dni.values()):
        i = max(dni["IMTP"].dropna())
        ktory = {"IMTP": i, "CMJ": min(set(dni["CMJ"].dropna()), key=lambda c: (abs(c - i), c))}
        return {**splits, **{t: splits[t][dni[t] == ktory[t]] for t in testy}}
    if not wspolne:
        return splits
    return {**splits, **{t: splits[t][dni[t] == max(wspolne)] for t in testy}}


def _normy_sekcje(splits: dict[str, pd.DataFrame]) -> list[str]:
    """Zakładki okna NORMS."""
    # SL CMJ nie ma norm/PB (L/P z jednego dnia), a Ankle i Knee ISO push listy metryk — bez pustej zakładki
    test_keys = [t for t in ENABLED_TEST_TYPES
                 if t != "SLJ" and METRICS_BY_TEST.get(t) and t in splits and not splits[t].empty]
    # DSI zawsze widoczne (jeśli jest jakikolwiek test) — bez IMTP pokazuje komunikat,
    # co go aktywuje. Tak Filip chce.
    return (test_keys + (["EUR"] if {"CMJ", "SJ"} <= set(test_keys) else [])
            + (["DSI"] if test_keys else []))


if __name__ == "__main__":
    main()

"""Weryfikator krzywych siły: czy krzywa, którą rysuje panel, daje te same liczby, które VALD
podał dla tej próby (Filip 2026-12-25: „czy na pewno jest 100 % zgodna z tym, co zobaczyłbym w VALD”).

Liczę z samej krzywej: szczyt lądowania i siłę przy zerowej prędkości każdej nogi, chwilę odbicia
i lądowania, prędkość w starcie fazy koncentrycznej (ma być zero) i prędkość wybicia. Inna próba,
przesunięcie w czasie, zamienione nogi albo zła skala psują co najmniej jedną z tych liczb.

Bez importu streamlit. Panel liczy to przy każdym złożeniu danych (przy niezgodnym skoku staje „!”),
tools/pt_przebiegi.py przy wczytaniu krzywych, tools/pt_krzywe.py na liczbach odczytanych z ekranu.
"""
from __future__ import annotations

import math

import numpy as np

G = 9.80665
# Progi z 680 krzywych z 25.12.2026: siły różniły się najwyżej o 0,5 N (zaokrąglenie do pełnych N),
# odbicie o 6 ms (próbka co 4 ms), prędkość w starcie koncentryki o 0,015 m/s, wybicia o 0,043 m/s;
# w locie platforma pokazuje najwyżej 36 N.
SILA_N, CZAS_MS, V_ZERO, V_ODB, LOT_N = 1.0, 8, 0.03, 0.06, 50
# Testy izometryczne: zamiast skoku siła po 100, 150 i 200 ms oraz Peak Force. W 318 próbach z 25.12.2026
# surowe nagranie dało te same liczby co VALD. Hamstring panel pokazuje netto, ponad ciężar nogi.
ISO = ("IMTP", "RSAIP", "RSKIP", "SHLDISOI", "SHLDISOY", "SHLDISOT", "SLHNTI", "SLHNNI", "SEICR", "SLSEICR")
NETTO = ("SLHNTI", "SLHNNI")


def rozjazdy(o: dict, q, typ: str, sila_n: float = SILA_N) -> list[str]:
    """[co się nie zgadza] w jednej próbie; pusta lista = krzywa zgodna z VALD. o = próba z magazynu
    przebiegów (tools/pt_przebiegi.py), q = wiersz biblioteki tej próby, sila_n = dopuszczalna różnica siły."""
    def vald(kolumna):
        try:
            x = float(q[kolumna])
        except (KeyError, TypeError, ValueError):
            return None
        return None if math.isnan(x) else x

    zle = []

    def sila(opis, z_krzywej, kolumna):
        x = vald(kolumna)
        if x is not None and abs(z_krzywej - x) > sila_n:
            zle.append(f"{opis}: krzywa {z_krzywej:.0f} N, VALD {x:.0f} N")

    if typ in ISO:
        p, netto = o.get("start", o), "Net " * (typ in NETTO)
        for k, strona, kol in (("S", "", ""), ("L", ", lewa", " (L)"), ("P", ", prawa", " (R)")):
            if k in o:
                for ms in (100, 150, 200) if "start" in o else (100, 200):      # cała krzywa ma punkt co 20 ms
                    i = round((ms / 1000 - p["t0"]) * p["hz"])
                    if "start" in o or i != np.argmax(p[k]):                    # w najbliższym punkcie stoi szczyt próby
                        sila(f"siła po {ms} ms{strona}", p[k][i], f"{netto}Force at {ms}ms{kol}")
                sila(f"Peak Force{strona}", max(o[k]), f"{netto}Peak Vertical Force{kol}")
        return zle

    ecc, soc, odb, lad = o["fazy"][:4]
    nogi = {"": o["S"]} if typ == "SLJ" else {" (L)": o["L"], " (R)": o["P"]}
    nogi = {k: np.asarray(v, float) for k, v in nogi.items()}
    F = sum(nogi.values())
    t = np.round(o["t0"] + np.arange(len(F)) / o.get("hz", 250), 4)
    masa = vald("Bodyweight in Kilograms") or vald("BW [KG]")              # w starszych testach BW [KG] = −1
    if typ in ("LCMJ", "LSJ") and masa:                                             # sztanga podana osobno albo zważona razem
        masa += vald("Effective Additional Load") or 0

    if None in (soc, odb, lad) or not (po := t >= lad - 0.0005).any():
        return ["krzywa kończy się przed lądowaniem"]
    dj, kontakt = typ == "DJ", (t >= ecc - 0.0005) & (t <= odb + 0.0005) if typ == "DJ" else None
    for noga, y in nogi.items():
        strona = {" (L)": ", lewa", " (R)": ", prawa"}.get(noga, "")
        if dj:
            sila("Peak Drop Landing Force" + strona, y[kontakt].max(), "Peak Drop Landing Force" + noga)
        sila("Peak Landing Force" + strona, max(y[po].max(), o.get("pozniej", {}).get({" (L)": "L", " (R)": "P"}.get(noga), 0)), "Peak Landing Force" + noga)
        if typ in ("CMJ", "ABCMJ", "LCMJ"):
            sila("Force at Zero Velocity" + strona, y[np.abs(t - soc).argmin()], "Force at Zero Velocity" + noga)
    if "R" in o:
        sila("Peak Landing Force, obie nogi", max(np.asarray(o["R"])[po[-len(o["R"]):]]), "Peak Landing Force")

    lot = np.flatnonzero((t >= soc) & (F < 20))
    if not len(lot) or abs(t[lot[0]] - odb) * 1000 > CZAS_MS:
        zle.append("odbicie w innej chwili niż w VALD")
    if not np.interp(lad - CZAS_MS / 1000, t, F) < LOT_N < np.interp(lad + CZAS_MS / 1000, t, F):
        zle.append("lądowanie w innej chwili niż w VALD")

    ruch = (t >= -0.0005) & (t <= odb + 0.0005)
    if masa and ruch.any() and not dj:                    # zeskok nie zaczyna się od stania, a krzywa ma najwyższe z czterech próbek
        f, tr = F[ruch] / masa - G, t[ruch]
        v = np.concatenate([[0], np.cumsum((f[1:] + f[:-1]) / 2 * np.diff(tr))])
        x = vald("Vertical Velocity at Takeoff")
        if x is not None and abs(v[-1] - x) > V_ODB:
            zle.append(f"prędkość wybicia: krzywa {v[-1]:.2f} m/s, VALD {x:.2f} m/s")
        if ecc is not None and abs(np.interp(soc, tr, v)) > V_ZERO:
            zle.append("start fazy koncentrycznej nie wypada w zerowej prędkości")
    return zle

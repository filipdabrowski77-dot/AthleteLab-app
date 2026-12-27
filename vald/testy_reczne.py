"""Testy mierzone bez platform: skok w dal obunóż (BJ) i na jednej nodze (SLBJ), w cm.

Próby wpisuje trener w Performance testing albo zawodnik w planie. Trafiają do tej samej
biblioteki co testy z VALD, więc dni, wykres w czasie i procenty liczą się tak samo."""

from __future__ import annotations

import datetime as dt
import uuid

import pandas as pd

from . import library

KOL = "Jump Distance [cm]"
ZAKRES = (50, 400)                      # cm; poza tym to literówka
NOGI = {"L": "Left", "P": "Right"}


def liczba(x) -> float | None:
    """„197,5” → 197.5; puste → None; coś, co nie jest odległością w cm → ValueError."""
    t = str(x or "").strip().lower().replace("cm", "").replace(",", ".").strip()
    if not t:
        return None
    try:
        v = float(t)
    except ValueError:
        v = 0
    if not ZAKRES[0] <= v <= ZAKRES[1]:
        raise ValueError(f"„{x}” to nie jest odległość w cm ({ZAKRES[0]}–{ZAKRES[1]})")
    return v


def _lista(proby) -> list:
    return [v for v in map(liczba, proby or []) if v is not None]


def _id(*x) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "aph:" + "|".join(map(str, x))))


def wpisz(nazwa: str, dzien: str, wyniki: dict) -> int:
    """Zapisuje dzień testów: {"BJ": [240, …], "SLBJ": {"L": […], "P": […]}}. Podany test zastępuje to,
    co było w nim tego dnia (bez żadnej próby = test znika), niepodany zostaje. Zwraca liczbę prób."""
    nazwa = " ".join(nazwa.split())
    if dt.date.fromisoformat(dzien) > dt.date.today():
        raise ValueError("data testu jest z przyszłości")
    wiersze, puste = [], []
    for typ in wyniki:
        nr, nogi = 0, wyniki[typ] if typ == "SLBJ" else {"": wyniki[typ]}
        for noga, proby in nogi.items():
            for cm in _lista(proby):
                nr += 1
                wiersze.append({
                    "Name": nazwa, "Test Type": typ, "TestId": _id(nazwa, typ, dzien),
                    "TrialId": _id(nazwa, typ, dzien, nr), "Rep": 0, "Reps": 1, "TrialLimb": NOGI.get(noga, "Both"),
                    # próby idą po kolei; południe UTC, żeby dzień był ten sam w Warszawie
                    "Date": pd.Timestamp(dzien) + pd.Timedelta(hours=12, minutes=nr), KOL: cm})
        if not nr:
            puste.append(typ)
    if library.LIBRARY_PATH.exists():
        library.daily_backup(library.LIBRARY_PATH)
    for typ in puste:
        if library.delete_athlete_test_series(nazwa, _id(nazwa, typ, dzien)):      # i nie wraca z planu
            library.blacklist_tests([{"testId": _id(nazwa, typ, dzien), "athlete": nazwa, "test_type": typ, "day": dzien,
                                      "reason": "skasowane w apce", "added_at": f"{dt.date.today()}"}])
    if not wiersze:
        return 0
    for typ in {w["Test Type"] for w in wiersze}:       # dzień skasowany i wpisany od nowa
        library.unblacklist_test_day(nazwa, typ, dzien)
    library.save_to_library(pd.DataFrame(wiersze))
    return len(wiersze)


def dni(nazwa: str) -> dict:
    """{dzień: {"BJ": […], "SLBJ": {"L": […], "P": […]}}} — to, co już jest wpisane."""
    df = library.get_athlete_data(nazwa)
    if df is None or KOL not in df.columns:
        return {}
    out: dict = {}
    for _, w in df[df["Test Type"].isin(["BJ", "SLBJ"])].sort_values("Date").iterrows():
        d = out.setdefault(w["Date"].strftime("%Y-%m-%d"), {})
        if w["Test Type"] == "BJ":
            d.setdefault("BJ", []).append(float(w[KOL]))
        else:
            noga = next(k for k, v in NOGI.items() if v == w["TrialLimb"])
            d.setdefault("SLBJ", {}).setdefault(noga, []).append(float(w[KOL]))
    return out


def z_planu(nazwa: str, plany: list) -> int:
    """Wyniki wpisane przez zawodnika w planie: skok w dal rozpisany jako „test”, z zakończonego
    treningu. Dzień, który ma już ten test albo z którego test skasowano, zostaje, jaki jest."""
    from .training import test_cm, week_params
    sa = {(d, typ) for d, w in dni(nazwa).items() for typ in w}
    sa |= set(library.get_deleted_test_days(nazwa))
    zapisane = 0
    for p in plany:
        if " ".join((p.get("athlete") or "").split()) != " ".join(nazwa.split()):
            continue
        for s in p.get("sessions") or []:
            for wk, kiedy in (s.get("done_weeks") or {}).items():
                dzien = str(kiedy or "")[:10]
                wyniki: dict = {}
                for it in s.get("items") or []:
                    typ = test_cm(it, int(wk))
                    if not typ or (dzien, typ) in sa:
                        continue
                    serie = week_params(it, int(wk)).get("sets_done") or []
                    try:
                        wyniki[typ] = (_lista(x.get("kg") for x in serie) if typ == "BJ" else
                                       {"L": _lista(x.get("kg_l") for x in serie), "P": _lista(x.get("kg") for x in serie)})
                    except ValueError:      # wpisał coś innego niż cm; trener poprawi to ręcznie
                        continue
                if wyniki and dzien:
                    zapisane += wpisz(nazwa, dzien, wyniki)
    return zapisane

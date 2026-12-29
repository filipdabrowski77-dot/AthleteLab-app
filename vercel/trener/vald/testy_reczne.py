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
TYPY = ("BJ", "SLBJ")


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


def _dobre(proby) -> list:
    """Próby wpisane na telefonie: literówka albo metry zamiast cm wypada sama, a nie z całym testem (2026-12-29)."""
    out = []
    for x in proby:
        try:
            out += _lista([x])
        except ValueError:
            continue
    return out


def _id(*x) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "aph:" + "|".join(map(str, x))))


def _zapisane(nazwa: str, dzien: str) -> dict:
    """{typ: [TestId]} testów wpisanych tego dnia. Po zmianie nazwiska TestId dalej jest ten sam, więc brany stąd, nie z nazwy."""
    df = library.get_athlete_data(nazwa)
    if df is None or KOL not in df.columns:
        return {}
    df = df[df["Test Type"].isin(TYPY)]
    df = df[df["Date"].astype(str).str[:10] == dzien]
    return {typ: list(cz["TestId"].drop_duplicates()) for typ, cz in df.groupby("Test Type")}


def wpisz(nazwa: str, dzien: str, wyniki: dict) -> int:
    """Zapisuje dzień testów: {"BJ": [240, …], "SLBJ": {"L": […], "P": […]}}. Podany test zastępuje to,
    co było w nim tego dnia (bez żadnej próby = test znika), niepodany zostaje. Zwraca liczbę prób."""
    nazwa = " ".join(nazwa.split())
    if dt.date.fromisoformat(dzien) > dt.date.today():
        raise ValueError("data testu jest z przyszłości")
    wiersze, puste, byly = [], [], _zapisane(nazwa, dzien)
    for typ in wyniki:
        nr, nogi = 0, wyniki[typ] if typ == "SLBJ" else {"": wyniki[typ]}
        test = (byly.get(typ) or [_id(nazwa, typ, dzien)])[0]
        for noga, proby in nogi.items():
            lista = _lista(proby)
            for i, cm in enumerate(lista):
                nr += 1
                wiersze.append({
                    "Name": nazwa, "Test Type": typ, "TestId": test,
                    # z wyniku, nie z kolejności: „nie licz” zostaje przy swojej próbie, gdy dopisana albo usunięta jest inna
                    "TrialId": _id(test, noga, f"{cm:g}", lista[:i].count(cm)), "Rep": 0, "Reps": 1,
                    "TrialLimb": NOGI.get(noga, "Both"),
                    # próby idą po kolei; południe UTC, żeby dzień był ten sam w Warszawie
                    "Date": pd.Timestamp(dzien) + pd.Timedelta(hours=12, minutes=nr), KOL: cm})
        if not nr:
            puste.append(typ)
    if library.LIBRARY_PATH.exists():
        library.daily_backup(library.LIBRARY_PATH)
    for typ in wyniki:
        for test in byly.get(typ, [])[0 if typ in puste else 1:]:
            library.delete_athlete_test_series(nazwa, test)
            if typ in puste:            # i nie wraca z planu
                library.blacklist_tests([{"testId": test, "athlete": nazwa, "test_type": typ, "day": dzien,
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
    for _, w in df[df["Test Type"].isin(TYPY)].sort_values("Date").iterrows():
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
    sa, zapisane = None, 0
    for p in plany:
        if " ".join((p.get("athlete") or "").split()) != " ".join(nazwa.split()):
            continue
        for s in p.get("sessions") or []:
            for wk, kiedy in (s.get("done_weeks") or {}).items():
                dzien = str(kiedy or "")[:10]
                wyniki: dict = {}
                for it in s.get("items") or []:
                    typ = test_cm(it, int(wk))
                    if typ and sa is None:      # biblioteka czytana tylko u kogoś, kto ma w planie taki test
                        sa = {(d, t) for d, w in dni(nazwa).items() for t in w} | set(library.get_deleted_test_days(nazwa))
                    if not typ or (dzien, typ) in sa:
                        continue
                    serie = week_params(it, int(wk)).get("sets_done") or []
                    L, P = (_dobre(x.get(k) for x in serie) for k in ("kg_l", "kg"))
                    if L or P:
                        wyniki[typ] = P if typ == "BJ" else {"L": L, "P": P}
                if wyniki and dzien:
                    zapisane += wpisz(nazwa, dzien, wyniki)
    return zapisane

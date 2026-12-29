"""
Metadane zawodników — sport, urazy, cele, notatki.

Plik: ~/Documents/ValdLibrary/athletes_meta.json
Klucz = imię i nazwisko (znormalizowane spacje, jak w bibliotece testów).
"""
from __future__ import annotations

import json
import os
from typing import TypedDict

from .library import LIBRARY_DIR, daily_backup

PROFILES_PATH = LIBRARY_DIR / "athletes_meta.json"
_STORE_KEY = "athlete_profiles"


def _save_profiles(profiles: dict) -> None:
    """Zapis ATOMOWO (temp + os.replace) + kopia dzienna — jak plany/baza.
    Bez tego crash w połowie json.dump zostawiał uszkodzony plik ze
    WSZYSTKIMI profilami (sport/uraz/cele/płeć-do-norm/notatki testowe).
    Ze wspólnym magazynem (Supabase) idzie tam, nie do pliku — inaczej
    w chmurze profil dodany przez trenera znika przy restarcie."""
    from . import store
    if store.enabled():
        # profil dodany albo zmieniony obok (czat, drugi komputer) po moim odczycie zostaje
        baza = store.surowy(_STORE_KEY)
        if baza is None:                 # bez znanego odczytu nie wiadomo, co usunąłem ja, a co dodał ktoś
            store.kv_put(_STORE_KEY, {"profiles": profiles})
        else:
            store.kv_scal(_STORE_KEY, lambda swieze: {"profiles": store.scal_slowniki(
                baza.get("profiles") or {}, profiles, (swieze or {}).get("profiles") or {})})
        return
    daily_backup(PROFILES_PATH)
    PROFILES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROFILES_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(profiles, f, indent=2, ensure_ascii=False)
    os.replace(tmp, PROFILES_PATH)


class AthleteProfile(TypedDict, total=False):
    sport: str
    injury: str
    goals: str
    notes: str
    sex: str  # "male" | "female" | "" — dobiera normy testów (RSI, Ankle ISO push)
    test_notes: dict  # {"YYYY-MM-DD": "notatka coacha do testu z tego dnia"}


def _normalize(name: str) -> str:
    return " ".join(str(name).split())


def podpiete(profiles: dict) -> dict:
    """{nazwa z testów: osoba w planach} z pola `vald` — jedna osoba, nie dwie."""
    return {p["vald"]: n for n, p in profiles.items() if p.get("vald") and p["vald"] != n}


def _klucz(profiles: dict, name: str) -> str:
    """Performance testing pyta nazwą z testów. Kto w planach nazywa się inaczej,
    ma płeć (dobór norm) i notatki pod nazwą z planów — bez tego po zmianie
    nazwiska znikały, a zapis zakładał drugi profil (2026-12-24)."""
    key = _normalize(name)
    return key if key in profiles else podpiete(profiles).get(key, key)


def load_profiles() -> dict[str, AthleteProfile]:
    from . import store
    if store.enabled():
        data = store.kv_get(_STORE_KEY) or {}
        prof = data.get("profiles") if isinstance(data, dict) else None
        return prof if isinstance(prof, dict) else {}
    if not PROFILES_PATH.exists():
        return {}
    try:
        with open(PROFILES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        # plik JEST, ale uszkodzony — cichy {} + kolejny save = utrata
        # wszystkich profili; głośno, z podpowiedzią gdzie kopia
        raise RuntimeError(
            f"{PROFILES_PATH.name} jest uszkodzony — przywróć kopię z "
            f"{PROFILES_PATH.parent / 'backups'}/") from e
    except OSError:
        return {}
    return data if isinstance(data, dict) else {}


def save_profile(
    name: str,
    *,
    sport: str = "",
    injury: str = "",
    goals: str = "",
    notes: str = "",
    sex: str = "",
    coach: str = "",
) -> None:
    """Zapisz / zaktualizuj profil zawodnika. Zachowuje istniejące test_notes."""
    profiles = load_profiles()
    key = _klucz(profiles, name)
    if not key:
        return
    existing = profiles.get(key, {})
    profiles[key] = {
        # starty, powiązanie z VALD i ukrycie mają własny zapis — edycja profilu ich nie kasuje
        **{k: existing[k] for k in ("starty", "vald", "hidden") if k in existing},
        "sport": sport.strip(),
        "injury": injury.strip(),
        "goals": goals.strip(),
        "notes": notes.strip(),
        "sex": sex.strip().lower(),
        # do kogo należy zawodnik (Coach Filip / Coach Kuba) — puste = Filip
        "coach": (coach or existing.get("coach") or "").strip().lower(),
        # Notatki do dni testowych są zarządzane osobno (save_test_note) —
        # tutaj tylko zachowujemy istniejące przy update'cie reszty profilu.
        "test_notes": existing.get("test_notes", {}),
    }
    _save_profiles(profiles)


def _day_key(day) -> str:
    """Konwersja dnia (date / datetime / str) na klucz YYYY-MM-DD."""
    if hasattr(day, "isoformat"):
        s = day.isoformat()
        return s[:10]  # date.isoformat() = "YYYY-MM-DD", datetime też się zmieści
    return str(day)[:10]


def save_test_note(athlete: str, day, note: str) -> None:
    """Zapisz / nadpisz / usuń notatkę coacha do testu danego dnia.
    Pusta notatka kasuje wpis. Jeśli profil zawodnika nie istnieje — tworzy szkielet."""
    profiles = load_profiles()
    key = _klucz(profiles, athlete)
    if not key:
        return
    profile = profiles.get(key, {})
    test_notes = dict(profile.get("test_notes") or {})
    dkey = _day_key(day)
    if note.strip():
        test_notes[dkey] = note.strip()
    else:
        test_notes.pop(dkey, None)
    profile["test_notes"] = test_notes
    profiles[key] = profile
    _save_profiles(profiles)


def get_test_note(athlete: str, day) -> str:
    """Notatka do testu z danego dnia. Pusty string gdy brak."""
    profiles = load_profiles()
    key = _klucz(profiles, athlete)
    if not key:
        return ""
    return (profiles.get(key, {}).get("test_notes") or {}).get(_day_key(day), "")


def get_profile(name: str) -> AthleteProfile:
    profiles = load_profiles()
    return profiles.get(_klucz(profiles, name), {})


def list_profile_names() -> list[str]:
    """Lista imion zawodników którzy mają profil (mogą jeszcze nie mieć testów)."""
    return sorted(load_profiles().keys())


def rename_profile(old: str, new: str, vald: str = "") -> bool:
    """Przenieś profil pod nowy klucz. Zwraca True jeśli przeniesiono.
    Nie nadpisuje istniejącego profilu o nowym kluczu — wtedy False.
    `vald`: nazwa tej osoby w testach, gdy zmienia się tylko w planach; profil ją
    pamięta, żeby testy i trendy zostały przy osobie (2026-12-24)."""
    profiles = load_profiles()
    old_key = _normalize(old)
    new_key = _normalize(new)
    if not new_key or old_key == new_key:
        return False
    if old_key not in profiles:
        return False
    czyja = podpiete(profiles).get(new_key)     # nazwa z testów należy już do kogoś?
    if czyja != old_key and (czyja or new_key in profiles):
        return False  # kolizja — caller decyduje co zrobić
    prof = profiles.pop(old_key)
    # osobny profil pod nazwą z testów tej osoby: to, czego tu brak, bierzemy z niego
    for k, v in profiles.pop(new_key, {}).items():
        if k == "test_notes":
            prof[k] = {**v, **(prof.get(k) or {})}
        elif k == "starty":
            prof[k] = v + (prof.get(k) or [])
        elif k != "hidden" and not prof.get(k):
            prof[k] = v
    if vald:
        prof.setdefault("vald", vald)
    if prof.get("vald") == new_key:
        del prof["vald"]                    # wraca do nazwy z testów
    profiles[new_key] = prof
    _save_profiles(profiles)
    return True


def zmien_vald(stara: str, nowa: str) -> None:
    """Kto w planach nazywa się inaczej niż w testach, ma nazwę z testów w `vald`;
    po zmianie nazwiska w testach musi wskazywać nową."""
    profiles = load_profiles()
    moje = [p for p in profiles.values() if p.get("vald") == stara]
    for p in moje:
        p["vald"] = nowa
    if moje:
        _save_profiles(profiles)


def delete_profile(name: str) -> None:
    profiles = load_profiles()
    key = _normalize(name)
    if key not in profiles:
        return
    del profiles[key]
    from . import store
    # z magazynem pusty słownik też trzeba zapisać: gałąź „plik" kasowała
    # lokalny athletes_meta.json Filipa, a profil w magazynie zostawał
    # (trener usuwający jedynego podopiecznego, 2026-09-28)
    if profiles or store.enabled():
        _save_profiles(profiles)
    else:
        daily_backup(PROFILES_PATH)
        try:
            PROFILES_PATH.unlink()
        except FileNotFoundError:
            pass


def coach_of(name: str) -> str:
    """Trener zawodnika; puste = Coach Filip (dane sprzed podziału)."""
    return (get_profile(name).get("coach") or "").strip().lower()


def set_coach(name: str, coach: str) -> None:
    profiles = load_profiles()
    key = _klucz(profiles, name)
    if not key:
        return
    prof = dict(profiles.get(key) or {})
    prof["coach"] = (coach or "").strip().lower()
    profiles[key] = prof
    _save_profiles(profiles)


def set_info(name: str, **pola: str) -> None:
    """Płeć (dobiera normy testów), sport i krótka notatka z okna „Podopieczny”;
    reszta profilu bez zmian."""
    profiles = load_profiles()
    key = _klucz(profiles, name)
    if not key:
        return
    profiles[key] = {**(profiles.get(key) or {}), **{k: " ".join(v.split()) if k == "sport" else v.strip()
                                                     for k, v in pola.items() if k in ("sex", "sport", "notes")}}
    _save_profiles(profiles)


def set_hidden(name: str, hidden: bool = True) -> None:
    """Ukryj/pokaż zawodnika na liście wyboru (dane i plany zostają)."""
    profs = load_profiles()
    name = _klucz(profs, name or "")
    key = next((n for n in profs if n.strip().lower() == name.lower()), "")
    if not key:
        return
    if hidden:
        profs[key]["hidden"] = True
    else:
        profs[key].pop("hidden", None)
    _save_profiles(profs)


def hidden_names() -> list[str]:
    """Kto jest ukryty — do panelu, żeby dało się cofnąć."""
    profs = load_profiles()
    inne = podpiete(profs)              # osoba jest na liście pod nazwą z planów
    return sorted(n for n, p in profs.items() if p.get("hidden") and n not in inne)


def names_for_coach(coach: str, *, vald_names: "set[str] | None" = None) -> list[str]:
    """Zawodnicy tego trenera do listy wyboru. Baza testów VALD i profile
    bez znacznika należą do Filipa — to jego dane sprzed rozdzielenia
    paneli. Profile z `hidden` są pomijane (Filip 2026-09-02: zawodnicy
    klubu nie mają się pokazywać przy rozpisywaniu planu)."""
    coach = (coach or "").strip().lower()
    profs = load_profiles()
    out = set()
    for n, prof in profs.items():
        if prof.get("hidden"):
            continue          # ukryty — np. jednorazowa robota dla klubu
        c = (prof.get("coach") or "").strip().lower()
        if c == coach or (not c and coach == "filip"):
            out.add(n)
    if coach == "filip" and vald_names:
        out |= {n for n in vald_names
                if not ((profs.get(n) or {}).get("coach") or "")
                and not (profs.get(n) or {}).get("hidden")}
    return sorted(out - set(podpiete(profs)))       # ta sama osoba stoi już pod nazwą z planów


# ── najbliższe starty (Filip 2026-12-23) ─────────────────────────────────────
# Wpis: {id, nazwa, kiedy, szac, data}. `kiedy` to słowa trenera („przełom maja
# i czerwca"), `data` (ISO albo "") służy tylko do kolejności i chowania minionych.
# formy nazw miesięcy (pełne słowa i skróty) — sam trzyliterowy rdzeń łapał
# „Grudziądz", „maraton", „Czechy", „siedem"
_MIESIACE = (
    r"stycz\w*|sty", r"lut(?:y|ego|ym)|lut", r"mar(?:zec|ca|cu)|mar", r"kwie[ct]\w*|kwi",
    r"maj(?:a|u|em)?", r"czerw(?:iec|ca|cu)|cze", r"lip(?:iec|ca|cu)|lip", r"sierp\w*|sie",
    r"wrze[sś]\w*|wrz", r"pa[źz]dziernik\w*|pa[źz]", r"listopad\w*|lis",
    r"grud(?:zie[nń]|ni)\w*|gru")


def _data_startu(kiedy: str, dzis=None) -> tuple[str, bool, str]:
    """(pierwszy dzień ISO albo "", czy dokładna, ostatni dzień ISO albo "")."""
    import calendar
    import re
    from datetime import date, timedelta
    dzis = dzis or date.today()
    t = " ".join(str(kiedy or "").lower().split())

    def rok_dla(mies: int, dzien: int, rok, zapas: int = 0) -> "int | None":
        """Bez roku: najbliższe wystąpienie; `zapas` dni wstecz jeszcze się liczy
        (start w toku, data przybliżona wpisana tuż po)."""
        if rok:
            return rok if rok > 99 else 2000 + rok
        try:
            d = date(dzis.year, mies, min(dzien, calendar.monthrange(dzis.year, mies)[1]))
        except ValueError:
            return None
        return dzis.year if d >= dzis - timedelta(days=zapas) else dzis.year + 1

    def dokladna(mies: int, d1: int, d2: "int | None", rok) -> tuple[str, bool, str]:
        try:
            r = rok_dla(mies, d2 or d1, rok)          # zakres liczy się do ostatniego dnia
            pocz = date(r, mies, d1)
            return pocz.isoformat(), True, (date(r, mies, d2).isoformat() if d2 else "")
        except (ValueError, TypeError):
            return "", False, ""

    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        return dokladna(int(m[2]), int(m[3]), None, int(m[1]))
    m = re.search(r"\b(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\.(\d{1,2})(?:\.(\d{2,4}))?", t)
    if m:
        wynik = dokladna(int(m[3]), int(m[1]), int(m[2]) if m[2] else None,
                         int(m[4]) if m[4] else None)
        if wynik[0]:                # „15 maja godz. 18.30" — nieudana liczba idzie do nazw
            return wynik
    rok = re.search(r"\b(20\d{2})\b", t)
    r_ = int(rok[1]) if rok else None
    # pierwszy miesiąc w zdaniu: „przełom grudnia i stycznia" to koniec grudnia
    trafione = sorted((m_.start(), nr, m_) for nr, wz in enumerate(_MIESIACE, 1)
                      for m_ in [re.search(rf"\b(?:{wz})\b", t)] if m_)
    for _, nr, m_ in trafione[:1]:
        # dzień przed nazwą miesiąca („14 marca", „14–15 marca") to data dokładna
        md = re.search(r"\b(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\s*$", t[:m_.start()])
        if md and not re.search(r"\bok\b|około", t):
            wynik = dokladna(nr, int(md[1]), int(md[2]) if md[2] else None, r_)
            if wynik[0]:
                return wynik
        if md:
            dzien = int(md[1])
        elif "pocz" in t:
            dzien = 1
        elif "przeł" in t or "przel" in t or "koniec" in t or "końc" in t:
            dzien = 31
        else:
            dzien = 15
        r = rok_dla(nr, dzien, r_, zapas=31)
        if not r:
            return "", False, ""
        return date(r, nr, min(dzien, calendar.monthrange(r, nr)[1])).isoformat(), False, ""
    return "", False, ""


def data_startu(kiedy: str, dzis: "date | None" = None) -> tuple[str, bool]:
    """(data ISO albo "", czy dokładna). Dokładna = podany dzień: 14.03.2027,
    14-15.11, 14 marca, 2027-03-14 (zakres: pierwszy dzień). Sam miesiąc („maj",
    „przełom maja i czerwca", „koniec maja") albo „ok. 20 stycznia" = przybliżona."""
    return _data_startu(kiedy, dzis)[:2]


def starty(name: str) -> list[dict]:
    return list((load_profiles().get(_normalize(name)) or {}).get("starty") or [])


def dodaj_start(name: str, nazwa: str, kiedy: str, szac: bool = False) -> None:
    import uuid
    key, nazwa, kiedy = _normalize(name), _normalize(nazwa), _normalize(kiedy)
    if not key or not (nazwa or kiedy):
        return
    iso, dokladna, do = _data_startu(kiedy)
    profiles = load_profiles()
    prof = dict(profiles.get(key) or {})
    prof["starty"] = list(prof.get("starty") or []) + [{
        "id": uuid.uuid4().hex[:10], "nazwa": nazwa, "kiedy": kiedy,
        "szac": bool(szac) or not dokladna, "data": iso, **({"do": do} if do else {})}]
    profiles[key] = prof
    _save_profiles(profiles)


def usun_start(name: str, sid: str) -> None:
    key = _normalize(name)
    profiles = load_profiles()
    prof = profiles.get(key) or {}
    zostaja = [s for s in (prof.get("starty") or []) if s.get("id") != sid]
    if len(zostaja) == len(prof.get("starty") or []):
        return
    profiles[key] = {**prof, "starty": zostaja}
    _save_profiles(profiles)

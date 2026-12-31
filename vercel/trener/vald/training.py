"""
Plany treningowe (inspiracja Relay Athletics) — storage + model.

Model (v3 — kafelki, bez kalendarza; decyzja Filipa 2026-07-18):
  plan = {
    "id": str, "athlete": str, "name": str, "created": "YYYY-MM-DD",
    "start_date": "YYYY-MM-DD",         # początek zakresu dat planu
    "weeks": int,                        # długość → koniec = start + weeks*7-1
    "sessions": [                        # treningi A/B/C… (litera = pozycja)
      {"id": str,
       "title": "Lower Body Strength",
       "items": [  # rubryki wg stylu Filipa; dawki PER TYDZIEŃ (jak kolumny
                   # TYD.1–4 w jego Excelach) — progresja tygodniowa
         {"section": "Main",            # "Prep" | "Plyo & Power" | "Main"
          "slot": "1a",                 # superserie 1a/1b/2a… (tylko Main)
          "exercise": "BB Bench Press",
          "note": "pauza 1 sec",
          "weeks": {                    # klucz = numer tygodnia planu (str)
            "1": {"sets_n": "3", "reps": "6", "intent": "rpe 8",
                  "rest": "2-3 min",
                  "load": "80 / 85 / 82,5",  # WYKONANIE: ciężary kolejnych
                                             # serii — NIE dziedziczy się
                  "sets": []},               # (legacy wyniki S1–S4)
            "2": {"sets_n": "3", "reps": "5", "intent": "rpe 9", ...},
          }},
       ],
       "done_date": "YYYY-MM-DD"|""},   # data ostatniego wykonania
    ],
  Tydzień bez wpisu dziedziczy dawkę z najbliższego wcześniejszego
  (week_params) — rozpisanie T1 powiela się na T2, wprowadzasz tylko zmiany.
  Legacy: "workouts" {"w1d1": {...}} → ensure_sessions(); płaskie pola
  itemu (sets_n/reps/intent/sets, "target") → item_weeks() jako tydzień 1.
  }

Plik: <ValdLibrary>/training_plans.json → {"plans": [...]}. Zapis atomowy.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import date, timedelta

from .dyktando import TYLKO_DZIEN
from .library import LIBRARY_DIR

PLANS_PATH = LIBRARY_DIR / "training_plans.json"
KOSZ_PATH = LIBRARY_DIR / "training_plans_kosz.json"

PHASE_COLORS = ["#3BA776", "#D8553F", "#2F6BD8", "#E08A2B", "#7C6FF0", "#14B8A6"]
SLOT_LETTERS = list("ABCDEFGH")


_STORE_KEY = "training_plans"


# ── scalanie zapisu (magazyn trzyma JEDEN dokument ze wszystkimi planami)
# Telefon zawodnika i panel trenera piszą do tego samego klucza. Bez scalania
# zapis trenera cofał serie odklikane w międzyczasie na telefonie — a tego
# trener nie odtworzy, bo sam tego nie wpisywał (audyt 2026-09-20).
# ocena_weeks / uwaga_weeks: ocena ciężkości sesji 1–10 i uwaga zawodnika
# z „Zakończ trening” na telefonie (Filip 2026-12-24); czas_weeks: ile minut trwał (2026-12-27)
_WYKONANIE_SESJI = ("done_weeks", "started_weeks", "done_date", "ocena_weeks", "uwaga_weeks", "czas_weeks", "przyszlo_weeks", "powtorki")
# snapshot pól wykonania sprzed moich zmian — osobno dla każdego wątku.
# Telefon zawodnika i panel trenera to wątki JEDNEGO procesu Streamlit;
# wspólny słownik nadpisywał odczyt panelu w trakcie zapisu z telefonu
# i scalanie kasowało wykonanie z innego urządzenia (audyt 2026-09-24).
_watek = threading.local()


def _klucz_itemu(it: dict, i: int) -> str:
    """Item nie ma id — sklejam z pozycji i nazwy, to wystarcza do scalania."""
    return f"{i}|{(it.get('exercise') or '').strip().lower()}"


def _skad_wykonanie(sesja: dict, items: list) -> list:
    """Klucz wykonania w `sesja` dla każdej pozycji mojego zapisu ("" = brak): to samo miejsce i nazwa, potem
    sama nazwa (trener wstawił wiersz wyżej), potem dawna nazwa (`bylo`: trener ją właśnie zmienił).
    Każdy klucz najwyżej raz i do najbliższej pozycji, bo to samo ćwiczenie bywa w treningu dwa razy (2026-12-27)."""
    def _n(x) -> str:
        return str(x or "").strip().lower()

    wolne = {k: (int(k.split("|", 1)[0]), k.split("|", 1)[1]) for k in sesja if k != "_sesja"}
    wynik = [""] * len(items)
    for pasuje in (lambda i, it, poz, n: (poz, n) == (i, _n(it.get("exercise"))),
                   lambda i, it, poz, n: n == _n(it.get("exercise")),
                   lambda i, it, poz, n: n in [_n(b) for b in it.get("bylo") or []]):
        for _, i, k in sorted((abs(poz - i), i, k) for i, it in enumerate(items) if not wynik[i]
                              for k, (poz, n) in wolne.items() if pasuje(i, it, poz, n)):
            if not wynik[i] and k in wolne:
                wynik[i] = k
                del wolne[k]
    return wynik


def _dopisz_do_usunietych(sess: dict, it: dict, wpisy: dict) -> None:
    """Zawodnik wpisał wyniki do ćwiczenia, które trener w tej samej chwili usunął: zostają przy usuniętym,
    tak jak przy usunięciu po wpisie. `nr_tel` = które z ćwiczeń o tej nazwie miał telefon."""
    usuniete = list(sess.get("removed_items") or [])
    nr = it.get("nr_tel")
    u = next((x for x in reversed(usuniete) if _klucz_itemu(x, 0) == _klucz_itemu(it, 0)
              and (nr is None or x.get("nr_tel") in (None, nr))), None)
    if u is None:
        u = copy.deepcopy(it)
        usuniete.append(u)
    u["weeks"] = {**item_weeks(u), **{wk: {**(item_weeks(u).get(wk) or {}), **pola} for wk, pola in wpisy.items()}}
    sess["removed_items"] = usuniete


def _zbierz_wykonanie(data: dict) -> dict:
    """{plan_id: {sess_id: {"_sesja": {...}, klucz_itemu: {tydzień: {pola}}}}}"""
    out: dict = {}
    for p in data.get("plans", []):
        sesje = {}
        for s_ in (p.get("sessions") or []):
            poz = {"_sesja": {k: s_.get(k) for k in _WYKONANIE_SESJI
                              if s_.get(k) is not None}}
            for i, it in enumerate(s_.get("items") or []):
                tyg = {}
                for wk, par in (it.get("weeks") or {}).items():
                    exec_ = {k: par[k] for k in _EXEC_FIELDS if par and k in par}      # pusty tydzień w jednym planie gasił wszystkie linki
                    if exec_:
                        tyg[wk] = exec_
                if tyg:
                    poz[_klucz_itemu(it, i)] = tyg
            sesje[s_.get("id") or ""] = poz
        out[p.get("id") or ""] = sesje
    # kopia: baza żyje dłużej niż odczyt (upsert_plan, SRV-02), a plan z tego
    # odczytu jest potem zmieniany w miejscu (oznacz_start, ustaw_serie)
    return copy.deepcopy(out)


def _scal_plany(swieze: dict, moje: dict, ruszone: set | None = None, zrodlo: dict | None = None) -> dict:
    """Moja rozpiska + cudze wykonanie, którego nie dotknąłem (scalanie 3-way).

    `ruszone` = plany, które ten zapis zmienia; pozostałe idą prosto z magazynu — inaczej zapis
    jednego planu cofał w innych zmiany z ostatnich 15 s (cache). `zrodlo` = odczyt, na którym
    stoi moja wersja: rozpiskę zmienioną po nim przez kogoś innego łączy _scal_plan (2026-12-29).

    baza = stan sprzed moich zmian; jeśli pole wykonania w mojej wersji jest
    takie samo jak w bazie, a w świeżej inne — ktoś je zmienił po moim odczycie
    i to jego wartość zostaje.
    """
    baza = getattr(_watek, "baza", {})
    swieze_w = _zbierz_wykonanie(swieze)
    swieze_id = {p.get("id") for p in swieze.get("plans", [])}
    swieze_poz = {(p.get("id"), s_.get("id") or ""): s_.get("items") or []
                  for p in swieze.get("plans", []) for s_ in p.get("sessions") or []}
    moje_id = {p.get("id") for p in moje.get("plans", [])}
    ze_swiezych = {p.get("id"): p for p in swieze.get("plans", [])}
    ze_zrodla = {p.get("id"): p for p in (zrodlo or {}).get("plans") or []}
    wynik = []
    for p in moje.get("plans", []):
        pid = p.get("id")
        if ruszone is not None and pid not in ruszone and pid in ze_swiezych:
            wynik.append(ze_swiezych[pid])
            continue
        if pid in ze_swiezych and pid in ze_zrodla and _ksztalt(ze_zrodla[pid]) != _ksztalt(ze_swiezych[pid]):
            q = _scal_plan(p, ze_zrodla[pid], ze_swiezych[pid])
            if q is not p:                   # wykonanie połączone już parami pozycji, nie po nazwach
                wynik.append(q)
                continue
        if pid in baza and pid not in swieze_id:
            # był w moim odczycie, a w magazynie już go nie ma = ktoś usunął
            # po moim odczycie; zapis z cache wskrzeszał plan (poza koszem)
            continue
        s_plan, b_plan = swieze_w.get(pid, {}), baza.get(pid, {})
        for s_ in (p.get("sessions") or []):
            sid = s_.get("id") or ""
            s_sess, b_sess = s_plan.get(sid, {}), b_plan.get(sid, {})
            for k in _WYKONANIE_SESJI:            # done_weeks / started_weeks
                m, bz = s_.get(k), (b_sess.get("_sesja") or {}).get(k)
                sw = (s_sess.get("_sesja") or {}).get(k)
                if sw is not None and m == bz and sw != bz:
                    s_[k] = sw
            poz = s_.get("items") or []
            skad = _skad_wykonanie(s_sess, poz)
            for it, ks, kb in zip(poz, skad, _skad_wykonanie(b_sess, poz)):
                s_it, b_it = s_sess.get(ks) or {}, b_sess.get(kb) or {}
                for wk, sw_pola in s_it.items():
                    par = (it.get("weeks") or {}).get(wk)
                    if par is None:
                        # tydzień dziedziczony (bez własnej dawki), w którym
                        # zawodnik wpisał serie po moim odczycie — w mojej
                        # wersji tego klucza nie ma, a `continue` kasowało
                        # wpis przy KAŻDYM zapisie trenera, też w planach,
                        # których nie ruszał (audyt 2026-09-30, SRV-01).
                        # Brak w bazie = dopisane później, nie skasowane przeze mnie
                        if wk not in b_it and isinstance(it.get("weeks"), dict):
                            it["weeks"][wk] = dict(sw_pola)
                        continue
                    for pole, sw in sw_pola.items():
                        m, bz = par.get(pole), (b_it.get(wk) or {}).get(pole)
                        if m == bz and sw != bz:
                            par[pole] = sw
            for kl in s_sess.keys() - {"_sesja", *skad}:
                nowe = {wk: w for wk, w in s_sess[kl].items() if w != (b_sess.get(kl) or {}).get(wk)}
                if nowe:
                    _dopisz_do_usunietych(s_, swieze_poz[pid, sid][int(kl.split("|", 1)[0])], nowe)
        wynik.append(p)
    for p in wynik:                          # usuwany dzień odkładam z wersji, która jest w magazynie teraz: trening wysłany po moim
        swiezy = ze_swiezych.get(p.get("id"))      # odczycie (cache do 15 s) znikał razem z dniem (2026-12-29)
        if swiezy is not None and swiezy is not p:
            _odloz_usuniete_dni(swiezy, p)
    # plan dodany przez kogoś innego po moim odczycie — nie kasuję go
    for p in swieze.get("plans", []):
        if p.get("id") not in moje_id and p.get("id") not in baza:
            wynik.append(p)
    out = dict(moje)
    out["plans"] = wynik
    return out


def _load_all() -> dict:
    # Wspólny magazyn (Supabase) — Mac i chmura czytają to samo źródło.
    from . import store
    if store.enabled():
        zrodlo = store.kv_get(_STORE_KEY)      # ten sam odczyt co `data`: druga karta podmienia cache w trakcie
        data = store._kopia(zrodlo) or {"plans": []}
        if not (isinstance(data, dict) and isinstance(data.get("plans"), list)):
            raise RuntimeError(
                "Dane planów w magazynie mają nieoczekiwaną strukturę.")
        _watek.baza, _watek.zrodlo = _zbierz_wykonanie(data), zrodlo
        return data
    # Tryb plikowy (lokalny dev / offline) — bez zmian.
    if not PLANS_PATH.exists():
        return {"plans": []}
    try:
        with open(PLANS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        # Plik JEST, ale się nie parsuje. Ciche {"plans": []} byłoby
        # katastrofą: apka pokazałaby pustkę, a pierwszy zapis nadpisałby
        # plik jednym planem, kasując resztę. Lepiej głośno paść.
        raise RuntimeError(
            f"{PLANS_PATH.name} jest uszkodzony — nie zapisuję nic, żeby "
            f"nie nadpisać danych. Przywróć kopię z "
            f"{PLANS_PATH.parent / 'backups'}/"
        ) from e
    if not (isinstance(data, dict) and isinstance(data.get("plans"), list)):
        raise RuntimeError(
            f"{PLANS_PATH.name} ma nieoczekiwaną strukturę — przywróć kopię "
            f"z {PLANS_PATH.parent / 'backups'}/")
    return data


def _save_all(data: dict, ruszone: set | None = None, zrodlo: dict | None = None) -> None:
    from . import store
    if store.enabled():
        # scalanie wpisuje cudze wyniki w moje plany, więc każda następna próba idzie na czystej kopii
        zapas, pierwsza = store._kopia(data), [data]
        store.kv_scal(_STORE_KEY, lambda swieze: _scal_plany(
            swieze or {"plans": []}, pierwsza.pop() if pierwsza else store._kopia(zapas), ruszone, zrodlo))
        return
    from .library import daily_backup
    with _ZAPIS:
        daily_backup(PLANS_PATH)
        PLANS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PLANS_PATH.with_suffix(f".json.{os.getpid()}.{threading.get_ident()}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PLANS_PATH)


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def get_plans(athlete: str) -> list[dict]:
    plans = [p for p in _load_all()["plans"] if p.get("athlete") == athlete]
    return sorted(plans, key=lambda p: p.get("created", ""), reverse=True)


def get_all_plans() -> list[dict]:
    return _load_all()["plans"]


# tryb plikowy (bez magazynu): trener i zawodnik to wątki jednego procesu —
# dwa zapisy naraz przeplatały się we wspólnym .tmp i psuły plik (weryfikacja
# 2026-09-30, OFF-V1-02). Odczyt-zmiana-zapis pod jedną blokadą.
_ZAPIS = threading.RLock()


def upsert_plan(plan: dict) -> None:
    with _ZAPIS:
        stara, zrodlo = getattr(_watek, "baza", {}), getattr(_watek, "zrodlo", None)
        data = _load_all()
        # zapisywany plan zbudowano z WCZEŚNIEJSZEGO odczytu — jego wykonanie
        # scalam względem tamtej bazy; baza z odczytu tuż przed zapisem
        # zawierała już serie zawodnika, więc stara wartość trenera je
        # kasowała (audyt 2026-09-30, SRV-02). Pozostałe plany: baza świeża.
        if plan.get("id") in stara and isinstance(getattr(_watek, "baza", None), dict):
            _watek.baza[plan.get("id")] = stara[plan.get("id")]
        _odloz_usuniete_dni(next((p for p in data["plans"] if p.get("id") == plan.get("id")), None), plan)
        data["plans"] = [p for p in data["plans"] if p.get("id") != plan.get("id")]
        data["plans"].append(plan)
        _save_all(data, {plan.get("id")}, zrodlo)
        _odniesienie([plan], stara, zrodlo)


def _odniesienie(plany: list[dict], baza: dict, zrodlo: dict | None) -> None:
    """Następny zapis tych planów porównuje się z ich obecnym kształtem (właśnie je zapisałem albo odczytałem), a nie
    ze starszym odczytem: dopisane ćwiczenie wyglądało na dopisane po obu stronach. Inne plany zostają przy `zrodlo`."""
    if not isinstance(zrodlo, dict):           # wołający niczego nie czytał: zostaje odczyt z samego zapisu
        baza, zrodlo = getattr(_watek, "baza", {}), getattr(_watek, "zrodlo", None)
    if isinstance(zrodlo, dict):
        ids = {p.get("id") for p in plany}
        _watek.baza = {**baza, **_zbierz_wykonanie({"plans": plany})}
        _watek.zrodlo = {"plans": [p for p in zrodlo.get("plans") or [] if p.get("id") not in ids] + copy.deepcopy(plany)}


def _odloz_usuniete_dni(bylo: dict | None, jest: dict) -> None:
    """Dzień treningowy usunięty z planu leży w `usuniete_dni`: podopieczny może go właśnie robić
    i wyniki z telefonu przywracają go do planu (Filip 2026-12-27: „żeby nie było wywalenia”)."""
    ids = {s.get("id") for s in jest.get("sessions") or []}
    bylo = [s for s in (bylo or {}).get("sessions") or [] if s.get("id") not in ids and s.get("items")]
    stare = [s for s in jest.get("usuniete_dni") or [] if s.get("id") not in ids | {s_["id"] for s_ in bylo if s_.get("id")}]
    if bylo or len(stare) != len(jest.get("usuniete_dni") or []):
        jest["usuniete_dni"] = [*stare, *bylo][-5:]


def upsert_plans(plans: list[dict]) -> None:
    """Kilka planów jednym zapisem. Zmiana nazwy ćwiczenia albo folderu
    dotyka kilkunastu planów naraz — osobny upsert na każdy to tyle samo
    PUT-ów całego magazynu do Supabase (2026-09-10: 160 KB × N)."""
    if not plans:
        return
    with _ZAPIS:
        stara, zrodlo = getattr(_watek, "baza", {}), getattr(_watek, "zrodlo", None)
        data = _load_all()
        ids = {p.get("id") for p in plans}
        if isinstance(getattr(_watek, "baza", None), dict):   # jak w upsert_plan (SRV-02)
            for pid in ids & set(stara):
                _watek.baza[pid] = stara[pid]
        data["plans"] = [p for p in data["plans"] if p.get("id") not in ids] + list(plans)
        _save_all(data, ids, zrodlo)
        _odniesienie(plans, stara, zrodlo)


# Kosz: w trybie chmury nie ma kopii dziennej (daily_backup działa tylko na
# plikach), więc usunięcie planu było nieodwracalne — Filip 2026-09-20.
_KOSZ_KEY = "training_plans_kosz"
_KOSZ_MAX = 20


def _kosz_load() -> list[dict]:
    from . import store
    if store.enabled():
        return (store.kv_get(_KOSZ_KEY) or {}).get("plans", [])
    if not KOSZ_PATH.exists():
        return []
    try:
        with open(KOSZ_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("plans", [])
    except Exception:
        return []


def _kosz_save(plany: list[dict]) -> None:
    from . import store

    def _dane(plany: list[dict]) -> dict:
        # z najstarszych zostaje sam ślad linku (czyj był): link w czyimś telefonie nie gaśnie od liczby kasowań
        slad = [{k: p.get(k) or "" for k in ("id", "athlete", "group", "share_token")}
                for p in plany[:-_KOSZ_MAX] if p.get("share_token")]
        return {"plans": slad + plany[-_KOSZ_MAX:]}
    dane = _dane(plany)
    if store.enabled():
        # plan odłożony przez kogoś innego po moim odczycie zostaje w koszu (symulacja 2026-12-29)
        znane = {p.get("id") for p in [*((store.surowy(_KOSZ_KEY) or {}).get("plans") or []), *plany]}
        store.kv_scal(_KOSZ_KEY, lambda swieze: _dane(
            plany + [p for p in (swieze or {}).get("plans") or [] if p.get("id") not in znane]))
        return
    KOSZ_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(KOSZ_PATH, "w", encoding="utf-8") as f:
        json.dump(dane, f, ensure_ascii=False, indent=2)


def delete_plan(plan_id: str) -> None:
    """Usuwa plan, ale odkłada kopię do kosza — patrz restore_plan. Kopia ze świeżego odczytu (trening wysłany przed chwilą)
    i przed usunięciem: gdy zapis kosza padł, plan z wynikami znikał z obu miejsc (symulacja 2026-12-29)."""
    from . import store
    if store.enabled():
        store.invalidate(_STORE_KEY)
    data = _load_all()
    usuwany = next((p for p in data["plans"] if p.get("id") == plan_id), None)
    if usuwany is not None:
        kosz = [p for p in _kosz_load() if p.get("id") != plan_id]
        kosz.append({**usuwany, "_usuniety": date.today().isoformat()})
        _kosz_save(kosz)
    data["plans"] = [p for p in data["plans"] if p.get("id") != plan_id]
    _save_all(data, set())


def kosz_plany() -> list[dict]:
    """Usunięte plany, od najnowszego."""
    return list(reversed(_kosz_load()))


def zostaw_link(plan: dict, token: str) -> None:
    """Plan przeszedł na kogoś innego: stary link zostaje przy osobie, która go dostała."""
    kosz = _kosz_load()
    kosz.append({"id": f"link-{token[:12]}", "athlete": plan.get("athlete") or "", "group": plan.get("group") or "", "share_token": token})
    _kosz_save(kosz)


def restore_plan(plan_id: str = "") -> dict | None:
    """Przywraca plan z kosza (domyślnie ostatnio usunięty). Zwraca plan."""
    from . import store
    if store.enabled():                                  # świeży odczyt, jak w delete_plan
        store.invalidate(_STORE_KEY)
        store.invalidate(_KOSZ_KEY)
    kosz = [p for p in _kosz_load() if "name" in p]      # sam ślad linku to nie plan
    if not kosz:
        return None
    if plan_id:
        wybrany = next((p for p in kosz if p.get("id") == plan_id), None)
    else:
        wybrany = kosz[-1]
    if wybrany is None:
        return None
    plan = {k: v for k, v in wybrany.items() if k != "_usuniety"}
    # wraca celowo: przy odczycie sprzed usunięcia zapis uznawał, że plan usunął ktoś inny, pomijał go i czyścił kosz,
    # więc plan z wynikami przepadał z obu miejsc (symulacja 2026-12-29)
    getattr(_watek, "baza", {}).pop(plan.get("id"), None)
    upsert_plan(plan)
    if not any(p.get("id") == plan.get("id") for p in _load_all()["plans"]):
        return None                                      # nie wrócił: zostaje w koszu
    _kosz_save([p for p in _kosz_load() if p.get("id") != plan.get("id")])
    return plan


def create_plan(athlete: str, name: str, start: date, weeks: int = 4,
                group: str = "") -> dict:
    plan = {
        "id": new_id(), "athlete": athlete, "name": name,
        "group": (group or "").strip(),   # folder/klub
        "created": date.today().isoformat(),
        "start_date": start.isoformat(), "weeks": int(weeks),
        "sessions": [],
    }
    upsert_plan(plan)
    return plan


def folder_osoby(athlete: str) -> str:
    """Folder najnowszego planu osoby. Nowy plan trafia tam, gdy nikt nie wskazał innego: link
    zawodnika szuka następnego planu tylko w tym samym folderze (`ten_sam_folder`)."""
    return next(((p.get("group") or "").strip() for p in sorted(
        get_plans(athlete), key=lambda p: p.get("created") or "", reverse=True) if (p.get("group") or "").strip()), "")


def powtorzone(plan: dict, on: date | None = None) -> set:
    """{(tydzień, które podejście)} tygodni robionych od nowa („Powtórz Week N”), do dnia `on`."""
    return {(int(r["wk"]), r["nr"]) for s in plan.get("sessions") or [] for r in s.get("powtorki") or []
            if on is None or str(r.get("kiedy") or "") <= on.isoformat()}


def plan_end(plan: dict) -> date | None:
    """Ostatni dzień zakresu planu: start + tygodnie, a każdy tydzień robiony od nowa przesuwa koniec o 7 dni. Bez tego
    następny blok startował tydzień za wcześnie i zamykał na telefonie niedokończony plan (symulacja 2026-12-29)."""
    try:
        start = date.fromisoformat(plan["start_date"])
    except Exception:
        return None
    return start + timedelta(days=(int(plan.get("weeks", 0)) + len(powtorzone(plan))) * 7 - 1)


_MIESIACA = ("stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia", "września",
             "października", "listopada", "grudnia")


def daty_planu(plan: dict) -> str:
    """„23 listopada – 20 grudnia”, rok dopiero przy planie z poprzednich lat; bez daty startu dzień zapisania planu
    (Filip 2026-12-27: daty przy planach mniej sucho). Ten sam napis na laptopie i na telefonie podopiecznego."""
    try:
        start = date.fromisoformat(str(plan.get("start_date") or plan.get("created") or "")[:10])
    except ValueError:
        return ""
    koniec = (plan_end(plan) if plan.get("start_date") else None) or start
    dzien = lambda d: f"{d.day} {_MIESIACA[d.month - 1]}"
    od = "" if koniec == start else f"{start.day} – " if (start.year, start.month) == (koniec.year, koniec.month) else f"{dzien(start)} – "
    return od + dzien(koniec) + (f" {koniec.year}" if koniec.year < date.today().year else "")


def is_current(plan: dict, on: date | None = None) -> bool:
    """Czy data (domyślnie dziś) mieści się w zakresie planu."""
    try:
        start = date.fromisoformat(plan["start_date"])
    except Exception:
        return False
    end = plan_end(plan)
    on = on or date.today()
    return bool(end and start <= on <= end)


def czeka_na_poprzedni(plan: dict, plany: list[dict], on: date | None = None) -> bool:
    """Blok ustawiony zaraz po poprzednim, a w poprzednim ktoś robił tydzień od nowa: ten rusza dopiero, gdy tamten się
    skończy. Inaczej link zamykał niedokończony plan (symulacja 2026-12-29). Blok zaczęty przed pierwotnym końcem
    poprzedniego nie czeka: tam dalej wygrywa nowszy."""
    for p in plany:
        dni = 7 * len(powtorzone(p))
        if dni and p is not plan and is_current(p, on) and (plan_end(p) - timedelta(days=dni)).isoformat() < str(plan.get("start_date") or ""):
            return True
    return False


def item_weeks(it: dict) -> dict:
    """Warianty tygodniowe itemu {"1": {sets_n,reps,intent,rest,sets}}.
    Legacy płaskie pola (sets_n/reps/… wprost na itemie) → tydzień 1."""
    ws = it.get("weeks")
    if isinstance(ws, dict) and ws:
        return ws
    legacy = {
        "sets_n": it.get("sets_n", ""),
        "reps": it.get("reps") or it.get("target", ""),
        "intent": it.get("intent", ""),
        "rest": it.get("rest", ""),
        "sets": it.get("sets") or [],
    }
    return {"1": legacy} if any(legacy.values()) else {}


# pola WYKONANIA (zawodnik) — nigdy nie dziedziczą na kolejne tygodnie;
# dziedziczy wyłącznie ROZPISKA (sets_n/reps/intent/rest)
_EXEC_FIELDS = ("load", "sets_done", "session_note", "sets", "wpisana_nazwa")


def week_params(it: dict, wk: int) -> dict:
    """Dawka itemu dla tygodnia wk. Brak wpisu → dziedziczenie z najbliższego
    WCZEŚNIEJSZEGO tygodnia (auto-powielanie rozpiski przy progresji).
    Przy dziedziczeniu odcinamy pola wykonania — inaczej kg/serie/notatka
    z W1 wyglądałyby na telefonie jak już zrobione w W2/W3."""
    ws = item_weeks(it)
    for w in range(int(wk), 0, -1):
        p = ws.get(str(w))
        # PUŁAPKA: dict z samymi pustymi stringami jest truthy — wyczyszczony
        # tydzień zatrzymywał dziedziczenie i zabijał dawkę w nim ORAZ we
        # wszystkich kolejnych (audyt 2026-09-20). Liczy się treść rozpiski.
        if p and any(str(v or "").strip() for k, v in p.items()
                     if k not in _EXEC_FIELDS):
            if w != int(wk):
                p = {k: v for k, v in p.items() if k not in _EXEC_FIELDS}
            return p
        if p and w == int(wk) and any(p.get(k) for k in _EXEC_FIELDS):
            # sam wpis wykonania bez rozpiski: wykonanie z tego tygodnia,
            # dawka z najbliższego wcześniejszego (audyt 2026-09-30 — zawodnik
            # widział „—” zamiast dawki w tygodniu, w którym już coś wpisał)
            wyk = {k: v for k, v in p.items() if k in _EXEC_FIELDS}
            dawka = week_params(it, int(wk) - 1) if int(wk) > 1 else {}
            return {**{k: v for k, v in dawka.items() if k not in _EXEC_FIELDS}, **wyk}
    return {}


def poza_tygodniem(it: dict, wk: int) -> bool:
    """Kreska w komórce tygodnia („-”) = ćwiczenia w tym tygodniu nie ma
    (Filip 2026-12-24: usunąć / dodać ćwiczenie na dany tydzień). Dziedziczy
    się jak dawka: kreska w W3 obowiązuje też w W4, aż trener wpisze dawkę.
    Tak samo ćwiczenie rozpisane dopiero od późniejszego tygodnia: zawodnik widział je
    w Week 1 bez dawki i odhaczał (2026-12-27). Bez rozpiski w żadnym tygodniu zostaje.
    Tydzień, w którym są już wpisy wykonania, zostaje widoczny."""
    def _dawka(w: dict) -> list:
        return [str(w.get(k) or "").strip() for k in ("sets_n", "reps", "intent")]

    def _kreska(w: dict) -> bool:
        return not _dawka(w)[0] and _dawka(w)[1] in ("-", "—", "–")

    p = week_params(it, wk)
    if any(p.get(k) for k in _EXEC_FIELDS):
        return False
    if _kreska(p):
        return True
    rozpisane = {int(k): w for k, w in item_weeks(it).items() if str(k).isdigit() and any(_dawka(w or {}))}
    return not any(k <= int(wk) for k in rozpisane) and any(not _kreska(w) for w in rozpisane.values())


# skok w dal rozpisany jako „test”: zawodnik wpisuje cm, wynik idzie do Performance testing (Filip 2026-12-27)
TESTY_CM = {"broad jump": "BJ", "sl broad jump": "SLBJ"}


def test_cm(it: dict, wk: int) -> str:
    """Typ testu, którego wynik wpisuje się w cm („BJ”, „SLBJ”), albo ""."""
    typ = TESTY_CM.get(" ".join(str(it.get("exercise") or "").lower().split()), "")
    p = week_params(it, wk)             # „3x1 @ test” i „3x1 test”: słowo trafia raz do intencji, raz do powtórzeń
    return typ if "test" in f"{p.get('reps') or ''} {p.get('intent') or ''}".lower() else ""


def ma_cwiczenia(s: dict, wk: int) -> bool:
    """Trening ma w tygodniu wk co robić; dzień, w którym wszystko zaczyna się później, nie czeka na zrobienie."""
    return any(not poza_tygodniem(it, wk) for it in s.get("items") or [])


# ── wykonanie treningu przez zawodnika (telefon) ──────────────────────────
SERIA_OK, SERIA_SKIP = "ok", "skip"


def stan_serii(s: dict) -> str:
    """Stan jednej serii: "ok", "skip" albo "" (nietknięta).

    Zapisy sprzed trybu prowadzonego nie mają pola `stan` — tam wypełnione
    kg albo powtórzenia znaczy „zrobiona"."""
    if not isinstance(s, dict):
        return ""
    stan = (s.get("stan") or "").strip()
    if stan in (SERIA_OK, SERIA_SKIP):
        return stan
    if s.get("tkniete"):        # zawodnik świadomie cofnął — mimo kg w polach
        return ""
    return SERIA_OK if (s.get("reps") or s.get("kg")) else ""


def _load_z_serii(sets_done: list) -> str:
    """Load = ciężary kolejnych ZROBIONYCH serii; pominięta daje „—"."""
    kgs = [(s.get("kg") or "").strip() if stan_serii(s) == SERIA_OK else ""
           for s in sets_done]
    return " / ".join(k or "—" for k in kgs) if any(kgs) else ""


def load_tekstowy(params: dict) -> str:
    """Load wpisany tekstem, a nie wyliczony z serii („80 80 80", „BW",
    „20, 20, BW" — stare wpisy bez sets_done). "" gdy Load jest z serii."""
    load = str((params or {}).get("load") or "").strip()
    serie = [s if isinstance(s, dict) else {}
             for s in ((params or {}).get("sets_done") or [])]
    return load if load and load != _load_z_serii(serie) else ""


def _ustaw_load(params: dict, done: list) -> None:
    """Load po zmianie serii (params jeszcze ze STARYMI sets_done).
    Load z serii liczy się od nowa; Load tekstowy zostaje, dopóki nowe serie
    nie dadzą ciężaru — sama notatka albo ✓ bez kg nie może go skasować
    (recenzja 2026-09-27: 12 takich wpisów w training_plans.json)."""
    tekst = load_tekstowy(params)
    load = _load_z_serii(done)
    if load:
        params["load"] = load
    elif tekst:
        params["load"] = tekst
    else:
        params.pop("load", None)


def ustaw_serie(plan: dict, sess_id: str, item_i: int, wk: int, si: int,
                stan: str, reps: str = "", kg: str = "") -> dict:
    """Odklikanie jednej serii w trakcie treningu (zawodnik, telefon).

    stan: "ok" (zrobiona), "skip" (świadomie pominięta) albo "" (cofnięcie).
    Zapisuje do weeks[wk]["sets_done"][si] i przelicza Load. Zwraca plan —
    zapis do magazynu robi wołający (jeden upsert_plan na akcję)."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    if sess is None:
        return plan
    items = sess.get("items") or []
    if not (0 <= item_i < len(items)):
        return plan
    it = items[item_i]
    params = dict(week_params(it, wk))
    done = [dict(x) for x in (params.get("sets_done") or [])]
    while len(done) <= si:
        done.append({})
    stare = done[si] if isinstance(done[si], dict) else {}
    nowy = {"reps": (reps or "").strip() or (stare.get("reps") or ""),
            "kg": (kg or "").strip() or (stare.get("kg") or ""),
            "stan": stan if stan in (SERIA_OK, SERIA_SKIP) else ""}
    # RPE wpisuje trener (tryb trenera) — klik zawodnika go nie kasuje
    if (stare.get("rpe") or "").strip():
        nowy["rpe"] = stare["rpe"]
    if not nowy["stan"]:
        nowy["tkniete"] = True   # cofnięcie: liczby zostają, stan pusty
    done[si] = nowy
    while done and not (done[-1].get("reps") or done[-1].get("kg")
                        or stan_serii(done[-1])):
        done.pop()
    _ustaw_load(params, done)
    params["sets_done"] = done
    it["weeks"] = dict(item_weeks(it))
    it["weeks"][str(wk)] = params
    return plan


def przecinek_dziesietny(x) -> str:
    """„82.5" → „82,5" (UI po polsku); tekst bez liczb zostaje bez zmian."""
    return re.sub(r"(?<=\d)\.(?=\d)", ",", str(x if x is not None else "").strip())


def zapisz_cwiczenie(plan: dict, sess_id: str, item_i: int, wk: int,
                     serie: list, notatka: str | None = None,
                     exercise: str = "", wpisana: str | None = None) -> bool:
    """Pełny stan JEDNEGO ćwiczenia w tygodniu wk — tryb trenera (telefon).

    serie: [{"kg","reps","rpe","stan": "ok"|"skip"|""}] — każda seria ma
    własne liczby, niezależne od rozpiski (cięższe serie, falowanie).
    Wiersz z liczbami, ale bez ✓, dostaje stan "" + tkniete (jak cofnięcie
    u zawodnika) i nie liczy się do Load. notatka: None = bez zmian,
    "" = usuń, tekst = session_note tego tygodnia. Load wpisany tekstem
    (stary wpis bez serii) zostaje, dopóki serie nie dadzą ciężaru.
    kg_l: ciężar lewej strony przy ćwiczeniu ze `strony` (kg = prawa).
    wpisana: jak notatka — ćwiczenie wpisane przy pozycji z `nazwa_do_wpisania`
    („Core” → „Dead bug”), weeks[wk]["wpisana_nazwa"].

    Ćwiczenie szukane po indeksie i nazwie, potem po samej nazwie (trener
    mógł w międzyczasie przestawić rozpiskę na komputerze). Nie ma go —
    False i plan bez zmian. Zapis do magazynu robi wołający."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    if sess is None:
        return False
    items = sess.get("items") or []
    nazwa = (exercise or "").strip().lower()

    def _nazwa(x: dict) -> str:
        return (x.get("exercise") or "").strip().lower()

    if 0 <= item_i < len(items) and (not nazwa or _nazwa(items[item_i]) == nazwa):
        it = items[item_i]
    else:
        pasujace = [j for j, x in enumerate(items) if nazwa and _nazwa(x) == nazwa]
        if not pasujace:
            return False
        it = items[min(pasujace, key=lambda j: abs(j - item_i))]

    done = []
    for s in serie or []:
        s = s if isinstance(s, dict) else {}
        stan = s.get("stan") if s.get("stan") in (SERIA_OK, SERIA_SKIP) else ""
        nowy = {"reps": str(s.get("reps") or "").strip(),
                "kg": przecinek_dziesietny(s.get("kg")), "stan": stan}
        rpe = przecinek_dziesietny(s.get("rpe"))
        if rpe:
            nowy["rpe"] = rpe
        kg_l = przecinek_dziesietny(s.get("kg_l"))
        if kg_l:
            nowy["kg_l"] = kg_l
        if not stan and (nowy["reps"] or nowy["kg"] or rpe or kg_l):
            nowy["tkniete"] = True
        done.append(nowy)
    while done and not (done[-1]["reps"] or done[-1]["kg"] or done[-1].get("kg_l")
                        or done[-1].get("rpe") or done[-1]["stan"]):
        done.pop()

    # „własny” = tydzień z własną ROZPISKĄ; sam wpis wykonania (zapisany
    # niżej bez dawki) nie czyni tygodnia własnym — inaczej drugi zapis
    # materializował odziedziczoną dawkę
    _own = item_weeks(it).get(str(wk)) or {}
    wlasny = any(str(v or "").strip() for k, v in _own.items() if k not in _EXEC_FIELDS)
    params = dict(week_params(it, wk))
    _ustaw_load(params, done)
    params["sets_done"] = done
    if notatka is not None:
        if notatka.strip():
            params["session_note"] = notatka.strip()
        else:
            params.pop("session_note", None)
    if wpisana is not None:
        if wpisana.strip():
            params["wpisana_nazwa"] = wpisana.strip()
        else:
            params.pop("wpisana_nazwa", None)
    if not wlasny and not any(params.get(k) for k in _EXEC_FIELDS):
        # nic do zapisania — dziedziczenie rozpiski zostaje żywe; stary wpis
        # samego wykonania (wyczyszczona nazwa/notatka bez serii) znika, inaczej
        # telefon dostawał potwierdzenie, a nazwa wracała (przegląd 2026-10-14)
        if str(wk) in item_weeks(it):
            it["weeks"] = dict(item_weeks(it))
            it["weeks"].pop(str(wk), None)
        return True
    if not wlasny:
        # tydzień bez własnej dawki: zapisuję SAMO wykonanie — kopia rozpiski
        # z W1 zamrażała W2 (poprawka dawki w W1 nie schodziła niżej), a
        # week_params umie złożyć „wykonanie + dawka z wcześniejszego tygodnia”
        params = {k: v for k, v in params.items() if k in _EXEC_FIELDS}
    it["weeks"] = dict(item_weeks(it))
    it["weeks"][str(wk)] = params
    return True


def oznacz_start(plan: dict, sess_id: str, wk: int, dzien: str = "") -> dict:
    """„Zacznij trening" — trener widzi, że sesja jest w toku.
    dzien: data z telefonu — seria zrobiona bez zasięgu dostawała datę
    wysyłki, nie treningu (audyt 2026-09-30, SRV-07)."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    if sess is not None:
        sess.setdefault("started_weeks", {})[str(wk)] = \
            _data_z_telefonu(dzien) if dzien else str(date.today())
    return plan


def oznacz_koniec(plan: dict, sess_id: str, wk: int, dzien: str = "") -> dict:
    """„Zakończ trening" — to samo pole, którego używa zapis z desktopu.
    dzien: data z telefonu (wpis wysłany po powrocie zasięgu następnego dnia
    ma datę treningu, nie wysyłki). Tydzień już zakończony zachowuje swoją
    datę — ponowne „Zakończ” po poprawce wpisów nie przesuwa „W1 · 08.09”
    na dziś (audyt 2026-09-30)."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    if sess is not None:
        dw = sess.setdefault("done_weeks", {})
        if str(wk) in dw:
            return plan
        d = _data_z_telefonu(dzien)
        sess["done_date"] = d
        dw[str(wk)] = d
        if d < str(date.today()):            # wysłany po czasie: powiadomienie ma dzień, w którym doszedł
            sess.setdefault("przyszlo_weeks", {})[str(wk)] = str(date.today())
    return plan


def ustaw_ocene(plan: dict, sess_id: str, wk: int, ocena=None, uwaga=None, czas=None) -> dict:
    """Ocena ciężkości sesji (1–10), uwaga zawodnika i czas treningu w minutach
    z ekranu „Zakończ trening”. None = pola nie ruszam (stary telefon, ponowienie
    bez oceny); pusta uwaga kasuje poprzednią. Ocena spoza 1–10 i czas spoza
    1–600 min są pomijane."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    if sess is None:
        return plan
    try:
        o = int(ocena) if ocena is not None and str(ocena).strip() != "" else None
    except (TypeError, ValueError):
        o = None
    if o is not None and 1 <= o <= 10:
        sess.setdefault("ocena_weeks", {})[str(wk)] = o
    if str(czas or "").isdigit() and 1 <= int(czas) <= 600:
        sess.setdefault("czas_weeks", {})[str(wk)] = int(czas)
    if uwaga is not None:
        u = str(uwaga).strip()[:500]
        uw = sess.setdefault("uwaga_weeks", {})
        if u:
            uw[str(wk)] = u
        else:
            uw.pop(str(wk), None)
            if not uw:
                sess.pop("uwaga_weeks", None)
    return plan


# ── powtórzony tydzień (Filip 2026-12-26: „wypadł na parę dni i bez sensu, żeby szedł Week 3, tylko
# drugi raz robi Week 2”). Zawodnik klika „Powtórz Week 2”: wyniki tego tygodnia przechodzą do
# sess["powtorki"], a tydzień jest znów do zrobienia. Wpis to kopia treningu z tym jednym tygodniem,
# więc historia i „Wykonane treningi” czytają go jak zwykły trening.
_POLA_TYGODNI = ("done_weeks", "started_weeks", "ocena_weeks", "uwaga_weeks", "czas_weeks", "przyszlo_weeks")
_POLA_WPISU = ("sets_done", "session_note", "wpisana_nazwa")


def podejscia(sess: dict) -> list[dict]:
    """Trening i jego wcześniejsze podejścia z powtórzonych tygodni — do czytania wyników."""
    return [*(sess.get("powtorki") or []), sess]


def dopisek_powtorki(raz: int) -> str:
    """Powtórzony tydzień: „Week 2 (powtórka)” obok „Week 2” (Filip 2026-12-27), bez liczenia, który to raz."""
    return "" if raz < 2 else " (powtórka)" if raz == 2 else f" (powtórka {raz - 1})"


def ktory_raz(plan: dict, wk) -> int:
    """1 = tydzień robiony pierwszy raz, 2 = powtarzany…"""
    return 1 + max((r["nr"] for s in ensure_sessions(plan) for r in s.get("powtorki") or []
                    if r["wk"] == int(wk)), default=0)


def _ma_wpisy(sess: dict, wk) -> bool:
    k = str(int(wk))
    return any(k in (sess.get(p) or {}) for p in _POLA_TYGODNI) or any(
        (item_weeks(it).get(k) or {}).get(f) for f in _POLA_WPISU
        for it in [*(sess.get("items") or []), *(sess.get("removed_items") or [])])


def mozna_cofnac(plan: dict, wk) -> bool:
    """„Cofnij” przy powtarzanym tygodniu: dopóki nie ma w nim nowych wyników."""
    return ktory_raz(plan, wk) > 1 and not any(_ma_wpisy(s, wk) for s in ensure_sessions(plan))


def powtorz_tydzien(plan: dict, wk: int, oid: str, powod: str = "", dzien: str = "") -> None:
    """Wyniki tygodnia wk ze wszystkich treningów → powtorki, z powodem i dniem powtórzenia (dla trenera).
    Ta sama operacja drugi raz (telefon nie dostał potwierdzenia) niczego nie zmienia."""
    sesje, k = ensure_sessions(plan), str(int(wk))
    if any(r.get("op") == oid for s in sesje for r in s.get("powtorki") or []):
        return
    nr = ktory_raz(plan, wk)

    def _odetnij(it: dict) -> dict:
        kopia = {**{a: b for a, b in it.items() if a != "weeks"}, "weeks": {k: copy.deepcopy(week_params(it, wk))}}
        if poza_tygodniem(it, wk):      # kopia z jednym tygodniem nie wie, że ćwiczenie zaczyna się później
            kopia["weeks"][k]["reps"] = "-"
        tyg = item_weeks(it).get(k)
        if tyg and any(tyg.get(f) for f in _POLA_WPISU):
            # puste pola zamiast usuniętych: _scal_plany przenosi wtedy też skasowanie
            it["weeks"] = {**item_weeks(it), k: {**tyg, "load": load_tekstowy(tyg),
                                                 **{f: [] if f == "sets_done" else "" for f in _POLA_WPISU if f in tyg}}}
        return kopia

    for s in sesje:
        if not _ma_wpisy(s, wk):
            continue
        wpis = {"op": oid, "nr": nr, "wk": int(wk), "kiedy": _data_z_telefonu(dzien), "powod": powod,
                "id": s["id"], "title": s.get("title", ""),
                "items": [_odetnij(it) for it in s.get("items") or []],
                "removed_items": [_odetnij(it) for it in s.get("removed_items") or []]}
        for pole in _POLA_TYGODNI:
            if k in (s.get(pole) or {}):
                wpis[pole] = {k: s[pole][k]}
                s[pole] = {a: b for a, b in s[pole].items() if a != k}
        s["done_date"] = max((s.get("done_weeks") or {}).values(), default="")
        s["powtorki"] = [*(s.get("powtorki") or []), wpis]


def dawne_podejscie(plan: dict, sess: dict, wk: int, nr: int) -> dict:
    """Trening z podejścia `nr` do tygodnia wk (wpis w `powtorki`). Nic z niego wtedy nie doszło = pusty, z dniem i powodem
    tej powtórki, jeszcze niedopisany do treningu."""
    ten = lambda s: next((r for r in s.get("powtorki") or [] if (r["wk"], r["nr"]) == (int(wk), nr)), None)
    if ten(sess):
        return ten(sess)
    wzor, k = next(filter(None, map(ten, ensure_sessions(plan))), {}), str(int(wk))
    items = []
    for it in copy.deepcopy(sess.get("items") or []):
        dawka = {f: v for f, v in week_params(it, wk).items() if f not in _EXEC_FIELDS}
        items.append({**it, "weeks": {k: {**dawka, "reps": "-"} if poza_tygodniem(it, wk) else dawka}})
    return {"op": wzor.get("op", ""), "nr": nr, "wk": int(wk), "kiedy": wzor.get("kiedy", ""), "powod": wzor.get("powod", ""),
            "id": sess["id"], "title": sess.get("title", ""), "items": items, "removed_items": []}


def cofnij_powtorke(plan: dict, wk: int) -> str:
    """Wyniki sprzed ostatniego „Powtórz” wracają na miejsce. "" albo powód odmowy."""
    if ktory_raz(plan, wk) == 1:
        return ""                                     # już cofnięte
    if not mozna_cofnac(plan, wk):
        return "W tym tygodniu są już nowe wyniki"
    nr, k = ktory_raz(plan, wk) - 1, str(int(wk))
    for s in ensure_sessions(plan):
        wpis = next((r for r in s.get("powtorki") or [] if (r["wk"], r["nr"]) == (int(wk), nr)), None)
        if wpis is None:
            continue
        wolne, dawne = list(s.get("items") or []), [x.get("exercise") for x in wpis["items"]]
        for stary in wpis["items"]:
            wyk = {f: v for f, v in stary["weeks"][k].items() if f in _EXEC_FIELDS and v}
            it = next((x for x in wolne if x.get("exercise") == stary.get("exercise")), None) or next(
                (x for x in wolne if stary.get("exercise") in (x.get("bylo") or []) and x.get("exercise") not in dawne), None)
            if it is not None:
                wolne.remove(it)
                if wyk:
                    it["weeks"] = {**item_weeks(it), k: {**(item_weeks(it).get(k) or {}), **wyk}}
            elif wyk:                                 # trener usunął ćwiczenie w międzyczasie
                s["removed_items"] = [*(s.get("removed_items") or []), stary]
        for stary in wpis["removed_items"]:
            it = next((x for x in s.get("removed_items") or [] if x.get("exercise") == stary.get("exercise")), None)
            if it is not None and stary["weeks"][k]:
                it["weeks"] = {**item_weeks(it), k: stary["weeks"][k]}
        for pole in _POLA_TYGODNI:
            if wpis.get(pole):
                s[pole] = {**(s.get(pole) or {}), **wpis[pole]}
        s["done_date"] = max((s.get("done_weeks") or {}).values(), default="")
        s["powtorki"] = [r for r in s["powtorki"] if r is not wpis]
    return ""


def _data_z_telefonu(dzien: str) -> str:
    """Data RRRR-MM-DD z telefonu, jeśli wiarygodna (ostatnie 31 dni, tyle telefon trzyma niewysłane wpisy; nie
    później niż jutro — strefa czasowa telefonu), inaczej dzisiejsza."""
    from datetime import timedelta
    dzis = date.today()
    try:
        d = date.fromisoformat(str(dzien or "").strip())
    except ValueError:
        return str(dzis)
    return str(d) if dzis - timedelta(days=31) <= d <= dzis + timedelta(days=1) else str(dzis)


_POLA_SERII = ("kg", "kg_l", "reps", "rpe", "stan")


def scal_serie(baza: list, moje: list, obecne: list) -> list:
    """Scalanie trójstronne serii jednego ćwiczenia w tygodniu, pole po polu.

    baza — serie, które telefon widział, zanim coś zmienił; moje — serie
    z telefonu; obecne — serie w planie teraz. Pole zmienione na telefonie
    (moje ≠ baza) wygrywa, każde inne zostaje z planu. Trener i zawodnik
    wpisujący w tym samym ćwiczeniu nie kasują sobie serii, a wpis wysłany
    z opóźnieniem (brak zasięgu) nie cofa tego, czego telefon nie ruszał
    (audyt 2026-09-30: A3-01, OFF-09)."""
    def _s(lst, i):
        x = lst[i] if isinstance(lst, list) and i < len(lst) else {}
        return x if isinstance(x, dict) else {}

    def _v(x, f, plan=False):
        # stan z telefonu DOSŁOWNIE: "" z liczbami = „wpisane, bez ✓”;
        # stan_serii zrobiłby z tego „zrobiona” (weryfikacja 2026-09-30:
        # kg bez ✓ szło jako seria zrobiona, cofnięcia ✓ nie dało się zapisać).
        # Tylko wpis z planu może być stary, bez pola `stan` (kg = zrobiona).
        if f == "stan":
            return stan_serii(x) if plan else (str(x.get("stan") or "").strip()
                                               if x.get("stan") in (SERIA_OK, SERIA_SKIP) else "")
        return str(x.get(f) or "").strip()

    def _pole(b, m, c, f):
        if _v(m, f) == _v(b, f):
            return _v(c, f, plan=True)
        # liczba wstawiona samym ✓ (podpowiedź) ustępuje wpisanej przez drugą
        # stronę — ✓ trenera kasował 85×4 zawodnika (weryfikacja R1-02)
        if f in (m.get("auto") or ()) and _v(c, f, plan=True):
            return _v(c, f, plan=True)
        return _v(m, f)

    n = max(len(baza or []), len(moje or []), len(obecne or []))
    out = []
    for i in range(n):
        b, m, c = _s(baza, i), _s(moje, i), _s(obecne, i)
        out.append({f: _pole(b, m, c, f) for f in _POLA_SERII})
    while out and not any(out[-1].values()):
        out.pop()
    return out


# ── zmiany rozpiski z telefonu (tryb trenera, Filip 2026-09-28: „usunąć,
#    dodać, zamienić" w trakcie treningu) ────────────────────────────────────
def rozpiska_z_tekstu(dawka: str, inh: dict | None = None) -> dict:
    """„3 x 6 @ rpe 8" → {sets_n, reps, intent} — ta sama składnia co komórka
    siatki (apply_grid). Bez „@" intent dziedziczy z inh, pusty tekst → inh."""
    inh = inh or {}
    cell = (dawka or "").strip()
    if not cell:
        return {k: inh.get(k, "") for k in ("sets_n", "reps", "intent", "rest")}
    # zapis z dyktanda („4x6 rpe 8”, „2x 8-12 rb 9”) do jednej notacji: bez
    # tego RPE lądowało w powtórzeniach i ✓ nie wstawiał liczby (audyt 2026-10-04)
    from .dyktando import normalizuj_dawke
    cell = normalizuj_dawke(cell).strip() or cell
    intent = inh.get("intent", "")
    if "@" in cell:
        cell, _int = cell.split("@", 1)
        intent = _int.strip()
    s, r = split_dose(cell.strip())
    return {"sets_n": s, "reps": r, "intent": intent, "rest": inh.get("rest", "")}


def _znajdz_item(sess: dict, item_i: int, exercise: str) -> int:
    """Indeks ćwiczenia po pozycji i nazwie, potem po samej nazwie (jak
    w zapisz_cwiczenie). -1 = nie ma."""
    items = sess.get("items") or []
    nazwa = (exercise or "").strip().lower()

    def _nazwa(x: dict) -> str:
        return (x.get("exercise") or "").strip().lower()

    if 0 <= item_i < len(items) and (not nazwa or _nazwa(items[item_i]) == nazwa):
        return item_i
    pasujace = [j for j, x in enumerate(items) if nazwa and _nazwa(x) == nazwa]
    if not pasujace:            # ćwiczenie dostało w międzyczasie nową nazwę
        dawne = [j for j, x in enumerate(items) if nazwa
                 and nazwa in [str(b).strip().lower() for b in (x.get("bylo") or [])]]
        return dawne[0] if len(dawne) == 1 else -1
    return min(pasujace, key=lambda j: abs(j - item_i))


def zapamietaj_nazwe(it: dict, stara: str) -> None:
    """Ćwiczenie zmieniło nazwę ze `stara`. Telefon może mieć niewysłane wpisy
    pod starą — po `bylo` trafiają do tego ćwiczenia, a nie do sąsiada, który
    stanął pod jego numerem (2026-12-24)."""
    stara, nowa = (stara or "").strip(), (it.get("exercise") or "").strip().lower()
    bylo = [b for b in (it.get("bylo") or [])
            if str(b).strip().lower() not in (nowa, stara.lower())]
    if stara and stara.lower() != nowa:
        bylo.append(stara)
    if bylo:
        it["bylo"] = bylo[-5:]
    else:
        it.pop("bylo", None)


def dopasuj_wiersze(wiersze: list[dict], stare: list[dict],
                    archiwum: list[dict]) -> list:
    """Czyje wyniki dostaje każdy wiersz edytora: pozycja zapisanego treningu
    (albo z `removed_items`) lub None. Jedna pozycja najwyżej raz.

    `_zr` = [indeks, nazwa] pozycji, z której wiersz powstał. Po kolei:
    ta sama nazwa co w źródle → ta sama nazwa co inna wolna pozycja (zamiana dwóch
    ćwiczeń nazwami: wyniki idą za ćwiczeniem) → zmieniona nazwa wiersza (wyniki
    zostają, jak przy zamianie na siłowni) → ćwiczenie z archiwum (2026-12-24)."""
    def _n(x) -> str:
        return str(x or "").strip().lower()

    wynik: list = [None] * len(wiersze)
    wolne = list(range(len(stare)))
    zr = [w.get("_zr") or [None, ""] for w in wiersze]

    def _wez(pos: int, pasuje: list) -> None:
        if wynik[pos] is None and pasuje:
            blisko = zr[pos][0] if isinstance(zr[pos][0], int) else pos
            j = min(pasuje, key=lambda x: abs(x - blisko))
            wolne.remove(j)
            wynik[pos] = stare[j]

    def _pod_nazwa(nazwa) -> list:
        return [j for j in wolne if _n(nazwa) and _n(stare[j].get("exercise")) == _n(nazwa)]

    bez_zmian = [i for i, w in enumerate(wiersze) if _n(w.get("exercise")) == _n(zr[i][1])]
    for i in bez_zmian:                       # najpierw dokładne miejsce, potem najbliższe
        _wez(i, [j for j in _pod_nazwa(zr[i][1]) if j == zr[i][0]])
    for i in bez_zmian:
        _wez(i, _pod_nazwa(zr[i][1]))
    for i, w in enumerate(wiersze):
        _wez(i, _pod_nazwa(w.get("exercise")))
    for i in range(len(wiersze)):
        _wez(i, _pod_nazwa(zr[i][1]) or [
            j for j in wolne if _n(zr[i][1])
            and _n(zr[i][1]) in [_n(b) for b in (stare[j].get("bylo") or [])]])
    z_arch = list(archiwum)
    for i, w in enumerate(wiersze):
        for nazwa in (w.get("exercise"), zr[i][1]):
            o = next((x for x in reversed(z_arch) if _n(nazwa)
                      and _n(x.get("exercise")) == _n(nazwa)), None)
            if wynik[i] is None and o is not None:
                z_arch = [x for x in z_arch if x is not o]
                wynik[i] = o
    return wynik


# ── Ten sam plan zmieniony w dwóch miejscach naraz (2026-12-29) ─────────────
#    Trener ma otwarty edytor, a rozpiska zmienia się z czatu, z telefonu albo z drugiego
#    komputera. Pole, które zmieniła jedna strona, zostaje z tej strony; gdy obie — moje.

def _pole(x):
    """Wartość do porównań: brak, None i pusty tekst to to samo."""
    x = x.strip() if isinstance(x, str) else x
    return None if x in ("", None, [], {}) else x


def _dawka_tyg(v) -> dict:
    """Tydzień pozycji bez wykonania i pustych pól."""
    return {k: str(x).strip() for k, x in (v if isinstance(v, dict) else {}).items()
            if k not in _EXEC_FIELDS and _pole(x) is not None}


def rozpiska_pozycji(it: dict) -> dict:
    """Pozycja planu bez wykonania — to, co rozpisał trener."""
    tyg = {str(k): _dawka_tyg(v) for k, v in (it.get("weeks") or {}).items()}
    return {**{k: _pole(v) for k, v in it.items()
               if k not in ("weeks", "film") and not k.startswith("_") and _pole(v) is not None},
            "weeks": {k: d for k, d in tyg.items() if d}}


def _ksztalt(p: dict) -> dict:
    """Plan bez wykonania zawodnika."""
    def _dzien(s: dict) -> dict:
        return {**{k: _pole(v) for k, v in s.items()
                   if k not in ("items", *_WYKONANIE_SESJI) and _pole(v) is not None},
                "items": [rozpiska_pozycji(i) for i in s.get("items") or []]}
    return {**{k: _pole(v) for k, v in p.items() if k != "sessions" and _pole(v) is not None},
            "sessions": [_dzien(s) for s in p.get("sessions") or []]}


def _pary_pozycji(stare: list[dict], nowe: list[dict]) -> list:
    """Dla każdej pozycji `stare`: indeks tej samej pozycji w `nowe` albo None. Po kolei: ta sama
    nazwa na swoim miejscu → przeniesiona → zapamiętana stara nazwa (`bylo`) → nowa nazwa w tym
    samym miejscu listy (_podobne)."""
    from difflib import SequenceMatcher

    def _n(x) -> str:
        return str(x or "").strip().lower()
    a, b = [_n(x.get("exercise")) for x in stare], [_n(x.get("exercise")) for x in nowe]
    pary: list = [None] * len(a)
    wolne, luki = set(range(len(b))), []

    def _wez(i: int, pasuje: list) -> None:
        if pary[i] is None and pasuje:
            pary[i] = min(pasuje, key=lambda j: abs(j - i))
            wolne.discard(pary[i])

    if len(set(a)) < len(a) or len(set(b)) < len(b):       # to samo ćwiczenie dwa razy w dniu: rozróżnia je dawka
        ra, rb = ([(_pole(x.get("section")), rozpiska_pozycji(x)["weeks"]) for x in y] for y in (stare, nowe))
        for i in range(len(a)):
            if a.count(a[i]) > 1 or b.count(a[i]) > 1:
                _wez(i, [j for j in sorted(wolne) if b[j] == a[i] and rb[j] == ra[i]])
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                _wez(i, [j] if j in wolne else [])
        elif op == "replace":
            luki.append((i1, i2, j1, j2))
    for i in range(len(a)):
        _wez(i, [j for j in wolne if a[i] and b[j] == a[i]])
    for i in range(len(a)):
        _wez(i, [j for j in wolne if a[i] and a[i] in [_n(x) for x in nowe[j].get("bylo") or []]])

    def _podobne(i: int, j: int) -> int:
        """Czy to ta sama pozycja pod nową nazwą: podobna nazwa (2), ten sam numer, te same dawki."""
        if _pole(stare[i].get("section")) != _pole(nowe[j].get("section")):
            return 0
        x, y = rozpiska_pozycji(stare[i])["weeks"], rozpiska_pozycji(nowe[j])["weeks"]
        sx, sy = set(a[i].split()), set(b[j].split())
        nazwa = sx <= sy or sy <= sx or SequenceMatcher(None, a[i], b[j]).ratio() >= .6
        return 2 * nazwa + (_pole(stare[i].get("slot")) == _pole(nowe[j].get("slot"))) + all(
            y.get(k) == d for k, d in x.items())

    for i1, i2, j1, j2 in luki:
        prog = 1 if i2 - i1 == j2 - j1 else 2      # obok zmiany nazwy coś jeszcze dopisano: ostrożniej
        for ile, i, j in sorted(((-_podobne(i, j), i, j) for i in range(i1, i2) for j in range(j1, j2)
                                 if pary[i] is None and j in wolne)):
            if -ile >= prog and j in wolne:
                _wez(i, [j])
    return pary


def _scal_pola(moj: dict, baza: dict, obok: dict, bez: tuple = ()) -> dict:
    out = {}
    for k in ("removed_items", "usuniete_dni"):          # obie strony coś usunęły: zostają oba komplety wyników
        m, b, o = (x.get(k) or [] for x in (moj, baza, obok))
        if k not in bez and m != b and o != b:
            out[k] = [x for x in o if x in m or x not in b] + [x for x in m if x not in b and x not in o]
    for k in [k for k in dict.fromkeys([*moj, *obok]) if k not in out]:
        zrodlo = obok if _pole(moj.get(k)) == _pole(baza.get(k)) else moj
        if k not in bez and k in zrodlo:
            out[k] = zrodlo[k]
    return out


def _scal_pozycje(moj: dict, baza: dict, obok: dict) -> dict:
    """Jedna pozycja planu. Dawka tygodnia to jedna całość; z wykonania moje jest tylko to, co zmieniłem."""
    out = _scal_pola(moj, baza, obok, ("weeks",))
    m, b, o = ({str(k): v for k, v in (x.get("weeks") or {}).items()} for x in (moj, baza, obok))
    tyg = {}
    for k in dict.fromkeys([*o, *m]):
        zrodlo = o if _dawka_tyg(m.get(k)) == _dawka_tyg(b.get(k)) else m
        mk, bk, ok = (x.get(k) if isinstance(x.get(k), dict) else {} for x in (m, b, o))
        wyk = {f: x for f in _EXEC_FIELDS if (x := (mk if mk.get(f) != bk.get(f) else ok).get(f)) is not None}
        if k in zrodlo and not isinstance(zrodlo[k], dict):
            tyg[k] = zrodlo[k]
        elif k in zrodlo or wyk:
            tyg[k] = {**{f: x for f, x in (zrodlo.get(k) or {}).items() if f not in _EXEC_FIELDS}, **wyk}
    if "weeks" in moj or "weeks" in obok:
        out["weeks"] = tyg
    return out


def _wpisy(it: dict) -> dict:
    """{tydzień: wykonanie} pozycji."""
    return {str(k): d for k, v in (it.get("weeks") or {}).items() if isinstance(v, dict)
            and (d := {f: v[f] for f in _EXEC_FIELDS if v.get(f)})}


def _scal_wiersze(wiersze: list[dict], skad: list, baza: list[dict], obok: list[dict], wpisy: bool = False) -> list:
    """Moje wiersze (skad[i] = indeks w `baza`, None = dopisany) połączone z `obok`.
    wpisy: ćwiczenie usunięte obok zostaje, gdy właśnie wpisałem do niego wyniki.
    Zwraca [(wiersz, indeks w `obok` albo None)]."""
    pary = _pary_pozycji(baza, obok)
    wolne = [j for j in range(len(obok)) if j not in pary]

    def _dopisane_obok(w: dict) -> "int | None":
        """Moje dopisane ćwiczenie jest już w magazynie: ponowiony zapis albo wiadomość wysłana przed odpowiedzią."""
        n = str(w.get("exercise") or "").strip().lower()
        j = next((j for j in wolne if n and str(obok[j].get("exercise") or "").strip().lower() == n
                  and _pole(obok[j].get("section")) == _pole(w.get("section"))), None)
        if j is not None:
            wolne.remove(j)
        return j

    glowa, bloki, kolej = [], [], []       # blok: [indeks w `obok`, [wiersz i moje dopisane po nim]]
    for w, i in zip(wiersze, skad):
        j = pary[i] if i is not None else _dopisane_obok(w)
        if j is not None:
            bloki.append([j, [(_scal_pozycje(w, baza[i] if i is not None else {}, obok[j]), j)]])
            kolej += [] if i is None else [i]
        elif i is None or rozpiska_pozycji(w) != rozpiska_pozycji(baza[i]) or wpisy and _wpisy(w) != _wpisy(baza[i]):
            (bloki[-1][1] if bloki else glowa).append((w, None))
        # inaczej: obok usunęli, a ja tego nie ruszałem
    if kolej == sorted(kolej):             # nie przestawiałem ćwiczeń — kolejność z `obok`
        bloki.sort(key=lambda x: x[0])
    for j in wolne:
        k = max((n for n, x in enumerate(bloki) if x[0] < j), key=lambda n: bloki[n][0], default=None)
        nowy = [j, [(copy.deepcopy(obok[j]), j)]]
        if k is not None:                  # zaraz za ćwiczeniem, po którym je dopisano
            nowy[1] += bloki[k][1][1:]
            del bloki[k][1][1:]
        bloki.insert(0 if k is None else k + 1, nowy)
    return glowa + [x for blok in bloki for x in blok[1]]


def scal_items(moje: list[dict], baza: list[dict], obok: list[dict]) -> list[dict]:
    """Ćwiczenia dnia zmienione przeze mnie i przez kogoś obok od stanu `baza`."""
    skad: list = [None] * len(moje)
    for i, j in enumerate(_pary_pozycji(baza, moje)):
        if j is not None:
            skad[j] = i
    return [w for w, _ in _scal_wiersze(moje, skad, baza, obok, wpisy=True)]


def scal_edytor(wiersze: list[dict], baza: list[dict], obok: list[dict]) -> list[dict]:
    """Wiersze otwartego edytora + zmiany, które weszły do planu od jego otwarcia (`baza`).
    Wiersze bez nazwy zostają na swoich miejscach."""
    def _nazwany(w) -> bool:
        return bool((w.get("exercise") or "").strip())
    nr = {id(b): i for i, b in enumerate(baza)}
    czyje = iter(dopasuj_wiersze([w for w in wiersze if _nazwany(w)], baza, []))
    skad = [nr.get(id(next(czyje))) if _nazwany(w) else None for w in wiersze]
    return [w if j is None else {"note": "", "tempo": "", **w, "_zr": [j, obok[j].get("exercise") or ""]}
            for w, j in _scal_wiersze(wiersze, skad, baza, obok)]


def _scal_plan(moj: dict, baza: dict, obok: dict) -> dict:
    """Cały plan: `obok` = wersja z magazynu, w której ktoś zmienił rozpiskę po moim odczycie."""
    m, b, o = ({s.get("id") or "": s for s in p.get("sessions") or []} for p in (moj, baza, obok))
    if any("" in d or len(d) != len(p.get("sessions") or []) for d, p in ((m, moj), (b, baza), (o, obok))):
        return moj                         # dni bez własnych id — nie ma po czym łączyć
    wspolne = [x for x in m if x in b and x in o]
    dni = {}
    for x in wspolne:
        mi, bi, oi = (d[x].get("items") or [] for d in (m, b, o))
        dni[x] = {**_scal_pola(m[x], b[x], o[x], ("items",)), "items": scal_items(mi, bi, oi)}
        for it, j, k in zip(bi, _pary_pozycji(bi, mi), _pary_pozycji(bi, oi)):
            if j is None and k is not None and _wpisy(oi[k]) != _wpisy(it):      # usunąłem, a obok ktoś właśnie wpisał wyniki
                _dopisz_do_usunietych(dni[x], oi[k], _wpisy(oi[k]))
    # dzień usunięty obok wraca tylko z moją zmianą albo z wpisanymi właśnie wynikami
    ids = [x for x in m if x in dni or x not in b or x in o or m[x] != b[x]]
    if wspolne == [x for x in b if x in dni]:              # nie przestawiałem dni
        kolej = iter([x for x in o if x in dni])
        ids = [next(kolej) if x in dni else x for x in ids]
    for n, x in enumerate(list(o)):
        if x not in b and x not in ids:                    # dzień dopisany obok
            przed = next((y for y in reversed(list(o)[:n]) if y in ids), None)
            ids.insert(0 if przed is None else ids.index(przed) + 1, x)
    return {**_scal_pola(moj, baza, obok, ("sessions",)),
            "sessions": [dni.get(x) or m.get(x) or o[x] for x in ids]}


def usun_cwiczenie(plan: dict, sess_id: str, item_i: int, exercise: str = "") -> bool:
    """Ćwiczenie znika z planu (wszystkie tygodnie); z wpisami zawodnika →
    removed_items, tak jak przy usunięciu w edytorze. Numery porządkuje
    normalize_slots (samotne „1a" → „1")."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    if sess is None:
        return False
    j = _znajdz_item(sess, item_i, exercise)
    if j < 0:
        return False
    it = sess["items"].pop(j)
    if item_has_content(it):
        sess["removed_items"] = list(sess.get("removed_items") or []) + [it]
    normalize_slots(sess["items"])
    return True


def dodaj_cwiczenie(plan: dict, sess_id: str, section: str, exercise: str,
                    dawka: str = "", wk: int = 1, slot: str = "") -> bool:
    """Nowe ćwiczenie na końcu sekcji; rozpiska od tygodnia wk (wcześniejsze
    tygodnie puste — nie dopisuję wstecz). Bez slotu dostaje kolejny numer."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    nazwa = (exercise or "").strip()
    if sess is None or not nazwa:
        return False
    items = sess.setdefault("items", [])
    section = section or "Main"
    if not slot:
        numery = [int(m.group(1)) for x in items if x.get("section") == section
                  for m in [re.match(r"^\s*(\d+)", str(x.get("slot") or ""))] if m]
        slot = str(max(numery) + 1 if numery else 1)
    nowy = {"slot": slot, "exercise": nazwa, "section": section, "note": "",
            "weeks": {str(max(int(wk), 1)): rozpiska_z_tekstu(dawka)}}
    ostatni = max((j for j, x in enumerate(items) if x.get("section") == section),
                  default=-1)
    items.insert(ostatni + 1, nowy)
    return True


def zamien_cwiczenie(plan: dict, sess_id: str, item_i: int, exercise: str,
                     nowe: str, dawka: str = "", wk: int = 1) -> bool:
    """Inne ćwiczenie w tym samym miejscu (numer i sekcja zostają). Nowa dawka — od tygodnia wk; wpisy
    tygodnia (kg/serie/notatka) zostają. Bez dawki rozpiska bez zmian. Gdy wcześniejsze tygodnie są już
    zrobione, stare ćwiczenie zostaje w nich pod swoją nazwą, a nowe wchodzi od tygodnia wk: inaczej
    „nie zrobił, ból kolana” przechodziło na ćwiczenie, którego wtedy nie było (2026-12-27)."""
    sess = next((s for s in ensure_sessions(plan) if s["id"] == sess_id), None)
    nazwa = (nowe or "").strip()
    if sess is None or not nazwa:
        return False
    j = _znajdz_item(sess, item_i, exercise)
    if j < 0:
        return False
    it, tyg = sess["items"][j], int(wk)
    inne = nazwa.lower() != (it.get("exercise") or "").strip().lower()
    if inne and any(k.isdigit() and int(k) < tyg and any(w.get(f) for f in _EXEC_FIELDS)
                    for k, w in item_weeks(it).items()):
        stare, it = it, {**copy.deepcopy(it), "exercise": nazwa, "note": "", "weeks": {
            str(tyg): copy.deepcopy(week_params(it, tyg)),
            **{k: copy.deepcopy(w) for k, w in item_weeks(it).items() if k.isdigit() and int(k) > tyg}}}
        it.pop("bylo", None)
        stare["weeks"] = {**{k: w for k, w in item_weeks(stare).items() if k.isdigit() and int(k) < tyg},
                          str(tyg): {"sets_n": "", "reps": "-", "intent": "", "rest": ""}}
        sess["items"].insert(j + 1, it)
    else:
        if inne:
            # uwagi z planu („do przepalenia”) opisywały stare ćwiczenie — zawodnik
            # widział je przy nowym (e2e 2026-10-06); notatka z sesji zostaje w weeks
            it["note"] = ""
        stara, it["exercise"] = it.get("exercise") or "", nazwa
        zapamietaj_nazwe(it, stara)
    if (dawka or "").strip():
        params = dict(week_params(it, wk))
        _d = lambda p: [str(p.get(k) or "").strip() for k in ("sets_n", "reps", "intent")]
        stara_d = _d(params)
        params.update(rozpiska_z_tekstu(dawka, params))
        it["weeks"] = dict(item_weeks(it))
        it["weeks"][str(wk)] = params
        # „od Week 2”: dalsze tygodnie z tą samą dawką wpisaną wprost idą za nową — wracała
        # w nich stara (audyt 2026-12-25). Stop na innej dawce (progresja) i na zrobionym tygodniu.
        for k in sorted(int(x) for x in it["weeks"] if str(x).isdigit() and int(x) > int(wk)):
            p = it["weeks"][str(k)] or {}
            if not any(_d(p)):
                continue                                    # pusty i tak dziedziczy
            if _d(p) != stara_d or p.get("sets_done") or p.get("load"):
                break
            it["weeks"][str(k)] = {**p, **rozpiska_z_tekstu(dawka, p)}
    return True


def wykonanie_sesji(sess: dict, wk: int) -> list[dict]:
    """Co zawodnik odklikał w tygodniu wk — dla panelu trenera.

    Zwraca po jednym wpisie na ćwiczenie, które ma jakikolwiek ślad:
    [{"exercise","slot","section","serie":[{"nr","stan","reps","kg","rpe"}],
      "zrobione","pominiete","note"}]."""
    out = []
    for it in (sess.get("items") or []):
        p = week_params(it, wk)
        done = p.get("sets_done") or []
        serie = [{"nr": i + 1, "stan": stan_serii(s),
                  "reps": (s.get("reps") or "").strip(),
                  "kg": (s.get("kg") or "").strip(),
                  "kg_l": (s.get("kg_l") or "").strip(),
                  "rpe": (s.get("rpe") or "").strip()}
                 for i, s in enumerate(done) if stan_serii(s) or s.get("reps")
                 or s.get("kg") or s.get("kg_l") or s.get("rpe")]
        nazwa = (p.get("wpisana_nazwa") or "").strip()
        if not serie and not (p.get("session_note") or "").strip() and not nazwa:
            continue
        out.append({
            "exercise": it.get("exercise", "") + (f" · {nazwa}" if nazwa else ""),
            "slot": str(it.get("slot", "") or ""),
            "section": it.get("section", "Main"),
            "serie": serie,
            "zrobione": sum(1 for s in serie if s["stan"] == SERIA_OK),
            "pominiete": sum(1 for s in serie if s["stan"] == SERIA_SKIP),
            "note": (p.get("session_note") or "").strip(),
        })
    return out


def merge_week_rows(old_items: list[dict], new_rows: list[dict],
                    section: str, wk: int,
                    dropped: list | None = None) -> list[dict]:
    """Nowa lista itemów sekcji po edycji tygodnia wk.

    new_rows: [{"slot","exercise","note","params":{sets_n,reps,intent,rest,sets}}]
    Dawki INNYCH tygodni przenoszone ze starego itemu — dopasowanie po nazwie
    ćwiczenia, w drugiej kolejności po pozycji (rename zachowuje progresję).
    dropped (opcjonalnie): lista, do której trafią stare itemy USUNIĘTE
    w tym zapisie — pozwala wołającemu zarchiwizować wyniki zawodnika."""
    used: set[int] = set()
    out: list[dict] = []
    for pos, r in enumerate(new_rows):
        prev = None
        for j, o in enumerate(old_items):
            if j not in used and o.get("exercise", "") == r.get("exercise", ""):
                prev, _ = o, used.add(j)
                break
        if prev is None and pos < len(old_items) and pos not in used:
            prev = old_items[pos]
            used.add(pos)
        ws = dict(item_weeks(prev)) if prev else {}
        params = dict(r.get("params") or {})
        # Edytor trenera dotyka TYLKO rozpiski (sets_n/reps/intent/rest).
        # Dane WYKONANIA wpisane przez zawodnika (load, sets_done,
        # session_note) + legacy sets — zachowujemy ze starego wpisu tego
        # tygodnia, inaczej zapis trenera skasowałby wyniki podopiecznego.
        # Wyjątek: klucz JAWNIE dostarczony przez edytor (Main ma kolumnę
        # Load) wygrywa — puste pole = trener celowo wyczyścił.
        key_wk = str(int(wk))
        prev_wk = ws.get(key_wk) or {}
        for _exec in _EXEC_FIELDS:
            if _exec not in params and prev_wk.get(_exec):
                params[_exec] = prev_wk[_exec]
        # NIE materializuj tygodnia przy samym PRZEGLĄDANIU: jeśli ten
        # tydzień nie miał jawnego wpisu, a edytor oddaje dokładnie to,
        # co wynika z dziedziczenia (i zero wykonania) — zostaw
        # dziedziczenie żywe. Inaczej klikanie pigułek Week 2/3/4
        # zamrażałoby kopie i późniejsza poprawka W1 nie propagowałaby
        # (kontrakt: „rozpisanie T1 powiela się na T2").
        if key_wk not in ws:
            inh = week_params(prev, wk) if prev is not None else {}
            same_as_inh = all(
                (params.get(f) or "") == (inh.get(f) or "")
                for f in ("sets_n", "reps", "intent", "rest"))
            has_exec = any(params.get(f) for f in _EXEC_FIELDS)
            if same_as_inh and not has_exec:
                out.append({"section": section,
                            "slot": r.get("slot", ""),
                            "exercise": r.get("exercise", ""),
                            "note": r.get("note", ""),
                            "weeks": ws})
                continue
        ws[key_wk] = params
        out.append({"section": section,
                    "slot": r.get("slot", ""),
                    "exercise": r.get("exercise", ""),
                    "note": r.get("note", ""),
                    "weeks": ws})
    if dropped is not None:
        dropped.extend(o for j, o in enumerate(old_items) if j not in used)
    return out


def split_dose(dose: str) -> tuple[str, str]:
    """'3 x 5' → ('3','5'); '2 x 30 sec' → ('2','30 sec'); 'AMRAP' → ('','AMRAP').
    Jedno źródło parsowania dawki dla edytora tygodniowego i siatki."""
    m = re.match(r"^\s*(\d+(?:\s*-\s*\d+)?)\s*[x×X]\s*(.+)$", dose or "")
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", (dose or "").strip()


def apply_grid(old_items: list[dict], section: str, grid_rows: list[dict],
               weeks_n: int, dropped: list | None = None) -> list[dict]:
    """Zapis widoku SIATKI (Excel-owy: wiersz = ćwiczenie, kolumny W1..Wn).

    grid_rows: [{"slot","exercise","note",
                 "doses":{1:"3 x 5 @ rpe 8", 2:"", ...}}]
    Komórka Wk niesie pełną dawkę jak w Excelach Filipa:
    "sets x reps @ intent" (np. "3 x 6 @ rpe 8"); bez "@" → intent
    dziedziczony. PUSTA komórka = dziedzicz cały tydzień (nie
    materializuje — mechanizm same_as_inh w merge_week_rows).
    Rest i wyniki zawodnika (load/sets_done/notatki) nietykane —
    siatka nie dostarcza tych kluczy (Rest → widok Edytor)."""
    items = [it for it in old_items]
    first_dropped: list = []
    for wk in range(1, max(int(weeks_n), 1) + 1):
        used: set[int] = set()
        rows_wk = []
        for pos, g in enumerate(grid_rows):
            # dopasuj BIEŻĄCY item (po nazwie, potem pozycji) — po zapisie
            # W1 kaskada widzi już zaktualizowane itemy (rename działa)
            prev = None
            for j, o in enumerate(items):
                if j not in used and o.get("exercise", "") == \
                        g.get("exercise", ""):
                    prev, _ = o, used.add(j)
                    break
            if prev is None and pos < len(items) and pos not in used:
                prev = items[pos]
                used.add(pos)
            inh = week_params(prev, wk) if prev is not None else {}
            cell = (g.get("doses") or {}).get(wk, "") or \
                   (g.get("doses") or {}).get(str(wk), "")
            cell = (cell or "").strip()
            intent = inh.get("intent", "")
            if cell:
                if "@" in cell:
                    cell, _int = cell.split("@", 1)
                    intent = _int.strip()
                s, r = split_dose(cell.strip())
            else:
                s, r = inh.get("sets_n", ""), inh.get("reps", "")
            if wk == 1 and "rest" in g:
                rest = (g.get("rest") or "").strip()
            else:
                rest = inh.get("rest", "")
            rows_wk.append({"slot": g.get("slot", ""),
                            "exercise": g.get("exercise", ""),
                            "note": g.get("note", ""),
                            "params": {"sets_n": s, "reps": r,
                                       "intent": intent,
                                       "rest": rest}})
        drop_wk: list = []
        items = merge_week_rows(items, rows_wk, section, wk, drop_wk)
        if wk == 1:
            first_dropped = drop_wk
    if dropped is not None:
        dropped.extend(first_dropped)
    return items


def normalize_slots(items: list[dict]) -> list[dict]:
    """Litera przy numerze tylko gdy grupa ma ≥2 ćwiczenia (reguła Filipa):
    samotne „3a" → „3"; para „1a"+„1b" zostaje bez zmian. Para z jedną literą
    („1" + dopisane „1b") dostaje brakującą: „1a" + „1b". Grupy liczone
    osobno w każdej sekcji. Modyfikuje i zwraca tę samą listę."""
    grupy: dict[tuple, list] = {}
    for it in items:
        m = re.match(r"^\s*(\d+)\s*([a-hA-H]?)\s*$", str(it.get("slot") or ""))
        if m:
            grupy.setdefault((it.get("section", ""), m.group(1)), []).append(
                (it, m.group(2).lower()))
    for (_, nr), grupa in grupy.items():
        litery = [lit for _, lit in grupa]
        for it, lit in grupa:
            if len(grupa) == 1:
                if lit:
                    it["slot"] = nr
            elif not lit and litery.count("") == 1:
                it["slot"] = nr + next((x for x in "abcdefgh" if x not in litery), "")
    return items


def litera_treningu(s: dict, i: int) -> str:
    """Tytuł z jedną literą jest literą treningu — sam „B" w planie
    pokazywał się jako „A · B" (2026-09-30), a plan z samym „Dzień B"
    jako „Day A" (2026-12-24)."""
    m = TYLKO_DZIEN.fullmatch((s.get("title") or "").strip().upper())
    return m.group(1) if m else (chr(ord("A") + i) if i < 26 else str(i + 1))


def nazwa_dnia(s: dict, i: int) -> str:
    """Nazwa treningu na ekranie i w wydrukach: „Day B” (Filip 2026-12-24: „Day A,
    Day B, Day C”), z dopiskiem trenera „Day B · Week 3”; własny tytuł („Main
    lower”) zostaje dosłownie."""
    t = (s.get("title") or "").strip()
    if not t or TYLKO_DZIEN.fullmatch(t.upper()):
        return f"Day {litera_treningu(s, i)}"
    return re.sub(r"^(?:Trening|Dzień) (?=[A-Z] )", "Day ", t)


def item_has_content(it: dict) -> bool:
    """Czy item ma JAKĄKOLWIEK treść (rozpiska lub wykonanie) w dowolnym
    tygodniu — używane do archiwizacji itemów usuwanych w edytorze."""
    for wv in (it.get("weeks") or {}).values():
        if any((wv or {}).get(f) for f in
               ("sets_n", "reps", "intent", "rest",
                "load", "sets_done", "session_note", "wpisana_nazwa")):
            return True
    return False


def next_block_name(name: str) -> str:
    """'GPP blok 2' → 'GPP blok 3'; 'Jan Testowy 1.0' → 'Jan Testowy 2.0' (system
    wersji Filipa — dawało „1.1”, test linku 2026-10-09); bez liczby na
    końcu → dopisz ' 2'."""
    import re as _re
    w = _re.match(r"^(.*?)(\d+)\.\d+\s*$", name or "")
    if w:
        return f"{w.group(1)}{int(w.group(2)) + 1}.0"
    m = _re.match(r"^(.*?)(\d+)\s*$", name or "")
    if m:
        return f"{m.group(1)}{int(m.group(2)) + 1}"
    return f"{(name or 'Plan').strip()} 2"


def duplicate_as_next_block(plan: dict, **pola) -> dict:
    """Kolejny blok wg systemu Filipa: nowy plan startuje dzień po końcu
    poprzedniego, te same treningi A/B/C i ćwiczenia; DAWKA z ostatniego
    rozpisanego tygodnia staje się tygodniem 1 (punkt wyjścia progresji);
    Load/wyniki/done się NIE przenoszą (to wykonanie, nie plan).
    `pola`: nazwa, daty itd. wybrane na telefonie, w tym samym jednym zapisie."""
    end = plan_end(plan)
    start = (end + timedelta(days=1)) if end else date.today()
    new = {
        "id": new_id(), "athlete": plan.get("athlete", ""),
        "name": next_block_name(plan.get("name", "")),
        "created": date.today().isoformat(),
        "start_date": start.isoformat(),
        "weeks": int(plan.get("weeks", 4)),
        "sessions": [],
    }
    for s in ensure_sessions(plan):
        items = []
        for it in s.get("items") or []:
            ws = item_weeks(it)
            last = {}
            for k in sorted(ws, key=lambda x: -int(x)):
                p = ws[k]
                if any(p.get(f) for f in ("sets_n", "reps", "intent", "rest")):
                    last = p
                    break
            w1 = {f: last.get(f, "") for f in
                  ("sets_n", "reps", "intent", "rest")}
            # wszystkie pola pozycji (tempo, dwie_kg…) — bez pól wykonania
            items.append({**{k: v for k, v in it.items()
                             if k not in _EXEC_FIELDS},
                          "weeks": {"1": {**w1, "sets": []}}
                          if any(w1.values()) else {}})
        new["sessions"].append({"id": new_id(),
                                "title": s.get("title", ""),
                                "items": items, "done_date": ""})
    new.update(pola)
    upsert_plan(new)
    return new


def _clean_weeks_execution(weeks: dict) -> dict:
    """Kopia dawek tygodniowych BEZ danych wykonania (load, sets_done,
    session_note, legacy sets) — rozpiska zostaje, wyniki nie."""
    out = {}
    for k, p in (weeks or {}).items():
        out[k] = {f: p.get(f, "") for f in ("sets_n", "reps", "intent",
                                            "rest")}
        out[k]["sets"] = []
    return out


def duplicate_session(sess: dict, title_suffix: str = " (kopia)") -> dict:
    """Kopia treningu w ramach planu: pełna rozpiska (wszystkie tygodnie),
    wyczyszczone wykonanie i done_date."""
    # wszystkie pola pozycji (tempo, dwie_kg…) — bez pól wykonania
    items = [{**{k: v for k, v in it.items() if k not in _EXEC_FIELDS},
              "weeks": _clean_weeks_execution(item_weeks(it))}
             for it in (sess.get("items") or [])]
    title = (sess.get("title") or "").strip()
    return {"id": new_id(),
            "title": (title + title_suffix) if title else "",
            "items": items, "done_date": ""}


def _tytul_dla(plan: dict, athlete: str) -> str:
    """„Jan Testowy 4.0” skopiowany do Ewy to „Ewa Nowak 4.0”, a gdy taki już ma, to 5.0. Tytuł widać
    w linku, więc nie może w nim zostać nazwisko innej osoby (2026-12-26)."""
    nazwa, skad = plan.get("name", "Plan"), (plan.get("athlete") or "").strip()
    imie, _, reszta = skad.partition(" ")
    for kto in filter(None, (skad, reszta and f"{imie} {reszta[0]}.", imie)):
        nowa, ile = re.subn(rf"(?<!\w){re.escape(kto)}(?!\w)", lambda _m: athlete, nazwa, flags=re.I)
        if ile:
            nazwa = nowa
            break
    zajete = {p.get("name") for p in get_plans(athlete)}
    while nazwa in zajete:
        nazwa = next_block_name(nazwa)
    return nazwa


def copy_plan_to_athlete(plan: dict, athlete: str, start: date, **pola) -> dict:
    """Kopia planu dla INNEGO zawodnika: pełna progresja tygodni,
    zero wyników/notatek wykonania/done_date, świeże id, BEZ share_token
    (nowy zawodnik dostaje własny link po wygenerowaniu)."""
    new = {
        "id": new_id(), "athlete": athlete,
        "name": _tytul_dla(plan, athlete),
        "created": date.today().isoformat(),
        "start_date": start.isoformat(),
        "weeks": int(plan.get("weeks", 4)),
        # bez tego kopia znikała: lista „Wszystkie" pokazuje in_base=True,
        # a folder decyduje o pozostałych zakładkach (2026-09-06). Folder tej osoby, nie
        # tej, od której kopiuję: jej link nie otwierał skopiowanego planu (2026-12-26)
        "group": folder_osoby(athlete) if get_plans(athlete) else (plan.get("group") or "").strip(),
        "in_base": plan.get("in_base"),
        "sessions": [
            {**duplicate_session(s, title_suffix=""), }
            for s in ensure_sessions(plan)
        ],
    }
    new.update(pola)
    upsert_plan(new)
    return new


def get_or_create_share_token(plan: dict) -> str:
    """Link zawodnika: jeden na osobę, ten sam przy każdym kolejnym planie, więc wysyła się go raz (Filip 2026-12-27:
    „ma przypisany link do niego”). Tworzony leniwie, zapisany w planie; gasi go tylko „Nowy link”."""
    tok = (plan.get("share_token") or "").strip()
    if not tok:
        tok = next((p["share_token"] for p in _z_linkiem(plan)), "") or uuid.uuid4().hex + uuid.uuid4().hex[:8]
        plan["share_token"] = tok
        upsert_plan(plan)
    return tok


@contextmanager
def _odczyt_na_boku():
    """Dodatkowy odczyt tuż przed zapisem: plan, który mam w ręku, dalej porównuje się ze SWOIM
    odczytem (SRV-02), inaczej ćwiczenie dopisane obok wyglądałoby na usunięte przeze mnie."""
    stan = getattr(_watek, "baza", None), getattr(_watek, "zrodlo", None)
    yield
    if stan[0] is not None:
        _watek.baza, _watek.zrodlo = stan


def _z_linkiem(plan: dict) -> list[dict]:
    """Plany tej samej osoby (nazwa i folder), które mają link: najpierw obecne od najnowszego, potem skasowane.
    Ze świeżego odczytu i razem z tym planem: link zrobiony przed chwilą w drugim oknie zostaje, zamiast dostać następcę,
    przez którego przestałby działać (2026-12-27: dwa linki do jednego planu w tej samej minucie, jeden martwy)."""
    from . import store
    kto = (plan.get("athlete") or "").strip().lower()
    if store.enabled():
        store.invalidate("training_plans")
    with _odczyt_na_boku():
        obecne = sorted(_load_all()["plans"], key=lambda p: p.get("start_date") or "", reverse=True)
    return [p for p in [*obecne, *reversed(_kosz_load())] if p.get("share_token") and (p.get("id") == plan.get("id")
            or kto and (p.get("athlete") or "").strip().lower() == kto and ten_sam_folder(p, plan))]


def regenerate_share_token(plan: dict) -> str:
    """Nowy link — jedyny sposób, żeby stary zgasł. Każdy link osoby, także ze skasowanego planu, prowadzi
    do jej aktualnego planu, więc gasną wszystkie; inaczej „nowy link” nikogo by nie odciął (SEC-1)."""
    stare = {p["share_token"] for p in _z_linkiem(plan)} | {plan.get("share_token") or ""} - {""}
    plan["share_token"] = uuid.uuid4().hex + uuid.uuid4().hex[:8]
    with _odczyt_na_boku():
        zmienione = [p for p in get_plans(plan.get("athlete", "")) if p.get("id") != plan.get("id") and p.get("share_token") in stare]
    _odniesienie(zmienione, getattr(_watek, "baza", {}), getattr(_watek, "zrodlo", None))
    for p in zmienione:
        p["share_token"] = plan["share_token"]
    upsert_plans([plan, *zmienione])
    kosz = _kosz_load()
    if any(p.get("share_token") in stare for p in kosz):
        for p in kosz:
            p["share_token"] = "" if p.get("share_token") in stare else p.get("share_token") or ""
        _kosz_save(kosz)
    return plan["share_token"]


def ten_sam_folder(a: dict, b: dict) -> bool:
    """Ta sama osoba w sensie linku: ta sama nazwa (wołający) i ten sam folder.
    Dwóch „Michałów” z dwóch klubów się nie łączy (A6-04). „Pusty pasuje do
    każdego” łączył prywatnego Michała z Michałem ze Ślepska — cudze wyniki
    w „Ostatnio” i zapis do cudzego planu (weryfikacja R3-04), więc ściśle."""
    ga = str(a.get("group") or "").strip().lower()
    gb = str(b.get("group") or "").strip().lower()
    return ga == gb


def find_plan_by_token(token: str) -> dict | None:
    token = (token or "").strip()
    if len(token) < 20:
        return None
    for p in _load_all()["plans"]:
        if p.get("share_token") == token:
            return p
    return None


def osoba_linku(token: str) -> dict | None:
    """Plan, od którego pochodzi link, także skasowany. Link należy do osoby, nie do planu: kasowanie i podmiana
    planu go nie gaszą, tylko „Nowy link” (Filip 2026-12-27: „żeby nie rozwalało mu jego linku”)."""
    token = (token or "").strip()
    return find_plan_by_token(token) or (next((p for p in reversed(_kosz_load()) if p.get("share_token") == token), None)
                                         if len(token) >= 20 else None)


def ensure_sessions(plan: dict) -> list[dict]:
    """Lista treningów planu; leniwa migracja legacy workouts {w1d1: …}
    (kolejność wg tygodnia/dnia). Puste legacy wpisy pomijane."""
    if not isinstance(plan.get("sessions"), list):
        def _order(k: str):
            try:
                return int(k.split("d")[0][1:]), int(k.split("d")[1])
            except Exception:
                return (9999, 9999)
        plan["sessions"] = [
            {"id": new_id(), "title": (w or {}).get("title", ""),
             "items": (w or {}).get("items") or [],
             "done_date": (w or {}).get("done_date", "")}
            for k, w in sorted((plan.get("workouts") or {}).items(),
                               key=lambda kv: _order(kv[0]))
            if (w or {}).get("title") or (w or {}).get("items")
        ]
    return plan["sessions"]


def tydzien_treningu(plan: dict, sess: dict, on: date | None = None) -> int:
    """Tydzień do wydruku: pierwszy, w którym ten trening nie jest zakończony (jak
    w linku zawodnika), a gdy nikt go nie odhacza — z daty, w granicach planu."""
    n = max(int(plan.get("weeks") or 1), 1)
    zrobione = sess.get("done_weeks") or {}
    if zrobione:
        return next((w for w in range(1, n + 1) if str(w) not in zrobione), n)
    koniec = plan_end(plan)
    return current_week(plan, on) or (n if koniec and (on or date.today()) > koniec else 1)


_WEEK_ZERO = re.compile(r"\bweek\s*(?:0|zero)\b", re.I)


def nr_tygodnia(plan: dict, wk) -> int:
    """Numer tygodnia na ekran. Plan „… Week 0” to tydzień przed startem właściwego planu
    (Filip 2026-12-26), liczy od zera; w danych klucze tygodni zostają od „1”."""
    return int(wk) - bool(_WEEK_ZERO.search(plan.get("name") or ""))


def current_week(plan: dict, on: date | None = None) -> int | None:
    """Numer tygodnia planu dla daty (None poza zakresem); tydzień robiony od nowa przesuwa następne o 7 dni."""
    on = on or date.today()
    if not is_current(plan, on):
        return None
    powt = powtorzone(plan, on)
    wk = (on - date.fromisoformat(plan["start_date"])).days // 7 + 1 - len(powt)
    return min(max([wk, 1, *(w for w, _ in powt)]), int(plan.get("weeks", 0)))


def opcjonalny(s: dict) -> bool:
    """Dzień z „opcjonalny” w nazwie: nikt na niego nie czeka (Filip 2026-12-27: „trening C będzie takim opcjonalnym”)."""
    return "opcjonaln" in str(s.get("title") or "").lower()


def tydzien_osoby(plan: dict, on: date | None = None) -> int:
    """Tydzień, na którym jest podopieczny: ten z ostatniego treningu albo z „Powtórz Week N”, a od następnego dnia po zrobieniu
    całego — następny niezrobiony. Gdy nikt nie odhacza treningów, z daty (po końcu planu ostatni, przed startem pierwszy)."""
    n, on = max(int(plan.get("weeks") or 4), 1), on or date.today()
    sesje = ensure_sessions(plan)
    slady = [(str(kiedy or "")[:10], 0, int(k)) for s in sesje for pole in ("started_weeks", "done_weeks")
             for k, kiedy in (s.get(pole) or {}).items() if str(k).isdigit() and 1 <= int(k) <= n]
    slady += [(str(r.get("kiedy") or "")[:10], 1, int(r["wk"])) for s in sesje for r in s.get("powtorki") or []]
    if not slady:
        koniec = plan_end(plan)
        return current_week(plan, on) or (n if koniec and on > koniec else 1)
    dzien, _, w = max(slady)
    while dzien < on.isoformat() and w < n and all(
            str(w) in (s.get("done_weeks") or {}) for s in sesje if ma_cwiczenia(s, w) and not opcjonalny(s)):
        w += 1
    return w

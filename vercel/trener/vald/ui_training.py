"""
UI trybu treningowego — Plany (kafelki plan→treningi A/B/C, edytor
z progresją per tydzień, podgląd telefonu, udostępnianie), Baza ćwiczeń,
tryb SIŁOWNIA (?mode=gym) i widok ZAWODNIKA (?plan=<token>).

Wydzielone z app.py (2026-07-21) — moduł nie zależy od app.py; wszystkie
dane przez vald.training / vald.exlib / vald.library.
"""
from __future__ import annotations

import copy
import json
import re
import threading

import pandas as pd
import streamlit as st

from .dyktando import TYLKO_DZIEN as _TR_DZIEN
from .library import get_athletes_summary
from .profiles import list_profile_names
from .training import (
    _POLA_TYGODNI,
    _STORE_KEY,
    copy_plan_to_athlete,
    czeka_na_poprzedni,
    dopasuj_wiersze,
    ensure_sessions,
    find_plan_by_token,
    get_all_plans,
    get_plans,
    is_current,
    osoba_linku,
    item_weeks,
    litera_treningu as _tr_litera_treningu,
    ma_cwiczenia,
    nazwa_dnia as _tr_nazwa_dnia,
    plan_end,
    rozpiska_pozycji,
    scal_edytor,
    tydzien_osoby,
    upsert_plan,
    week_params,
    zapamietaj_nazwe,
)

# ─────────────────────────────────────────────────────────────────────────────
# TRYB: Plany treningowe — nawigacja w sidebarze.
# Widok kafelkowy (decyzja Filipa 2026-07-18, bez kalendarza):
# kafelki planów (nazwa + zakres dat, aktualny podświetlony) → klik →
# kafelki treningów A/B/C → klik → dialog treningu (ćwiczenia + wyniki).
# ─────────────────────────────────────────────────────────────────────────────

def _bazowa_dawka(nazwa: str) -> dict:
    """Bazowa dawka przy dodaniu ćwiczenia z Bazy (Filip 2026-08-30):
    kategoria Movement Prep dostaje od razu 1 x 8-12, plyometria 2 x 5.
    Zawsze do edycji — to tylko punkt startowy."""
    from vald import exlib as _ex_bd
    cat = ""
    for e in _ex_bd.exercises():
        if e["name"].strip().lower() == (nazwa or "").strip().lower():
            cat = (e.get("cat") or "").strip().lower()
            break
    if cat == "movement prep":
        return {"sets_n": "1", "reps": "8-12"}
    if cat in ("plyometrics", "plyometria"):
        return {"sets_n": "2", "reps": "5"}
    return {}


@st.dialog("Edytuj plan")
def _tr_edit_plan_dialog(plan_id: str) -> None:
    plan = next((p for p in get_all_plans()
                 if p["id"] == plan_id), None)
    if not plan:
        st.info("Plan nie istnieje.")
        return
    pname = st.text_input("Nazwa planu", value=plan.get("name", ""),
                          key=f"trpe_name_{plan_id}")
    c1, c2 = st.columns(2)
    with c1:
        try:
            start_val = pd.Timestamp(plan.get("start_date")).date()
        except Exception:
            start_val = pd.Timestamp.now().date()
        start = st.date_input("Start (dzień 1)", value=start_val,
                              key=f"trpe_start_{plan_id}")
    with c2:
        weeks = st.number_input("Tygodnie", min_value=1, max_value=52,
                                value=int(plan.get("weeks", 4)),
                                key=f"trpe_weeks_{plan_id}")
    if st.button("Zapisz", type="primary", use_container_width=True,
                 key=f"trpe_save_{plan_id}"):
        if not pname.strip():
            st.warning("Podaj nazwę.")
            return
        plan["name"] = pname.strip()
        plan["start_date"] = str(start)
        plan["weeks"] = int(weeks)
        upsert_plan(plan)
        st.rerun()


_DYKT_WZOR = """plan: Imię Nazwisko | Nazwa planu | 2026-09-21 | 4
trening: A
prep
- 90/90 | 1x8-10
plyo
- 1a broad jump | 2x3
main
- 1a rumuński martwy ciąg | 2x5 rpe 7 | tempo: 3 sec ecc
- 1b swiss ball leg curl | 2x10-15 rpe 9 | uwagi: do upadku"""


_DYKT_NOWE = "➕ nowe ćwiczenie"
_DYKT_WYBIERZ = "— wybierz —"


def _odmiana(n: int, poj: str, kilka: str, wiele: str) -> str:
    """1 trening, 2-4 treningi, 5+ (i 12-14) treningów."""
    n = abs(int(n))
    if n == 1:
        return poj
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return kilka
    return wiele


# bez zamykania Esc i kliknięciem obok: wklejony tekst trafia do Pythona
# dopiero po wyjściu z pola, więc Esc kasował go bez śladu (audyt 2026-09-28)
@st.dialog("Dyktafon", width="large", dismissible=False)
def _tr_dyktando_dialog() -> None:
    """Dyktando (Wispr Flow) wprost w apce — bez terminala i bez asystenta.
    Parser `vald/dyktando.py` jest czystym Pythonem: liczebniki słowne,
    pięć notacji dawek i dopasowanie nazw do Bazy działają też w chmurze.
    Nazwy, których nie ma pewnych, potwierdza się z listy — inaczej trzeba
    by znać składnię `=> Nazwa`, a tego nie da się zgadnąć."""
    from . import dyktando as dk
    from . import exlib as _ex
    ss = st.session_state
    # treść pola znika z sesji razem z oknem, więc „Zamknij” kasowało cały podyktowany
    # tekst; szkic czeka do utworzenia planu (2026-12-24)
    for pole in ("dykt_tekst", "dykt_claude_wpis"):
        if pole not in ss and ss.get(f"{pole}_szkic"):
            ss[pole] = ss[f"{pole}_szkic"]
    # Claude w apce (Filip 2026-09-29): mówię do telefonu, Claude oddaje blok
    # planu, który wchodzi niżej jak zwykłe dyktando. Tylko z kluczem API.
    from . import claude_plan as _cp
    if _cp.dostepny():
        rozm = ss.setdefault("dykt_claude", [])
        for m in rozm:
            if m["role"] == "user":
                st.markdown("**Ty:** " + m["content"])
            elif _cp.wyciagnij_blok(m["content"]):
                st.markdown("**Claude:** plan poniżej ↓ (popraw słowami albo zapisz)")
            else:
                st.markdown("**Claude:** " + m["content"])
        wpis = st.text_area("Do Claude", height=90, key="dykt_claude_wpis",
                            placeholder=("Powiedz, dla kogo i co ma być w planie — jak "
                                         "w rozmowie. Potem poprawki: „1b na rpe 7”, "
                                         "„dopisz dzień B”."),
                            label_visibility="collapsed")
        ss["dykt_claude_wpis_szkic"] = wpis
        _k1, _k2 = st.columns([3, 1])
        if _k1.button("Ułóż z Claude", type="primary", use_container_width=True,
                      key="dykt_claude_go") and (wpis or "").strip():
            from .shell import _all_names
            rozm.append({"role": "user", "content": wpis.strip()})
            try:
                with st.spinner("Claude układa…"):
                    odp = _cp.odpowiedz(rozm, [e["name"] for e in _ex.exercises()],
                                        _all_names())
            except Exception as e:
                rozm.pop()
                st.error(f"Claude nie odpowiedział: {e}")
                return
            rozm.append({"role": "assistant", "content": odp})
            blok = _cp.wyciagnij_blok(odp)
            if blok:
                ss["dykt_tekst"] = blok
            ss.pop("dykt_claude_wpis", None)
            ss.pop("dykt_claude_wpis_szkic", None)
            st.rerun()
        if rozm and _k2.button("Od nowa", use_container_width=True, key="dykt_claude_reset"):
            ss["dykt_claude"] = []
            for k in ("dykt_tekst", "dykt_tekst_szkic", "dykt_wybory"):
                ss.pop(k, None)
            st.rerun()
        st.divider()
    elif ss.get("dykt_pokaz_klucz", True):
        st.caption("Claude w Dyktafonie włącza się po dodaniu sekretu "
                   "`anthropic_api_key` w ustawieniach apki. Bez niego wklej gotową "
                   "rozpiskę poniżej.")
    tekst = st.text_area("Dyktando", height=240, key="dykt_tekst",
                         placeholder=_DYKT_WZOR, label_visibility="collapsed")
    ss["dykt_tekst_szkic"] = tekst
    with st.expander("Wzór"):
        st.code(_DYKT_WZOR, language=None)
        st.caption("Kolejne `|` z dawką to kolejne tygodnie (W1, W2, …). "
                   "Sekcje: prep, plyo, main, akcesoria.")
    # Streamlit oddaje treść pola dopiero po ⌘+Enter albo kliknięciu poza nie —
    # bez tego przycisku wklejenie tekstu nie robiło z pozoru NIC.
    _c1, _c2 = st.columns([3, 1])
    _c1.button("Sprawdź dopasowania", use_container_width=True,
               key="dykt_sprawdz")
    if _c2.button("Zamknij", use_container_width=True, key="dykt_zamknij"):
        st.rerun()
    if not (tekst or "").strip():
        return
    try:
        dane = dk.parsuj_dyktando(tekst)
    except Exception as e:
        st.error(f"Nie rozumiem tego zapisu: {e}")
        return
    nazwy = [e["name"] for e in _ex.exercises()]
    al = dk.aliasy()
    niepewne = []
    for t in dane["treningi"]:
        dk.rozstrzygnij(t["items"], nazwy, al, dk.cwiczenia_dnia(dane, t))
        niepewne += [it for it in t["items"] if it["pewnosc"] < 0.999]
    p_ = dane["plan"]
    _kto = dk.osoba(p_["athlete"])
    _istn = dk.istniejacy_plan(_kto, p_["name"])
    _tyg = max(int((_istn or p_).get("weeks") or 4), dane["od_tygodnia"])
    _tr_n = len(dane["treningi"])
    _poz = sum(len(t["items"]) for t in dane["treningi"])
    st.markdown(f"**{_kto or '(brak zawodnika)'}** · "
                f"{p_['name'] or '(brak nazwy planu)'} · "
                f"{_tyg} tyg. · "
                f"{_tr_n} {_odmiana(_tr_n, 'trening', 'treningi', 'treningów')} · "
                f"{_poz} {_odmiana(_poz, 'pozycja', 'pozycje', 'pozycji')}")
    _info = []
    if _kto != p_["athlete"]:
        _info.append(f"„{p_['athlete']}” zapiszę jako „{_kto}” — ta osoba już jest w apce.")
    if _istn is not None and dane["od_tygodnia"]:
        _info.append(f"Dopiszę dawki od Week {dane['od_tygodnia']}. Wcześniejsze tygodnie, wpisy zawodnika i link zostają.")
    elif _istn is not None:
        _tyt = {dk.klucz_dnia(s.get("title"), i) for i, s in enumerate(_istn.get("sessions") or [])}
        _pod = [t["title"] for t in dane["treningi"] if t["title"] and dk.klucz_dnia(t["title"]) in _tyt]
        _nowe = [t["title"] or "kolejny dzień" for t in dane["treningi"] if t["title"] not in _pod]
        _info.append("Ten plan już istnieje — dopiszę do niego"
                     + (f" nowe treningi: {', '.join(_nowe)}" if _nowe else "")
                     + (f"; podmienię rozpiskę: {', '.join(_pod)}" if _pod else "")
                     + ". Link zawodnika zostaje ten sam.")
        if dane["tygodnie"] not in (0, _tyg) or p_["start"] not in ("", _istn.get("start_date")):
            from .shell import _d
            _info.append(f"Data i liczba tygodni zostają z planu: {_d(_istn.get('start_date'))}, {_tyg} tyg.")
    if _info:
        st.info(" ".join(_info))
    _dawki = dk.dawki_do_sprawdzenia(dane)
    if _dawki:
        st.warning("Sprawdź te dawki, mogły wejść źle:\n" + "\n".join(f"- {d}" for d in _dawki))
    # wybór trzyma się nazwy: z numerem linii w kluczu wracał do podpowiedzi po dopisaniu
    # czegokolwiek wyżej. Ta sama nazwa w dwóch liniach to jedno pytanie (2026-12-24)
    pytania = {}
    for it in niepewne:
        pytania.setdefault(it["tekst"].lower(), []).append(it)
    wybory = ss.setdefault("dykt_wybory", {})
    for nazwa, poz in pytania.items():
        kand = [n for n, _ in poz[0]["kandydaci"]]
        # „(high)” z dyktanda ma każda nazwa na liście, nie tylko trzy pierwsze
        nawias = dk.intensywnosc(nazwa)[1]
        reszta = [f"{dk.intensywnosc(n)[0]} {nawias}" for n in nazwy] if nawias else nazwy
        # z góry wybrane podobne, kliknięte bez patrzenia, szło do planu i do aliasów (2026-12-27)
        opcje = [_DYKT_WYBIERZ] * bool(kand) + list(dict.fromkeys(kand + reszta)) + [_DYKT_NOWE]
        # bez kandydatów domyślny wybór to „nowe ćwiczenie”, nie pierwsze
        # alfabetycznie z Bazy (kliknięte bez patrzenia szło do planu i do aliasów)
        domyslny = 0 if kand else len(opcje) - 1
        wybor = st.selectbox(
            f"„{poz[0]['tekst']}” — potwierdź (linia {', '.join(str(it['linia']) for it in poz)})", opcje,
            index=opcje.index(wybory[nazwa]) if wybory.get(nazwa) in opcje else domyslny,
            key=f"dykt_w_{abs(hash(nazwa)) % 10**8}")
        wybory[nazwa] = wybor if wybor != opcje[domyslny] else ""
        for it in poz:
            it["_wybor"] = wybor
    with st.expander("Raport dopasowań", expanded=not niepewne):
        st.code(dk.raport(dane), language=None)
    # nowe pytanie = nowy przycisk: kliknięcie sprzed pokazania pytania (dopisana linia i od
    # razu „Utwórz plan”) zapisywało podpowiedź, której nikt nie widział (2026-12-24)
    czeka = any(it["_wybor"] == _DYKT_WYBIERZ for it in niepewne)
    if czeka:                 # styl apki maluje zablokowany przycisk tak samo jak aktywny
        st.html("<style>[data-testid='stDialog'] button:disabled{opacity:.45}</style>")
    if st.button("Utwórz plan", type="primary", use_container_width=True, disabled=czeka,
                 key=f"dykt_utworz{len(wybory) or ''}") and not czeka:
        for it in niepewne:
            if it.get("_wybor") == _DYKT_NOWE:
                it["nowe"] = True
            elif it.get("_wybor"):
                # ta sama droga co „=> Nazwa" w tekście: zapis planu utrwali
                # to jako alias, więc następne dyktando trafi od razu
                it["wskazana"] = it["_wybor"]
        try:
            plan = dk.zapisz_plan(dane)
        except ValueError as e:
            st.error(str(e))
            return
        from .shell import touch_recent
        touch_recent(plan["id"])
        for k in ("dykt_claude", "dykt_claude_wpis_szkic", "dykt_tekst_szkic", "dykt_wybory"):
            ss.pop(k, None)
        ss["tr_open_plan"] = plan["id"]
        ss["app_mode"] = "training"
        st.rerun()


# Kolory badge grup superserii — z projektu Filipa (Claude Design,
# "Panel planu treningowego"): grupa 1 niebieska, 2 fioletowa, 3 morska,
# 4 śliwkowa; Prep zielony, Plyo pomarańczowy.
_TRV_GROUP_ACCENT = {
    "1": ("#dbe6ff", "#2f5fd0"), "2": ("#e6e3fb", "#5b52c9"),
    "3": ("#d6eef3", "#127c90"), "4": ("#efe0f7", "#8046b3"),
}


def _trv_chip(text: str, bg: str, fg: str, dashed: bool = False) -> str:
    border = "border:1px dashed #cfd4da;" if dashed else ""
    return (f"<span style='background:{bg};color:{fg};{border}"
            f"padding:2px 9px;border-radius:7px;font-size:11.5px;"
            f"font-weight:600;white-space:nowrap;'>{text}</span>")


@st.dialog("Kopiuj plan do zawodnika")
def _tr_copy_plan_dialog(plan_id: str) -> None:
    plan = next((p for p in get_all_plans() if p["id"] == plan_id), None)
    if not plan:
        st.info("Plan nie istnieje.")
        return
    from . import store as _st
    from .profiles import load_profiles, podpiete
    from .shell import dymek
    # VALD = zawodnicy Filipa: w cudzej przestrzeni ich nazwisk nie podpowiadam
    vald = set() if _st.workspace() else {a["name"] for a in get_athletes_summary()}
    names = sorted((vald
                    | set(list_profile_names())
                    | {p.get("athlete", "") for p in get_all_plans()})
                   - {""} - set(podpiete(load_profiles())))
    target = st.selectbox("Zawodnik docelowy", options=names, index=None, placeholder="Wybierz zawodnika",
                          key=f"trcp_ath_{plan_id}")
    start = st.date_input("Start planu u zawodnika",
                          value=pd.Timestamp.now().date(),
                          key=f"trcp_start_{plan_id}")
    if st.button("Kopiuj", type="primary", use_container_width=True, disabled=not target,
                 key=f"trcp_go_{plan_id}"):
        newp = copy_plan_to_athlete(plan, target, start)
        # ekran się nie zmienia, więc ten napis to jedyny znak, że kopia jest
        dymek(f"Skopiowano „{newp['name']}” → {target}", icon="✅", duration="long")
        st.rerun()


def _pp_reset(plan_id: str, sid: str) -> None:
    """Otwarcie treningu z kafelka: stan edytora budowany od nowa z planu
    (draft po zamknieciu X bez zapisu jest odrzucany, jak w kazdym edytorze)."""
    # pp_ = wartosc widgetu komponentu — trwa po zamknieciu dialogu i bez
    # popa wracalaby jako "nowy" seq (draft wskrzeszony po reopen)
    for pre in ("ppw_", "ppbaza_", "ppui_", "pp_pdfc_", "ppznak_", "pp_"):
        st.session_state.pop(f"{pre}{plan_id}_{sid}", None)
    st.session_state.update(pp_dirty=False, pp_zapisz_i_wyjdz=False)


def _tr_workout_body(plan_id: str, sid: str) -> None:
    """Edytor treningu. Klik w trakcie zapisu uruchamia nowy przebieg, zanim stary skończy: nowy czeka,
    inaczej zapisałby to samo drugi raz i ćwiczenie stało w planie podwójnie (symulacja 2026-12-29)."""
    with st.session_state.setdefault("pp_zamek", threading.RLock()):
        _tr_workout_tresc(plan_id, sid)


def _tr_workout_tresc(plan_id: str, sid: str) -> None:
    """Struktura treningu wg Filipa: Prep → Plyo & Power → Main (superserie
    1a/1b… prefill z przerwami między grupami). Dawka jako JEDNA kolumna
    "Sets x reps" (+ RPE/Intent, Notatka, Rest), rozpisywana PER TYDZIEŃ:
    przełącznik Week 1..N NAD sekcjami, tydzień bez wpisu dziedziczy
    z poprzedniego (auto-powielanie), zmiana tygodnia zapisuje bieżący."""
    plan = next((p for p in get_all_plans()
                 if p["id"] == plan_id), None)
    if not plan:
        st.info("Plan nie istnieje.")
        return
    sessions = ensure_sessions(plan)
    idx = next((i for i, s in enumerate(sessions) if s.get("id") == sid), None)
    if idx is None:
        st.info("Trening nie istnieje.")
        return
    w = sessions[idx]
    key = f"{plan_id}_{sid}"
    weeks_n = max(int(plan.get("weeks", 4)), 1)

    # ── Panel z handoffu Claude Design (views/plan_panel/) — jedyny
    #    widok treningu (Filip 2026-09-01: „użyj kodu jak jest, podłącz
    #    tylko zapis, Bazę i datę") ────────────────────────────────────
    from views.plan_panel import plan_panel
    from vald import exlib as _exl_pp, wyglad

    _ppk = f"ppw_{key}"
    _pbk = f"ppbaza_{key}"
    # co już załatwione z wiadomości panelu: {"seq", "zapis", "tygodnie"} i {"toast"} do pokazania. Zwykły słownik:
    # sięgnięcie do st.session_state przerywa przebieg, gdy w międzyczasie przyszło następne kliknięcie
    _znak = st.session_state.setdefault(f"ppznak_{key}", {})

    def _pp_baza(ses: dict, tygodnie: int, nr: int = 0, b: "dict | None" = None) -> int:
        """Migawka treningu, na której stoją wiersze edytora — po niej _pp_save poznaje, co
        w tym czasie zmieniło się w planie obok (czat, telefon). Panel odsyła jej numer (`_bv`):
        wiadomość wysłana przed odpowiedzią wiąże się ze swoją wersją (2026-12-29)."""
        b = st.session_state.setdefault(_pbk, {}) if b is None else b
        nr = nr or max(b, default=0) + 1
        b[nr] = {"items": copy.deepcopy(ses.get("items") or []), "name": _tr_nazwa_dnia(ses, idx),
                 "date": ses.get("plan_date", "") or "", "weeks": int(tygodnie)}
        for stary in sorted(b)[:-6]:
            del b[stary]
        return nr

    def _pp_obok() -> "tuple[dict, bool, bool]":
        """(migawka edytora, inne ćwiczenia w planie?, cokolwiek inne?) wobec świeżego planu."""
        b = (st.session_state.get(_pbk) or {}).get(_wk.get("_bv")) or {}
        if not b:
            return {}, False, False
        inne = [rozpiska_pozycji(i) for i in b["items"]] != [rozpiska_pozycji(i) for i in w.get("items") or []]
        return b, inne, inne or (b["name"], b["date"], b["weeks"]) != (
            _tr_nazwa_dnia(w, idx), w.get("plan_date", "") or "", int(plan.get("weeks") or weeks_n))

    # pusta sekcja dostaje gotowe wiersze do wypelnienia — Filip 2026-09-02:
    # „jak tworze nowy plan daj bazowo 4 / 4 / 8, jako puste, zebym nie
    # musial klikac". Sekcja, w ktorej cos juz jest, zostaje nietknieta.
    _PP_PUSTE = (("Prep", 4), ("Plyo & Power", 4), ("Main", 8))

    def _pp_cache() -> dict:
        """Stan edytora w session_state, budowany z zapisanej sesji planu
        (po zapisie: sessions[idx] = swieza wersja z filmami z Bazy)."""
        if _ppk not in st.session_state:
            _yt_pp = _exl_pp.url_map()
            ses = sessions[idx] if idx < len(sessions) else w
            # _zr = [indeks, nazwa] pozycji planu, z ktorej powstal wiersz —
            # panel przenosi klucz bez zmian, _pp_save wiaze po nim wykonanie
            _exs = [
                {**dict(it),
                 "tempo": it.get("tempo", ""),
                 "film": _exl_pp.film(_yt_pp, it.get("exercise")),
                 "_zr": [j, it.get("exercise", "")]}
                for j, it in enumerate(ses.get("items") or [])]
            # sekcja jest UZUPELNIANA do minimum, nie tylko wypelniana gdy
            # pusta — inaczej po pierwszym zapisie i po powrocie z Bazy
            # wiersze znikaja i trzeba znowu klikac „Dodaj cwiczenie".
            # Trening, ktory ma juz jakies cwiczenia, NIE dostaje sekcji,
            # ktorej w nim nie ma (plany Slepska nie maja Plyo & Power).
            _nowy = not _exs or bool(ses.get("pp_seed"))
            for _sec, _ile in _PP_PUSTE:
                _ma = sum(1 for e in _exs if e.get("section") == _sec)
                if _ma == 0 and not _nowy:
                    continue
                _brak = _ile - _ma
                if _brak > 0:
                    _exs += [{"section": _sec, "slot": "", "exercise": "",
                              "note": "", "tempo": "", "film": "",
                              "weeks": {}} for _ in range(_brak)]
            # wiersze z dawką bez nazwy nie weszły do planu przy zapisie — wracają
            # na swoje miejsce, także po powrocie z Bazy (2026-12-24: ostrzeżenie
            # kazało dopisać nazwę, a wiersza już nie było)
            _bez = st.session_state.pop("ppbez", None) or {}
            if _bez.get("k") == key:
                for _i, (_po, _e) in enumerate(_bez["w"]):
                    _exs.insert(_po + _i, _e)
                    st.session_state["pp_dirty"] = True
            st.session_state[_ppk] = {
                "id": sid,
                "name": _tr_nazwa_dnia(ses, idx),
                "date": ses.get("plan_date", ""),   # data rozpiski ≠ done_date (wykonanie)
                "weeks": int(plan.get("weeks") or weeks_n),
                "exercises": _exs,
                "_bv": _pp_baza(ses, int(plan.get("weeks") or weeks_n)),
            }
        return st.session_state[_ppk]
    _wk = _pp_cache()

    def _pp_items() -> list:
        from vald.training import normalize_slots
        items = [{k: v for k, v in e.items() if k != "film" and not k.startswith("_")}
                 for e in _wk.get("exercises", [])
                 if (e.get("exercise") or "").strip()]
        normalize_slots(items)
        return items

    _EXEC_F = ("load", "sets_done", "session_note", "sets", "wpisana_nazwa")

    def _pp_bez_nazwy() -> list:
        """Wiersze z dawka/uwaga/tempem, ale bez nazwy cwiczenia: (ile nazwanych
        stoi przed nim, wiersz). Do planu nie wchodza, wiec ostrzegam zamiast
        po cichu je gubic. Bez wykonania — wyniki zostaja przy zapisanym planie."""
        out, nazwane = [], 0
        for e in _wk.get("exercises", []):
            if (e.get("exercise") or "").strip():
                nazwane += 1
            elif (e.get("note") or "").strip() or (e.get("tempo") or "").strip() \
                    or any((v or {}).get(f) for v in (e.get("weeks") or {}).values()
                           for f in ("sets_n", "reps", "intent")):
                # _zr zostaje: gdy nazwa wróci, wyniki wracają z archiwum
                out.append((nazwane, {
                    **e,
                    "weeks": {k: {f: x for f, x in (v or {}).items() if f not in _EXEC_F}
                              for k, v in (e.get("weeks") or {}).items()}}))
        return out

    def _pp_shift(d: dict, ops: list) -> dict:
        """Ta sama mapa przesuniec tygodni (insert/remove z edytora) dla
        slownikow {"1": ..., "2": ...} — items[].weeks, done_weeks, started_weeks."""
        for op in ops:
            at = int(op.get("at") or 0)
            out = {}
            for k, v in (d or {}).items():
                try:
                    i = int(k)
                except (TypeError, ValueError):
                    out[k] = v
                    continue
                if op.get("op") == "insert":
                    out[str(i + 1 if i > at else i)] = v
                elif op.get("op") == "remove":
                    if i == at:
                        continue
                    out[str(i - 1 if i > at else i)] = v
                else:
                    out[k] = v
            d = out
        return d

    # pola wiersza edytowane w siatce; reszta pozycji planu (np. „strony”) należy do ćwiczenia
    _PP_POLA = ("section", "slot", "exercise", "note", "tempo", "weeks")

    def _pp_filmy() -> None:
        """Do Bazy ida tylko linki wklejone recznie w tej edycji. Zapis calej
        listy przywracal stary film, gdy to samo cwiczenie stalo w dwoch wierszach."""
        def _n(x) -> str:
            return (x or "").strip().lower()
        wiersze = [e for e in _wk.get("exercises", []) if _n(e.get("exercise"))]
        nowe = [e for e in wiersze if e.get("_film")]
        if not nowe:
            return
        znane = {_n(x.get("name")) for x in _exl_pp.exercises()}
        uzywane = {_n(e["exercise"]) for e in wiersze} | {
            _n(it.get("exercise")) for p_ in get_all_plans() for s_ in (p_.get("sessions") or [])
            if s_.get("id") != sid for it in (s_.get("items") or [])}
        _exl_pp.sync_from_plan(
            [(e["exercise"], e.get("film", "")) for e in nowe],
            {e["_wpis"]: e["exercise"] for e in nowe
             if e.get("_wpis") and _n(e["_wpis"]) not in uzywane})
        for e in nowe:
            e["_film"], e["_wpis"] = False, "" if _n(e["exercise"]) in znane else e["exercise"]

    def _pp_save(prosba: str = "") -> int:
        """Zapis do planu; zwraca, ile wierszy czeka na nazwe cwiczenia. Przerwany przed upsert_plan nie zapisał nic
        i `prosba` (numer „Zapisz” z panelu) czeka na następny przebieg; po upsert_plan nic go już nie przerywa."""
        nonlocal plan, sessions, idx, w
        _pp_filmy()
        bazy, _yt_pp = st.session_state.setdefault(_pbk, {}), _exl_pp.url_map()
        # plan prosto z magazynu, nie z cache (15 s): zmiana z czatu sprzed chwili ma się liczyć
        from . import store
        store.invalidate(_STORE_KEY)
        _sw = next((p for p in get_all_plans() if p["id"] == plan_id), None)
        _ses = ensure_sessions(_sw) if _sw else []
        _i = next((i for i, x in enumerate(_ses) if x.get("id") == sid), None)
        if _sw is None:                # plan usunięty obok leży w koszu — zapis nie wskrzesza go po cichu
            from .shell import dymek as _dymek
            _dymek("Ten plan został przed chwilą usunięty. Zmian nie zapisano.", icon="⚠️", duration="long")
            st.session_state["pp_dirty"] = False
            st.session_state.pop("tr_open_workout", None)
            st.rerun()
        if _i is None:                 # dzień usunięty obok wraca z moją edycją, reszta planu prosto z magazynu
            _ses.append(w)
            _i = len(_ses) - 1
        plan, sessions, idx, w = _sw, _ses, _i, _ses[_i]
        ops = list(_wk.get("weekOps") or [])
        baza, inne, obok = _pp_obok()
        # to, co właśnie zapisuję: wiadomość wysłana, zanim panel dostanie odpowiedź, stoi na tym, a nie na otwarciu
        wyslane = (_wk.get("_bv"), {"items": copy.deepcopy(_pp_items()), "name": (_wk.get("name") or "").strip(),
                                    "date": _wk.get("date", ""), "weeks": int(_wk.get("weeks") or weeks_n)})
        if inne:
            def _prz(it: dict) -> dict:
                return {**it, "weeks": _pp_shift(dict(it.get("weeks") or {}), ops)}
            _wk["exercises"] = scal_edytor(_wk.get("exercises") or [], [_prz(i) for i in baza["items"]],
                                           [_prz(i) for i in w.get("items") or []])
        stare = list(sessions[idx].get("items") or []) \
            if idx < len(sessions) else []
        archiwum = [x for x in (w.get("removed_items") or []) if isinstance(x, dict)]
        items = _pp_items()
        # ten sam filtr co w _pp_items — kolejnosc zgodna z items
        wiersze = [e for e in _wk.get("exercises", []) if (e.get("exercise") or "").strip()]
        nazwy = {(it["exercise"] or "").strip().lower() for it in items}
        # wykonanie zawodnika (load/sets_done/session_note) nie moze zginac przy
        # edycji rozpiski ani trafic pod inne cwiczenie
        czyje = dopasuj_wiersze(wiersze, stare, archiwum)
        for pos, o in enumerate(czyje):
            it = items[pos] = {**{k: v for k, v in (czyje[pos] or {}).items() if k not in _PP_POLA},
                               **{k: v for k, v in items[pos].items() if k in _PP_POLA}}
            if o is not None and (o.get("exercise") or "").strip().lower() not in nazwy:
                zapamietaj_nazwe(it, o.get("exercise") or "")
            ow = _pp_shift(dict((o or {}).get("weeks") or {}), ops)
            # wykonanie ZAWSZE ze swiezego planu, nie ze stanu edytora z chwili
            # otwarcia — zawodnik mogl w tym czasie odklikac kolejne serie
            # i zapis cofal 3 serie do 1 (audyt 2026-09-24). Panel nie edytuje
            # wykonania (setDose w index.html przenosi je bez zmian).
            it["weeks"] = {k: {f: x for f, x in v.items() if f not in _EXEC_F}
                           if isinstance(v, dict) else v for k, v in (it.get("weeks") or {}).items()}
            for wk_k, pw in ow.items():
                wyk = {f: pw[f] for f in _EXEC_F if pw.get(f)} if isinstance(pw, dict) else {}
                if wyk:
                    it["weeks"][wk_k] = {
                        **(it["weeks"].get(wk_k)
                           or {"sets_n": "", "reps": "", "intent": "", "rest": ""}), **wyk}
        dropped = [o for o in stare if not any(o is c for c in czyje)
                   and any(any((pw or {}).get(f) for f in _EXEC_F)
                           for pw in (o.get("weeks") or {}).values()
                           if isinstance(pw, dict))]
        nowa = dict(w)
        tytul = (_wk.get("name") or "").strip()
        nowa.update({"id": sid,
                     # „Day A” pokazane z automatu to nie jest tytul trenera
                     "title": w.get("title", "") if tytul in (_tr_nazwa_dnia(w, idx), baza.get("name")) else tytul,
                     "items": items,
                     "plan_date": w.get("plan_date", "") if baza and _wk.get("date", "") == baza["date"]
                     else _wk.get("date", "")})
        # usuniete cwiczenia z wynikami zawodnika → archiwum, w numeracji po zmianie
        # tygodni — inaczej „(usunięte)” lądowało w cudzych tygodniach (V4-03)
        nowa["removed_items"] = [
            {**o, "weeks": _pp_shift(dict(o.get("weeks") or {}), ops)}
            for o in archiwum if not any(o is c for c in czyje)] + [
            {**o, "weeks": _pp_shift(dict(o.get("weeks") or {}), ops)} for o in dropped]
        if not nowa["removed_items"]:
            nowa.pop("removed_items")
        # started_weeks razem z done_weeks — bez tego po usunieciu tygodnia
        # „w toku" zostawalo na starym numerze (tydzien, ktorego nikt nie zaczal)
        for _k in _POLA_TYGODNI:
            if ops and nowa.get(_k):
                nowa[_k] = _pp_shift(nowa[_k], ops)
        sessions[idx] = nowa
        if ops:
            for s_ in sessions:
                for r in s_.get("powtorki") or []:
                    r["wk"] = int(next(iter(_pp_shift({str(r["wk"]): 1}, ops)), 0))
                    for x in r["items"] + r["removed_items"]:
                        x["weeks"] = _pp_shift(x["weeks"], ops)
                    for _k in _POLA_TYGODNI:
                        if r.get(_k):
                            r[_k] = _pp_shift(r[_k], ops)
                if s_.get("powtorki"):
                    s_["powtorki"] = [r for r in s_["powtorki"] if r["wk"]]
        if ops:          # tygodnie planu sa wspolne — przesun tez inne treningi
            for j, s_ in enumerate(sessions):
                if j == idx:
                    continue
                for it in (s_.get("items") or []) + (s_.get("removed_items") or []):
                    if isinstance(it.get("weeks"), dict):
                        it["weeks"] = _pp_shift(it["weeks"], ops)
                for _k in _POLA_TYGODNI:
                    if s_.get(_k):
                        s_[_k] = _pp_shift(s_[_k], ops)
        nowe_tyg = int(_wk.get("weeks") or weeks_n)
        plan["weeks"] = nowe_tyg + (int(plan.get("weeks") or weeks_n) - baza["weeks"] if baza else 0)
        upsert_plan(plan)
        _wk.pop("weekOps", None)
        _znak["tygodnie"] = [*_znak.get("tygodnie", []), *(o["id"] for o in ops if o.get("id"))]
        _znak["toast"] = "Plan zapisany" + (" razem ze zmianami zrobionymi obok" if inne else "")
        if prosba:
            _znak["zapis"] = prosba
        # wiersze zostaja na swoich miejscach, takze puste miedzy nimi: ktos juz moze
        # pisac dalej, a przestawiony wiersz dostawalby cudzy wpis (2026-12-24)
        for j, (e, it) in enumerate(zip(wiersze, items)):
            e.update({**copy.deepcopy(it), "film": _exl_pp.film(_yt_pp, it["exercise"]),
                      "_zr": [j, it["exercise"]]})
        _wk.update(name=_tr_nazwa_dnia(nowa, idx), date=nowa["plan_date"], weeks=plan["weeks"])
        _wk["_bv"] = _pp_baza(nowa, plan["weeks"], 0 if obok or not baza else _wk["_bv"], bazy)
        w = nowa                       # inaczej mój własny zapis wyglądał na zmianę obok i układał wiersze od nowa
        if wyslane[0] and wyslane[0] != _wk["_bv"]:
            bazy[wyslane[0]] = wyslane[1]
        try:                    # ślad do „Ostatnio edytowane" na Start
            from .shell import touch_recent as _tr_touch
            _tr_touch(plan["id"])
        except Exception:
            pass
        return len(_pp_bez_nazwy())

    def _pp_library(sec_key: str) -> None:
        # wiersze bez nazwy czekaja na powrot z Bazy, reszta wczyta sie z planu
        st.session_state["ppbez"] = {"k": key, "w": _pp_bez_nazwy()}
        _pp_save()
        st.session_state.pop(_ppk, None)
        # plan właśnie zapisany — bez tego powrót z Bazy pytał „Zapisać
        # zmiany?", choć wszystko już siedziało w bazie (audyt 2026-09-05)
        st.session_state["pp_dirty"] = False
        st.session_state["exlib_pick"] = {"plan": plan_id, "sid": sid}
        st.session_state["exlib_pick_sec"] = sec_key
        st.session_state["app_mode"] = "exlib"
        st.rerun()

    def _pp_pod() -> dict:
        """Plan z BIEZACYM stanem edytora (bez zapisu) — PDF i Excel
        pokazuja to, co widac w siatce, nie ostatnio zapisana wersje."""
        pod = dict(plan)
        ops = _wk.get("weekOps") or []      # dodany / usuniety tydzien dotyczy tez innych dni
        ses = [{**x, "items": [{**it, "weeks": _pp_shift(it["weeks"], ops)}
                               if ops and isinstance(it.get("weeks"), dict) else it
                               for it in (x.get("items") or [])]} for x in sessions]
        ses[idx] = {**dict(w), "id": sid,
                    "title": (_wk.get("name") or "").strip(),
                    "items": _pp_items(), "plan_date": _wk.get("date", "")}
        pod["sessions"] = ses
        pod["weeks"] = int(_wk.get("weeks") or plan.get("weeks", 4))
        return pod

    def _pp_pdf_bytes() -> bytes:
        from .plan_pdf_adapter import build_plan_pdf_green
        return build_plan_pdf_green(_pp_pod(), _exl_pp.url_map())

    def _pp_pdf_cached() -> tuple:
        """(pdf_bytes, png_data_uri) po odcisku tresci — generator nie
        biega przy kazdym rerunie."""
        import base64 as _b64
        import json as _js
        import fitz as _fz
        odcisk = _js.dumps(_wk, sort_keys=True, default=str)
        ck = f"pp_pdfc_{key}"
        c = st.session_state.get(ck)
        if c and c[0] == odcisk:
            return c[1], c[2]
        pdf = _pp_pdf_bytes()
        dok = _fz.open(stream=pdf, filetype="pdf")
        nr = min(max(0, idx), dok.page_count - 1)
        png = dok[nr].get_pixmap(dpi=150).tobytes("png")
        uri = "data:image/png;base64," + _b64.b64encode(png).decode()
        st.session_state[ck] = (odcisk, pdf, uri)
        return pdf, uri

    # modal na 96vw — panel ma min. 1080 px (CLAUDE_CODE.md pkt 5)
    st.markdown(
        "<style>div[data-testid='stDialog'] div[role='dialog']"
        "{max-width:96vw!important;width:96vw!important;"
        "background:var(--aph-page)}</style>",
        unsafe_allow_html=True)

    _ath_pp = plan.get("athlete", "")
    if any(t and t in (plan.get("name", "").lower())
           for t in _ath_pp.lower().split()):
        _ath_pp = ""     # nazwa planu juz zawiera zawodnika — bez dubla

    _uik = f"ppui_{key}"
    ui = st.session_state.get(_uik) or {}

    # ── wartosc komponentu z poprzedniego SEND konsumujemy PRZED renderem:
    #    iframe ma dostac aktualny stan (inaczej jest o krok wstecz — od 2.
    #    edycji cofa wpisana wartosc i zabiera fokus). Wartosc trzyma sie
    #    miedzy rerunami, wiec akcje tylko dla nowego seq (inaczej petla).
    #    seq i prosba o zapis sa zalatwione dopiero po wykonaniu: przebieg
    #    przerwany nastepnym kliknieciem powtarza sie w calosci (2026-12-29).
    _val = st.session_state.get(f"pp_{key}")
    _val = _val if isinstance(_val, dict) else {}
    _ack, _act = _val.get("seq"), _val.get("action")
    # prosba o zapis jedzie z kazda wiadomoscia, az na nia odpowiem: klik zaraz po
    # „Zapisz” potrafi zastapic tamta wiadomosc, zanim ten przebieg ja zobaczy
    _zap = _val.get("zapis") or ({"id": _ack} if _act == "save" else {})
    _czeka = bool(_zap) and _zap.get("id") != _znak.get("zapis")
    _nowa = bool(_val) and (_ack != _znak.get("seq") or _czeka)
    if _nowa:
        ui = _val.get("ui") or {}
        st.session_state[_uik] = ui
        if isinstance(_val.get("workout"), dict):
            _wk.clear()
            _wk.update(_val["workout"])
        # ramka otwarta przed aktualizacja apki wysyla weekOps osobno; przesuniecie juz zapisane nie idzie drugi raz
        _wk["weekOps"] = [o for o in [*((_zap.get("ops") or []) if _czeka else []),
                                      *(_val.get("weekOps") or _wk.get("weekOps") or [])]
                          if o.get("id") not in _znak.get("tygodnie", ())]
        if "dirty" in _val:
            # wiersz z dawką bez nazwy nie wszedł do planu — wciąż jest co stracić
            st.session_state["pp_dirty"] = bool(_val.get("dirty") or _czeka or _pp_bez_nazwy())

    # „Zapisz i wróć" z paska nad edytorem — zapis żyje w tym domknięciu,
    # więc pasek tylko podnosi flagę, a wykonanie jest tutaj
    if st.session_state.get("pp_zapisz_i_wyjdz"):
        from .shell import dymek
        _bez = _pp_save(_zap.get("id") or "")
        st.session_state.pop("tr_open_workout", None)      # najpierw: przerwany tutaj nie wraca do edytora
        st.session_state.update(pp_zapisz_i_wyjdz=False, pp_dirty=False)
        dymek(_znak.pop("toast", "Plan zapisany").replace("Plan zapisany", "Zapisano") + (
            f". Pominięto {_bez} {_odmiana(_bez, 'wiersz', 'wiersze', 'wierszy')}"
            " bez nazwy ćwiczenia." if _bez else ""), icon="✅")
        st.rerun()
    if _nowa:
        if _czeka:
            _bez = _pp_save(_zap.get("id"))
            st.session_state["pp_dirty"] = bool(_bez)
            if _bez:               # toast: komunikat nad edytorem był poza ekranem
                st.toast(f"{_bez} {_odmiana(_bez, 'wiersz czeka', 'wiersze czekają', 'wierszy czeka')}"
                         " na nazwę ćwiczenia — wpisz ją i zapisz ponownie.", icon="⚠️", duration="long")
        if _act == "usun_trening":
            # dodanie treningu było dotąd nieodwracalne (Filip 2026-09-05)
            _p = next((x for x in get_all_plans() if x["id"] == plan_id), None)
            if _p is not None:
                _ses = ensure_sessions(_p)
                _p["sessions"] = [x for x in _ses if x.get("id") != sid]
                upsert_plan(_p)
                st.session_state.pop("tr_open_workout", None)
                st.session_state["pp_dirty"] = False
                from .shell import dymek
                dymek("Trening usunięty", icon="🗑")
                st.rerun()

        elif _act == "library":
            _pp_library(_val.get("section") or "Main")    # st.rerun() → Baza
        _znak["seq"] = _ack
    if _znak.get("toast"):         # także za przebieg, który zapisał i został przerwany
        from .shell import dymek
        (dymek if st.session_state.get("wk_back") else st.toast)(_znak["toast"], icon="✅")   # wychodzi → na następnym ekranie
        _znak.pop("toast")

    # plan zmienił się obok, a tu nic nie czeka na zapis → edytor pokazuje świeżą wersję
    if not st.session_state.get("pp_dirty") and _pp_obok()[2]:
        st.session_state.pop(_ppk, None)
        _wk = _pp_cache()

    w_pdf = ui.get("view") == "podglad" and ui.get("pvMode") == "pdf"
    pdf_uri, pdf_bytes, pdf_err = "", b"", ""
    if w_pdf:
        try:
            pdf_bytes, pdf_uri = _pp_pdf_cached()
        except Exception as e:                 # brak PyMuPDF / blad generatora
            pdf_err = f"{type(e).__name__}: {e}"

    # baza ćwiczeń do podpowiedzi w polu nazwy (Filip 2026-09-02: wpisuję
    # „hip" i mam listę dopasowań, klik pobiera nazwę razem z filmem)
    _sug = [{"name": e.get("name", ""), "url": e.get("url", "") or "",
             "cat": e.get("cat", "") or ""}
            for e in _exl_pp.exercises() if (e.get("name") or "").strip()]
    # przekręcenia i synonimy utrwalone przy dyktowaniu („rumuński martwy
    # ciąg” → Barbell RDL) szukają w polu nazwy tak samo jak nazwa z Bazy
    try:
        from .dyktando import aliasy as _aliasy_pp
        _al_pp: dict = {}
        for _a, _n in _aliasy_pp().items():
            _al_pp.setdefault(_n.lower(), []).append(_a)
        for _s in _sug:
            if _s["name"].lower() in _al_pp:
                _s["alias"] = _al_pp[_s["name"].lower()]
    except Exception:
        pass                      # bez aliasów podpowiedzi działają jak dotąd
    # tygodnie z wynikami w CAŁYM planie: usunięcie tygodnia przesuwa wszystkie
    # treningi, a pytanie widziało tylko otwarty (weryfikacja V4-01)
    from .training import stan_serii as _st_pp
    _wyn_pp = sorted({int(k) for s_ in sessions for it_ in (s_.get("items") or [])
                      for k, v_ in (it_.get("weeks") or {}).items()
                      if str(k).isdigit() and isinstance(v_, dict)
                      and any(isinstance(x, dict) and (_st_pp(x) or x.get("kg") or x.get("reps"))
                              for x in (v_.get("sets_done") or []))})
    plan_panel({"athlete": _ath_pp, "name": plan.get("name", ""), "wyniki": _wyn_pp},
               _wk, tryb=wyglad.tryb(), key=f"pp_{key}", pdf_png=pdf_uri, pdf_err=pdf_err,
               ack=_ack, ui=ui, exlist=_sug, dirty=bool(st.session_state.get("pp_dirty")),
               miejsce={"plan": plan_id, "sid": sid})   # wpis w historii (Wstecz)

    if w_pdf and pdf_bytes:
        from .plan_xlsx import build_plan_xlsx
        _d1, _d2, _ = st.columns([1.1, 1.25, 3.4])
        _d1.download_button(
            "Pobierz PDF", data=pdf_bytes,
            file_name=f"{plan.get('name', 'plan')}.pdf",
            mime="application/pdf", type="primary",
            key=f"ppdf_{key}", use_container_width=True)
        _d2.download_button(
            "Pobierz Excel", data=build_plan_xlsx(_pp_pod(), _exl_pp.url_map()),
            file_name=f"{plan.get('name', 'plan')}.xlsx",
            mime=("application/vnd.openxmlformats-officedocument"
                  ".spreadsheetml.sheet"),
            key=f"ppxl_{key}", use_container_width=True)
    return


def _yt_thumb(url: str) -> "str | None":
    """Miniatura YouTube z linku (jak w Relay): img.youtube.com/vi/<id>."""
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})",
                  url or "")
    return (f"https://img.youtube.com/vi/{m.group(1)}/default.jpg"
            if m else None)


# ── Widok zawodnika „z kółkami" — 1:1 z podglądu Mobile app w edytorze
#    (views/plan_panel/index.html: .pv-slot/.pv-row, kolory SECTIONS).
#    Filip 2026-09-18: „niech to będzie ten widok na telefon, który był z kółkami".
_PV_SEKCJE = {
    "Prep": ("oklch(0.58 0.13 155)", "oklch(0.97 0.02 155)", "Movement Prep", True),
    "Plyo & Power": ("oklch(0.58 0.13 60)", "oklch(0.97 0.02 60)", "Plyo & Power", False),
    "Main": ("oklch(0.58 0.13 255)", "oklch(0.97 0.02 255)", "Main Strength", False),
}
_PV_INNE = ("oklch(0.55 0.02 90)", "oklch(0.97 0.005 90)")


def _pv_sekcja_kolory(section: str) -> tuple[str, str]:
    """(accent, tint) kółka i nagłówka — koloruje SEKCJA, nie grupa superserii."""
    return _PV_SEKCJE.get(section, (_PV_INNE[0], _PV_INNE[1]))[:2]


def _pv_slot_label(it: dict, idx: int, section: str) -> str:
    """Treść kółka: slot z rozpiski; Prep zawsze P1, P2…; reszta → numer.

    W Prep slot NIE oznacza superserii — służy tylko do odstępu między
    blokami w PDF (zielony szablon grupuje wiersze po numerze). Gdyby kółko
    brało go wprost, cała rozgrzewka miałaby „1" i wyglądała jak jedna
    superseria (Filip 2026-09-20, plan Michała 2.0)."""
    if _PV_SEKCJE.get(section, (0, 0, 0, False))[3]:
        return f"P{idx + 1}"
    slot = str(it.get("slot", "") or "").strip()
    return slot or str(idx + 1)


def _pv_etykiety(w_sekcji: list, section: str) -> list:
    """Treści kółek całej sekcji. Sekcja mieszana (część pozycji bez numeru,
    część z 1a/1b — Plyo z dyktanda) numeruje się po kolei blokami: 1, 2, 3,
    4a, 4b. Z osobna dawało „1, 2, 3” obok „1a, 1b” w jednej sekcji (test
    linku 2026-10-09). Numer w Plyo i tak nie drukuje się w PDF.
    `w_sekcji` to ćwiczenia jednego tygodnia: gdy para jest w nim zdjęta, samotne „2a” to „2”."""
    etyk = [_pv_slot_label(it, idx, section) for idx, (_, it) in enumerate(w_sekcji)]
    sloty = [str(it.get("slot", "") or "").strip() for _, it in w_sekcji]
    if _PV_SEKCJE.get(section, (0, 0, 0, False))[3] or all(sloty) or not any(sloty):
        nr = [re.sub(r"(?<=\d)[a-hA-H]$", "", e) for e in etyk]
        return [n if nr.count(n) == 1 else e for e, n in zip(etyk, nr)]
    out, nr, poprz = [], 0, None
    for slot in sloty:
        m = re.match(r"(\d+)(.*)", slot)
        grupa = m.group(1) if m else None
        if grupa is None or grupa != poprz:
            nr += 1
        poprz = grupa
        out.append(f"{nr}{m.group(2)}" if m else str(nr))
    return out


def _pv_dawka(it: dict, wk: int) -> tuple[str, str]:
    """(dawka z ×, intent) dla tygodnia — przez week_params, więc dziedziczy."""
    p = week_params(it, wk)
    s_n, r = p.get("sets_n", ""), p.get("reps", "")
    dawka = f"{s_n} × {r}" if s_n and r else (r or s_n or "—")
    return dawka, (p.get("intent") or "")


def _pv_status(sess: dict, wk: int) -> str:
    if str(wk) in (sess.get("done_weeks") or {}):
        return "Zapisany"
    if str(wk) in (sess.get("started_weeks") or {}):
        return "W toku"
    return "Zaplanowany"


_PV_CSS = """<style>
        /* publiczna apka zawodnika nie ma motywu z app.py — bez tych
           zmiennych var(--aph-…) jest nieważne i style po cichu znikają
           (np. czarna pigułka aktywnego tygodnia) */
        .stApp { --aph-ink:#f4f2ed; --aph-bone:#17191d; --aph-dim:#a8a49b;
            --aph-mute:#a29e95; --aph-card:#202329; --aph-line:#3a3e47;
            --aph-shadow:0 1px 2px rgba(0,0,0,.35);
            --aph-display:-apple-system,"Segoe UI",system-ui,sans-serif;
            --aph-text:-apple-system,"Segoe UI",system-ui,sans-serif; }
        .stApp .pvhead { display:flex; justify-content:space-between;
            align-items:flex-start; gap:12px; padding: 6px 0 2px; }
        .stApp .pvhead .pvtitle { font-family: var(--aph-display); font-size:21px;
            font-weight:800; color:#f4f2ed; line-height:1.15; }
        .stApp .pvhead .pvsub { font-family: var(--aph-text); font-size:13px;
            color:#a29e95; margin-top:2px; }
        .stApp .pvbadge { font-family: var(--aph-text); font-size:12px;
            font-weight:600; color:#d3d0c8; background:#2b2f36;
            border-radius:999px; padding:5px 13px; white-space:nowrap; }
        .stApp .pvsec { display:flex; align-items:center; gap:8px;
            font-family: var(--aph-text); font-size:12px; font-weight:800;
            letter-spacing:.1em; text-transform:uppercase;
            margin:20px 0 14px; }
        .stApp .pvsec i { display:inline-block; width:4px; height:15px;
            border-radius:2px; }
        .stApp .pvrow { display:flex; gap:12px; align-items:flex-start;
            border-bottom:1px solid #2f333b; padding-bottom:14px;
            margin-bottom:16px; overflow-wrap:anywhere; }
        .stApp .pvslot { width:32px; height:32px; border-radius:999px;
            font-family: var(--aph-text); font-size:12px; font-weight:700;
            display:inline-flex; align-items:center; justify-content:center;
            flex-shrink:0; }
        .stApp .pvcol { display:flex; flex-direction:column; gap:4px;
            min-width:0; }
        .stApp .pvname { font-family: var(--aph-text); font-size:16px;
            font-weight:700; color:#8fbcff; text-decoration:none; }
        .stApp .pvdose { font-family: var(--aph-text); font-size:15px;
            font-weight:700; color:#f4f2ed; font-variant-numeric:tabular-nums; }
        .stApp .pvintent { font-family: var(--aph-text); font-size:12px;
            font-weight:600; color:#f5b869; background:#3d2f17;
            border-radius:6px; padding:2px 8px; vertical-align:1px; }
        .stApp .pvdet { display:flex; flex-direction:column; gap:6px;
            background:#1a1d22; border-radius:10px; padding:10px 12px;
            margin-top:4px; font-family: var(--aph-text); font-size:13px;
            color:#a8a49b; }
        .stApp .pvdet a { color:#8fbcff; font-weight:700; text-decoration:none; }
        /* pigułki tygodni i treningów jak .wkpill z designu */
        .stApp [class*="st-key-gymwk_"] button,
        .stApp [class*="st-key-gymt_"] button {
            border:1px solid #3a3e47; background:#202329; color:#d3d0c8;
            font-size:12px !important; font-weight:600 !important;
            border-radius:999px !important; min-height:44px !important;
            padding:6px 13px !important; }
        /* telefon: „W1 · 08.09” i „B · Nogi i plecy” ucinało na 320 px
           (weryfikacja 2026-09-30) — mniej paddingu i czcionki */
        @media (max-width: 420px) {
          .stApp [class*="st-key-gymwk_"] button,
          .stApp [class*="st-key-gymt_"] button { padding:4px 2px !important; }
          .stApp [class*="st-key-gymwk_"] button p,
          .stApp [class*="st-key-gymt_"] button p { font-size:13px !important;
            letter-spacing:-0.02em; white-space:nowrap; }
        }
        .stApp [class*="st-key-gymwk_"] button p,
        .stApp [class*="st-key-gymt_"] button p { white-space:pre-line; line-height:1.2; }
        </style>"""

_GYM_CSS = """<style>
        [data-testid="stSidebar"], [data-testid="collapsedControl"],
        #MainMenu, header[data-testid="stHeader"] { display: none !important; }
        .block-container { padding: 0.8rem 0.9rem 4rem !important;
            max-width: 640px !important; }
        /* puste kontenery (same <style>/<script>, iframe o wysokości 0) trzymały
           po 16 px odstępu każdy — ~80 px pustego pasa nad treścią na telefonie
           (pomiar e2e 2026-10-06, iPhone 390×664) */
        .stApp [data-testid="stElementContainer"]:has(> iframe[height="0"]),
        .stApp [data-testid="stElementContainer"]:has(> iframe[title="st.iframe"][scrolling="no"]:not([height])),
        .stApp [data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > style:only-child),
        .stApp [data-testid="stElementContainer"]:empty { display: none !important; }
        .stApp .gymhead { font-family: var(--aph-display); font-size: 20px;
            letter-spacing: -0.02em; color: var(--aph-ink); }
        .stApp .gymsub { font-family: var(--aph-text); font-size: 12px;
            color: var(--aph-mute); margin-bottom: 4px; }
        .stApp .gymsec { font-family: var(--aph-text); font-size: 11px;
            font-weight: 700; letter-spacing: 0.08em;
            text-transform: uppercase; margin: 14px 0 4px; }
        .stApp .gymro { background: var(--aph-card);
            border: 1px solid var(--aph-line); border-radius: 10px;
            padding: 8px 12px; margin-bottom: 6px; }
        .stApp .gymro b { font-size: 14px; color: var(--aph-ink); }
        .stApp .gymro .d { font-family: var(--aph-text); font-size: 12.5px;
            color: var(--aph-dim); }
        .stApp .gymro .n { font-family: var(--aph-text); font-size: 12px;
            color: var(--aph-mute); margin-top: 2px; }
        .stApp .gymex, .stApp .gymro { overflow-wrap: anywhere; }
        .stApp .gymex { background: var(--aph-card);
            border: 1px solid var(--aph-line); border-radius: 12px;
            padding: 10px 12px 2px; margin-bottom: 8px;
            box-shadow: var(--aph-shadow); }
        .stApp .gymex .t { font-size: 15px; font-weight: 700;
            color: var(--aph-ink); }
        .stApp .gymslot { display: inline-flex; align-items: center;
            justify-content: center; width: 30px; height: 30px;
            border-radius: 50%; font-family: ui-monospace, Menlo, monospace;
            font-size: 10.5px; font-weight: 700;
            margin-right: 8px; vertical-align: -9px; }
        .stApp .gymex .d { font-family: var(--aph-text); font-size: 12.5px;
            color: var(--aph-dim); margin: 2px 0 6px; }
        .stApp .gym-sn { font-family: var(--aph-text); font-size: 12px;
            color: var(--aph-mute); padding-top: 10px; }
        div[class*="st-key-gym_"] input { font-size: 16px !important; }
        /* mobile: kolumny (S | powt. | kg, przyciski tygodni/treningów)
           w JEDNYM wierszu — bez streamlitowego stackowania na wąskich
           ekranach; proporcje szerokości z st.columns() ZACHOWANE
           (tylko brak zawijania + brak nadmiaru) */
        .stApp [data-testid="stHorizontalBlock"] {
            flex-wrap: nowrap !important; flex-direction: row !important;
            gap: 6px !important; }
        .stApp [data-testid="stHorizontalBlock"] [data-testid="stColumn"] {
            min-width: 0 !important; }
        .stApp [data-testid="stColumn"] button {
            padding-left: 6px !important; padding-right: 6px !important;
            white-space: nowrap !important; }
        </style>"""


def _render_plan_workout_body(plan: dict, sub: str,
                              head: str = "", prowadzony: bool = False,
                              trener: bool = False) -> None:
    """Wspólne ciało widoku wykonania treningu (tryb SIŁOWNIA
    trenera i widok ZAWODNIKA z sekretnego linku): tygodnie,
    treningi A/B/C, karty ćwiczeń z wpisem kg/powt per seria,
    notatka, zapis → sets_done + Load + done_date.
    trener=True (z prowadzony=True): ten sam nagłówek i pigułki, zamiast
    kart zawodnika komponent trybu trenera (_render_trener_panel)."""
    from html import escape as _html_esc
    weeks_n = max(int(plan.get("weeks", 4)), 1)
    sessions = ensure_sessions(plan)
    if prowadzony:
        st.markdown(_PV_CSS, unsafe_allow_html=True)
    else:
        st.markdown(
            f"<div class='gymhead'>"
            f"{_html_esc(head or plan.get('name', ''))}</div>"
            f"<div class='gymsub'>{_html_esc(sub)}</div>",
            unsafe_allow_html=True,
        )
    if not sessions:
        st.info("Brak treningów.")
        if prowadzony and not trener:
            # link zawodnika: komponent bez treningu i tak powstaje — wpisy
            # z kolejki telefonu (np. ze starego bloku) mają jak się wysłać
            # (audyt 2026-10-06, jak _zaw_bez_magazynu)
            from views.trener_panel import trener_panel
            trener_panel({"ctx": None, "sekcje": [], "karty": [], "status": {},
                          "ack": [], "odrzucone": [], "blad": "", "rola": "zawodnik"},
                         key="zaw_panel")
        return

    # tydzień planu — przełączany, zmienia dawki WSZYSTKICH treningów;
    # start = tydzień, na którym jest ta osoba (tak jak na jej telefonie), a gdy
    # nikt nie odhacza treningów — z daty. Sama data otwierała Week 4 komuś, kto
    # jest w Week 1, i tam trafiały wyniki (symulacja 2026-12-29). Po końcu bloku
    # domyślnie OSTATNI tydzień + wyraźny baner, nigdy po cichu Week 1.
    _today = pd.Timestamp.now().date()
    _end = plan_end(plan)
    _started = True
    try:
        from datetime import date as _date
        _started = _date.fromisoformat(plan.get("start_date", "")) <= _today
    except Exception:
        pass
    wkk = f"gym_wk_{plan['id']}"
    if st.session_state.get(wkk) not in range(1, weeks_n + 1):
        cw = tydzien_osoby(plan)
        # tryb trenera: tydzień z adresu — odświeżenie wraca w to samo miejsce
        _qw = str(st.query_params.get("w") or "") if trener else ""
        if _qw.isdigit() and 1 <= int(_qw) <= weeks_n:
            cw = int(_qw)
        st.session_state[wkk] = cw
    wk = int(st.session_state[wkk])
    # komunikaty o datach planu tylko trenerowi — zawodnik ich nie chce
    # (Filip 2026-11-11: „nie dawaj takich wiadomości”)
    if not trener:
        pass
    elif _end and _today > _end:
        st.warning(f"Plan zakończył się {_end:%d.%m.%Y}. Wpisy trafią do Week {wk}"
                   + (" — nowy plan wybierzesz wyżej." if f"trk_plan_{plan['id']}" in st.session_state else "."))
    elif not _started:
        st.info(f"Plan startuje {plan.get('start_date', '')[8:10]}."
                f"{plan.get('start_date', '')[5:7]}.")
    st.markdown(
        f"<style>.stApp .st-key-gymwk_{plan['id']}_{wk} button{{"
        f"background:var(--aph-ink)!important;"
        f"border-color:var(--aph-ink)!important;}}"
        f".stApp .st-key-gymwk_{plan['id']}_{wk} button, "
        f".stApp .st-key-gymwk_{plan['id']}_{wk} button *{{"
        f"color:var(--aph-bone)!important;}}</style>",
        unsafe_allow_html=True,
    )
    # ── wybór treningu: duże przyciski A/B/C ────────────────────────────
    sk = f"gym_sess_{plan['id']}"
    if st.session_state.get(sk) not in {s["id"] for s in sessions}:
        _dom = sessions[0]["id"]
        if trener or prowadzony:
            # trening z adresu (tryb trenera), a bez niego pierwszy
            # niezakończony w tym tygodniu — telefon po przeładowaniu wraca
            # do dzisiejszego treningu, nie do A (audyt A1-09)
            _qt = str(st.query_params.get("t") or "") if trener else ""
            # najpierw zaczęty i niezakończony (zawodnik po przeładowaniu
            # wracał do A zamiast do B, który robił — ZAW-06), potem pierwszy
            # niezakończony z ćwiczeniami (pusty A zasłaniał B — ZAW-12)
            _otw = [s for s in sessions if ma_cwiczenia(s, wk)
                    and str(wk) not in (s.get("done_weeks") or {})]
            _nz = next((s["id"] for s in _otw
                        if str(wk) in (s.get("started_weeks") or {})),
                       _otw[0]["id"] if _otw else _dom)
            _dom = _qt if _qt in {s["id"] for s in sessions} else _nz
        st.session_state[sk] = _dom
    sel = st.session_state[sk]
    if trener:
        # tylko przy zmianie — każdy zapis adresu to wpis w historii przeglądarki
        for _k, _v in (("w", str(wk)), ("t", sel)):
            if st.query_params.get(_k) != _v:
                st.query_params[_k] = _v
    # tryb trenera: na przycisku tygodnia data wykonania WYBRANEGO treningu
    # („Week 2” i „12.09”), na przyciskach treningów data z bieżącego tygodnia
    _sel_s = (next((s_ for s_ in sessions if s_["id"] == sel), None)
              if trener or prowadzony else None)
    for row_start in range(0, weeks_n, 4):
        row_weeks = list(range(row_start + 1, min(row_start + 4, weeks_n) + 1))
        wk_cols = st.columns(len(row_weeks))
        for t, col in zip(row_weeks, wk_cols):
            # pełne „Week 1” wszędzie (Filip 2026-11-11: „rozwiń skróty”, 24.12:
            # „zawsze”); u trenera data wykonania w drugiej linii przycisku
            _d = _trk_data(_sel_s, t) if trener else ""
            lbl = f"Week {t}" + (f"\n{_d}" if _d else "")
            # zawodnik: ✓ przy tygodniu, w którym zrobił wszystkie treningi (2026-10-10)
            if prowadzony and not trener and all(
                    str(t) in (s_.get("done_weeks") or {}) for s_ in sessions if ma_cwiczenia(s_, t)) \
                    and any(s_.get("items") for s_ in sessions):
                lbl = f"Week {t} ✓"
            if col.button(lbl, key=f"gymwk_{plan['id']}_{t}",
                          use_container_width=True) and t != wk:
                st.session_state[wkk] = t
                st.rerun()

    st.markdown(
        f"<style>.stApp .st-key-gymt_{sel} button{{"
        f"background:var(--aph-ink)!important;"
        f"border-color:var(--aph-ink)!important;}}"
        f".stApp .st-key-gymt_{sel} button, "
        f".stApp .st-key-gymt_{sel} button p, "
        f".stApp .st-key-gymt_{sel} button *{{"
        f"color:var(--aph-bone)!important;}}</style>",
        unsafe_allow_html=True,
    )
    # wiersze po max 5 — przy 6+ treningach każdy musi być dostępny; zawodnik
    # z jednym treningiem nie dostaje pigułki, która nic nie wybiera
    for _t0 in range(0, 0 if (prowadzony and not trener and len(sessions) == 1)
                     else len(sessions), 5):
        _chunk = sessions[_t0:_t0 + 5]
        tcols = st.columns(len(_chunk))
        for s, col in zip(_chunk, tcols):
            i = sessions.index(s)
            _t = (s.get("title") or "").strip()
            _l = _tr_litera_treningu(s, i)
            _sam = _TR_DZIEN.fullmatch(_t.upper())   # „B”, „Trening B”, „Dzień B”
            lbl = _l + (f" · {_t}" if _t and not _sam and not prowadzony else "")
            _d = _trk_data(s, wk) if trener else ""
            # u trenera „Day A” z datą w drugiej linii — „B · Nogi i plecy · 24.09”
            # wychodziło poza przycisk (audyt A2-10); pełny tytuł jest w nagłówku
            lbl = (f"Day {_l}" + (f"\n{_d}" if _d else "")) if trener else lbl[:16]
            if prowadzony and not trener and str(wk) in (s.get("done_weeks") or {}):
                lbl = f"{_l} ✓"          # zawodnik: trening zrobiony w tym tygodniu
            if col.button(lbl, key=f"gymt_{s['id']}",
                          use_container_width=True) and s["id"] != sel:
                st.session_state[sk] = s["id"]
                st.rerun()
    w = next(s for s in sessions if s["id"] == st.session_state[sk])
    items = w.get("items") or []
    prep = [it for it in items if it.get("section") == "Prep"]
    plyo = [it for it in items if it.get("section") == "Plyo & Power"]
    mains = [it for it in items
             if it.get("section") not in ("Prep", "Plyo & Power")]
    _exl = __import__("vald.exlib", fromlist=["url_map"])
    yt = _exl.url_map()

    def _dose_txt(it):
        from html import escape as _esc
        p = week_params(it, wk)
        s_n, r = p.get("sets_n", ""), p.get("reps", "")
        sets = (f"{_esc(s_n)}&times;{_esc(r)}" if s_n and r
                else _esc(r or s_n))
        out = (f"<span style='font-weight:700;color:var(--aph-ink);"
               f"font-variant-numeric:tabular-nums;'>{sets}</span>")
        if p.get("intent"):
            out += " " + _trv_chip(_esc(p["intent"]), "#fbefe1", "#b26a17")
        if p.get("rest"):
            out += " " + _trv_chip(f"Rest {_esc(p['rest'])}",
                                   "#eef0f2", "#5b616b")
        return out

    def _name_html(it):
        from html import escape as _esc
        n = it.get("exercise", "")
        u = _exl.film(yt, n)
        return (f"<a href='{_esc(u)}' target='_blank'>{_esc(n)}</a>"
                if u else _esc(n))

    def _gym_sec(label, color):
        st.markdown(
            f"<div class='gymsec' style='color:{color};display:flex;"
            f"align-items:center;gap:8px;'><span style='width:4px;"
            f"height:13px;border-radius:2px;background:{color};"
            f"display:inline-block;'></span>{label}</div>",
            unsafe_allow_html=True,
        )

    if prowadzony:
        # nagłówek jak w podglądzie Mobile app: trening, zawodnik · plan, status
        _tyt = _tr_nazwa_dnia(w, sessions.index(w))
        st.markdown(
            f"<div class='pvhead'><div><div class='pvtitle'>{_html_esc(_tyt)}</div>"
            f"<div class='pvsub'>{_html_esc(plan.get('athlete', '')) + ' · ' if trener else ''}"
            f"{_html_esc(plan.get('name', ''))}</div></div>"
            f"<span class='pvbadge'>{_pv_status(w, wk)}"
            f"{(' ' + _trk_data(w, wk)) if _trk_data(w, wk) else ''}</span></div>",
            unsafe_allow_html=True)
        if trener:
            _render_trener_panel(plan, w, wk)
        else:
            _render_zawodnik_panel(plan, w, wk)
        return

    # ── Prep / Plyo: tylko odczyt ───────────────────────────────────────
    for label, color, lst in (("Movement Prep", "#16a34a", prep),
                              ("Plyo & Power", "#dd8412", plyo)):
        if not lst:
            continue
        _gym_sec(label, color)
        for it in lst:
            note_html = (f"<div class='n'>{_html_esc(it['note'])}</div>"
                        if it.get("note") else "")
            st.markdown(
                f"<div class='gymro'><b>{_name_html(it)}</b> "
                f"<span class='d'>{_dose_txt(it)}</span>{note_html}</div>",
                unsafe_allow_html=True,
            )

    # ── Main Strength: karty z wpisem KG / POWT. per seria.
    #    CAŁOŚĆ w st.form → wpisywanie NIE robi rerunu przy każdym polu
    #    (przez tunel każdy rerun = widoczny lag); jeden rerun przy 💾.
    #    Zamiast „＋ Set" zawsze jest 1 zapasowy pusty wiersz — po zapisie
    #    z wypełnionym zapasem pojawia się kolejny. ─────────────────────
    def _n_rows(it) -> int:
        p_ = week_params(it, wk)
        done_ = p_.get("sets_done") or []
        try:
            n_plan_ = int(re.match(r"\d+",
                                   str(p_.get("sets_n", ""))).group())
        except Exception:
            n_plan_ = 3
        return max(len(done_), n_plan_, 1) + 1

    if mains:
        _gym_sec("Main Strength", "#2563eb")
    # enter_to_submit=False: „gotowe"/Enter na klawiaturze telefonu NIE
    # może zapisywać treningu w połowie wpisywania
    _form = st.form(key=f"gym_form_{w['id']}_{wk}", border=False,
                    enter_to_submit=False) if mains else None
    submitted = False
    if _form is not None:
        with _form:
            for mi, it in enumerate(mains):
                p = week_params(it, wk)
                done = p.get("sets_done") or []
                n_sets = _n_rows(it)
                _slot = str(it.get("slot", "") or "")
                _mg = re.match(r"\d+", _slot)
                _bg, _fg = _TRV_GROUP_ACCENT.get(
                    _mg.group() if _mg else "1", _TRV_GROUP_ACCENT["1"])
                slot_html = (
                    f"<span class='gymslot' style='background:{_bg};"
                    f"color:{_fg};'>{_slot}</span>" if _slot else "")
                note = (f" {_html_esc(it['note'])}"
                        if it.get("note") else "")
                # Load rozpisany przez trenera (jawny wpis TEGO tygodnia,
                # bez dziedziczenia) — zawodnik musi go widzieć na karcie
                _ld = (item_weeks(it).get(str(wk)) or {}).get("load", "")
                ld_chip = (" " + _trv_chip(f"Load {_html_esc(_ld)}",
                                           "#eef0f2", "#3a404b")
                           if _ld else "")
                st.markdown(
                    f"<div class='gymex'>{slot_html}<span class='t'>"
                    f"{_name_html(it)}</span><div class='d'>"
                    f"{_dose_txt(it)}{ld_chip}{note}</div></div>",
                    unsafe_allow_html=True,
                )
                for si in range(n_sets):
                    prev = done[si] if si < len(done) else {}
                    cs, cr, ckg = st.columns([0.8, 1.6, 1.6])
                    cs.markdown(
                        f"<div class='gym-sn'>Set {si + 1}</div>",
                        unsafe_allow_html=True)
                    cr.text_input("Powt.", value=prev.get("reps", ""),
                                  placeholder=p.get("reps", "") or "powt.",
                                  key=f"gym_r_{w['id']}_{mi}_{si}_{wk}",
                                  label_visibility="collapsed")
                    ckg.text_input("Kg", value=prev.get("kg", ""),
                                   placeholder="kg",
                                   key=f"gym_k_{w['id']}_{mi}_{si}_{wk}",
                                   label_visibility="collapsed")
                st.text_input("Notatka", value=p.get("session_note", ""),
                              placeholder="np. za łatwe, +2,5 kg",
                              key=f"gym_note_{w['id']}_{mi}_{wk}",
                              label_visibility="collapsed")
            submitted = st.form_submit_button(
                "💾 Zapisz trening", type="primary",
                use_container_width=True)
        # trwały sygnał zapisu (toast łatwo przegapić przy klawiaturze)
        _dwx = w.get("done_weeks") or {}
        if str(wk) in _dwx:
            try:
                _dd = f"{pd.Timestamp(_dwx[str(wk)]):%d.%m}"
            except Exception:
                _dd = _dwx[str(wk)]
            st.caption(f"✅ Trening zapisany w tym tygodniu ({_dd})")

    if mains and submitted:
        any_entry = False
        for mi, it in enumerate(mains):
            # tyle wierszy, ile wyrenderował formularz (te same dane,
            # ten sam przebieg skryptu → ta sama liczba)
            n_sets = _n_rows(it)
            sets_done = []
            for si in range(n_sets):
                r = st.session_state.get(
                    f"gym_r_{w['id']}_{mi}_{si}_{wk}", "").strip()
                kg = st.session_state.get(
                    f"gym_k_{w['id']}_{mi}_{si}_{wk}", "").strip()
                sets_done.append({"reps": r, "kg": kg})
            while sets_done and not (sets_done[-1]["reps"]
                                     or sets_done[-1]["kg"]):
                sets_done.pop()
            params = dict(week_params(it, wk))
            params["sets_done"] = sets_done
            params["session_note"] = st.session_state.get(
                f"gym_note_{w['id']}_{mi}_{wk}", "").strip()
            kgs = [s["kg"] for s in sets_done]
            if any(kgs):
                params["load"] = " / ".join(k or "—" for k in kgs)
            elif not sets_done:
                # wszystkie pola wyczyszczone → bez widmowego Load
                # z poprzedniego zapisu tego tygodnia
                params.pop("load", None)
            if sets_done or params["session_note"]:
                any_entry = True
            it["weeks"] = dict(item_weeks(it))
            it["weeks"][str(wk)] = params
        # "wykonany" tylko przy realnym wpisie; done_date = OSTATNIE
        # wykonanie (kontrakt modelu), done_weeks = które tygodnie zrobione
        if any_entry:
            _dnow = str(pd.Timestamp.now().date())
            w["done_date"] = _dnow
            w.setdefault("done_weeks", {})[str(wk)] = _dnow
        upsert_plan(plan)
        from .shell import dymek
        dymek("Zapisano trening", icon="✅")
        st.rerun()


# ── Tryb trenera na telefonie (?mode=gym) ────────────────────────────────────
# Filip 2026-09-27: „Prowadzę kogoś, mam jego treningi na telefonie i na
# treningu jednym kliknięciem wpisuję, ile zrobił powtórzeń, na jakim ciężarze
# … z opcją dodania RPE i notatki" + „mogą być te kółka, tylko nie musisz mieć
# linków. To ma być prosty widok dla trenera". Kółka i kolory sekcji jak
# u zawodnika (_pv_*), bez filmów. Serie wpisuje komponent views/trener_panel:
# klawiatury numerycznej (inputmode) i pól 44 px nie da się ustawić przez API
# Streamlita 1.50, a każde ✓ widżetem to przeładowanie całej strony.
_TRK_KOLEJNOSC = ("Prep", "Prep 2", "Plyo & Power", "Main")
_TRK_ZWINIETE = ("Prep", "Prep 2", "Plyo & Power")
_TRK_MAX_SERII = 20
_TRK_PAMIEC = 1000          # ile id zastosowanych operacji pamięta sesja
_TRK_STANY = ("ok", "skip", "")
# element listy na serie: „6", „6+6" (na stronę), „6-8"
_TRK_ELEMENT_LISTY = re.compile(r"^\d+(?:\s*[+\-–]\s*\d+)?$")
# „2 x 5", „1x 6-10", „1 x ISO…" → (liczba serii, powtórzenia albo nic)
# „3×70%” to trzy serie na 70 %, nie po 70 powtórzeń — ✓ wpisywał 70 (2026-12-26)
_TRK_N_X_R = re.compile(r"(\d+)\s*[x×]\s*(\d+(?:\s*-\s*\d+)?(?!\d*\s*%))?", re.I)
# „+” oddziela SERIE tylko wtedy, gdy za nim nie stoi goła liczba: „3 x 20+20 kroków”,
# „1 x 6+6+6”, „2×8+8 @ rpe 7”, „2 x 8+8 sec” to powtórzenia na stronę w JEDNEJ serii.
# Pomiar na planach 2026-12-24: 61 wystąpień takich dawek dostawało o wiersz za dużo
# (X band walk „3 x 20+20 kroków” → 4 wiersze). „+ 2 x 5” i „+ 1 seria ISO” dalej dzielą.
_TRK_PLUS_SERII = re.compile(
    r"\+(?!\s*\d+(?:\s*-\s*\d+)?(?!\s*(?:-\s*\d+\s*)?[x×]|\s*seri|\s*set\b|\s*amrap|\d))", re.I)

_TRK_CSS = """<style>
        /* podopieczni jako kafelki, trzy obok siebie (Filip 2026-09-29):
           siatka na kontenerze, bo st.columns na telefonie idą pod siebie */
        .stApp .st-key-trk_kafle {
            display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 10px !important; }
        @media (min-width: 600px) {
            .stApp .st-key-trk_kafle { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
        .stApp .st-key-trk_kafle > div { width: auto !important; min-width: 0; }
        /* kafelek jak w Podopiecznych (Filip 2026-10-16): inicjały w kwadracie,
           zielone „AKTYWNY” przy aktualnym planie, imię i nazwisko na dole */
        .stApp [class*="st-key-trk_z_"] button { position: relative;
            min-height: 112px !important; height: 100%; padding: 62px 14px 14px 16px !important;
            display: flex !important; align-items: flex-end !important;
            justify-content: flex-start !important; white-space: normal !important;
            border-radius: 14px !important; border: 1px solid #3a3e47 !important;
            background: #202329 !important; box-shadow: 0 1px 2px rgba(0,0,0,.35); }
        .stApp [class*="st-key-trk_z_"] button:hover { border-color: #5b606b !important; }
        .stApp [class*="st-key-trk_z_"] button p { text-align: left; font-size: 15.5px;
            font-weight: 700; line-height: 1.25; color: #f4f2ed; overflow-wrap: break-word;
            hyphens: auto; }
        .stApp [class*="st-key-trk_z_"] button::before { position: absolute; left: 16px;
            top: 14px; width: 40px; height: 40px; border-radius: 10px; background: #343841;
            color: #d3d0c8; font: 700 13px/40px Archivo, system-ui, sans-serif;
            text-align: center; letter-spacing: .02em; }
        .stApp [class*="st-key-trk_z_"] button::after { position: absolute; right: 12px;
            top: 16px; padding: 3px 8px; border-radius: 6px; background: #1c2f27;
            color: #74d6a4; font: 800 10.5px/1.3 Archivo, system-ui, sans-serif;
            letter-spacing: .08em; }
        .stApp .st-key-trk_pop { display: none !important; }
        /* tablet w poziomie (Filip 2026-10-15): szeroka strona — komponent
           rysuje wtedy dwie kolumny (Prep+Plyo | Main); wybór planu, tygodnie
           i treningi nie rozciągają się na całą szerokość */
        @media (min-width: 900px) and (orientation: landscape) {
            .block-container { max-width: 1280px !important;
                padding: 1rem 1.5rem 4rem !important; }
            .stApp [data-testid="stHorizontalBlock"]:has([class*="st-key-gymwk_"]),
            .stApp [data-testid="stHorizontalBlock"]:has([class*="st-key-gymt_"]),
            .stApp [class*="st-key-trk_plan_"] { max-width: 720px; }
            .stApp .st-key-trk_kafle {
                grid-template-columns: repeat(5, minmax(0, 1fr)); }
        }
        </style>"""


def _trk_powt_czlonu(c) -> str:
    """Powtórzenia z „2 x 5" do jednego stuknięcia ✓ — tylko sama liczba;
    zakres, „ISO", sekundy („1 x 30 sek") → puste pole."""
    r = c.group(2) or ""
    if re.match(r"(sek|sec|s\b|min|m\b|/|\+)", c.string[c.end():].lstrip().lower()):
        return ""
    return r if r.isdigit() else ""


def _trk_serie_plan(it: dict, wk: int) -> tuple:
    """(liczba wierszy, powtórzenia per seria do jednego stuknięcia ✓,
    rozpiska powtórzeń jako podpowiedź).

    Powtórzenia wstawiamy tylko, gdy rozpiska mówi jednoznacznie: sama liczba
    („7") albo lista na serie („6, 6, 6"). Zakres „8-12", sekundy, „/str",
    „6+6" → puste pole z podpowiedzią — dolna granica zakresu byłaby
    wymyśloną liczbą udającą wynik. Liczba wierszy: sets_n (pierwsza liczba,
    jak u zawodnika), bez niej długość listy, minimum 1. Top set w jednej
    komórce („1 x 4 @ rpe 8 + 2 x 6-7", „rpe 9 + 2x 7" w intent) dokłada
    kolejne serie."""
    p = week_params(it, wk)
    reps = str(p.get("reps") or "").strip()
    czesci = [c.strip() for c in reps.split(",")] if "," in reps else []
    lista = len(czesci) >= 2 and all(_TRK_ELEMENT_LISTY.match(c) for c in czesci)
    # top set w jednej komórce: „1 x 4 @ rpe 8 + 2 x 6-7" → serie po kolei;
    # gdy któryś człon nie ma „N x R" (np. „4 opuszczania"), zostaje jak dotąd
    if _TRK_PLUS_SERII.search(reps) and not lista:
        # split_dose odcina „2 x” od pierwszego członu („2 x 6 + 1 x 30 sec ISO”
        # → sets_n=2, reps=„6 + 1 x 30 sec ISO”) — bez doklejenia pierwszy
        # człon liczył się jako jedna seria (audyt 2026-10-06, Kadeci: 2 zamiast 3)
        sn = re.match(r"\s*(\d+)\s*$", str(p.get("sets_n") or ""))
        czesci_s = _TRK_PLUS_SERII.split(reps)
        pierwszy = czesci_s[0]
        # liczba serii należy do pierwszego członu, gdy ten jest gołą liczbą/zakresem
        # („6”, „5-7”, też „5-7 rpe 8”) albo gdy dalszy człon ma własne „N x”
        # („2 x 4 opuszczania + 1x 6-10 na gumie” = 2 serie + 1 seria, tak samo
        # pokazuje to edytor; 2026-12-24). „6 + 4 opuszczania” nie ma tu „+” serii.
        if sn and not _TRK_N_X_R.search(pierwszy) and (
                re.fullmatch(r"\s*\d+(\s*-\s*\d+)?\s*(@?\s*rpe\b.*)?", pierwszy, re.I)
                or any(_TRK_N_X_R.search(c) for c in czesci_s[1:])):
            reps = f"{sn.group(1)} x {reps.lstrip()}"
        czlony = [_TRK_N_X_R.search(c) for c in _TRK_PLUS_SERII.split(reps)]
        # „Test ciężka piątka + 2 x 5”, „2x 8 + 1 seria ISO”: człon bez
        # „N x R” to jedna seria (R4-01).
        if any(czlony):
            na_serie = []
            for c in czlony:
                na_serie += [_trk_powt_czlonu(c)] * int(c.group(1)) if c else [""]
            na_serie = (na_serie or [""])[:_TRK_MAX_SERII]
            return len(na_serie), na_serie, reps
    m = re.match(r"\d+", str(p.get("sets_n") or "").strip())
    # dawka wpisana w polu powtórzeń („3x7 rpe 8”) przy pustej liczbie serii —
    # 1 wiersz zamiast 3 (weryfikacja V6-03 na prawdziwych planach)
    mr = None if (m or lista) else re.match(r"\s*" + _TRK_N_X_R.pattern, reps, re.I)
    mc = None if (m or lista or mr) else re.search(r"cluster\s+(\d+)\s*(?:seri|[x×])", reps, re.I)
    n = (int(m.group()) if m else int(mr.group(1)) if mr
         else int(mc.group(1)) if mc else (len(czesci) if lista else 1))
    n = min(max(n, 1), _TRK_MAX_SERII)
    if mr:
        # „2x 3+3” — powtórzenia na stronę, ✓ nie wstawia „3” (R3-07)
        na_serie = [("" if reps[mr.end():].lstrip().startswith("+") else _trk_powt_czlonu(mr))] * n
    elif re.fullmatch(r"\d+", reps):
        na_serie = [reps] * n
    elif lista:
        na_serie = [czesci[i] if i < len(czesci) and czesci[i].isdigit() else ""
                    for i in range(n)]
    else:
        na_serie = [""] * n
    # dalsze serie dopisane za RPE: „rpe 9 + 2x 7 rpe 7/8" → +2 wiersze po 7
    # (też „rpe 7 + ISO 1x30-45 sek” — słowo przed „N x”; 10 wystąpień w planach 2026-12-24)
    # „+ AMRAP BW”, „+ 2 serie 7-10”: bez „1 x” to też serie (Filip 2026-12-26 tak dyktuje)
    for czlon in _TRK_PLUS_SERII.split(str(p.get("intent") or ""))[1:]:
        c = _TRK_N_X_R.search(czlon)
        if c:
            na_serie += [_trk_powt_czlonu(c)] * int(c.group(1))
        elif (c := re.match(r"\s*(\d+)?\s*(?:amrap|seri)", czlon, re.I)):
            na_serie += [""] * int(c.group(1) or 1)
    na_serie = na_serie[:_TRK_MAX_SERII]
    return len(na_serie), na_serie, reps


_TRK_POWT_KROTKO = re.compile(r"\d+(?:\s*[-–+]\s*\d+)*(?:\s*(?:sec|sek|s|min|m)\b|\s*/\s?(?:str|nog)\w*)?(?![\d%]|\s*%|\s*RM)|amrap|max\b", re.I)


def _trk_reps_hinty(it: dict, wk: int, n: int) -> list:
    """Powtórzenia z rozpiski osobno na każdą serię, gdy dawka ma serie dopisane po „+” albo dopisek
    w nawiasie; [] = wystarcza reps_hint. W „2 x 7 + 1 x AMRAP” trzecia seria dostawała siódemkę
    i ✓ zapisywał ją jako wynik, a „40 sec (blisko odcinki)” zostawiało puste pole (2026-12-26)."""
    p = week_params(it, wk)
    s_n, reps, intent = (str(p.get(k) or "").strip() for k in ("sets_n", "reps", "intent"))
    czlony = _TRK_PLUS_SERII.split(" @ ".join(x for x in (reps, intent) if x))
    if len(czlony) < 2 and "(" not in reps:
        return []
    out = []
    for i, c in enumerate(czlony):
        ile = re.match(r"\d+", s_n) if s_n and i == 0 else None
        nxr = None if ile else _TRK_N_X_R.search(c) or re.match(r"\s*(\d+)\s*(?:seri|amrap)", c, re.I)
        reszta = c[nxr.end(1):].lstrip(" x×") if nxr else c.strip()
        m = _TRK_POWT_KROTKO.match(re.sub(r"^seri\w*\s*", "", reszta, flags=re.I))
        if not m and "iso" in reszta.lower():            # „ISO nad drążkiem 10-30 sec”
            m = re.search(r"\d+(?:\s*-\s*\d+)?\s*(?:sec|sek|s)\b", reszta, re.I)
        h = m.group().strip() if m else ""
        if len(h) > 7:
            h = re.sub(r"\s*se[ck]$", " s", h, flags=re.I)
        out += [h] * int((ile or nxr).group(0 if ile else 1) if ile or nxr else 1)
    return (out + [""] * n)[:n]


def _trk_jednostka(it: dict) -> str:
    """Skok w dal mierzy się w cm, także w historii ćwiczenia (Filip 2026-12-28: „nie chcę w kilogramach, tylko w centymetrach”)."""
    from .dyktando import intensywnosc
    from .training import TESTY_CM
    return "cm" if " ".join(intensywnosc(str(it.get("exercise") or ""))[0].lower().split()) in TESTY_CM else "kg"


def _trk_seria_txt(s: dict, jedn: str = "kg") -> str:
    """„85×6 @9" / „40 kg" / „×10" / „✓" — jedna zrobiona seria; przy
    ćwiczeniu ze stronami „P 27,5 L 32,5×6"."""
    from .training import przecinek_dziesietny
    kg = _trk_kg_txt(s)
    reps = str(s.get("reps") or "").strip()
    rpe = przecinek_dziesietny(s.get("rpe"))
    txt = (f"{kg}×{reps}" if kg and reps else kg if kg == "BW" else f"{kg} {jedn}" if kg
           else _trk_razy(reps) if reps else "✓")
    return txt + (f" @{rpe}" if rpe else "")


def _trk_razy(reps: str) -> str:
    """„×10”, a czas bez krzyżyka: „40 sec”."""
    return reps if re.search(r"\d\s*(?:sec|sek|s|min|m)\b", reps, re.I) else f"×{reps}"


def _trk_kg_txt(s: dict) -> str:
    """Ciężar serii: „85", a gdy jest lewa strona (kg_l) — „P 27,5 L 32,5"."""
    from .training import przecinek_dziesietny
    kg, kg_l = przecinek_dziesietny(s.get("kg")), przecinek_dziesietny(s.get("kg_l"))
    if not kg_l:
        return kg
    return " ".join(x for x in (f"P {kg}" if kg else "", f"L {kg_l}") if x)


def _trk_data(sess: dict | None, wk) -> str:
    """„12.09" — kiedy ten trening był zrobiony w tygodniu wk (done_weeks)."""
    iso = ((sess or {}).get("done_weeks") or {}).get(str(wk), "")
    try:
        return f"{pd.Timestamp(iso):%d.%m}" if iso else ""
    except Exception:
        return ""


def _trk_ostatnio(plan: dict, it: dict, wk: int, plany=(), sess: dict | None = None,
                  pole: str = "kg") -> tuple:
    """(„W1: 70×7 · 80×7 · 85×6", kg pierwszej serii) — odniesienie na karcie.
    pole="kg_l": kg lewej strony pierwszej serii (ćwiczenie ze stronami).

    Najbliższy wcześniejszy tydzień TEGO ćwiczenia z seriami ✓, a gdy go nie
    ma (np. W1 nowego bloku) — wcześniejsze plany zawodnika (plany), po
    nazwie ćwiczenia, z dopiskiem nazwy planu. Tylko serie zrobione; bez
    nich stary Load wpisany tekstem („W1: 80 80 80", bez podpowiedzi kg).
    Bez etykiety „Ostatnio" — dokłada ją komponent."""
    from .training import (SERIA_OK, load_tekstowy, nr_tygodnia,
                           przecinek_dziesietny, stan_serii)

    def _ok(tyg) -> list:
        return [s for s in ((tyg or {}).get("sets_done") or [])
                if isinstance(s, dict) and stan_serii(s) == SERIA_OK]

    def _wynik(serie: list, prefiks: str) -> tuple:
        kg = next((przecinek_dziesietny(s.get(pole)) for s in serie
                   if str(s.get(pole) or "").strip()), "")
        return f"{prefiks}: " + " · ".join(_trk_seria_txt(s, _trk_jednostka(it)) for s in serie), kg

    def _z_tygodnia(tyg, prefiks: str):
        ok = _ok(tyg)
        # „Core” z wpisaną nazwą: „W1 · Dead bug: ×12” — liczby różnych ćwiczeń
        nw = str((tyg or {}).get("wpisana_nazwa") or "").strip() if isinstance(tyg, dict) else ""
        prefiks = f"{prefiks} · {nw}" if nw else prefiks
        tekst = load_tekstowy(tyg if isinstance(tyg, dict) else {})
        if ok:                  # Load tekstowy zostaje tylko przy seriach bez kg
            txt, kg = _wynik(ok, prefiks)
            return (f"{txt} · Load {tekst}" if tekst else txt), kg
        return (f"{prefiks}: {tekst}", "") if tekst else None

    ws = item_weeks(it)
    # powtarzany tydzień: najbliżej jest ten sam tydzień z poprzedniego razu
    for r in reversed((sess or {}).get("powtorki") or []):
        x = next((x for x in r["items"] if r["wk"] == int(wk) and x.get("exercise") == it.get("exercise")), None)
        d_ = _trk_data(r, wk)
        wynik = x and _z_tygodnia(x["weeks"].get(str(wk)), f"Week {nr_tygodnia(plan, wk)}" + (f" · {d_}" if d_ else ""))
        if wynik:
            return wynik
    for w_ in range(int(wk) - 1, 0, -1):
        # z datą wykonania (Filip 2026-09-29: „każdy tydzień miał datę")
        d_ = _trk_data(sess, w_)
        wynik = _z_tygodnia(ws.get(str(w_)), f"Week {nr_tygodnia(plan, w_)}" + (f" · {d_}" if d_ else ""))
        if wynik:
            return wynik
    nazwa = (it.get("exercise") or "").strip().lower()
    if not nazwa:
        return "", ""

    def _od(p: dict) -> str:
        return p.get("start_date") or p.get("created") or ""

    wczesniejsze = sorted((p for p in plany if p.get("id") != plan.get("id")
                           and _od(p) < _od(plan)), key=_od, reverse=True)
    for p in wczesniejsze:
        best = None
        for s_ in ensure_sessions(p):
            for x in (s_.get("items") or []):
                if (x.get("exercise") or "").strip().lower() != nazwa:
                    continue
                for k, tyg in item_weeks(x).items():
                    d_ = _trk_data(s_, k)
                    if not str(k).isdigit():
                        continue
                    wynik = _z_tygodnia(tyg, f"{p.get('name', '')} W{nr_tygodnia(p, k)}"
                                        + (f" · {d_}" if d_ else ""))
                    if wynik and (best is None or int(k) > best[0]):
                        best = (int(k), wynik)
        if best:
            return best[1]
    return "", ""


def _trk_historia(it: dict, wk: int, sess: dict | None, plan: dict = {}) -> list:
    """Inne tygodnie tego ćwiczenia z seriami ✓ i liczbami, rosnąco:
    [„W1 · 08.09: 80×5 · 70×5”]. Filip 2026-09-30: zawodnik i trener mają
    widzieć tydzień po tygodniu, ile było zrobione. Same ✓ bez liczb
    (rozgrzewka) pomijam — nic by nie mówiły."""
    from .training import SERIA_OK, nr_tygodnia, stan_serii
    # tydzień powtórzony stoi tyle razy, ile był robiony
    tyg = [(int(k), it, sess) for k in item_weeks(it) if str(k).isdigit() and int(k) != int(wk)]
    tyg = [(r["wk"], x, r) for r in (sess or {}).get("powtorki") or [] for x in r["items"]
           if x.get("exercise") == it.get("exercise")] + tyg
    out = []
    for w_, x_, sess in sorted(tyg, key=lambda t: t[0]):
        ws = item_weeks(x_)
        ok = [x for x in ((ws.get(str(w_)) or {}).get("sets_done") or [])
              if isinstance(x, dict) and stan_serii(x) == SERIA_OK]
        if not any(str(x.get("kg") or "").strip() or str(x.get("kg_l") or "").strip()
                   or str(x.get("reps") or "").strip() for x in ok):
            continue
        d_ = _trk_data(sess, w_)
        nw = str((ws.get(str(w_)) or {}).get("wpisana_nazwa") or "").strip()
        out.append(f"Week {nr_tygodnia(plan, w_)}" + (f" · {d_}" if d_ else "") + (f" · {nw}" if nw else "") + ": "
                   + " · ".join(_trk_seria_txt(x, _trk_jednostka(it)) for x in ok))
    return out


def _trk_dawka_pelna(p: dict) -> str:
    """„1 × 5 @ RPE 8 + 2 × 7 @ RPE 8” — cała dawka jednym ciągiem; RPE zawsze
    z małpką (Filip 2026-09-30), inna intencja po kropce („3 × 5 · easy”)."""
    s_n, reps = str(p.get("sets_n") or "").strip(), str(p.get("reps") or "").strip()
    intent = str(p.get("intent") or "").strip()
    base = f"{s_n} x {reps}" if s_n and reps else (reps or s_n)
    if intent and re.search(r"\brpe\b", intent, re.I):
        txt = f"{base} @ {intent}" if base else intent
    else:
        txt = f"{base} · {intent}" if base and intent else (base or intent)
    txt = re.sub(r"(?<=\d)\s*[x×](?:\s*(?=\d)|\s+(?=\S))", " × ", txt)
    txt = re.sub(r"(?:@\s*)*\brpe\s*", "@ RPE ", txt, flags=re.I)
    return re.sub(r"\s+", " ", txt).strip()


def _trk_rpe_plan(it: dict, wk: int, n: int) -> list:
    """RPE z rozpiski na każdą serię — podpowiedź w polu RPE (Filip 2026-09-30:
    „1 × 5 RPE 8” → 8; top set „1 x 5 @ rpe 9 + 2 x 7 @ rpe 8” → 9, 8, 8)."""
    p = week_params(it, wk)
    s_n, reps = str(p.get("sets_n") or "").strip(), str(p.get("reps") or "").strip()
    intent = str(p.get("intent") or "").strip()
    pelna = " ".join(x for x in (f"{s_n} x {reps}" if s_n else reps,
                                 f"@ {intent}" if intent else "") if x)
    if not re.search(r"\brpe\b", pelna, re.I):
        return []
    out = []
    for czlon in _TRK_PLUS_SERII.split(pelna):
        mn = re.search(r"(\d+)\s*(?:[x×]|seri)", czlon, re.I)
        mr = re.search(r"\brpe\s*(\d+(?:[.,]\d+)?(?:\s*[-/]\s*\d+(?:[.,]\d+)?)?)", czlon, re.I)
        out += [mr.group(1).replace(" ", "").replace(".", ",") if mr else ""] * (int(mn.group(1)) if mn else 1)
    if len(out) == 1 and n > 1:
        out *= n
    return out[:n] + [""] * max(0, n - len(out))


# Filip 2026-12-25: zawodnik MUSI wpisać ciężar tylko w głównych ćwiczeniach — Main, numery 1–2:
# przysiady, martwe ciągi, push i pull. W ISO, skokach, akcesoriach i od numeru 3 pole jest, ale
# wystarczy „zrobione”. O ćwiczeniu mówi kategoria z Bazy, a spoza Bazy — nazwa.
_TRK_GLOWNE_KAT = ("Squat ", "Hinge ", "Horizontal ", "Vertical ")
_TRK_GLOWNA_NAZWA = re.compile(
    r"squat|przysiad|lunge|wykrok|step up|rfess|dead ?lift|\bdl\b|rdl|martwy|good morning|dzień dobry|clean|snatch|swing"
    r"|press|wyciskan|ława|\bdips?\b|pull[ -]?up|chin|podciąg|pull ?down|\bpull\b(?! *apart)|ściąg|\brow|wiosł", re.I)
_TRK_NAZWA_BEZ_KG = re.compile(
    r"\biso(?:metric)?\b|jump|skok|cmj|landing|throw|rzut|slam|\bgum|push[ -]?up|pompk|inverted row|\btrx|pallof|\bneck", re.I)
# plank robi się ciężarem ciała: bez pola kg (Filip 2026-12-26: „tylko w side bend nie chcę ciężaru”)
_TRK_BEZ_POLA_KG = re.compile(r"^(?!.*(?:weight|\bdb\b|dumbbell|\bkb\b|kettlebell|talerz|obciąż|\brow\b)).*plank", re.I)
_TRK_SERIA_BEZ_KG = re.compile(
    r"\biso\b|\bgum|\bbw\b|[x×]\s*\d+(?:\s*[-–/]\s*\d+)?\s*(?:sec|sek|s|min)\b", re.I)


def _trk_glowne(nazwa: str, kat: dict) -> bool:
    k = kat.get(nazwa.lower())
    glowne = k.startswith(_TRK_GLOWNE_KAT) if k else bool(_TRK_GLOWNA_NAZWA.search(nazwa))
    return not _TRK_NAZWA_BEZ_KG.search(nazwa) and bool(glowne or re.search(r"hip th?rust", nazwa, re.I))


def _trk_kg_trzeba(it: dict, sec: str, slot: str, wk: int, n: int, kat: dict) -> list:
    """Na każdą serię: czy bez ciężaru nie da się jej odhaczyć. [] = nigdzie."""
    if sec in _TRK_ZWINIETE or not re.match(r"[12](?!\d)", slot) \
            or not _trk_glowne(str(it.get("exercise") or "").strip(), kat):
        return []
    p, out = week_params(it, wk), []
    s_n = str(p.get("sets_n") or "").strip()
    for czlon in _TRK_PLUS_SERII.split(f"{s_n + ' x ' if s_n else ''}{p.get('reps') or ''} {p.get('intent') or ''}"):
        mn = re.search(r"(\d+)\s*(?:[x×]|seri)", czlon, re.I)
        out += [not _TRK_SERIA_BEZ_KG.search(czlon)] * (int(mn.group(1)) if mn else 1)
    return (out + out[-1:] * n)[:n]


def _trk_przerwa(rest) -> int:
    """Przerwa po serii w sekundach z kolumny Rest: „30 sec”, „2 min”,
    „1:30”, „1,5 min”, „90 s”, „2-3 min” (dolna granica). 0 = bez timera.
    Filip 2026-09-30: 1a→1b 30 s, po 1b 2 min — timer w trybie treningu."""
    t = str(rest or "").strip().lower().replace(",", ".")
    m = re.match(r"(\d+):(\d{2})\b", t)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.match(r"(\d+(?:\.\d+)?)\s*(?:-\s*\d+(?:\.\d+)?)?\s*(min|m\b|'|sec|s\b|sek|\")?", t)
    if not m or not m.group(1):
        return 0
    v = float(m.group(1))
    jedn = m.group(2) or ("min" if v <= 5 else "s")
    return int(round(v * 60)) if jedn in ("min", "m", "'") else int(round(v))


_TRK_DNI = ("pn", "wt", "śr", "czw", "pt", "sb", "nd")
_TRK_MIES = ("sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru")


def _trk_temu(d) -> str:
    """„dziś”, „wczoraj”, „6 dni temu”, „5 tyg. temu”, „3 mies. temu”."""
    from datetime import date
    n = (date.today() - d).days
    if n < -1:
        return ""
    return ("dziś" if n <= 0 else "wczoraj" if n == 1 else f"{n} dni temu" if n < 14
            else f"{n // 7} tyg. temu" if n < 60 else f"{n // 30} mies. temu")


def _trk_serie_grupy(ok: list, jedn: str = "kg") -> list:
    """Zrobione serie, kolejne jednakowe razem — „serie × powtórzenia”, kg,
    RPE osobno (okienko rysuje je jak kafelki): [{"sr": „1 × 5”, "kg": „52,5”,
    "rpe": „8”}, {"sr": „2 × 7”, "kg": „50 kg”, "rpe": „8”}]."""
    from .training import przecinek_dziesietny
    grupy = []
    for y in ok:
        klucz = (_trk_kg_txt(y), str(y.get("reps") or "").strip(),
                 przecinek_dziesietny(y.get("rpe")))
        if grupy and grupy[-1][0] == klucz:
            grupy[-1][1] += 1
        else:
            grupy.append([klucz, 1])
    out = []
    for (kg, reps, rpe), n in grupy:
        if reps:
            t = f"{n} × {reps}"
        else:
            t = f"{n} " + ("seria" if n == 1 else "serie" if 2 <= n % 10 <= 4
                           and not 12 <= n % 100 <= 14 else "serii")
        if re.fullmatch(r"\d+(?:,\d+)?", kg) or kg.startswith(("P ", "L ")):
            kg += f" {jedn}"
        out.append({"sr": t, "kg": kg, "rpe": rpe})
    return out


def _trk_max_kg(ok: list) -> float:
    """Najcięższa seria treningu, punkt na wykresie historii; 0 = bez kilogramów (BW)."""
    w = [str(y.get(pole) or "").strip().replace(",", ".") for y in ok for pole in ("kg", "kg_l")]
    return max((float(x) for x in w if re.fullmatch(r"\d+(?:\.\d+)?", x)), default=0)


def _trk_ostatnie(plan: dict, it: dict, wk: int, sess: dict | None, plany=(), ile: int = 4) -> list:
    """Filip 2026-09-30: przy każdym ćwiczeniu, które już było robione,
    „Ostatnie treningi” — `ile` ostatnich razy z datą: serie × powtórzenia,
    ciężar, RPE. Ten plan (inne tygodnie) i wcześniejsze plany tej osoby,
    po nazwie ćwiczenia; najnowsze pierwsze.
    [{"data": „24.09”, "dd": „24”, "mies": „wrz”, "dzien": „czw”,
      "temu": „6 dni temu”, "skad": „Blok 2 · W4”,
      "opis": „Blok 2 · Trening A · Week 4”,   # dla zawodnika (Filip 2026-11-11)
      "serie": [{"sr": „1 × 5”, "kg": „52,5 kg”, "rpe": „8”}, …], "max": 52.5}]"""
    from datetime import date, timedelta
    from .training import SERIA_OK, dopisek_powtorki, ktory_raz, nr_tygodnia, podejscia, stan_serii
    nazwa = (it.get("exercise") or "").strip().lower()
    if not nazwa:
        return []
    kand = {}

    def _dodaj(p_, s_, x, pref, trening):
        for k, tyg in item_weeks(x).items():
            if not str(k).isdigit() or (p_ is plan and s_ is sess and int(k) == int(wk)):
                continue
            ok = [y for y in ((tyg or {}).get("sets_done") or [])
                  if isinstance(y, dict) and stan_serii(y) == SERIA_OK]
            if not any(str(y.get("kg") or "").strip() or str(y.get("kg_l") or "").strip()
                       or str(y.get("reps") or "").strip() for y in ok):
                continue
            nr = nr_tygodnia(p_, k)
            iso = ((s_.get("done_weeks") or {}).get(str(k)) or
                   (s_.get("started_weeks") or {}).get(str(k)) or "")
            try:
                start = date.fromisoformat(p_.get("start_date") or "")
                przyb = str(start + timedelta(days=7 * (int(k) - 1)))
            except ValueError:
                przyb = ""
            # data tylko z Zakończ / rozpoczęcia — z kalendarza planu jest do
            # kolejności, na kafelku byłaby zmyślona (przegląd 2026-09-30)
            try:
                d_ = date.fromisoformat(str(iso)[:10])
                data_ = {"data": f"{d_:%d.%m}" + (f".{d_:%Y}" if d_.year != date.today().year else ""),
                         "dd": str(d_.day), "dzien": _TRK_DNI[d_.weekday()], "temu": _trk_temu(d_),
                         "mies": _TRK_MIES[d_.month - 1] + (f" {d_:%y}" if d_.year != date.today().year else "")}
            except ValueError:
                data_ = {"data": "", "dd": str(nr), "dzien": "Week", "temu": "bez daty", "mies": ""}
            # to samo ćwiczenie dwa razy w treningu (np. top set i back-off
            # osobnymi wierszami) — jeden dzień, jeden wpis
            klucz = (p_.get("id"), s_.get("id"), str(k), s_.get("nr"))      # nr: który raz (powtórzony tydzień)
            if klucz in kand:
                kand[klucz][3].extend(_trk_serie_grupy(ok, _trk_jednostka(it)))
                kand[klucz][1]["max"] = max(kand[klucz][1]["max"], _trk_max_kg(ok))
            else:
                nw = str((tyg or {}).get("wpisana_nazwa") or "").strip()
                # okienko zawodnika: przy dacie który trening i tydzień (Filip
                # 2026-11-11: „po kliknięciu widać z datami serie i trening”)
                opis = f"{pref}{trening} · Week {nr}{dopisek_powtorki(s_.get('nr') or ktory_raz(p_, int(k)))}" + (f" · {nw}" if nw else "")
                kand[klucz] = (iso or przyb, dict(data_, opis=opis, max=_trk_max_kg(ok)), f"{pref}W{nr}" + (f" · {nw}" if nw else ""),
                               _trk_serie_grupy(ok, _trk_jednostka(it)))

    for p_ in [plan] + [q for q in plany if q.get("id") != plan.get("id")]:
        pref = "" if p_ is plan else f"{p_.get('name', '')} · "
        for si_, s_ in ((i, y) for i, x in enumerate(ensure_sessions(p_)) for y in podejscia(x)):
            trening = _tr_nazwa_dnia(s_, si_)      # jak na stronie zawodnika
            for x in (s_.get("items") or []):
                if (x.get("exercise") or "").strip().lower() == nazwa:
                    _dodaj(p_, s_, x, pref, trening)
    wpisy = sorted(kand.values(), key=lambda t: t[0], reverse=True)
    return [dict(d_, skad=k_, serie=s_) for _, d_, k_, s_ in wpisy[:ile]]


def _trk_film(url) -> str:
    """Tylko http(s) — adres z Bazy trafia do href (audyt XSS-2)."""
    u = str(url or "").strip()
    return u if u.lower().startswith(("https://", "http://")) else ""


def _trk_dane(plan: dict, sess: dict, wk: int, plany=(), zawodnik: bool = False) -> dict:
    """Wszystko, czego komponent trybu trenera potrzebuje do narysowania
    treningu. Bez adresów URL — w trybie trenera nie ma filmów.
    Karta: i = indeks pozycji w sesji (adres zapisu), slot = treść kółka.
    Stary Load wpisany tekstem (bez serii) idzie do szczegółów — trener musi
    widzieć, co już jest zapisane w tym tygodniu.
    zawodnik=True (link zawodnika): do tego film z Bazy, bez listy nazw
    (zawodnik nie zmienia rozpiski)."""
    from .training import ktory_raz, load_tekstowy, przecinek_dziesietny, stan_serii
    items = sess.get("items") or []
    obecne: list = []
    for it in items:
        if (it.get("section") or "Main") not in obecne:
            obecne.append(it.get("section") or "Main")
    kolejnosc = sorted(obecne, key=lambda s_: (
        _TRK_KOLEJNOSC.index(s_) if s_ in _TRK_KOLEJNOSC else len(_TRK_KOLEJNOSC),
        obecne.index(s_)))
    sekcje, karty = [], []
    _exl = __import__("vald.exlib", fromlist=["url_map"])
    yt = _exl.url_map() if zawodnik else {}
    kat = _exl.kat_map() if zawodnik else {}
    from .dyktando import uwagi_ze_zdaniem
    from .training import poza_tygodniem, test_cm
    for sec in kolejnosc:
        acc, tint = _pv_sekcja_kolory(sec)
        # kreska w komórce tygodnia = ćwiczenia w tym tygodniu nie ma
        w_sekcji = [(i, it) for i, it in enumerate(items)
                    if (it.get("section") or "Main") == sec and not poza_tygodniem(it, wk)]
        if not w_sekcji:
            continue
        sekcje.append({"key": sec, "tytul": _PV_SEKCJE.get(sec, (0, 0, sec))[2],
                       "acc": acc, "tint": tint, "zwinieta": sec in _TRK_ZWINIETE})
        etykiety = _pv_etykiety(w_sekcji, sec)
        for idx, (i, it) in enumerate(w_sekcji):
            p = week_params(it, wk)
            dawka, intent = _pv_dawka(it, wk)
            load_txt = load_tekstowy(p)
            # uwagi trenera osobno: w liście ikonka, treść po stuknięciu
            # (Filip 2026-09-30)
            det = " · ".join(x for x in (
                f"Load {load_txt}" if load_txt else "",
                f"Rest {p['rest']}" if p.get("rest") else "",
                f"Tempo {it['tempo']}" if it.get("tempo") else "") if x)
            n_plan, reps_plan, reps_hint = _trk_serie_plan(it, wk)
            # „6/str rpe 7” (dawne dyktanda) i „6 na nogę”: pole powtórzeń na telefonie ma dostać „6/str”, inaczej jest puste
            reps_hint = re.sub(r"^([^@]*?)\s*rpe\s*[\d.,]+(?:\s*-\s*[\d.,]+)?$", r"\1", reps_hint.strip(), flags=re.I)
            reps_hint = re.sub(r"(?<=\d)\s+na\s+(?:stronę|strone|str|nogę|noge)\.?$", "/str", reps_hint, flags=re.I)
            strony = bool(it.get("strony")) or test_cm(it, wk) == "SLBJ"        # skok na jednej nodze: lewa i prawa osobno
            ostatnio, kg_hint = _trk_ostatnio(plan, it, wk, plany, sess)
            kg_hint_l = _trk_ostatnio(plan, it, wk, plany, sess, pole="kg_l")[1] if strony else ""
            # główne ćwiczenie ma na telefonie całą historię na wierzchu (Filip 2026-12-26)
            glowne = zawodnik and sec not in _TRK_ZWINIETE and _trk_glowne(str(it.get("exercise") or "").strip(), kat)
            serie = []
            for s in (p.get("sets_done") or []):
                s = s if isinstance(s, dict) else {}
                serie.append({"kg": przecinek_dziesietny(s.get("kg")),
                              "reps": str(s.get("reps") or "").strip(),
                              "rpe": przecinek_dziesietny(s.get("rpe")),
                              "stan": stan_serii(s)})
                if str(s.get("kg_l") or "").strip():      # lewa strona (strony)
                    serie[-1]["kg_l"] = przecinek_dziesietny(s.get("kg_l"))
            karty.append({
                "i": i, "exercise": it.get("exercise", ""), "section": sec,
                "slot": etykiety[idx], "dawka": dawka,
                "intent": intent, "det": det, "n_plan": n_plan,
                "reps_plan": reps_plan, "reps_hint": reps_hint, "reps_hinty": _trk_reps_hinty(it, wk, n_plan),
                "ostatnio": ostatnio, "kg_hint": kg_hint, "serie": serie,
                # Filip 2026-10-14: ciężar osobno prawa (kg) / lewa (kg_l)
                "strony": strony, "kg_hint_l": kg_hint_l,
                # „Core” — zawodnik / trener wpisuje, co zrobił
                "nazwa_wpis": bool(it.get("nazwa_do_wpisania")),
                "nazwa": str(p.get("wpisana_nazwa") or "").strip(),
                "notatka": str(p.get("session_note") or "").strip(),
                "historia": _trk_historia(it, wk, sess, plan),
                "ostatnie": _trk_ostatnie(plan, it, wk, sess, plany, 12 if glowne else 4) if zawodnik else [],
                "glowne": glowne,
                "slot_plan": str(it.get("slot") or ""),
                "uwagi": uwagi_ze_zdaniem(it),        # „(easy)”, „(medium)”, „(high)” z wyjaśnieniem
                "dawka_pelna": _trk_dawka_pelna(p),
                "rpe_plan": _trk_rpe_plan(it, wk, n_plan),
                "kg_trzeba": [] if not zawodnik else [True] * n_plan if test_cm(it, wk) else _trk_kg_trzeba(it, sec, etykiety[idx], wk, n_plan, kat),
                "cm": bool(test_cm(it, wk)),
                "bez_kg": zawodnik and bool(_TRK_BEZ_POLA_KG.match(str(it.get("exercise") or ""))),
                # timer dopiero od Main Strength (Filip 2026-09-30)
                "przerwa": 0 if sec in _TRK_ZWINIETE else _trk_przerwa(p.get("rest")),
                "film": _trk_film(_exl.film(yt, it.get("exercise"))),
                "filmy": [{"nazwa": n[:1].upper() + n[1:], "film": _trk_film(u)} for n, u in _exl.filmy_czesci(yt, it.get("exercise"))],
                "jedn": _trk_jednostka(it),
                # dawne nazwy: telefon poznaje po nich swoje niewysłane wpisy (2026-12-24)
                "bylo": list(it.get("bylo") or []),
            })
    iso = (sess.get("done_weeks") or {}).get(str(wk), "")
    try:
        data = f"{pd.Timestamp(iso):%d.%m}" if iso else ""
    except Exception:
        data = str(iso)
    _ss = ensure_sessions(plan)
    return {"ctx": {"plan_id": plan.get("id", ""), "sess_id": sess.get("id", ""),
                    # powtarzany tydzień to dla telefonu osobny trening: stare wpisy nie wchodzą w nowe
                    "wk": int(wk), "raz": ktory_raz(plan, wk)},
            "sekcje": sekcje, "karty": karty, "nazwy": [] if zawodnik else _trk_nazwy(),
            "status": {"stan": _pv_status(sess, wk), "data": data,
                       "tytul": _tr_nazwa_dnia(sess, next((i for i, x in enumerate(_ss) if x is sess), 0)),
                       # ocena ciężkości, czas w minutach i uwaga zawodnika z „Zakończ trening”
                       "ocena": (sess.get("ocena_weeks") or {}).get(str(wk)) or 0,
                       "czas": (sess.get("czas_weeks") or {}).get(str(wk)) or 0,
                       "uwaga": str((sess.get("uwaga_weeks") or {}).get(str(wk)) or "")}}


def _trk_nazwy() -> list:
    """Nazwy z Bazy ćwiczeń do podpowiedzi przy zamianie/dodaniu. Baza
    niedostępna → pusta lista, trener wpisuje ręcznie."""
    try:
        from . import exlib
        return sorted({str(e.get("name") or "").strip() for e in exlib.exercises()
                       if str(e.get("name") or "").strip()}, key=str.lower)
    except Exception:
        return []


def _trk_tekst(v, n: int) -> str:
    return str(v if v is not None else "").strip()[:n]


def _trk_op_cwiczenie(plan: dict, sess: dict, wk: int, op: dict, osobno: bool = False) -> str:
    """Pełny stan jednego ćwiczenia. Zwraca "" albo powód odrzucenia."""
    from .training import SERIA_OK, oznacz_start, zapisz_cwiczenie
    serie = op.get("serie")
    if not isinstance(serie, list):
        return "Nieprawidłowa lista serii"
    if len(serie) > _TRK_MAX_SERII:
        return f"Za dużo serii (najwyżej {_TRK_MAX_SERII})"
    czyste = []
    for s in serie:
        if not isinstance(s, dict) or (s.get("stan") or "") not in _TRK_STANY:
            return "Nieprawidłowa seria"
        czyste.append({"kg": _trk_tekst(s.get("kg"), 12),
                       "kg_l": _trk_tekst(s.get("kg_l"), 12),
                       "reps": _trk_tekst(s.get("reps"), 12),
                       "rpe": _trk_tekst(s.get("rpe"), 5),
                       "stan": s.get("stan") or "",
                       # pola wstawione samym ✓ (podpowiedź) — scal_serie
                       "auto": [f for f in (s.get("auto") or []) if f in ("kg", "kg_l", "reps", "rpe")]
                       if isinstance(s.get("auto"), list) else []})
    notatka = op.get("notatka")
    notatka = None if notatka is None else _trk_tekst(notatka, 500)
    nazwa = op.get("nazwa")              # None = bez zmian (jak notatka)
    nazwa = None if nazwa is None else _trk_tekst(nazwa, 80)
    # telefon wysyła też nazwę, od której zaczął: ta sama = nic nie zmieniał,
    # nie nadpisuję poprawki drugiej strony (przegląd 2026-10-14)
    if nazwa is not None and isinstance(op.get("nazwa_baza"), str) \
            and nazwa == _trk_tekst(op.get("nazwa_baza"), 80):
        nazwa = None
    try:
        i = int(op.get("i"))
    except (TypeError, ValueError):
        i = -1                                  # zostaje szukanie po nazwie
    baza, usuniete = op.get("baza"), False
    if isinstance(baza, list):
        # telefon podaje, od czego zaczął: scalam pole po polu z tym, co jest
        # w planie teraz — trener i zawodnik w tym samym ćwiczeniu nie kasują
        # sobie serii, spóźniony wpis (brak zasięgu) nie cofa cudzych zmian
        from .training import scal_serie
        i = -1 if osobno else _trk_miejsce(sess, wk, op, i)
        usuniete = i < 0
    if usuniete:
        if len(sess.get("removed_items") or []) >= 60:
            return "Plan zmienił się — wpisz ponownie"
        _trk_do_usunietych(sess, wk, op, czyste, notatka)
    elif isinstance(baza, list):
        tyg = week_params(sess["items"][i], wk)
        czyste = scal_serie(baza[:_TRK_MAX_SERII], czyste, tyg.get("sets_done") or [])
        # notatka: druga strona dopisała swoją w międzyczasie — obie zostają
        # (zawodnik bez zasięgu kasował notatkę trenera, R1-05)
        obecna = str(tyg.get("session_note") or "").strip()
        # wcześniejsza wersja notatki z tego samego telefonu (doszła, potwierdzenie nie):
        # poprawka ją zastępuje, a nie dokleja się do niej (symulacja 2026-12-29)
        moje = op.get("notatka_moje")
        for m in [_trk_tekst(x, 500) for x in (moje if isinstance(moje, list) else [])[-9:]]:
            if m and (obecna == m or obecna.endswith(" · " + m)):
                obecna = obecna[:-len(m)].rstrip(" ·")
                break
        nb = op.get("notatka_baza")
        if notatka is not None and isinstance(nb, str) and obecna \
                and obecna != nb.strip() and notatka.strip() != nb.strip():
            if notatka.strip() and obecna.endswith(" · " + notatka.strip()):
                # ponowienie po zgubionym potwierdzeniu (nowa sesja nie zna
                # id) — notatka już dopisana, druga kopia to śmieć (OFF-A4)
                notatka = obecna
            elif obecna not in notatka:
                notatka = _trk_tekst(f"{obecna} · {notatka}" if notatka.strip() else obecna, 500)
        op = dict(op, exercise=sess["items"][i].get("exercise", ""))
    if not usuniete and not zapisz_cwiczenie(plan, sess["id"], i, wk, czyste, notatka=notatka,
                                             exercise=str(op.get("exercise") or ""), wpisana=nazwa):
        return "Plan zmienił się — wpisz ponownie"
    if any(s["stan"] == SERIA_OK for s in czyste) \
            and str(wk) not in (sess.get("started_weeks") or {}) \
            and str(wk) not in (sess.get("done_weeks") or {}):
        oznacz_start(plan, sess["id"], wk, str(op.get("d") or ""))   # trener na desktopie: „w toku"
    return ""


def _trk_do_usunietych(sess: dict, wk: int, op: dict, serie: list, notatka: str | None) -> None:
    """Trener usunął ćwiczenie, zanim doszły wpisy z telefonu: zostają przy usuniętym, tak jak przy usunięciu po
    wysłaniu, i widać je w tym treningu (symulacja 2026-12-29: serie i notatka przepadały)."""
    from .training import _EXEC_FIELDS, _dopisz_do_usunietych, rozpiska_z_tekstu, zapisz_cwiczenie
    nazwa, dawki, nr = _trk_tekst(op.get("exercise"), 80), op.get("dawki"), op.get("nr")
    dawka = str(dawki[nr] or "") if isinstance(dawki, list) and isinstance(nr, int) and 0 <= nr < len(dawki) else ""
    it = {"exercise": nazwa, "slot": "", "section": "Main", "nr_tel": nr if isinstance(nr, int) else None,
          "weeks": {str(wk): rozpiska_z_tekstu(dawka[:80])}}
    zapisz_cwiczenie({"sessions": [{"id": "u", "items": [it]}]}, "u", 0, wk, serie, notatka=notatka or None)
    wpisy = {k: v for k, v in item_weeks(it)[str(wk)].items() if k in _EXEC_FIELDS and v}
    if wpisy:
        _dopisz_do_usunietych(sess, it, {str(wk): wpisy})


def _trk_miejsce(sess: dict, wk: int, op: dict, i: int) -> int:
    """Do którego ćwiczenia należy wpis z telefonu; -1 = do żadnego (2026-12-24:
    po usunięciu i dopisaniu ćwiczenia ciężary lądowały pod innym). Każde
    ćwiczenie, które telefon znał (`nazwy`, `dawki`; `nr` = które to; na końcu
    te, których nie ma już na liście), bierze najwyżej jedną pozycję: o tej samej
    nazwie i dawce, potem o tej samej nazwie (po kolei), na końcu jedyną, której
    trener zmienił nazwę (`bylo`).
    Telefon liczy tak samo: kartaWpisu w views/trener_panel/index.html."""
    from .training import poza_tygodniem

    def _n(x) -> str:
        return str(x or "").strip().lower()

    items = sess.get("items") or []
    if not _n(op.get("exercise")):
        return i if 0 <= i < len(items) else -1
    widac = [j for j, it in enumerate(items) if not poza_tygodniem(it, wk)]
    nazwy, dawki, nr = op.get("nazwy"), op.get("dawki"), op.get("nr")
    if isinstance(nazwy, list) and isinstance(dawki, list) and isinstance(nr, int) \
            and 0 <= nr < len(nazwy) == len(dawki):
        znane = [(_n(x), d) for x, d in zip(nazwy, dawki)]
    else:                       # wpis zapisany w telefonie przed tą zmianą: najbliższe o tej nazwie
        znane = [(_n(x), None) for x in [op.get("exercise")] + (nazwy if isinstance(nazwy, list) else [])]
        nr = 0
        widac.sort(key=lambda j: abs(j - i))
    # kreska w tym tygodniu: na telefonie ćwiczenia nie ma, ale wpis sprzed kreski zostaje
    kreska, moje = [j for j in range(len(items)) if j not in widac], {}
    for co in ("dawka", "nazwa", "bylo", "kreska"):
        wolne = kreska if co == "kreska" else widac
        for x, (n, d) in enumerate(znane):
            if x in moje:
                continue
            if co == "bylo":
                te = [j for j in wolne if n in map(_n, items[j].get("bylo") or [])]
            else:
                te = [j for j in wolne if _n(items[j].get("exercise")) == n
                      and (co != "dawka" or _trk_dawka_pelna(week_params(items[j], wk)) == d)]
            if len(te) == 1 or te and co in ("dawka", "nazwa"):
                moje[x] = te[0]
                wolne.remove(te[0])
    return moje.get(nr, -1)


def _trk_op_koniec(plan: dict, sess: dict, wk: int, op: dict) -> str:
    from .training import oznacz_koniec, ustaw_ocene
    oznacz_koniec(plan, sess["id"], wk, str(op.get("d") or ""))
    # ocena sesji 1–10, uwaga i czas z ekranu „Zakończ trening” (link zawodnika)
    ustaw_ocene(plan, sess["id"], wk, op.get("ocena"), op.get("uwaga"), op.get("czas"))
    return ""


def _trk_op_powtorz(plan: dict, sess: dict, wk: int, op: dict) -> str:
    """„Powtórz Week N” / „Cofnij” z linku zawodnika — cały tydzień, wszystkie treningi."""
    from .training import cofnij_powtorke, powtorz_tydzien
    if op.get("cofnij"):
        return cofnij_powtorke(plan, wk)
    powtorz_tydzien(plan, wk, str(op["id"]), str(op.get("powod") or "").strip()[:200], str(op.get("dzien") or ""))
    return ""


def _trk_op_usun(plan: dict, sess: dict, wk: int, op: dict) -> str:
    from .training import usun_cwiczenie
    if not str(op.get("exercise") or "").strip():
        return "Brak nazwy ćwiczenia"
    try:
        i = int(op.get("i"))
    except (TypeError, ValueError):
        i = -1
    if not usun_cwiczenie(plan, sess["id"], i, str(op.get("exercise") or "")):
        return "Tego ćwiczenia już nie ma w planie"
    return ""


def _trk_op_dodaj(plan: dict, sess: dict, wk: int, op: dict) -> str:
    from .training import dodaj_cwiczenie
    nazwa = _trk_tekst(op.get("nowe"), 80)
    if not nazwa:
        return "Wpisz nazwę ćwiczenia"
    if not dodaj_cwiczenie(plan, sess["id"], _trk_tekst(op.get("section"), 40),
                           nazwa, _trk_tekst(op.get("dawka"), 40), wk):
        return "Nie udało się dodać"
    return ""


def _trk_op_zamien(plan: dict, sess: dict, wk: int, op: dict) -> str:
    from .training import zamien_cwiczenie
    if not str(op.get("exercise") or "").strip():
        return "Brak nazwy ćwiczenia"
    nazwa = _trk_tekst(op.get("nowe"), 80)
    if not nazwa:
        return "Wpisz nazwę ćwiczenia"
    try:
        i = int(op.get("i"))
    except (TypeError, ValueError):
        i = -1
    if not zamien_cwiczenie(plan, sess["id"], i, str(op.get("exercise") or ""),
                            nazwa, _trk_tekst(op.get("dawka"), 40), wk):
        return "Tego ćwiczenia już nie ma w planie"
    return ""


def _trk_raz(op: dict) -> int:
    """Z którego podejścia do tygodnia jest wpis: 1 = pierwsze, 2 = po „Powtórz Week”…"""
    try:
        return max(int(op.get("raz") or 1), 1)
    except (TypeError, ValueError):
        return 1


# typ operacji z komponentu → obsługa (test kontraktu pilnuje zgodności z JS)
_TRK_EDYCJE = ("usun", "dodaj", "zamien")
_TRK_OPS_TEL = 50           # ile id zmian rozpiski pamięta trening
_TRK_OPY = {"cwiczenie": _trk_op_cwiczenie, "koniec": _trk_op_koniec, "powtorz": _trk_op_powtorz,
            "usun": _trk_op_usun, "dodaj": _trk_op_dodaj, "zamien": _trk_op_zamien}


def _trk_zastosuj(ops, zastosowane: list, dozwolone: dict | None = None) -> dict:
    """Operacje z komponentu → plany; czysta logika, bez Streamlita.

    Komponent wysyła WSZYSTKIE niepotwierdzone operacje (kolejka na
    telefonie), więc ta sama może przyjść kilka razy — id z `zastosowane`
    tylko potwierdzam. Plany czytam raz, na świeżo; jeden upsert_plan na
    plan. Błąd magazynu (odczyt albo zapis): nic nowego nie jest
    potwierdzone ani odrzucone, wpisy zostają w kolejce telefonu i przyjdą
    ponownie (każda operacja to pełny stan).
    dozwolone: {"plan_id": zbiór id, "typy"} — link zawodnika: tylko jego plany i tylko
    serie/koniec (plan_id z operacji przychodzi z telefonu, audyt SEC-4).
    Zwraca {"ack": [id], "odrzucone": [{"id","powod"}], "blad": str}."""
    from .training import _ZAPIS
    with _ZAPIS:
        # odczyt planów i zapis pod jedną blokadą: dwa wątki (trener i
        # zawodnik) czytały ten sam stan i drugi zapis kasował pierwszy (R3-02)
        return _trk_zastosuj_bez_blokady(ops, zastosowane, dozwolone)


def _trk_zastosuj_bez_blokady(ops, zastosowane: list, dozwolone: dict | None, zepsute: frozenset = frozenset()) -> dict:
    from .training import _kosz_load, _kosz_save, _ma_wpisy, dawne_podejscie, ktory_raz, powtorz_tydzien
    ack: list = []
    odrzucone: list = []
    blad = ""
    plany = None
    z_kosza: set = set()
    bylo: dict = {}                          # plan sprzed operacji: ponowienie, które nic nie wnosi, nie zapisuje planów drugi raz
    zmienione: dict = {}
    for op in (ops if isinstance(ops, list) else []):
        if not isinstance(op, dict) or not op.get("id"):
            continue
        oid = str(op["id"])
        if oid in zastosowane:
            ack.append(oid)
            continue
        if dozwolone is not None and (op.get("typ") not in dozwolone["typy"]
                                      or op.get("plan_id") not in dozwolone["plan_id"]):
            odrzucone.append({"id": oid, "powod": "Niedozwolone"})
            continue
        if plany is None and not blad:
            from . import store
            try:
                if store.enabled():
                    store.invalidate("training_plans")
                plany = {p.get("id"): p for p in get_all_plans()}
            except (RuntimeError, OSError) as e:
                blad = str(e) or "Nie udało się wczytać planów"
        if blad:
            continue        # odczyt padł: bez ack i bez odrzucenia — telefon ponowi
        obsluga = _TRK_OPY.get(op.get("typ"))
        wynik = op.get("typ") in ("cwiczenie", "koniec")
        # wyniki obok zepsutego ćwiczenia, tak jak przy usuniętym
        jak = {"osobno": True} if oid in zepsute and op.get("typ") == "cwiczenie" else {}
        plan = plany.get(op.get("plan_id"))
        if plan is not None and plan["id"] not in bylo:
            bylo[plan["id"]] = json.dumps(plan, sort_keys=True, default=str)
        if plan is None and wynik:
            # plan skasowany, gdy podopieczny z niego trenował: wyniki go przywracają
            plan = next((p for p in _kosz_load() if p.get("id") == op.get("plan_id") and p.get("sessions")), None)
            if plan is not None:
                plan = plany[plan["id"]] = {k: v for k, v in plan.items() if k != "_usuniety"}
                z_kosza.add(plan["id"])
        sess = next((s for s in ensure_sessions(plan)
                     if s.get("id") == op.get("sess_id")), None) if plan else None
        if sess is None and plan is not None and wynik:
            sess = next((s for s in plan.get("usuniete_dni") or [] if s.get("id") == op.get("sess_id")), None)
            if sess is not None:             # tak samo dzień usunięty w trakcie treningu
                plan["sessions"].append(sess)
        try:
            wk = int(op.get("wk"))
        except (TypeError, ValueError):
            wk = 0
        if plan is not None and wynik and int(plan.get("weeks") or 0) < wk <= 52:
            plan["weeks"] = wk               # plan skrócony w trakcie: zrobiony tydzień zostaje w planie
        if (op.get("typ") in _TRK_EDYCJE and sess is not None
                and oid in (sess.get("ops_tel") or [])):
            # zmiana rozpiski już jest w planie (ack zgubiony, telefon ponowił
            # z innej sesji) — drugi raz dodałaby/usunęła inne ćwiczenie
            ack.append(oid)
            zastosowane.append(oid)
            continue
        try:
            if f"osobno {oid}" in zepsute:
                powod = "Nie udało się zapisać"
            elif obsluga is None:
                powod = "Nieznana operacja"
            elif plan is None:
                powod = "Plan nie istnieje"
            elif sess is None:
                powod = "Trening nie istnieje"
            elif not 1 <= wk <= int(plan.get("weeks") or 0):
                powod = "Zły tydzień"
            elif wynik and _trk_raz(op) < ktory_raz(plan, wk):
                # spóźniony wpis sprzed „Powtórz Week” (druga karta, drugi telefon): do wyników tamtego podejścia, a przepadał
                # (symulacja 2026-12-29)
                dawny = dawne_podejscie(plan, sess, wk, _trk_raz(op))
                powod = obsluga({"weeks": plan["weeks"], "sessions": [dawny]}, dawny, wk, op, **jak)
                if _ma_wpisy(dawny, wk) and not any(r is dawny for r in sess.get("powtorki") or []):
                    sess["powtorki"] = [*(sess.get("powtorki") or []), dawny]
            else:
                if wynik and _trk_raz(op) > ktory_raz(plan, wk):   # powtórka cofnięta na drugim telefonie, a tu już zrobiona
                    powtorz_tydzien(plan, wk, f"wraca-{oid}")
                powod = obsluga(plan, sess, wk, op, **jak)
        except Exception:
            # jedno zepsute ćwiczenie w planie zatrzymywało cały trening i telefon ponawiał bez końca: od nowa na czystym
            # planie, a ten wpis obok (symulacja 2026-12-29)
            return _trk_zastosuj_bez_blokady(ops, zastosowane, dozwolone, zepsute | {f"osobno {oid}" if oid in zepsute else oid})
        if powod:
            odrzucone.append({"id": oid, "powod": powod})
            continue
        if op.get("typ") in _TRK_EDYCJE:
            # ślad w samym planie: przeżywa restart serwera i nową sesję
            sess["ops_tel"] = (list(sess.get("ops_tel") or []) + [oid])[-_TRK_OPS_TEL:]
        zmienione.setdefault(plan.get("id"), []).append(oid)
    for pid, ids in zmienione.items():
        try:
            if json.dumps(plany[pid], sort_keys=True, default=str) != bylo.get(pid):
                upsert_plan(plany[pid])
        except (RuntimeError, OSError) as e:
            blad = str(e) or "Nie udało się zapisać"
            continue
        if pid in z_kosza:
            _kosz_save([p for p in _kosz_load() if p.get("id") != pid])
        ack.extend(ids)
        zastosowane.extend(ids)
    del zastosowane[:-_TRK_PAMIEC]
    return {"ack": ack, "odrzucone": odrzucone, "blad": blad}


def _trk_konsumuj(klucz: str = "trk", dozwolone: dict | None = None) -> bool:
    """Wartość komponentu z poprzedniego wysłania — PRZED jego narysowaniem
    (wartość trwa między rerunami: bez seq zapis poszedłby dwa razy, a bez
    konsumpcji przed renderem komponent dostałby dane o krok wstecz).
    Pusta lista operacji = „ping” komponentu co ~20 s: świeży odczyt planów,
    żeby trener i zawodnik widzieli nawzajem swoje wpisy (audyt A3-04).
    klucz: "trk" tryb trenera, "zaw" link zawodnika. True = było wysłanie."""
    val = st.session_state.get(f"{klucz}_panel")
    if not isinstance(val, dict) or not val.get("seq") \
            or val.get("seq") == st.session_state.get(f"{klucz}_seq"):
        return False
    st.session_state[f"{klucz}_seq"] = val["seq"]
    if klucz == "zaw" and isinstance(val.get("wybor"), dict):
        st.session_state["_zaw_wybor"] = val["wybor"]
    ops = val.get("ops") or []
    if not ops:
        from . import store
        # plany pobrane przed chwilą w tym przebiegu (rozgrzej_magazyn) są
        # świeże — bez tego ping ściągał całą bazę planów drugi raz (audyt 2026-10-04)
        if store.enabled() and not store.swiezy("training_plans", 3.0):
            store.invalidate("training_plans")
    zast = st.session_state.setdefault(f"{klucz}_zastosowane", [])
    st.session_state[f"{klucz}_wynik"] = _trk_zastosuj(ops, zast, dozwolone)
    return True


def _render_trener_panel(plan: dict, sess: dict, wk: int) -> None:
    """Lista ćwiczeń z wpisywaniem serii. Klucz komponentu STAŁY — kolejka
    niezapisanych wpisów przeżywa zmianę treningu, tygodnia i zawodnika."""
    from views.trener_panel import trener_panel
    dane = _trk_dane(plan, sess, wk, get_plans(plan.get("athlete", "")))
    wynik = st.session_state.get("trk_wynik") or {}
    dane.update(ack=list(wynik.get("ack") or []),
                odrzucone=list(wynik.get("odrzucone") or []),
                blad=wynik.get("blad") or "")
    trener_panel(dane, key="trk_panel")


def _render_zawodnik_panel(plan: dict, sess: dict, wk: int) -> None:
    """Trening zawodnika w tym samym komponencie co tryb trenera (lista,
    serie po stuknięciu, kolejka w telefonie). Filip 2026-09-30: zapis ma
    działać bez zasięgu i wysłać się po jego powrocie — widżety Streamlita
    potrzebują serwera przy każdym stuknięciu (audyt: 0/4 scenariuszy)."""
    from views.trener_panel import trener_panel
    dane = _trk_dane(plan, sess, wk, _plany_tej_osoby(plan), zawodnik=True)
    wynik = st.session_state.get("zaw_wynik") or {}
    dane.update(ack=list(wynik.get("ack") or []),
                odrzucone=list(wynik.get("odrzucone") or []),
                blad=wynik.get("blad") or "", rola="zawodnik",
                # klucz kolejki w telefonie: plan z LINKU, nie po przeniesieniu —
                # inaczej kolejka starego bloku nigdy by się nie wysłała (V5-03)
                kolejka=_klucz_kolejki(plan))
    trener_panel(dane, key="zaw_panel")


def _klucz_kolejki(plan: dict) -> str:
    """Kolejka w telefonie na OSOBĘ (nazwa + folder), nie na plan: wpis bez
    zasięgu zrobiony w linku starego bloku wysyła się z każdego linku tej
    osoby, także po „nowym linku” (R1-04). Skrót — bez nazwiska w kluczu."""
    import hashlib
    k = f"{(plan.get('athlete') or '').strip().lower()}|{(plan.get('group') or '').strip().lower()}"
    return hashlib.sha1(k.encode("utf-8")).hexdigest()[:12]


def _plany_tej_osoby(plan: dict) -> list:
    """Plany tego samego zawodnika: ta sama nazwa i zgodny folder.
    Sama nazwa łączyła dwóch „Michałów” z różnych klubów — stary link
    przenosił do cudzego planu (audyt A6-04)."""
    from .training import ten_sam_folder
    if not (plan.get("athlete") or "").strip():      # plan drużynowy bez nazwiska: tylko on sam
        return [p for p in get_all_plans() if p.get("id") == plan.get("id")]
    return [p for p in get_plans(plan.get("athlete", "")) if ten_sam_folder(p, plan)]


def _plany_z_linku(token: str) -> list:
    """Obecne plany osoby, do której należy link: te z tym linkiem i reszta z ich folderów (jeden plan bywa przełożony do innego)."""
    zrodla = [p for p in get_all_plans() if p.get("share_token") == token.strip()] if len(token.strip()) >= 20 else []
    return list({p.get("id"): p for z in zrodla or filter(None, [osoba_linku(token)]) for p in _plany_tej_osoby(z)}.values())


def _plan_zawodnika(token: str) -> tuple:
    """(plan, info) z linku: aktualny plan osoby, do której link należy, choćby wziął się z dawnego albo skasowanego."""
    zrodlo = osoba_linku(token)
    if not zrodlo:
        return None, ""
    dzis = str(pd.Timestamp.now().date())
    kiedy = lambda p: (p.get("start_date") or "", p.get("created") or "")
    # plan bez ćwiczeń = trener dopiero go rozpisuje; link nie przeskakuje na puste „Brak ćwiczeń” (Filip 2026-11-11)
    cand = [p for p in _plany_z_linku(token) if any(s_.get("items") for s_ in (p.get("sessions") or []))]
    # najnowszy z trwających: nowy plan często rusza przed końcem poprzedniego, a link pokazywał stary jeszcze do dwóch
    # tygodni (2026-12-27); w przerwie między blokami najbliższy przyszły (R3-08), dalej ostatni rozpoczęty (V6-04)
    trwaja, przyszle = [p for p in cand if is_current(p) and not czeka_na_poprzedni(p, cand)], [p for p in cand if kiedy(p)[0] > dzis]
    plan = (max(trwaja, key=kiedy) if trwaja else min(przyszle, key=kiedy) if przyszle
            else max(cand, key=kiedy) if cand else find_plan_by_token(token))
    if plan is None or token.strip() == plan.get("share_token"):
        return plan, ""
    return plan, (f"Poprzedni blok zakończony. Aktualny plan: {plan.get('name', '')}."
                  if is_current(plan) else f"Najnowszy plan: {plan.get('name', '')}.")


def _plany_linku(token: str) -> set:
    """Id planów, do których ten link może wysłać wyniki: plany osoby, także skasowane w trakcie treningu."""
    from .training import _kosz_load, ten_sam_folder
    osoba = osoba_linku(token) or {}
    kto = (osoba.get("athlete") or "").strip().lower()
    return {p.get("id") for p in _plany_z_linku(token)} | {osoba.get("id")} | {
        p.get("id") for p in _kosz_load() if kto and (p.get("athlete") or "").strip().lower() == kto and ten_sam_folder(p, osoba)}


def _render_athlete_mode(token: str) -> None:
    """Widok PODOPIECZNEGO z sekretnego linku (?plan=<token>): wyłącznie
    JEDEN plan — bez selektorów, sidebara i dostępu do reszty aplikacji.
    Zawodnik widzi rozpiskę (z filmami), wpisuje kg/powtórzenia per seria
    i zapisuje — trener widzi Load i ✓ wykonania w edytorze."""
    st.markdown(_GYM_CSS, unsafe_allow_html=True)
    # okno Streamlita „Connection error” zasłaniało trening przy braku zasięgu;
    # widok zawodnika nie ma żadnych okien, więc chowam je na stałe
    st.markdown("<style>[data-testid='stDialog']{display:none!important}</style>",
                unsafe_allow_html=True)
    plan, info = _plan_zawodnika(token)
    # wpis z ostatniego dnia bloku wysłany po jego końcu (brak zasięgu) idzie
    # do starego bloku — dozwolone są plany tej osoby, nie tylko bieżący (V5-03)
    if plan and _trk_konsumuj("zaw", {"plan_id": _plany_linku(token), "typy": ("cwiczenie", "koniec")}):
        plan, info = _plan_zawodnika(token)   # świeży stan po zapisie
    # telefon po przeładowaniu podaje trening, który był otwarty (komponent
    # pamięta go w localStorage) — wracał do pierwszego zaczętego (R1-07)
    wyb = st.session_state.pop("_zaw_wybor", None)
    if plan and isinstance(wyb, dict) and wyb.get("plan_id") == plan.get("id"):
        _ids = {s_.get("id") for s_ in ensure_sessions(plan)}
        try:
            _wk = int(wyb.get("wk"))
        except (TypeError, ValueError):
            _wk = 0
        if wyb.get("sess_id") in _ids and 1 <= _wk <= int(plan.get("weeks") or 0):
            st.session_state[f"gym_sess_{plan['id']}"] = wyb["sess_id"]
            st.session_state[f"gym_wk_{plan['id']}"] = _wk
    if not plan:
        st.markdown(
            "<div style='max-width:420px;margin:80px auto;text-align:center;"
            "font-family:var(--aph-text);color:var(--aph-dim);'>"
            "<div style='font-size:40px;'>🔒</div>"
            "<div style='font-size:17px;font-weight:700;color:var(--aph-ink);"
            "margin:8px 0 4px;'>Ten link jest nieaktywny</div>"
            "Poproś trenera o nowy link do planu.</div>",
            unsafe_allow_html=True,
        )
        return
    first = (plan.get("athlete", "") or "").split(" ")[0]
    _render_plan_workout_body(
        plan, f"{plan.get('name', '')} · Twój plan",
        head=f"Cześć, {first}!" if first else "Twój plan",
        prowadzony=True,
    )


def _trk_lista_zawodnikow(plans: list) -> None:
    """Ekran startowy trybu trenera: najpierw osoby z aktualnym planem,
    reszta zwinięta. Filtr jak w panelu trenera, bez ukrytych profili."""
    import hashlib
    from html import escape as _esc
    from . import coaches, shell, store
    from .profiles import hidden_names
    # instancja gościa: ta sama nazwa co w stopce powłoki (shell.build_data),
    # inaczej drugi trener widział tu „Coach Filip"
    _ws = store.workspace()
    kto = (store.coach_name() or f"Coach {_ws.capitalize()}") if _ws else coaches.name()
    if st.button("← Start", key="trk_start"):
        st.session_state["app_mode"] = "home"
        for k in ("mode", "p", "t", "w"):
            st.query_params.pop(k, None)
        st.rerun()
    st.markdown(
        f"<div class='pvhead'><div><div class='pvtitle'>Prowadzenie treningu</div>"
        f"<div class='pvsub'>{_esc(kto)}</div>"
        f"</div></div>", unsafe_allow_html=True)
    ukryci = {n.strip().lower() for n in hidden_names()}
    po_osobie: dict = {}
    for p in shell._plany_trenera(plans):
        ath = (p.get("athlete") or "").strip()
        if ath and ath.lower() not in ukryci:
            po_osobie.setdefault(ath, []).append(p)
    teraz, reszta = [], []
    for ath in sorted(po_osobie, key=shell._goly):
        ps = sorted(po_osobie[ath], reverse=True,
                    key=lambda p: p.get("start_date") or p.get("created") or "")
        cur = [p for p in ps if is_current(p) and not czeka_na_poprzedni(p, ps)]
        (teraz if cur else reszta).append((ath, (cur or ps)[0]))
    if not teraz and not reszta:
        st.info("Brak planów.")
        return

    def _klucz(ath: str) -> str:
        return "trk_z_" + hashlib.md5(ath.encode("utf-8")).hexdigest()[:10]

    def _inicjaly(ath: str) -> str:
        cz = [c for c in re.split(r"\s+", ath.strip()) if c]
        lit = "".join(c[0] for c in cz[:2]).upper()
        return re.sub(r"[^\w]", "", lit) or "?"

    # inicjały i „AKTYWNY” jako ::before/::after — przycisk Streamlita nie
    # przyjmuje HTML w etykiecie (wygląd jak kafelki Podopiecznych, 2026-10-16)
    st.markdown("<style>" + "".join(
        f".stApp .st-key-{_klucz(ath)} button::before{{content:\"{_inicjaly(ath)}\"}}"
        + (f".stApp .st-key-{_klucz(ath)} button::after{{content:\"AKTYWNY\"}}" if akt else "")
        for akt, lista in ((True, teraz), (False, reszta)) for ath, _ in lista) + "</style>",
        unsafe_allow_html=True)

    def _przycisk(ath: str, plan: dict) -> None:
        # kafelek = imię i nazwisko; plan (aktualny albo ostatni) otwiera się
        # po stuknięciu, starszy wybiera się już w środku (Filip 2026-09-29)
        if st.button(ath, key=_klucz(ath), use_container_width=True):
            st.query_params["p"] = plan["id"]
            for k in ("t", "w"):
                st.query_params.pop(k, None)
            st.rerun()

    # jedna siatka jak w Podopiecznych: najpierw aktywni (zielone „AKTYWNY”),
    # potem reszta — wcześniej zwinięta pod „Pozostali” (Filip 2026-10-16)
    with st.container(key="trk_kafle"):
        for ath, plan in teraz + reszta:
            _przycisk(ath, plan)


def _render_gym_mode() -> None:
    """Tryb TRENERA na telefonie (?mode=gym): zawodnik → plan → trening →
    tydzień, serie wpisuje komponent views/trener_panel (kółka i sekcje jak
    u zawodnika, bez filmów). Wybór siedzi w adresie: &p=<id planu>
    &t=<id treningu>&w=<tydzień> — odświeżenie wraca w to samo miejsce,
    nazwisk w adresie nie ma. Stoi za bramą hasła (app.py → sprawdz_haslo);
    obejście tokenem ma tylko link zawodnika (?plan=)."""
    # osobno: sklejone bloki dają jeden <style> z tekstem „</style><style>"
    # w środku i pierwsza reguła każdego kolejnego bloku przepada
    for _css in (_GYM_CSS, _PV_CSS, _TRK_CSS):
        st.markdown(_css, unsafe_allow_html=True)
    _trk_wstecz()
    _trk_konsumuj()
    try:
        _trk_widok()
    except (RuntimeError, OSError) as e:
        _trk_bez_magazynu(e)


def _trk_wstecz() -> None:
    """Wstecz/Dalej przeglądarki w trybie trenera. Wybór siedzi w adresie
    (&p, &t, &w), ale Wstecz zmieniał tylko adres, a ekran stał (audyt
    2026-09-28). Po popstate skrypt klika ukryty przycisk: przebieg bierze
    tydzień i trening z adresu, a adres bez ?mode=gym wraca na Start."""
    import streamlit.components.v1 as components
    with st.container(key="trk_pop"):
        if st.button("wstecz", key="trk_popstate"):
            if st.query_params.get("mode") != "gym":
                st.session_state["app_mode"] = "home"
            for k in [k for k in st.session_state
                      if str(k).startswith(("gym_wk_", "gym_sess_"))]:
                st.session_state.pop(k, None)
            st.rerun()
        components.html("""<script>
        try {
          const P = window.parent;
          if (P.__aphGymPop) P.removeEventListener("popstate", P.__aphGymPop);
          P.__aphGymPop = () => {
            // wpisy pośrednie (plan bez tygodnia/treningu) powstają przy
            // zapisie adresu; przebieg dopisałby brakujące pole i Wstecz
            // kręciłby się w miejscu — przeskakujemy je
            const q = new URLSearchParams(P.location.search);
            if (q.get("mode") === "gym" && q.get("p") && !(q.get("w") && q.get("t"))) {
              P.history.back(); return;
            }
            const b = P.document.querySelector(".st-key-trk_popstate button");
            if (b) b.click();
          };
          P.addEventListener("popstate", P.__aphGymPop);
        } catch (e) {}
        </script>""", height=0)


def _trk_bez_magazynu(e: Exception) -> None:
    """Magazyn planów nie odpowiada (sieć na siłowni, Supabase) — zdanie
    zamiast tracebacku. Komponent zostaje narysowany bez treningu: jego
    kolejka niezapisanych wpisów dalej ponawia wysyłkę co 10 s i zapisze
    się sama, gdy magazyn wróci. Drugiego trk_panel w tym przebiegu nie ma:
    w _trk_widok komponent rysuje się jako ostatni, więc błąd odczytu
    przychodzi zawsze przed nim."""
    from views.trener_panel import trener_panel
    from . import store
    st.error("Nie mogę połączyć się z magazynem planów. Niezapisane wpisy "
             "czekają w telefonie i pójdą same, gdy połączenie wróci.")
    st.caption(str(e))
    if st.button("Spróbuj ponownie", key="trk_ponow", type="primary"):
        store.invalidate()
        st.rerun()
    wynik = st.session_state.get("trk_wynik") or {}
    trener_panel({"ctx": None, "sekcje": [], "karty": [], "status": {},
                  "ack": list(wynik.get("ack") or []),
                  "odrzucone": list(wynik.get("odrzucone") or []),
                  "blad": wynik.get("blad") or str(e) or "Brak połączenia"},
                 key="trk_panel")


def _zaw_bez_magazynu() -> None:
    """Link zawodnika, magazyn chwilowo nie odpowiada: zdanie, „Spróbuj
    ponownie” i komponent bez treningu — jego ping sam wraca do planu, gdy
    magazyn wróci (sam st.error zostawał na ekranie na stałe, SRV-06).
    Bez str(e): komunikat magazynu niesie ścieżkę serwera (OFF-V1-02)."""
    from views.trener_panel import trener_panel
    from . import store
    st.error("Nie mogę teraz wczytać planu. Wpisy czekają w telefonie.")
    if st.button("Spróbuj ponownie", key="zaw_ponow", type="primary"):
        store.invalidate()
        st.rerun()
    trener_panel({"ctx": None, "sekcje": [], "karty": [], "status": {},
                  "ack": [], "odrzucone": [], "blad": "", "rola": "zawodnik"},
                 key="zaw_panel")


def _trk_widok() -> None:
    """Lista zawodników albo wybrany plan z treningiem — wszystko, co czyta
    magazyn (błąd łapie _render_gym_mode)."""
    plans = get_all_plans()
    pid = str(st.query_params.get("p") or "")
    plan = next((p for p in plans if p.get("id") == pid), None)
    if plan is None:
        _trk_lista_zawodnikow(plans)
        return
    if not st.query_params.get("t") and not st.query_params.get("w"):
        # świeże wejście w plan (lista, zmiana planu, przycisk z komputera):
        # tydzień i trening liczone od nowa, nie z poprzedniej wizyty w sesji
        for k in (f"gym_wk_{pid}", f"gym_sess_{pid}"):
            st.session_state.pop(k, None)
    if st.button("← Zawodnicy", key="trk_wroc"):
        for k in ("p", "t", "w"):
            st.query_params.pop(k, None)
        st.rerun()
    ath = plan.get("athlete", "")
    aplans = sorted([p for p in plans if p.get("athlete") == ath], reverse=True,
                    key=lambda p: p.get("start_date") or p.get("created") or "")
    if len(aplans) > 1:
        kp = f"trk_plan_{pid}"          # klucz z id: po zmianie nowy widżet

        def _zmien_plan() -> None:
            st.query_params["p"] = st.session_state[kp]
            for k in ("t", "w"):
                st.query_params.pop(k, None)

        st.selectbox(
            "Plan", [p["id"] for p in aplans], key=kp,
            index=[p["id"] for p in aplans].index(pid), on_change=_zmien_plan,
            format_func=lambda i: next(
                f"{p.get('name', '')} · " + ("aktualny" if is_current(p) else
                                             (p.get("start_date") or "")[:10])
                for p in aplans if p["id"] == i),
            label_visibility="collapsed")

    _render_plan_workout_body(plan, ath, prowadzony=True, trener=True)



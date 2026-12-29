"""Zmiana planu z telefonu trenera (Filip 2026-12-29: „np. 3 week chcę zedytować i to będzie w apce”, „żeby nie wywaliło
podczas korzystania z apki przez podopiecznego”).

Telefon wysyła same komórki, które trener zmienił: ćwiczenie × tydzień, w nich dawkę albo inne ćwiczenie. Zmieniają się one
i nic poza nimi: tydzień, który brał dawkę z poprzedniego, dostaje swoją dotychczasową, a zrobiony trening jest nie do
ruszenia. Przed zapisem straz() porównuje plan sprzed i po: ubył choć jeden wpis podopiecznego albo zmienił się trening,
którego nie było w zmianach = nie zapisuje się nic. Zapis idzie tylko na wersję przeczytaną przed chwilą; gdy ktoś zapisał
w międzyczasie (podopieczny skończył trening, laptop), czytam plan jeszcze raz i nanoszę zmiany na nowy.
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
import re
import time
from datetime import datetime

from .training import (_EXEC_FIELDS, _STORE_KEY, _WYKONANIE_SESJI, _pary_pozycji, _scal_plan, _wpisy, ensure_sessions, item_has_content,
                       item_weeks, litera_treningu, normalize_slots, nr_tygodnia, poza_tygodniem, rozpiska_pozycji, week_params, zapamietaj_nazwe)

DZIENNIK = "trener_telefon_zmiany"                 # ostatnie zmiany z telefonu: dzień przed i po, bez wyników
ILE_ZMIAN, ILE_ID, PROB = 10, 20, 12
_KRESKI = ("-", "–", "—")


class Odmowa(Exception):
    """Zmiana, której nie zapisuję. kod 409: na serwerze jest już co innego niż w telefonie, 400: zła prośba, 404: nie ma planu."""
    def __init__(self, kod: int, tekst: str):
        super().__init__(tekst)
        self.kod, self.tekst = kod, tekst


# ── dawka: ten sam zapis co komórka edytora na laptopie (textToDose / doseToText w views/plan_panel/index.html) ──
_AT = re.compile(r"^(\d+(?:\s*-\s*\d+)?\s*[x×X][^@]*?)\s*@\s*(.+)$")
_RPE = re.compile(r"^(\d+(?:\s*-\s*\d+)?\s*[x×X](?!\s*rpe)(?:(?!rpe|\([^)]*rpe|\+\s*\d+\s*[x×X])[^@])*?)[\s,]*(rpe\s*\d(?:(?!rpe|\d\s*[x×X])[^@+])*)$", re.I)
_SERIE = re.compile(r"^(\d+(?:\s*-\s*\d+)?)\s*[x×X]\s*(.+)$")


def dawka(tekst: str, rest: str = "") -> dict:
    """„3 x 6 @ rpe 8” → {sets_n, reps, intent, rest}; kreska = w tym tygodniu ćwiczenia nie ma."""
    t = re.sub(r"\s*,\s+(?=\d+\s*[x×X]\s*\d)", " + ", " ".join(str(tekst or "").split()))
    if t in _KRESKI:
        return {"sets_n": "", "reps": "-", "intent": "", "rest": ""}
    m = _AT.match(t) or _RPE.match(t)
    core, intent = (m.group(1).strip(), m.group(2).strip()) if m else (t, "")
    s = _SERIE.match(core)
    return {"sets_n": re.sub(r"\s+", "", s.group(1)) if s else "", "reps": s.group(2).strip() if s else core, "intent": intent, "rest": rest}


def tekst(p: dict) -> str:
    s, r, i = (str(p.get(k) or "").strip() for k in ("sets_n", "reps", "intent"))
    d = f"{s} x {r}" if s and r else s or r
    return f"{d} @ {i}".strip() if i else d


# ── plan tak, jak go widać ───────────────────────────────────────────────────
def _tygodni(p: dict) -> int:
    return max(int(p.get("weeks") or 4), 1)


def _komorka(it: dict, wk: int) -> tuple | None:
    """Dawka, którą podopieczny widzi w tygodniu wk (własna albo z wcześniejszego); None = ćwiczenia w nim nie ma."""
    p = week_params(it, wk)
    return None if poza_tygodniem(it, wk) else tuple(str(p.get(k) or "").strip() for k in ("sets_n", "reps", "intent", "rest"))


def _n(x) -> str:
    return str(x or "").strip().lower()


def obraz(p: dict) -> dict:
    """{(dzień, tydzień): ćwiczenia z dawkami po kolei}."""
    return {(s.get("id"), wk): [(it.get("section") or "", it.get("exercise") or "", k) for it in s.get("items") or []
                                if (k := _komorka(it, wk)) is not None]
            for s in ensure_sessions(p) for wk in range(1, _tygodni(p) + 1)}


def wpisy(p: dict) -> list:
    """Wszystko, co wpisał podopieczny: gdzie, w którym tygodniu, przy którym ćwiczeniu i co; do porównania przed i po."""
    out = []
    for s in [*ensure_sessions(p), *(p.get("usuniete_dni") or [])]:
        sid = str(s.get("id"))
        out.append((sid, "", "", json.dumps({k: s[k] for k in _WYKONANIE_SESJI if s.get(k)}, sort_keys=True, ensure_ascii=False)))
        out += [(sid, wk, _n(it.get("exercise")), json.dumps(pola, sort_keys=True, ensure_ascii=False))
                for it in [*(s.get("items") or []), *(s.get("removed_items") or [])] for wk, pola in _wpisy(it).items()]
    return sorted(out)


def odcisk(s: dict) -> str:
    """Rozpiska dnia bez wyników: zmienia się, gdy ktoś zmienił plan, a nie gdy podopieczny coś wpisał."""
    return hashlib.md5(json.dumps([rozpiska_pozycji(it) for it in s.get("items") or []], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def do_zmiany(p: dict) -> dict:
    """Plan dla ekranu „Zmień”: każde ćwiczenie z dawką w każdym tygodniu, także tą wziętą z wcześniejszego."""
    from .ui_training import _PV_SEKCJE, _TRK_KOLEJNOSC, _pv_etykiety, _tr_nazwa_dnia
    tyg, dni = range(1, _tygodni(p) + 1), []
    for nr, s in enumerate(ensure_sessions(p)):
        items = s.get("items") or []
        obecne = list(dict.fromkeys(it.get("section") or "Main" for it in items))
        kolej = sorted(obecne, key=lambda x: (_TRK_KOLEJNOSC.index(x) if x in _TRK_KOLEJNOSC else len(_TRK_KOLEJNOSC), obecne.index(x)))
        numery: dict = {}
        for sek in obecne:
            for wk in tyg:
                w_tyg = [(i, it) for i, it in enumerate(items) if (it.get("section") or "Main") == sek and not poza_tygodniem(it, wk)]
                numery.update({(i, wk): e for (i, _), e in zip(w_tyg, _pv_etykiety(w_tyg, sek))})
        dni.append({"sid": s["id"], "nazwa": _tr_nazwa_dnia(s, nr), "h": odcisk(s), "stop": [wk for wk in tyg if str(wk) in (s.get("done_weeks") or {})],
                    "sekcje": [{"k": x, "t": _PV_SEKCJE.get(x, (0, 0, x))[2]} for x in kolej or ["Main"]],
                    "cw": [{"i": i, "n": it.get("exercise") or "", "sek": it.get("section") or "Main", "uw": it.get("note") or "",
                            "nr": [numery.get((i, wk), "") for wk in tyg],
                            "d": ["-" if poza_tygodniem(it, wk) else tekst(week_params(it, wk)) for wk in tyg],
                            "w": [wk for wk in tyg if str(wk) in _wpisy(it)]} for i, it in enumerate(items)]})
    return {"id": p.get("id", ""), "nazwa": p.get("name", ""), "tyg": [nr_tygodnia(p, wk) for wk in tyg], "dni": dni}


# ── zmiany ───────────────────────────────────────────────────────────────────
def _wpisz(it: dict, nowe: dict, bylo: dict) -> None:
    """Dawki w tygodniach `nowe`. Każdy inny tydzień zostaje taki, jaki był (`bylo`), także gdy brał dawkę z wcześniejszego."""
    ws = it["weeks"] = {str(k): v for k, v in item_weeks(it).items()}

    def _daj(wk: int, d: dict) -> None:
        ws[str(wk)] = {**{k: v for k, v in (ws.get(str(wk)) or {}).items() if k in _EXEC_FIELDS}, **d}
    for wk, d in nowe.items():
        _daj(wk, d)
    for wk, byla in sorted(bylo.items()):
        if wk not in nowe and _komorka(it, wk) != byla:
            _daj(wk, dawka("-") if byla is None else dict(zip(("sets_n", "reps", "intent", "rest"), byla)))
            if _komorka(it, wk) != byla:       # ćwiczenie bez dawki w żadnym tygodniu: nie da się go zmienić tylko w jednym
                raise Odmowa(400, f"„{it.get('exercise')}” nie ma dawki w innych tygodniach. Zmień je na laptopie.")


def _slot(items: list, sek: str) -> str:
    """Numer dla ćwiczenia dopisanego na końcu sekcji: kolejny, a w sekcji bez numerów pusty (rozgrzewka: ten sam blok co ostatnie)."""
    w_sek = [str(x.get("slot") or "").strip() for x in items if (x.get("section") or "Main") == sek]
    if sek.startswith("Prep"):
        return w_sek[-1] if w_sek else ""
    nr = [int(m.group()) for x in w_sek if (m := re.match(r"\d+", x))]
    return str(max(nr) + 1) if nr else "" if w_sek else "1"


def _tekst(x, ile: int) -> str:
    return " ".join(str(x if x is not None else "").split())[:ile]


def _tyg_opis(p: dict, tyg) -> str:
    return "Week " + ", ".join(str(nr_tygodnia(p, wk)) for wk in sorted(tyg))


def zmien(p: dict, zmiany: list, odciski: dict) -> tuple[set, list]:
    """Zmiany z telefonu w planie `p` (w miejscu) → (ruszone {(dzień, tydzień)}, opis). Jedna zmiana:
    {"sid", "i", "n", "tyg": {"3": {"d": "4 x 5 @ rpe 8"} | {"d": …, "n": inne ćwiczenie, "u": jego uwaga} | {"d": "-"}}, "uw": uwaga}
    albo nowe ćwiczenie: {"sid", "nowe", "sek", "tyg": {"3": {"d": …}}, "uw"}. `odciski`: {dzień: odcisk}, na którym stoi telefon."""
    N, dni = _tygodni(p), {s["id"]: s for s in ensure_sessions(p)}
    cele, ruszone, opis = [], set(), []
    if not isinstance(zmiany, list) or not 0 < len(zmiany) <= 200:
        raise Odmowa(400, "Nie ma czego zapisać")
    if not all(isinstance(z, dict) for z in zmiany):
        raise Odmowa(400, "Zły format")
    for z in zmiany:                               # najpierw wszystko sprawdzam i wskazuję ćwiczenia: numery zmieniają się po pierwszej zmianie
        s = dni.get(str(z.get("sid")))
        if s is None or odciski.get(s["id"]) != odcisk(s):
            raise Odmowa(409, "Plan zmienił się w międzyczasie")
        it = None
        if "nowe" not in z:
            i, items = z.get("i"), s.get("items") or []
            if not isinstance(i, int) or not 0 <= i < len(items) or _n(items[i].get("exercise")) != _n(z.get("n")):
                raise Odmowa(409, "Plan zmienił się w międzyczasie")
            it = items[i]
            if any(it is c[2] for c in cele):
                raise Odmowa(400, "To samo ćwiczenie dwa razy")
        if not isinstance(z.get("tyg") or {}, dict):
            raise Odmowa(400, "Zły format")
        tyg = {int(wk): {"d": _tekst(k.get("d"), 200), "n": _tekst(k.get("n"), 80), "u": str(k.get("u") or "").strip()[:500]}
               for wk, k in (z.get("tyg") or {}).items() if str(wk).isdigit() and isinstance(k, dict)}
        if any(wk > N for wk in tyg):                    # plan skrócony na laptopie, a telefon ma jeszcze stary
            raise Odmowa(409, "Plan zmienił się w międzyczasie")
        pusta = lambda wk, k: not k["d"] and not (it and k["n"] and not tekst(week_params(it, wk)))      # bez dawki tylko zamiana ćwiczenia, które jej nie ma
        if any(not 1 <= wk <= N or pusta(wk, k) for wk, k in tyg.items()) or not tyg and "uw" not in z:
            raise Odmowa(400, "Wpisz dawkę")
        for wk, k in tyg.items():
            if str(wk) in (s.get("done_weeks") or {}):
                raise Odmowa(409, f"{_nazwa(p, s)} · {_tyg_opis(p, [wk])} jest już zrobiony. Zrobionego treningu nie zmieniam.")
            inne = k["d"] in _KRESKI or k["n"] and _n(k["n"]) != _n(it and it.get("exercise"))
            if it is not None and inne and str(wk) in _wpisy(it):
                raise Odmowa(409, f"„{it.get('exercise')}” ma już wpisane wyniki: {_tyg_opis(p, [wk])}. Można zmienić samą dawkę.")
        cele.append((z, s, it, tyg))
    for z, s, it, tyg in cele:
        ruszone |= {(s["id"], wk) for wk in tyg}
        ile = len(opis)
        (_nowe if it is None else _zmien_cwiczenie)(p, s, it, z, tyg, opis)
        opis[ile:] = [f"{_nazwa(p, s)} · {x}" for x in opis[ile:]]
    return ruszone, opis


def _nazwa(p: dict, s: dict) -> str:
    return f"Day {litera_treningu(s, ensure_sessions(p).index(s))}"


def _nowe(p: dict, s: dict, _, z: dict, tyg: dict, opis: list) -> None:
    items, sek, nazwa = s.setdefault("items", []), _tekst(z.get("sek"), 40) or "Main", _tekst(z.get("nowe"), 80)
    if not nazwa or not tyg or all(k["d"] in _KRESKI for k in tyg.values()):
        raise Odmowa(400, "Wpisz nazwę i dawkę")
    it = {"slot": _slot(items, sek), "exercise": nazwa, "section": sek, "note": str(z.get("uw") or "").strip()[:500], "weeks": {}}
    _wpisz(it, {wk: dawka(k["d"]) for wk, k in tyg.items()}, dict.fromkeys(range(1, _tygodni(p) + 1)))
    items.insert(max((j for j, x in enumerate(items) if (x.get("section") or "Main") == sek), default=len(items) - 1) + 1, it)
    opis.append(f"{_tyg_opis(p, tyg)}: dodane {nazwa}, {tekst(dawka(next(iter(tyg.values()))['d']))}")


def _zmien_cwiczenie(p: dict, s: dict, it: dict, z: dict, tyg: dict, opis: list) -> None:
    N, stara, items, kopia = _tygodni(p), it.get("exercise") or "", s["items"], copy.deepcopy(it)
    bylo = {wk: _komorka(it, wk) for wk in range(1, N + 1)}
    widac = {wk for wk, k in bylo.items() if k is not None}
    rest = {wk: str(week_params(it, wk).get("rest") or "") for wk in bylo}
    swoje = {wk: dawka(k["d"], rest[wk]) for wk, k in tyg.items() if not k["n"] or _n(k["n"]) == _n(stara) or k["d"] in _KRESKI}
    bez = {wk for wk, d in swoje.items() if d["reps"] == "-" and not d["sets_n"]}
    obce: dict = {}
    for wk, k in tyg.items():
        if wk not in swoje:
            obce.setdefault(_n(k["n"]), {"n": k["n"], "u": "", "d": {}})
            obce[_n(k["n"])]["d"][wk] = dawka(k["d"], rest[wk])
            obce[_n(k["n"])]["u"] = obce[_n(k["n"])]["u"] or k["u"]
    for wk, d in sorted(swoje.items()):
        byla = tekst(dict(zip(("sets_n", "reps", "intent"), bylo[wk]))) if bylo[wk] else ""
        opis.append(f"{_tyg_opis(p, [wk])}: bez {stara}" if wk in bez else
                    f"{_tyg_opis(p, [wk])}: {stara}, {byla + ' → ' if byla else ''}{tekst(d)}")
    for o in obce.values():
        opis.append(f"{_tyg_opis(p, o['d'])}: {o['n']} zamiast {stara}")

    def _obok(nazwa: str, tygodnie) -> dict | None:
        """Ćwiczenie o tej nazwie pod tym samym numerem, którego w tych tygodniach nie ma: zostało po wcześniejszej zamianie."""
        return next((x for x in items if x is not it and _n(x.get("exercise")) == _n(nazwa) and (x.get("section"), x.get("slot")) == (
            it.get("section"), it.get("slot")) and all(_komorka(x, wk) is None for wk in tygodnie)), None)
    o = next(iter(obce.values()), None)
    if len(obce) == 1 and set(o["d"]) | bez >= widac and bez == set(swoje) and not _obok(o["n"], o["d"]):
        # inne ćwiczenie we wszystkich tygodniach, w których stało: ta sama pozycja pod nową nazwą, jak w edytorze na laptopie
        it["exercise"], it["note"] = o["n"], o["u"]
        zapamietaj_nazwe(it, stara)
        _wpisz(it, {**swoje, **o["d"]}, bylo)
        return
    _wpisz(it, {**swoje, **{wk: dawka("-") for o in obce.values() for wk in o["d"]}}, bylo)
    po = next(j for j, x in enumerate(items) if x is it)
    for o in obce.values():                        # stare zostaje w pozostałych tygodniach, nowe wchodzi zaraz pod nim, z tym samym numerem
        nowe = _obok(o["n"], o["d"])
        if nowe is None:
            nowe = {"slot": it.get("slot") or "", "exercise": o["n"], "section": it.get("section") or "Main", "note": o["u"], "weeks": {}}
            po += 1
            items.insert(po, nowe)
        elif o["u"]:
            nowe["note"] = o["u"]
        _wpisz(nowe, o["d"], {wk: _komorka(nowe, wk) if nowe["weeks"] else None for wk in range(1, N + 1)})
    if "uw" in z:
        uw = str(z.get("uw") or "").strip()[:500]
        if uw != (it.get("note") or "").strip():
            opis.append(f"uwaga do {stara}")
            it["note"] = uw
    if widac and tyg and all(_komorka(it, wk) is None for wk in bylo) and not _wpisy(it):
        del items[next(j for j, x in enumerate(items) if x is it)]        # nie ma go już w żadnym tygodniu
        if item_has_content(kopia):
            s["removed_items"] = [*(s.get("removed_items") or []), kopia]
        normalize_slots(items)


def straz(przed: dict, po: dict, ruszone: set) -> None:
    """Ostatnie sprawdzenie przed zapisem. Cokolwiek tu nie pasuje = nie zapisuję nic."""
    bez = lambda d, *pola: {k: v for k, v in d.items() if k not in pola}
    a, b = ensure_sessions(przed), ensure_sessions(po)
    if wpisy(przed) != wpisy(po):
        raise Odmowa(409, "Zapis naruszyłby wpisane wyniki, więc nic nie zmieniłem")
    if bez(przed, "sessions", "zmiany_tel") != bez(po, "sessions", "zmiany_tel") or [s.get("id") for s in a] != [s.get("id") for s in b] or any(
            bez(x, "items", "removed_items") != bez(y, "items", "removed_items") for x, y in zip(a, b)):
        raise Odmowa(409, "Zapis zmieniłby w planie więcej niż trzeba, więc nic nie zmieniłem")
    stary, nowy = obraz(przed), obraz(po)
    zrobione = {(s.get("id"), int(wk)) for s in a for wk in s.get("done_weeks") or {} if str(wk).isdigit()}
    if stary.keys() != nowy.keys() or any(stary[k] != nowy[k] for k in stary if k not in ruszone or k in zrobione):
        raise Odmowa(409, "Zapis zmieniłby inny trening, więc nic nie zmieniłem")


# ── zapis ────────────────────────────────────────────────────────────────────
def _bez_wynikow(s: dict) -> dict:
    s = {k: copy.deepcopy(v) for k, v in s.items() if k not in (*_WYKONANIE_SESJI, "removed_items")}
    for it in s.get("items") or []:
        it["weeks"] = {k: {a: b for a, b in (v or {}).items() if a not in _EXEC_FIELDS} for k, v in item_weeks(it).items()}
    return s


def _dziennik(wpis: dict) -> None:
    from . import store
    store.kv_scal(DZIENNIK, lambda d: {"zmiany": [*(z for z in (d or {}).get("zmiany") or [] if z["id"] != wpis["id"]), wpis][-ILE_ZMIAN:]})


def _zapisz(pid: str, oid: str, moj, zrob, **do_dziennika) -> dict:
    """Odczyt → `zrob(plan)` → straz → zapis na tę samą wersję; przegrany wyścig = od początku. Zwraca zapisany plan."""
    from . import store
    if not re.fullmatch(r"[A-Za-z0-9-]{8,60}", str(oid or "")):
        raise Odmowa(400, "Zły format")
    for proba in range(PROB):
        if proba:
            time.sleep(random.uniform(0, .1 * proba))
        store.invalidate(_STORE_KEY)
        dane = store.kv_get(_STORE_KEY) or {}
        plany = dane.get("plans") or []
        nr = next((i for i, p in enumerate(plany) if p.get("id") == pid and moj(p)), None)
        if nr is None:
            raise Odmowa(404, "Nie ma już tego planu")
        przed = plany[nr]
        if oid in (przed.get("zmiany_tel") or []):
            return przed                           # już zapisane, tylko odpowiedź nie dotarła do telefonu
        po = copy.deepcopy(przed)
        ruszone, opis = zrob(po)
        straz(przed, po, ruszone)
        po["zmiany_tel"] = [*(przed.get("zmiany_tel") or []), oid][-ILE_ID:]
        ids = {sid for sid, _ in ruszone} | {s["id"] for s, t in zip(ensure_sessions(przed), ensure_sessions(po)) if odcisk(s) != odcisk(t)}
        # przed i po trafia do dziennika, zanim ruszę plan: „Cofnij” ma skąd wziąć poprzednią wersję
        _dziennik({"id": oid, "plan": pid, "kiedy": datetime.now().isoformat(timespec="minutes"), "opis": opis[:40], "ruszone": sorted(map(list, ruszone)),
                   "przed": [_bez_wynikow(s) for s in ensure_sessions(przed) if s["id"] in ids],
                   "po": [_bez_wynikow(s) for s in ensure_sessions(po) if s["id"] in ids], **do_dziennika})
        if store._zamien(_STORE_KEY, {**dane, "plans": [*plany[:nr], po, *plany[nr + 1:]]}):
            return po
    raise RuntimeError("magazyn zajęty")


def zapisz(pid: str, oid: str, zmiany: list, odciski: dict, moj) -> dict:
    return _zapisz(pid, oid, moj, lambda p: zmien(p, zmiany, odciski))


def ostatnia(p: dict) -> dict | None:
    """Ostatnia zmiana planu z telefonu, jeśli można ją cofnąć."""
    from . import store
    ids = p.get("zmiany_tel") or []
    z = next((z for z in reversed((store.kv_get(DZIENNIK) or {}).get("zmiany") or []) if ids and z["id"] == ids[-1] and z["plan"] == p.get("id")), None)
    zrobione = {(s["id"], int(wk)) for s in ensure_sessions(p) for wk in s.get("done_weeks") or {} if str(wk).isdigit()}
    return None if z is None or z.get("cofa") or {tuple(x) for x in z["ruszone"]} & zrobione else z


def cofnij(pid: str, oid: str, ktora: str, moj) -> dict:
    """Plan jak przed zmianą `ktora`. Wyniki wpisane od tej pory zostają; zrobiony trening zostaje, jaki jest."""
    def zrob(p: dict) -> tuple[set, list]:
        z = ostatnia(p)
        if z is None or z["id"] != ktora:
            raise Odmowa(409, "Tej zmiany nie da się już cofnąć")
        q = _scal_plan({"sessions": copy.deepcopy(z["przed"])}, {"sessions": z["po"]}, copy.deepcopy(p))
        for s, t in zip(ensure_sessions(p), q["sessions"]):               # usunięte ćwiczenie wraca do planu, więc znika z usuniętych
            wrocily = [it for it, j in zip(t["items"], _pary_pozycji(t["items"], s.get("items") or [])) if j is None]
            t["removed_items"] = [x for x in s.get("removed_items") or [] if _wpisy(x) or not any(rozpiska_pozycji(x) == rozpiska_pozycji(y) for y in wrocily)]
            if not t["removed_items"] and "removed_items" not in s:
                del t["removed_items"]
        p.clear()
        p.update(q)
        return {(sid, wk) for sid, wk in z["ruszone"]}, ["cofnięte: " + x for x in z["opis"]]
    return _zapisz(pid, oid, moj, zrob, cofa=ktora)

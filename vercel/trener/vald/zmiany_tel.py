"""Zmiana planu z telefonu trenera (Filip 2026-12-29: „np. 3 week chcę zedytować i to będzie w apce”, „żeby nie wywaliło
podczas korzystania z apki przez podopiecznego”).

Telefon wysyła same komórki, które trener zmienił: ćwiczenie × tydzień, w nich dawkę albo inne ćwiczenie. Zmieniają się one
i nic poza nimi: tydzień, który brał dawkę z poprzedniego, dostaje swoją dotychczasową, a zrobiony trening jest nie do
ruszenia. Przed zapisem straz() porównuje plan sprzed i po: ubył choć jeden wpis podopiecznego albo zmienił się trening,
którego nie było w zmianach = nie zapisuje się nic. Zapis idzie tylko na wersję przeczytaną przed chwilą; gdy ktoś zapisał
w międzyczasie (podopieczny skończył trening, laptop), czytam plan jeszcze raz i nanoszę zmiany na nowy.

Tą samą drogą idą nazwa, daty i dni planu (uklad, zmien_uklad, straz_ukladu), żeby bez laptopa dało się rozpisać cały plan
(Filip 2026-12-31: „czy jestem w stanie zrobić wszystko z poziomu telefonu, gdyby na przykład laptop mi padł”).
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
import re
import time
from datetime import date, datetime

from .training import (_EXEC_FIELDS, _STORE_KEY, _WYKONANIE_SESJI, _odloz_usuniete_dni, _pary_pozycji, _scal_plan, _wpisy, ensure_sessions,
                       item_has_content, item_weeks, litera_treningu, nazwa_dnia, new_id, normalize_slots, nr_tygodnia, poza_tygodniem,
                       rozpiska_pozycji, week_params, zapamietaj_nazwe)

DZIENNIK = "trener_telefon_zmiany"                 # ostatnie zmiany z telefonu: dzień przed i po, bez wyników
ILE_ZMIAN, ILE_ID, PROB = 10, 20, 12
_KRESKI = ("-", "–", "—")
_SEKCJE = ("Prep", "Plyo & Power", "Main")         # stoją w każdym treningu, także pustym: jest gdzie dopisać ćwiczenie
_NR = re.compile(r"(\d{1,2})\s*([a-h]?)")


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
    from .ui_training import _PV_SEKCJE, _pv_etykiety
    tyg, dni = range(1, _tygodni(p) + 1), []
    for nr, s in enumerate(ensure_sessions(p)):
        items = s.get("items") or []
        obecne = list(dict.fromkeys(it.get("section") or "Main" for it in items))
        kolej = sorted(dict.fromkeys([*obecne, *_SEKCJE]), key=_kolej)
        numery: dict = {}
        for sek in obecne:
            for wk in tyg:
                w_tyg = [(i, it) for i, it in enumerate(items) if (it.get("section") or "Main") == sek and not poza_tygodniem(it, wk)]
                numery.update({(i, wk): e for (i, _), e in zip(w_tyg, _pv_etykiety(w_tyg, sek))})
        dni.append({"sid": s["id"], "nazwa": nazwa_dnia(s, nr), "h": odcisk(s), "stop": [wk for wk in tyg if str(wk) in (s.get("done_weeks") or {})],
                    "sekcje": [{"k": x, "t": _PV_SEKCJE.get(x, (0, 0, x))[2]} for x in kolej],
                    "cw": [{"i": i, "n": it.get("exercise") or "", "sek": it.get("section") or "Main", "uw": it.get("note") or "",
                            "sl": str(it.get("slot") or "").strip(), "tp": it.get("tempo") or "",
                            "nr": [numery.get((i, wk), "") for wk in tyg],
                            "d": ["-" if poza_tygodniem(it, wk) else tekst(week_params(it, wk)) for wk in tyg],
                            "w": [wk for wk in tyg if str(wk) in _wpisy(it)]} for i, it in enumerate(items)]})
    return {"id": p.get("id", ""), "nazwa": p.get("name", ""), "tyg": [nr_tygodnia(p, wk) for wk in tyg], "dni": dni, "uklad": uklad(p)}


def _kolej(sek: str) -> int:
    from .ui_training import _TRK_KOLEJNOSC
    return _TRK_KOLEJNOSC.index(sek) if sek in _TRK_KOLEJNOSC else len(_TRK_KOLEJNOSC)


def _z_wynikami(s: dict) -> set:
    """Tygodnie, w których podopieczny coś już w tym dniu zrobił albo wpisał."""
    pola = [s[k] for k in _WYKONANIE_SESJI if isinstance(s.get(k), dict)] + [_wpisy(it) for it in [*(s.get("items") or []), *(s.get("removed_items") or [])]]
    return {int(wk) for x in pola for wk in x if str(wk).isdigit()} | {int(r["wk"]) for r in s.get("powtorki") or []} | ({1} if s.get("done_date") else set())


def uklad(p: dict) -> dict:
    """Nazwa, daty i dni planu; „min”: krótszy plan być nie może, bo w tym tygodniu są już wyniki."""
    dni = ensure_sessions(p)
    o = [p.get("name") or "", str(p.get("start_date") or "")[:10], _tygodni(p), [[s["id"], s.get("title") or ""] for s in dni]]
    return {"nazwa": o[0], "start": o[1], "tyg": o[2], "h": hashlib.md5(json.dumps(o, ensure_ascii=False).encode()).hexdigest()[:12],
            "min": max({1}.union(*map(_z_wynikami, dni))),
            "dni": [{"sid": s["id"], "n": nazwa_dnia(s, i), "ile": sum(bool(_n(it.get("exercise"))) for it in s.get("items") or []), "w": bool(_z_wynikami(s))}
                    for i, s in enumerate(dni)]}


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


def _nr_slotu(it: dict) -> tuple | None:
    m = _NR.fullmatch(str(it.get("slot") or "").strip().lower())
    return (int(m.group(1)), m.group(2)) if m else None


def _na_miejsce(items: list, it: dict) -> None:
    """Zmiana numeru przestawia ćwiczenie w najbliższe miejsce sekcji, w którym numery idą po kolei: reguła edytora na laptopie
    (naMiejsce w views/plan_panel/index.html). Reszta stoi."""
    sek, nr = lambda x: x.get("section") or "Main", _nr_slotu(it)
    byly = [x for x in items if sek(x) == sek(it)]
    i, inne = next(j for j, x in enumerate(byly) if x is it), [x for x in byly if x is not it]
    numery = lambda l: [n for x in l if (n := _nr_slotu(x))] or [nr]
    cel = next((j for d in range(len(byly)) for j in (i - d, i + d)
                if 0 <= j <= len(inne) and numery(inne[:j])[-1] <= nr <= numery(inne[j:])[0]), i) if nr else i
    kolej = iter([*inne[:cel], it, *inne[cel:]])
    items[:] = [next(kolej) if sek(x) == sek(it) else x for x in items]


def _z_numerem(s: dict, it: dict, nr: str, ruszone: set) -> None:
    ruszone.add((s["id"], 0))
    it["slot"] = nr
    _na_miejsce(s["items"], it)
    normalize_slots(s["items"])


def _tekst(x, ile: int) -> str:
    return " ".join(str(x if x is not None else "").split())[:ile]


def _tyg_opis(p: dict, tyg) -> str:
    return "Week " + ", ".join(str(nr_tygodnia(p, wk)) for wk in sorted(tyg))


def zmien(p: dict, zmiany: list, odciski: dict) -> tuple[set, list]:
    """Zmiany z telefonu w planie `p` (w miejscu) → (ruszone {(dzień, tydzień)}, opis). Jedna zmiana:
    {"sid", "i", "n", "tyg": {"3": {"d": "4 x 5 @ rpe 8"} | {"d": …, "n": inne ćwiczenie, "u": jego uwaga} | {"d": "-"}}, "uw": uwaga,
    "nr": numer („2b”), "tp": tempo} albo nowe ćwiczenie: {"sid", "nowe", "sek", "tyg": {"3": {"d": …}}, "uw", "nr", "tp"}.
    `odciski`: {dzień: odcisk}, na którym stoi telefon. (dzień, 0) w ruszonych = zmieniła się kolejność ćwiczeń w tym dniu."""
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
        if any(not 1 <= wk <= N or pusta(wk, k) for wk, k in tyg.items()) or not tyg and not {"uw", "nr", "tp"} & z.keys():
            raise Odmowa(400, "Wpisz dawkę")
        if z.get("nr") and not _NR.fullmatch(_tekst(z["nr"], 10).lower()):
            raise Odmowa(400, "Numer to liczba i litera, np. 2 albo 2b")
        for wk, k in tyg.items():
            if str(wk) in (s.get("done_weeks") or {}):
                raise Odmowa(409, f"{_nazwa(p, s)} · {_tyg_opis(p, [wk])} jest już zrobiony. Zrobionego treningu nie zmieniam.")
            inne = k["d"] in _KRESKI or k["n"] and _n(k["n"]) != _n(it and it.get("exercise"))
            if it is not None and inne and str(wk) in _wpisy(it):
                raise Odmowa(409, f"„{it.get('exercise')}” ma już wpisane wyniki: {_tyg_opis(p, [wk])}. Można zmienić samą dawkę.")
        cele.append((z, s, it, tyg))
    for z, s, it, tyg in cele:
        ruszone |= {(s["id"], wk) for wk in tyg}
        ile, nr = len(opis), re.sub(r"\s", "", _tekst(z.get("nr"), 10).lower())
        if it is not None and "nr" in z and nr != str(it.get("slot") or "").strip():
            opis.append(f"{it.get('exercise')}: numer {str(it.get('slot') or '').strip() or '–'} → {nr or '–'}")
            _z_numerem(s, it, nr, ruszone)         # przed zamianą: ćwiczenie na jeden tydzień wchodzi zaraz pod nim, z tym samym numerem
        nowe = (_nowe if it is None else _zmien_cwiczenie)(p, s, it, z, tyg, opis)
        if nowe is not None and nr:
            _z_numerem(s, nowe, nr, ruszone)
        opis[ile:] = [f"{_nazwa(p, s)} · {x}" for x in opis[ile:]]
    return ruszone, opis


def _nazwa(p: dict, s: dict) -> str:
    return f"Day {litera_treningu(s, ensure_sessions(p).index(s))}"


def _nowe(p: dict, s: dict, _, z: dict, tyg: dict, opis: list) -> dict:
    items, sek, nazwa = s.setdefault("items", []), _tekst(z.get("sek"), 40) or "Main", _tekst(z.get("nowe"), 80)
    if not nazwa or not tyg or all(k["d"] in _KRESKI for k in tyg.values()):
        raise Odmowa(400, "Wpisz nazwę i dawkę")
    it = {"slot": _slot(items, sek), "exercise": nazwa, "section": sek, "note": str(z.get("uw") or "").strip()[:500], "weeks": {}}
    if _tekst(z.get("tp"), 60):
        it["tempo"] = _tekst(z["tp"], 60)
    _wpisz(it, {wk: dawka(k["d"]) for wk, k in tyg.items()}, dict.fromkeys(range(1, _tygodni(p) + 1)))
    pod = [j + 1 for j, x in enumerate(items) if (x.get("section") or "Main") == sek] or [
        j for j, x in enumerate(items) if _kolej(x.get("section") or "Main") > _kolej(sek)][:1] or [len(items)]
    items.insert(pod[-1], it)
    opis.append(f"{_tyg_opis(p, tyg)}: dodane {nazwa}, {tekst(dawka(next(iter(tyg.values()))['d']))}")
    return it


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
    if "tp" in z and _tekst(z["tp"], 60) != (it.get("tempo") or "").strip():
        it["tempo"] = _tekst(z["tp"], 60)
        opis.append(f"tempo {stara}: {it['tempo'] or 'bez tempa'}")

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
    rowne = lambda k: sorted(stary[k]) == sorted(nowy[k]) if (k[0], 0) in ruszone else stary[k] == nowy[k]      # nowy numer przestawia, ale niczego nie zmienia
    if stary.keys() != nowy.keys() or any(not rowne(k) for k in stary if k not in ruszone or k in zrobione):
        raise Odmowa(409, "Zapis zmieniłby inny trening, więc nic nie zmieniłem")


# ── nazwa, daty i dni planu ──────────────────────────────────────────────────
def zmien_uklad(p: dict, u: dict) -> tuple[None, list]:
    """Nazwa, start, tygodnie i dni w planie `p` (w miejscu) → (None, opis). `u`: {"h": odcisk, na którym stoi telefon, "nazwa", "start", "tyg",
    "dni": [{"sid", "n": nazwa} albo {"n": nazwa nowego dnia, „” = kolejna litera}]}. Dzień z wynikami zostaje, a skrócić plan da się do tygodnia z wynikami."""
    from .dyktando import _dodaj_dzien, nowy_tytul
    bylo, sesje = uklad(p), ensure_sessions(p)
    if not isinstance(u, dict) or not isinstance(u.get("dni"), list) or not all(isinstance(x, dict) for x in u["dni"]):
        raise Odmowa(400, "Zły format")
    nazwa, start, tyg = _tekst(u.get("nazwa"), 80), _data(u.get("start")), _ile(u.get("tyg"), 52)
    zostaja = {str(x["sid"]): _tekst(x.get("n"), 40) for x in u["dni"] if x.get("sid")}
    if u.get("h") != bylo["h"] or zostaja.keys() - {s["id"] for s in sesje}:
        raise Odmowa(409, "Plan zmienił się w międzyczasie")
    if not nazwa or not start or not tyg or not u["dni"] or len(u["dni"]) > 14:
        raise Odmowa(400, "Wpisz nazwę planu" if not nazwa else "Wybierz datę startu" if not start else "Plan ma mieć od 1 do 52 tygodni" if not tyg
                     else "Plan musi mieć choć jeden trening" if not u["dni"] else "Za dużo treningów")
    if tyg < bylo["min"]:
        raise Odmowa(409, f"Week {nr_tygodnia(p, bylo['min'])} ma już wyniki podopiecznego, więc plan nie może się skończyć wcześniej.")
    opis = [f"{co}: {a} → {b}" for co, a, b in (("nazwa", bylo["nazwa"], nazwa), ("start", _dm(bylo["start"]), _dm(start)), ("tygodnie", bylo["tyg"], tyg)) if a != b]
    widac = {d["sid"]: d["n"] for d in bylo["dni"]}
    for d in bylo["dni"]:
        if d["sid"] not in zostaja and d["w"]:
            raise Odmowa(409, f"{d['n']} ma już wyniki podopiecznego, więc zostaje w planie.")
        if d["sid"] not in zostaja:
            opis.append(f"usunięty {d['n']}")
    powtorzone = len(sesje) - len({_n(x) for x in widac.values()})
    for s in sesje:                                # litera z kolejności zmieniłaby się po usunięciu wcześniejszego dnia: „Day C” zostaje „Day C”
        if len(zostaja) < len(sesje) and not (s.get("title") or "").strip():
            s["title"] = widac[s["id"]]
        if zostaja.get(s["id"]) and zostaja[s["id"]] != widac[s["id"]]:
            opis.append(f"{widac[s['id']]} → {zostaja[s['id']]}")
            s["title"] = zostaja[s["id"]]
    sesje = [s for s in sesje if s["id"] in zostaja]
    for x in u["dni"]:
        if not x.get("sid"):
            nowy = {"id": new_id(), "title": _tekst(x.get("n"), 40) or nowy_tytul(sesje), "items": [], "done_date": "", "pp_seed": True}
            try:
                _dodaj_dzien(sesje, nowy)
            except ValueError:
                raise Odmowa(400, f"„{nowy['title']}” miałby literę innego dnia. Nazwij go np. „{nowy_tytul(sesje)}”.") from None
            opis.append(f"dodany {nazwa_dnia(nowy, sesje.index(nowy))}")
    nazwy = [_n(nazwa_dnia(s, i)) for i, s in enumerate(sesje)]
    if len(nazwy) - len(set(nazwy)) > powtorzone:
        raise Odmowa(400, "Dwa dni nazywałyby się tak samo. Zmień jedną nazwę.")
    if not opis:
        raise Odmowa(400, "Nie ma czego zapisać")
    p.update(name=nazwa, start_date=start, weeks=tyg, sessions=sesje)
    return None, opis


def _dm(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}" if iso else "–"


def _data(x) -> str:
    try:
        d = date.fromisoformat(str(x))
    except ValueError:
        return ""
    return d.isoformat() if 2000 <= d.year <= 2100 else ""


def _ile(x, do: int) -> int:
    return x if isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= do else 0


def straz_ukladu(przed: dict, po: dict) -> None:
    """Ta sama straż, gdy zmienia się nazwa, daty albo dni: wpisy co do jednego, a w dniach, które zostają, nic poza tytułem."""
    bez = lambda d, *pola: {k: v for k, v in d.items() if k not in pola}
    a, b = ({s["id"]: s for s in ensure_sessions(x)} for x in (przed, po))
    tresc, wspolne, pola = lambda x: [w for w in wpisy(x) if w[-1] != "{}"], [x for x in a if x in b], ("name", "start_date", "weeks", "sessions", "usuniete_dni", "zmiany_tel")
    if tresc(przed) != tresc(po) or any(_z_wynikami(a[x]) for x in a if x not in b) or _tygodni(po) < uklad(przed)["min"]:
        raise Odmowa(409, "Zapis naruszyłby wpisane wyniki, więc nic nie zmieniłem")
    if bez(przed, *pola) != bez(po, *pola) or [x for x in b if x in a] != wspolne or any(bez(a[x], "title") != bez(b[x], "title") for x in wspolne):
        raise Odmowa(409, "Zapis zmieniłby w planie więcej niż trzeba, więc nic nie zmieniłem")


# ── zapis ────────────────────────────────────────────────────────────────────
def _bez_wynikow(s: dict) -> dict:
    s = {k: copy.deepcopy(v) for k, v in s.items() if k not in (*_WYKONANIE_SESJI, "removed_items")}
    for it in s.get("items") or []:
        it["weeks"] = {k: {a: b for a, b in (v or {}).items() if a not in _EXEC_FIELDS} for k, v in item_weeks(it).items()}
    return s


def _dziennik(wpis: dict) -> None:
    from . import store
    store.kv_scal(DZIENNIK, lambda d: {"zmiany": [*(z for z in (d or {}).get("zmiany") or [] if z["id"] != wpis["id"]), wpis][-ILE_ZMIAN:]})


def _zarys(p: dict, obok: dict) -> dict:
    """Nazwa, daty i dni planu do dziennika; ćwiczenia tylko z dni, których w `obok` nie ma."""
    ids = {s["id"] for s in ensure_sessions(obok)}
    return {**{k: p.get(k) for k in ("name", "start_date", "weeks")},
            "sessions": [{**_bez_wynikow(s), **({"done_date": ""} if "done_date" in s else {}), **({"items": []} if s["id"] in ids else {})} for s in ensure_sessions(p)]}


def _zapisz(pid: str, oid: str, moj, zrob, **do_dziennika) -> dict:
    """Odczyt → `zrob(plan)` → straz → zapis na tę samą wersję; przegrany wyścig = od początku. Zwraca zapisany plan.
    `zrob` oddaje (ruszone, opis); ruszone None = zmieniły się nazwa, daty albo dni."""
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
        if ruszone is None:
            _odloz_usuniete_dni(przed, po)
            straz_ukladu(przed, po)
            slad = {"uklad": True, "ruszone": [], "przed": _zarys(przed, po), "po": _zarys(po, przed)}
        else:
            straz(przed, po, ruszone)
            ids = {sid for sid, _ in ruszone} | {s["id"] for s, t in zip(ensure_sessions(przed), ensure_sessions(po)) if odcisk(s) != odcisk(t)}
            slad = {"ruszone": sorted(map(list, ruszone)), "przed": [_bez_wynikow(s) for s in ensure_sessions(przed) if s["id"] in ids],
                    "po": [_bez_wynikow(s) for s in ensure_sessions(po) if s["id"] in ids]}
        po["zmiany_tel"] = [*(przed.get("zmiany_tel") or []), oid][-ILE_ID:]
        # przed i po trafia do dziennika, zanim ruszę plan: „Cofnij” ma skąd wziąć poprzednią wersję
        _dziennik({"id": oid, "plan": pid, "kiedy": datetime.now().isoformat(timespec="minutes"), "opis": opis[:40], **slad, **do_dziennika})
        if store._zamien(_STORE_KEY, {**dane, "plans": [*plany[:nr], po, *plany[nr + 1:]]}):
            return po
    raise RuntimeError("magazyn zajęty")


def zapisz(pid: str, oid: str, zmiany: list, odciski: dict, moj) -> dict:
    return _zapisz(pid, oid, moj, lambda p: zmien(p, zmiany, odciski))


def zapisz_uklad(pid: str, oid: str, u: dict, moj) -> dict:
    return _zapisz(pid, oid, moj, lambda p: zmien_uklad(p, u))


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
        if z.get("uklad"):
            q, sa = _scal_plan(copy.deepcopy(z["przed"]), z["po"], copy.deepcopy(p)), {s["id"] for s in z["przed"]["sessions"]}
            if any(s["id"] not in sa and s.get("items") for s in ensure_sessions(p)):
                raise Odmowa(409, "W dodanym dniu są już ćwiczenia, więc go nie usunę")
            p.clear()
            p.update(q)
            return None, ["cofnięte: " + x for x in z["opis"]]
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

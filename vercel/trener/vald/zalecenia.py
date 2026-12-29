"""„Dla trenera”: kilka kafelków z tym, nad czym pracować — wniosek, test, z którego wyszedł, i metody.

Reguły i metody podyktował Filip (2026-12-25). Metody na siłę i ballistic są z `focus`
tabel DSI i EUR w app.py, zdanie o plyometrii z tabeli stref RSI. Z Natery (VALD Cheat Sheets)
są progi Ankle ISO push, kwadrant Knee ISO push i podział plyometrii w procentach, bez liczby
skoków. Wyniki i tabele norm są na stronach testów, tu tylko zalecenia.
Widok trenera: nie wchodzi do linku zawodnika ani do PDF.
"""
from __future__ import annotations

import logging

from .pt_dane import NAZWY, PLYO_NATERY, _PROG_ASYM, _rnd, deficyt_kolana

ZOLTY, CZERWONY, SZARY = "#f59e0b", "#ef4444", "#8a8f98"

# strefa EUR i DSI albo kwadrant Knee ISO push → kierunki pracy (S siła, B ballistic, P plyometria)
KIERUNEK = {"Inwersja / brak SSC": "P", "Poniżej normy": "PB", "Norma": "SB", "Wysoki – weryfikacja": "SB",
            "Ballistic deficit": "B", "Zbalansowany": "SB", "Strength deficit": "S",
            "deficyt siły": "S", "deficyt siły i RFD": "S", "deficyt RFD": "B", "bez deficytu": "B"}
KIERUNKI = {
    "S": ("siła maksymalna", ["back squat, trap bar albo klasyczny deadlift: 80–95 % 1RM, 3–6 powt."]),
    "B": ("szybka siła, ballistic", ["jump squats 30–40 % 1RM, high pull, hang clean: maks. prędkość"]),
    "P": ("plyometria, mechanika SSC", ["plyometria ekstensywna", "bez ciężkiej siły maksymalnej"])}
# strefa, która ma w swojej tabeli własne metody
METODY = {"Zbalansowany": {"S": ["ciężko 5–8RM: squat, deadlift, RDL"], "B": ["jump squats, rzuty", "trening kontrastowy"]},
          "Poniżej normy": {"P": ["plyometria fast i slow SSC", "siła w tle"]}}

# strefa RSI → poziom Natery (podział plyometrii); World class i High jak Well established
RSI_POZIOM = {"Low": 1, "Moderate": 2, "Well established": 3, "High": 3, "World class": 3}

LYDKA_SILA = ["ciężkie wspięcia na palce obunóż i jednonóż", "supramax ekscentryka na łydkę",
              "soleus calf raise", "yielding ISO i pushing ISO na staw skokowy"]
LYDKA_SZYBKOSC = ["plyometria", "calf raise z maks. intencją wspięcia",
                  "ankle ISO push z szybką intencją pchania"]

# asymetrie CMJ i Squat Jumpa: (id, wniosek, metryki, próg w %, metody). Koncentryka razem: P1 i P2
# mają te same metody co Concentric Impulse, każda dokłada tylko swój nacisk.
_CONC, _P1, _P2 = "Concentric Impulse", "P1 Concentric Impulse", "P2 Concentric Impulse"
_LAND = "Peak Landing Force"
_KROTKO = {"Eccentric Braking Impulse": "Braking", "Eccentric Impulse": "Eccentric",
           "Eccentric Deceleration Impulse": "Deceleration", _P1: "P1", _P2: "P2"}
ASYMETRIE = [
    ("ecc", "hamowanie", ("Eccentric Braking Impulse", "Eccentric Impulse", "Eccentric Deceleration Impulse"), 10,
     ["sprawdź zakresy stawu skokowego i biodra",
      "jednonóż: wolna ekscentryka, supramax ecc, deep tier plyo, landing soft"]),
    ("rfd", "szybka ekscentryka", ("Eccentric Deceleration RFD",), 15,
     ["sprawdź trend, to bardzo chwiejna metryka",
      "drop and catch, supramax ecc, landing soft i hard, oscylacje"]),
    ("fzv", "głęboki zakres", ("Force at Zero Velocity",), 10, ["metody pauzowane, deep tier plyo"]),
    ("conc", "", (_CONC, _P1, _P2), 10, None),
    ("land", "jakość lądowania", (_LAND,), 30, ["jednonóż i obunóż: soft i hard landings", "bounds with landing"]),
]
# asymetria siły według tego, co bada test (Filip: Ankle ISO push to łydka, Knee ISO push to siła
# wzorca push kolana). Metody z jego planów: do tej reguły nie podał własnych.
SILA_PROG = 10
SILA = [("lydka", "łydka", [("RSAIP", "pfbw")], LYDKA_SILA),
        ("push", "wzorzec push kolana", [("RSKIP", "pfbw"), ("IMTP", "a:Peak Force"), ("ISOSQT", "a:Peak Force")],
         ["jednonóż: Bulgarian split squat, split squat", "leg ext, leg ext supramax"]),
        ("hamstring", "hamstring", [("SLHNTI", "pfmax"), ("SLHNNI", "pfmax")], ["SL RDL, leg curl jednonóż, leg curl supramax"]),
        ("bark", "bark", [("SHLDISOI", "pfkg"), ("SHLDISOY", "pfkg"), ("SHLDISOT", "pfkg")],
         ["ISO shoulder hold, literki Y T W"])]
# asymetria w skokach: czego brakuje, żeby sprawdzić, czy stoi za nią deficyt siły
DO_SPRAWDZENIA = [("Knee extension force test", ()), ("Knee flexion force test", ("SLHNTI", "SLHNNI")),
                  ("siła we wzorcu push: IMTP, Knee ISO push albo squat push", ("IMTP", "RSKIP", "ISOSQT"))]
ROZWIN = "warto rozwinąć assessment o testy siły"      # gdy nie ma ani Knee ISO push, ani IMTP
# w nawiasie przy zaleceniu stoi nazwa testu z jego zakładki (Filip: „zawsze dopisek, z czego wyszło”)
ANKLE, KNEE = NAZWY["RSAIP"][3], NAZWY["RSKIP"][3]


def _wiersz(t: dict | None, id_: str) -> dict:
    return next((w for w in (t or {}).get("wiersze", []) if w["id"] == id_), {})


def _ostatni(testy: dict, v: dict | None, *typy: str) -> str | None:
    """Ostatni dzień z wynikiem; dni, w których na platformie stał ktoś inny, się nie liczą."""
    obce = {d for typ in typy for d in (testy.get(typ) or {}).get("inna_masa") or []}
    return max((d for d, x in (v or {}).items() if x is not None and d not in obce), default=None)


def _strefa(dane: dict, w: dict, *typy: str) -> tuple | None:
    """(dzień, nazwa strefy, zdanie z jej tabeli) ostatniego wyniku."""
    d = _ostatni(dane["testy"], w.get("strefa"), *typy)
    if not d:
        return None
    z = next(z for z in dane["strefy"][w["strefy"]] if z["name"] == w["strefa"][d])
    return d, z["name"], z.get("krotko") or ""


def _wn(id_: str, t: str, z, praca=()) -> dict:
    return {"id": id_, "t": t, "z": list(z), "praca": list(praca)}


def _kafel(id_: str, nazwa: str, kolor: str, wn: list, uwaga: str = "") -> dict:
    return {"id": id_, "nazwa": nazwa, "uwaga": uwaga, "kolor": kolor, "wn": wn}


def _slabsza(v: list) -> str:
    """Noga (ręka) z niższym wynikiem; pusto, gdy metryki wskazują różne strony."""
    return "słabsza prawa" if max(v) < 0 else "słabsza lewa" if min(v) > 0 else ""


def _mocniej(v: list) -> str:
    """Lądowanie: większa siła to noga, na którą spada więcej, a nie ta silniejsza."""
    return "mocniej na lewą" if max(v) < 0 else "mocniej na prawą" if min(v) > 0 else ""


def _kierunek(g: list, uwaga: str) -> dict | None:
    """EUR, DSI i Knee ISO push razem (g: test, strefa): przy każdym kierunku testy, które na niego
    wskazują, i metody. Gdy dwa testy nie mają wspólnego kierunku, stoją oba i decyduje trener."""
    g = [(n, stan, KIERUNEK[stan]) for n, stan in g if stan in KIERUNEK]
    wn = []
    for x in dict.fromkeys("".join(na for _, _, na in g)):
        t, metody = KIERUNKI[x]
        wn.append(_wn(x, t, [n + (f": {stan}" if n == KNEE else "") for n, stan, na in g if x in na],
                      next((METODY[stan][x] for _, stan, _ in g if x in METODY.get(stan, {})), metody)))
    wn.sort(key=lambda q: -len(q["z"]))         # najpierw to, na co wskazuje więcej testów
    if any(not set(a) & set(b) for _, _, a in g for _, _, b in g):
        uwaga = uwaga or "testy się różnią"
    return _kafel("kierunek", "Kierunek", SZARY, wn, uwaga) if wn else None


def _koncentryka(ponad: set) -> tuple:
    p1, p2 = _P1 in ponad, _P2 in ponad
    return ("pierwsza i druga faza koncentryki" if p1 and p2 else "druga faza koncentryki" if p2
            else "pierwsza faza koncentryki" if p1 else "koncentryka",
            (["praca z głębszego zakresu"] if p1 else []) + (["praca nad wyprostem kolana"] if p2 else [])
            + ["jednonóż, nacisk na koncentrykę: box squat, pin squat", "czworogłowy: leg ext, leg ext supramax"]
            + (["skoki pauzowane i z boxa: SL step up jump, box jump, SL box jump"] if p2 else []))


def dla_trenera(dane: dict) -> dict:
    """Zalecenia to dodatek: błąd w nich nie zabiera wyników, tylko chowa sekcję."""
    try:
        return _zalecenia(dane)
    except Exception:
        logging.getLogger("vald.pt").exception("zalecenia: %s", (dane.get("osoba") or {}).get("nazwa"))
        return {"kafle": [], "ok": []}


def _zalecenia(dane: dict) -> dict:
    """{"kafle": to, nad czym pracować, po kolei: kierunek (EUR, DSI, Knee ISO push) → łydka →
    plyometria → asymetrie CMJ i Squat Jumpa → asymetria siły → brakujące testy; "ok": co jest w porządku}."""
    testy, plec = dane["testy"], dane["osoba"].get("plec")
    kafle, ok = [], []

    g, uwaga = [], ""                           # (test, strefa)
    for w in dane["wskazniki"]:                 # EUR, a gdy jest IMTP — DSI
        s = _strefa(dane, w, *(("CMJ", "SJ") if w["id"] == "eur" else ("IMTP",)))
        if not s:
            continue
        g.append((w["nazwa"], s[1]))
        if s[1] == "Invalid":
            uwaga = "powtórz IMTP po familiaryzacji"
        elif w["id"] == "eur":                  # Squat Jump sprawdzony na krzywej: False = każda próba z dipem
            czysty = (w.get("czysty") or {}).get(s[0])
            uwaga = "powtórz SJ bez dipu" if czysty is False else \
                "sprawdź SJ na krzywej" if czysty is None and s[1].startswith("Wysoki") else ""
    kw = (testy.get("RSKIP") or {}).get("kwadrant")     # tylko mężczyźni
    d = _ostatni(testy, {**kw["L"], **kw["P"]}, "RSKIP") if kw else None
    if d:
        g.append((KNEE, deficyt_kolana([kw[s][d] for s in "LP" if kw[s].get(d)])))
    rsi = None                                  # RSI: nowszy z testów, przy tym samym dniu Hop Test
    for typ in ("HJ", "DJ"):
        s = _strefa(dane, _wiersz(testy.get(typ), "rsi"), typ) if plec else None
        if s and (rsi is None or s[0] > rsi[0]):
            rsi = (*s, "RSI " + testy[typ]["skrot"])
    if rsi and rsi[1] in ("High", "World class") and any("P" in KIERUNEK.get(stan, "") for _, stan in g):
        uwaga = uwaga or "RSI już wysoki"       # EUR mówi o wolnym SSC, RSI o szybkim
    kafle.append(_kierunek(g, uwaga))

    asym = {}                                   # siła lewa / prawa: ostatni wynik każdego testu
    for id_, _, lista, _ in SILA:
        for typ, wiersz in lista:
            w = _wiersz(testy.get(typ), wiersz)
            v = w.get("as") or w.get("v") or {}
            d = _ostatni(testy, v, typ)
            if d:
                asym.setdefault(id_, []).append({"id": typ, "n": testy[typ]["skrot"], "v": v[d], "dec": 1})
    zle = {id_: [x for x in l if _rnd(abs(x["v"]), 1) > SILA_PROG] for id_, l in asym.items()}
    rowno = [x["n"] for id_, l in asym.items() for x in l if x not in zle[id_]]

    poziomy, wn = [], []                        # poziomy: (poziom Natery, z czego)
    w = _wiersz(testy.get("RSAIP"), "pfbw")
    d = _ostatni(testy, w.get("poziom"), "RSAIP")
    if d:
        f = _wiersz(testy["RSAIP"], "f100")
        sila, szybkosc = (all(_rnd(x[s][d], x["dec"]) >= x["cel"] for s in "LP" if x[s].get(d) is not None) for x in (w, f))
        bez = any(w[s].get(d) is not None and f[s].get(d) is None for s in "LP")     # zły start: siły w 100 ms nie ma
        if not (bez and rsi and w["poziom"][d] > 1):                # Level 2 czy 3 rozstrzyga siła w 100 ms, bez niej zostaje RSI
            poziomy.append((max(1, w["poziom"][d]), ANKLE))
        if not sila:
            wn.append(_wn("stan", "najpierw siła", [ANKLE], LYDKA_SILA))
        elif not szybkosc:
            wn.append(_wn("stan", "siła jest, brakuje szybkości", [ANKLE], LYDKA_SZYBKOSC))
        elif bez:
            wn.append(_wn("stan", "siła jest, szybkość do powtórki", [ANKLE]))
        else:
            ok.append(_wn("lydka", "łydka silna i szybka", [ANKLE]))
        if zle.get("lydka"):
            wn.append(_wn("lp", "asymetria, " + _slabsza([x["v"] for x in zle["lydka"]]), zle["lydka"], LYDKA_SILA if sila else ()))
        if wn:
            kafle.append(_kafel("lydka", "Łydka", CZERWONY if not sila or zle.get("lydka") else ZOLTY, wn))

    if rsi:
        poziomy.insert(0, (RSI_POZIOM[rsi[1]], rsi[3]))
    if poziomy:                                 # dwa testy o plyometrii: liczy się niższy poziom
        poziom = min(p for p, _ in poziomy)
        zdanie = [] if not rsi else [rsi[2]] if RSI_POZIOM[rsi[1]] == poziom else [f"RSI {rsi[1]}, ale najpierw łydka"]
        kafle.append(_kafel("plyo", "Plyometria", SZARY, [
            {"id": "podzial", "plyo": list(PLYO_NATERY[poziom]), "z": [z for p, z in poziomy if p == poziom], "praca": zdanie}]))

    # ostatni CMJ, a z nim Squat Jump z tego samego dnia albo nowszy
    skoki, zle_skoki = [], []                   # zle_skoki: testy z asymetrią ponad progiem, bez lądowania
    for typ in ("CMJ", "SJ"):
        d = _ostatni(testy, dict.fromkeys((testy.get(typ) or {}).get("dni", []), 1), typ)
        if d and (not skoki or d >= skoki[0][1]):
            skoki.append((typ, d, {w["nazwa"]: w["v"].get(d) for w in testy[typ]["wiersze"] if w["typ"] == "asym"}))
    for id_, t, metryki, prog, metody in ASYMETRIE:
        ponad = [(typ, m, a[m]) for typ, _, a in skoki for m in metryki
                 if a.get(m) is not None and _rnd(abs(a[m]), 1) > prog]
        if not ponad:
            continue
        if metody is None:
            t, metody = _koncentryka({m for _, m, _ in ponad})
        # w nawiasie pełna nazwa raz, dalej samo P1, P2, Deceleration
        z = [{"id": f"{typ} {m}", "v": v, "dec": 1, "n": " ".join(filter(None, (
            typ if typ == "SJ" else "", _KROTKO.get(m, "") if i else m)))} for i, (typ, m, v) in enumerate(ponad)]
        gdzie, v = list(dict.fromkeys(typ for typ, _, _ in ponad)), [v for _, _, v in ponad]
        if id_ != "land":                       # lądowanie to jakość ruchu, nie powód do szukania deficytu siły
            zle_skoki += [typ for typ in gdzie if typ not in zle_skoki]
        kafle.append(_kafel(id_, "Asymetria " + " i ".join(gdzie), CZERWONY, [_wn("t", t, z, metody)],
                            (_mocniej if id_ == "land" else _slabsza)(v)))
    if skoki and not zle_skoki and all(_rnd(abs(a.get(_LAND) or 0), 1) <= _PROG_ASYM[_LAND] for _, _, a in skoki):
        ok.append(_wn("skoki", "skoki bez asymetrii", [typ for typ, _, _ in skoki]))

    wn = [_wn(id_, f"{t}, {_slabsza([x['v'] for x in zle[id_]])}".rstrip(", "), zle[id_], metody)
          for id_, t, _, metody in SILA if id_ != "lydka" and zle.get(id_)]
    if wn:
        kafle.append(_kafel("sila", "Asymetria siły", CZERWONY, wn))
    if rowno:
        ok.append(_wn("sila", "pełna symetria siły", rowno))

    brak = [n for n, typy in DO_SPRAWDZENIA if zle_skoki and not any(testy.get(t) for t in typy)]
    if brak:
        skad = "asymetria " + " i ".join(sorted(zle_skoki))
        kafle.append(_kafel("testy", "Brakujące testy", ZOLTY, [
            _wn("t", "sprawdź, czy to deficyt siły", [skad], brak) if any(testy.get(t) for t in ("RSKIP", "IMTP", "ISOSQT"))
            else _wn("t", ROZWIN, [skad, "brak Knee ISO push i IMTP"], brak)]))
    return {"kafle": [k for k in kafle if k], "ok": ok}

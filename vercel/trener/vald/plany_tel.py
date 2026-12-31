"""Praca z samego telefonu (Filip 2026-12-31: „czy jestem w stanie zrobić wszystko z poziomu telefonu, gdyby na przykład laptop
mi padł”): link podopiecznego, kolejny blok, kopia i pusty plan, plan z wklejonej rozpiski, film do ćwiczenia, nowa osoba
i „Do zrobienia”.

Liczą i zapisują te same funkcje co na laptopie (training, dyktando, profiles, todos). Każda prośba ma numer nadany przez telefon:
wysłana drugi raz, bo odpowiedź nie dotarła, nie robi drugiego planu ani drugiego zadania. Zmiany w planie, który już jest,
idą przez zmiany_tel.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, timedelta

from . import zmiany_tel
from .training import (_STORE_KEY, _kosz_load, _kosz_save, _z_linkiem, copy_plan_to_athlete, daty_planu, duplicate_as_next_block,
                       ensure_sessions, folder_osoby, get_all_plans, get_or_create_share_token, is_current, kosz_plany, nazwa_dnia, new_id,
                       next_block_name, plan_end, restore_plan, upsert_plan)
from .zmiany_tel import Odmowa, _data, _ile, _tekst

ADRES = "https://athlete-lab-app.vercel.app"
PODOPIECZNY = "Podopieczny"                        # tak nazywa się osoba w tekście dla Claude: nazwisko nie wychodzi z apki


def _numer(c: dict) -> str:
    """Numer nowego planu albo zadania: początek numeru prośby."""
    if not re.fullmatch(r"[0-9a-f]{20,60}", str(c.get("id") or "")):
        raise Odmowa(400, "Zły format")
    return c["id"][:10]


def _kto(shell, nazwa) -> str:
    kto = shell._osoba(_tekst(nazwa, 80))
    if not kto or kto not in {r["name"] for r in shell.build_data("start")["roster"]}:
        raise Odmowa(404, "Nie ma tej osoby na liście")
    return kto


def _moj(shell, pid) -> dict:
    p = next((x for x in shell._plany_trenera(get_all_plans()) if x.get("id") == str(pid or "")), None)
    if p is None:
        raise Odmowa(404, "Nie ma już tego planu")
    return p


# ── link podopiecznego ───────────────────────────────────────────────────────
def link(shell, pid) -> dict:
    """Link osoby, do której należy plan; „” gdy jeszcze żadnego nie ma."""
    p = _moj(shell, pid)
    tok = (p.get("share_token") or "").strip() or next((x["share_token"] for x in _z_linkiem(p)), "")
    return {"link": f"{ADRES}/?plan={tok}" if tok else ""}


def zrob_link(shell, c: dict) -> dict:
    return {"link": f"{ADRES}/?plan={get_or_create_share_token(_moj(shell, c.get('plan')))}"}


# ── nowy plan ────────────────────────────────────────────────────────────────
def _start(plany: list) -> str:
    """Dzień po ostatnim planie osoby, a gdy to już minęło, najbliższy poniedziałek."""
    dzis = date.today()
    po = max((k for p in plany if (k := plan_end(p))), default=dzis - timedelta(days=1)) + timedelta(days=1)
    return (po if plany and po >= dzis else dzis + timedelta(days=-dzis.weekday() % 7)).isoformat()


def _nastepna(nazwa: str, zajete: set) -> str:
    nazwa = next_block_name(nazwa)
    while nazwa in zajete:
        nazwa = next_block_name(nazwa)
    return nazwa


def _plany_osoby(shell, kto: str) -> list:
    """Od najnowszego."""
    from . import roster
    return roster.profil(kto, shell._plany_trenera(get_all_plans()))["plans"]


def formularz(shell, nazwa: str) -> dict:
    """Ekran „Nowy plan”: z czego może powstać i podpowiedziane nazwa, start i tygodnie."""
    kto, wszystkie = _kto(shell, nazwa), shell._plany_trenera(get_all_plans())
    swoje, tyg, dzis = _plany_osoby(shell, kto), lambda p: max(int(p.get("weeks") or 4), 1), date.today().isoformat()
    starty = [(str(p.get("start_date") or ""), is_current(p)) for p in swoje if shell._ile_treningow(p)]          # kiedy zobaczy nowy: jak wybiera link (_plan_zawodnika)
    zajete, opis = {p.get("name") for p in swoje}, lambda p: {"id": p["id"], "n": p.get("name") or "", "k": daty_planu(p), "tyg": tyg(p), "dni": len(ensure_sessions(p))}
    nowa = _nastepna(swoje[0].get("name") or kto, zajete) if swoje else f"{kto} 1.0"
    return {"kto": kto, "nazwa": nowa, "start": _start(swoje), "trwa": max((s for s, trwa in starty if trwa), default=""),
            "potem": min((s for s, _ in starty if s > dzis), default=""),
            "bloki": [{**opis(p), "nazwa": _nastepna(p.get("name") or kto, zajete)} for p in swoje if shell._ile_treningow(p)],
            "kopie": [{**opis(p), "kto": p.get("athlete") or ""} for p in sorted(wszystkie, key=lambda p: str(p.get("start_date") or p.get("created") or ""), reverse=True)
                      if shell._ile_treningow(p)]}


def nowy_plan(shell, c: dict) -> dict:
    """„Utwórz plan”: kolejny blok, kopia innego planu albo pusty; wszystko jednym zapisem."""
    pid, kto, skad = _numer(c), _kto(shell, c.get("kto")), c.get("skad")
    if any(p.get("id") == pid for p in get_all_plans()):
        return {"plan": pid, "byl": True}              # już jest, tylko odpowiedź nie dotarła do telefonu
    if any(p.get("id") == pid for p in kosz_plany()):
        raise Odmowa(409, "Ten plan jest już usunięty")
    nazwa, start, tyg, dni = _tekst(c.get("nazwa"), 80), _data(c.get("start")), _ile(c.get("tyg"), 52), _ile(c.get("dni"), 7)
    if not nazwa or not start or not tyg or skad not in ("blok", "kopia", "pusty") or skad == "pusty" and not dni:
        raise Odmowa(400, "Wpisz nazwę planu" if not nazwa else "Wybierz datę startu" if not start else "Plan ma mieć od 1 do 52 tygodni" if not tyg else "Zły format")
    z = _moj(shell, c.get("z")) if skad != "pusty" else {}
    if skad == "blok" and (z.get("athlete") or "").strip() != kto:
        raise Odmowa(400, "To plan innej osoby")
    shell._przypisz_zawodnika(kto)
    pola = {"id": pid, "name": nazwa, "start_date": start, "weeks": tyg, "created": datetime.now().isoformat(timespec="seconds")}
    if skad == "blok":
        duplicate_as_next_block(z, **pola, group=(z.get("group") or "").strip())
    elif skad == "kopia":
        copy_plan_to_athlete(z, kto, date.fromisoformat(start), **pola)
    else:
        upsert_plan({**pola, "athlete": kto, "group": folder_osoby(kto),
                     "sessions": [{"id": new_id(), "title": "", "items": [], "done_date": "", "pp_seed": True} for _ in range(dni)]})
    return {"plan": pid}


def usun_plan(shell, c: dict) -> dict:
    """Plan bez wyników idzie do kosza, tak jak na laptopie; z wynikami zostaje, także gdy wpis wejdzie w tej samej chwili."""
    from . import store
    pid = str(c.get("plan") or "")
    for _ in range(zmiany_tel.PROB):
        store.invalidate(_STORE_KEY)
        dane = store.kv_get(_STORE_KEY) or {}
        p = next((x for x in shell._plany_trenera(dane.get("plans") or []) if x.get("id") == pid), None)
        if p is None:
            if any(x.get("id") == pid for x in shell._plany_trenera(kosz_plany())):
                return {"usuniety": pid}
            raise Odmowa(404, "Nie ma już tego planu")
        if any(zmiany_tel._z_wynikami(s) for s in [*ensure_sessions(p), *(p.get("usuniete_dni") or [])]):
            raise Odmowa(409, "W tym planie są już wyniki podopiecznego, więc zostaje.")
        _kosz_save([*(x for x in _kosz_load() if x.get("id") != pid), {**copy.deepcopy(p), "_usuniety": date.today().isoformat()}])      # kopia przed usunięciem
        if store._zamien(_STORE_KEY, {**dane, "plans": [x for x in dane["plans"] if x.get("id") != pid]}):
            return {"usuniety": pid}
    raise RuntimeError("magazyn zajęty")


def przywroc_plan(shell, c: dict) -> dict:
    pid = str(c.get("plan") or "")
    if not any(p.get("id") == pid for p in shell._plany_trenera(get_all_plans())) and not (
            any(p.get("id") == pid for p in shell._plany_trenera(kosz_plany())) and restore_plan(pid)):
        raise Odmowa(404, "Tego planu nie ma już w koszu")
    return {"plan": pid}


# ── plan z wklejonej rozpiski ────────────────────────────────────────────────
def _przydomek(plany: list, kto: str) -> str:
    """Jak plany osoby nazywają się przed numerem: „Jan Testowy” z „Jan Testowy 3.0”."""
    return next((x for p in plany if (x := re.sub(r"\s*\d+(\.\d+)?\s*$", "", p.get("name") or "").strip())), kto)


def instrukcja(shell, nazwa: str) -> dict:
    """Tekst do zwykłej apki Claude: reguły rozpisywania, nazwy z Bazy i ostatni plan osoby, bez jej nazwiska."""
    from . import claude_plan, dyktando, exlib
    kto = _kto(shell, nazwa)
    plany = [p for p in _plany_osoby(shell, kto) if shell._ile_treningow(p)]
    tekst = claude_plan.system([e["name"] for e in exlib.exercises()], [PODOPIECZNY]).replace("przyjmij dzisiejszą", f"przyjmij {_start(plany)}")
    if plany:
        nr = re.search(r"\s*\d*(\.\d+)?\s*$", plany[0].get("name") or "").group()
        tekst += "\n\nOSTATNI PLAN (następny dostaje w nazwie kolejny numer):\n\n" + dyktando.plan_do_tekstu(
            {**plany[0], "athlete": PODOPIECZNY, "name": f"{PODOPIECZNY}{nr}", "group": ""})
    return {"tekst": tekst + "\n\nPlan oddawaj w bloku kodu, żebym kopiował go jednym dotknięciem. Jeśli to jasne, odpisz tylko: „Dyktuj”."}


def _rozpiska(shell, c: dict) -> tuple[dict, list, list]:
    """(rozpiska, nazwy bez pewnego dopasowania, uwagi do pokazania) z wklejonego tekstu; plan zawsze dla osoby, u której go wklejono."""
    from . import claude_plan, dyktando as dk, exlib
    # z apki Claude wkleja się cała wiadomość: plan stoi w bloku kodu, a zaznaczona palcem lista ma kropki zamiast myślników
    kto, tekst = _kto(shell, c.get("kto")), re.sub(r"(?m)^\s*[•*–]\s+", "- ", str(c.get("tekst") or ""))
    blok = re.search(r"```\w*\n(\s*plan:.*?)```", tekst, re.S | re.I)
    try:
        dane = dk.parsuj_dyktando(blok.group(1) if blok else claude_plan.wyciagnij_blok(tekst) or tekst)
    except Exception as e:  # noqa: BLE001 — wklejone bywa cokolwiek
        raise Odmowa(400, f"Nie rozumiem tego zapisu: {e}") from None
    p, uwagi, plany = dane["plan"], [], _plany_osoby(shell, kto)
    czyj = dk.osoba(p["athlete"])
    if czyj and czyj.lower() not in (kto.lower(), PODOPIECZNY.lower()):
        uwagi.append(f"W rozpisce jest „{czyj}”, a plan trafi do: {kto}.")
    p["athlete"], p["name"] = kto, re.sub(rf"\b{PODOPIECZNY}\b", lambda _: _przydomek(plany, kto), _tekst(p["name"], 80), flags=re.I)
    p["start"] = p["start"] or _start(plany)
    if not p["name"] or not any(t["items"] for t in dane["treningi"]):
        raise Odmowa(400, "Brakuje nazwy planu w pierwszej linii" if not p["name"] else "Nie widzę tu żadnego ćwiczenia")
    nazwy, al, wybory, pytania = [e["name"] for e in exlib.exercises()], dk.aliasy(), c.get("wybory") if isinstance(c.get("wybory"), dict) else {}, {}
    for t in dane["treningi"]:
        w_dniu = dk.cwiczenia_dnia(dane, t)
        for it in dk.rozstrzygnij(t["items"], nazwy, al, w_dniu):
            if it["pewnosc"] >= .999:
                continue
            wybor = wybory.get(it["tekst"].lower())
            if wybor == "":
                it["nowe"] = True
            elif wybor in nazwy or wybor and dk.intensywnosc(str(wybor))[0] in nazwy:
                it["wskazana"] = wybor                 # ta sama droga co na laptopie: zapis utrwala to jako alias
            else:
                pytania.setdefault(it["tekst"].lower(), {"t": it["tekst"], "k": [n for n, _ in it["kandydaci"]][:5]})
        dk.rozstrzygnij(t["items"], nazwy, al, w_dniu)
    return dane, list(pytania.values()), uwagi


def _tygodniami(dawki: list) -> list[str]:
    """Dawki tydzień po tygodniu: puste miejsce znaczy „jak tydzień wcześniej”, więc bez niego dawka z Week 4 wyglądała na Week 2."""
    out: list[str] = []
    for d in dawki:
        out.append(d or (out[-1] if out else "–"))
    return out if any(dawki) else []


def wklejone(shell, c: dict) -> dict:
    """„Sprawdź” i „Utwórz plan” przy wklejonej rozpisce. Bez `zapisz` tylko pokazuje, co z niej wyjdzie."""
    from . import dyktando as dk
    dane, pytania, uwagi = _rozpiska(shell, c)
    p, jest = dane["plan"], dk.istniejacy_plan(dane["plan"]["athlete"], dane["plan"]["name"])
    if c.get("zapisz") and not pytania:
        p["prosba"] = _numer(c)
        try:
            return {"plan": dk.zapisz_plan(dane)["id"]}
        except ValueError as e:
            raise Odmowa(409, str(e)[:1].upper() + str(e)[1:]) from None
    tyg = max(int((jest or p).get("weeks") or 4), dane["od_tygodnia"])
    if jest is not None and dane["od_tygodnia"]:
        uwagi.append(f"Dopiszę dawki od Week {dane['od_tygodnia']}. Wcześniejsze tygodnie i wyniki zostają.")
    elif jest is not None:
        uwagi.append("Ten plan już jest: dopiszę do niego nowe dni, a w tych, które już ma, podmienię rozpiskę.")
    return {"nazwa": p["name"], "k": daty_planu({"start_date": (jest or {}).get("start_date") or p["start"], "weeks": tyg}), "tyg": tyg, "jest": jest is not None,
            "pytania": pytania, "uwagi": uwagi, "dawki": dk.dawki_do_sprawdzenia(dane),
            "dni": [{"n": nazwa_dnia(t, i), "cw": [{"n": it["nazwa"] if it["pewnosc"] >= .999 else it["tekst"], "nr": it["slot"], "sek": it["section"],
                                                    "d": _tygodniami(it["dawki_norm"][max(dane["od_tygodnia"] - 1, 0):]), "zle": it["pewnosc"] < .999,
                                                    "uw": " · ".join(x for x in (it.get("tempo"), it.get("note")) if x)} for it in t["items"]]}
                    for i, t in enumerate(dane["treningi"])]}


# ── osoba i „Do zrobienia” ───────────────────────────────────────────────────
def nowa_osoba(shell, c: dict) -> dict:
    from . import coaches, profiles
    nazwa = _tekst(c.get("nazwa"), 60)
    if len(nazwa) < 2:
        raise Odmowa(400, "Wpisz imię i nazwisko")
    jest, trener = shell._osoba(nazwa), coaches.current()
    if jest and jest in profiles.hidden_names():       # dodana od nowa wraca na listę ze swoim profilem
        profiles.set_hidden(jest, False)
        profiles.set_coach(jest, trener)
    elif jest:
        return {"osoba": _kto(shell, jest), "byla": True}
    else:
        profiles.save_profile(nazwa, coach=trener)
    return {"osoba": jest or nazwa}


def zadanie(shell, c: dict) -> dict:
    """Nowa pozycja „Do rozpisania” albo odhaczenie („zrobione”: numer, „tak”: nie = z powrotem na listę)."""
    from . import coaches, todos
    if "zrobione" in c:
        zad = str(c["zrobione"])
        if not any(t.get("id") == zad for t in todos.list_todos(include_done=True, coach=coaches.current())):
            raise Odmowa(404, "Nie ma już tego zadania")
        todos.set_done(zad, c.get("tak") is not False)
        return {}
    osoba, co, kiedy = _tekst(c.get("kto"), 60), _tekst(c.get("co"), 120), str(c.get("kiedy") or "")
    if not (osoba or co) or kiedy and not _data(kiedy):
        raise Odmowa(400, "Wpisz, kto albo co" if not (osoba or co) else "Wybierz datę")
    todos.add_todo(osoba=shell._osoba(osoba) or osoba, plan=co, due=kiedy, coach=coaches.current(), tid=_numer(c))
    return {}


# ── film ćwiczenia ───────────────────────────────────────────────────────────
_YT = re.compile(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:\S*&)?v=|(shorts)/|live/|embed/))([\w-]{11})(?![\w-])", re.I)


def film(shell, c: dict) -> dict:
    """Link z YouTube do ćwiczenia bez filmu (Filip 2026-12-31: „mam linki do ćwiczeń z tej bazy”). Nieznane ćwiczenie wchodzi z nim do Bazy
    jako „Nieprzypisane”, tak samo jak z edytora na laptopie (exlib.sync_from_plan). Filmu, który już jest, nie podmieniam; poprawić albo
    zdjąć (pusty link) da się tylko ten, który ten telefon sam dodał: podaje go w „zamiast”."""
    from . import exlib
    nazwa, link, zamiast = exlib._INTENSYWNOSC.sub("", str(c.get("nazwa") or "").strip()[:120]), str(c.get("url") or "").strip(), str(c.get("zamiast") or "")
    m = _YT.search(link)
    if not nazwa or not m and (link or not zamiast):
        raise Odmowa(400, "Wpisz nazwę ćwiczenia" if not nazwa else "To nie jest link do filmu z YouTube")
    url = f"https://www.youtube.com/{'shorts/' if m.group(1) else 'watch?v='}{m.group(2)}" if m else ""
    jest = exlib.film(exlib.url_map(), nazwa)
    if jest and jest != zamiast:
        return {"nazwa": nazwa, "film": jest, "byl": True}
    dane = exlib._load_all()
    e = next((x for x in dane["exercises"] if (x.get("name") or "").strip().lower() == nazwa.lower()), None)
    if e is None and url:
        e = {"id": new_id(), "name": nazwa, "cat": "Nieprzypisane", "sub": ""}
        dane["exercises"].append(e)
    if e is not None and (e.get("url") or "") != url:
        e["url"] = url
        exlib._save_all(dane)
    return {"nazwa": nazwa, "film": url}


# ── kopia dnia ───────────────────────────────────────────────────────────────
KOPIE, ILE_KOPII = "trener_telefon_kopie", 14        # spis {miejsce: data}; sama kopia leży obok, pod trener_telefon_kopie_<miejsce>


def jest_kopia() -> bool:
    from . import store
    return date.today().isoformat() in (store.kv_get(KOPIE) or {}).values()


def kopia(shell=None, c: dict | None = None) -> dict:
    """Raz dziennie plany z wynikami, Baza i profile odłożone obok, na 14 miejsc po kolei. Kopię na dysku robi tylko laptop
    (store.kopia_dnia), a on bywa wyłączony przez cały wyjazd (Filip 2026-12-31). Chroni przed złą zmianą, nie przed utratą samej
    bazy; na laptop pobiera ją tools/kopie_z_chmury.py. Prosi o nią telefon po pierwszym otwarciu apki i każdy skończony trening."""
    from . import store
    dzis = date.today()
    miejsce = str(dzis.toordinal() % ILE_KOPII)
    if not jest_kopia():
        dane = store.kv_get_many(list(store._DO_KOPII))
        if (dane.get(_STORE_KEY) or {}).get("plans"):
            store.kv_put(f"{KOPIE}_{miejsce}", {"dzien": dzis.isoformat(), "dane": dane})
            store.kv_scal(KOPIE, lambda spis: {**(spis or {}), miejsce: dzis.isoformat()})
    return {}


# prośba z telefonu → (funkcja, dokumenty, które wolno jej zapisać)
ROBI = {
    "link": (zrob_link, (_STORE_KEY,)),
    "plan": (nowy_plan, (_STORE_KEY, "athlete_profiles")),
    "usun": (usun_plan, (_STORE_KEY, "training_plans_kosz")),
    "przywroc": (przywroc_plan, (_STORE_KEY, "training_plans_kosz")),
    "wklejone": (wklejone, (_STORE_KEY, "athlete_profiles", "exercise_aliases")),
    "osoba": (nowa_osoba, ("athlete_profiles",)),
    "zadanie": (zadanie, ("plan_todos",)),
    "film": (film, ("exercise_library",)),
    "kopia": (kopia, (KOPIE, *(f"{KOPIE}_{i}" for i in range(ILE_KOPII)))),
}

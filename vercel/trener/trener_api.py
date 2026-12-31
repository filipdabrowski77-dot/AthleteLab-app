"""
Apka trenera na telefonie Filipa: /trener/ na tym samym Vercelu co linki podopiecznych.

Filip 2026-12-29: „mam całe APH z wszystkimi podopiecznymi i widzę wykonane treningi”, „przejrzyście, bo to jednak telefon”.
Dane liczą te same funkcje co na laptopie (vald/shell.py) z własnej kopii vald obok tego pliku (tools/telefon_trenera.py),
więc wgranie apki trenera nie rusza strony podopiecznych i odwrotnie.

Zapisuje się stąd tylko licznik prób hasła, lista telefonów z powiadomieniami, zmiana planu z ekranu „Zmień” (vald/zmiany_tel.py:
same wskazane tygodnie, wpisy podopiecznego nie do ruszenia), to, co potrzebne do pracy bez laptopa: nowy plan, link, nowa osoba,
„Do zrobienia” i film do ćwiczenia, które go nie ma (vald/plany_tel.py), oraz kopia dnia. Każda prośba otwiera tylko swoje dokumenty,
cała reszta jest zamknięta. Wchodzi się hasłem konta Filipa; ciasteczko widzi tylko serwer (HttpOnly), a zmiana hasła je unieważnia,
tak samo jak powiadomienia.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, urlparse

TU = os.path.dirname(os.path.abspath(__file__))              # vercel/trener
sys.path[:0] = [TU, os.path.dirname(TU)]                     # kopia vald stąd przed kopią podopiecznych, atrapa streamlit z vercel/
if not os.path.isdir(os.path.join(TU, "vald")):              # u Filipa na laptopie: vald z repo
    sys.path.append(os.path.dirname(os.path.dirname(TU)))

KTO = "filip"                                                # jedyne konto, które tu wchodzi
PROBY, PUSH = "trener_telefon_proby", "trener_telefon_push"
ADRES = "https://athlete-lab-app.vercel.app"                 # tak serwer przedstawia się Apple i Google przy powiadomieniach
CIASTKO, ZNANY, WAZNE = "aph_trener", "aph_trener_zna", 365 * 86400
LIMIT, OKNO, ODSTEP = 10, 15 * 60, 30                        # jak na laptopie (vald/brama.py): 10 prób na kwadrans, potem co 30 s


_ZAMEK = threading.Lock()      # sesja atrapy streamlit jest jedna na proces, a Vercel bywa, że puszcza dwa żądania naraz
_OTWARTE: set = set()          # dokumenty, które ta jedna prośba może zapisać (prośby idą po kolei, pod _ZAMEK)


class TylkoOdczyt(RuntimeError):
    pass


@contextmanager
def _zapis(*nazwy: str):
    """Tylko na czas tej prośby i tylko te dokumenty."""
    _OTWARTE.update(nazwy)
    try:
        yield
    finally:
        _OTWARTE.clear()


def przygotuj() -> None:
    """Raz na start funkcji: polska data (serwer stoi w UTC) i zamknięty zapis do bazy."""
    os.environ["TZ"] = "CET-1CEST,M3.5.0,M10.5.0/3"
    time.tzset()
    from vald import store

    def pilnuj(zapis):
        def f(nazwa, *a, **k):
            if nazwa != PROBY and nazwa not in _OTWARTE:
                raise TylkoOdczyt(f"apka na telefonie nie zapisuje: {nazwa}")
            return zapis(nazwa, *a, **k)
        return f
    store.kv_put, store._zamien = pilnuj(store.kv_put), pilnuj(store._zamien)


# ── wejście ──────────────────────────────────────────────────────────────────
def _konto() -> dict | None:
    from vald import konta
    lista, awaria = konta.stan()
    if awaria:                               # baza nie odpowiada: telefon zostaje zalogowany i pokazuje ostatnie dane
        raise RuntimeError("konta")
    return next((k for k in lista if k["id"] == KTO and k.get("skrot") and k.get("sol")), None)


def _podpis(k: dict, waznosc: int, co: str = "telefon") -> str:
    from vald import konta
    return konta._podpis(k["id"], waznosc, f"{co}|{k['skrot']}")


def _ciastko(h, nazwa: str, wartosc: str = "") -> str:
    lokalnie = (h.headers.get("Host") or "").startswith("127.0.0.1:")          # podgląd na laptopie, bez https
    return (f"{nazwa}={wartosc}; Path=/api/trener; Max-Age={WAZNE if wartosc else 0}; "
            f"HttpOnly; SameSite=Strict{'' if lokalnie else '; Secure'}")


def _wpusc(h, k: dict) -> tuple[str, str]:
    """Ciasteczko wejścia i znak, że ten telefon już tu wchodził (zostaje po wylogowaniu, sam nie wpuszcza)."""
    waznosc = int(time.time()) + WAZNE
    return _ciastko(h, CIASTKO, f"{waznosc}.{_podpis(k, waznosc)}"), _ciastko(h, ZNANY, _podpis(k, 0, "telefon-zna"))


def _z_ciastek(h, nazwa: str) -> str:
    try:
        return SimpleCookie("; ".join(h.headers.get_all("Cookie") or []))[nazwa].value      # przeglądarka może je rozdzielić
    except (CookieError, KeyError):
        return ""


def _znany(h, k: dict) -> bool:
    podpis = _z_ciastek(h, ZNANY)
    return podpis.isascii() and hmac.compare_digest(podpis, _podpis(k, 0, "telefon-zna"))


def zalogowany(h) -> tuple[dict, int] | None:
    """(konto, ważność ciasteczka) albo None."""
    try:
        waznosc, podpis = _z_ciastek(h, CIASTKO).split(".", 1)
        waznosc = int(waznosc)
    except ValueError:
        return None
    if waznosc < time.time() or not podpis.isascii():
        return None
    k = _konto()
    return (k, waznosc) if k and hmac.compare_digest(podpis, _podpis(k, waznosc)) else None


def _czekaj(kto: str) -> int:
    """0 = można sprawdzić hasło (próba policzona, zanim je sprawdzę), inaczej ile sekund poczekać. Telefon, który już tu
    wchodził, ma własny licznik, jak na laptopie: ktoś obcy zgadujący hasło nie zablokuje nim wejścia Filipowi."""
    from vald import store
    ile = 0

    def zloz(stan):
        nonlocal ile
        stan, teraz = stan or {}, int(time.time())
        t = [x for x in stan.get(kto) or [] if teraz - x < OKNO]
        ile = ODSTEP - (teraz - t[-1]) if len(t) >= LIMIT and teraz - t[-1] < ODSTEP else 0
        return {**stan, kto: t if ile else [*t, teraz][-50:]}
    store.invalidate(PROBY)
    zloz(store.kv_get(PROBY))
    if not ile:
        store.kv_scal(PROBY, zloz)
    return ile


# ── dane ─────────────────────────────────────────────────────────────────────
def _wejdz(k: dict):
    """Panel Filipa dla tego żądania: (shell, dokument z laptopa)."""
    import streamlit as st
    from vald import konta, shell, store, telefon_trenera
    st.session_state.clear()
    konta.wejdz(k)
    dok = store.kv_get(telefon_trenera.KLUCZ) or {}
    # to, co panel czyta z dysku laptopa, tu przychodzi z dokumentu
    shell._todo_dashboardu = lambda: dok.get("zadania") or []
    shell.get_athletes_summary = lambda: [{"name": n} for n in dok.get("osoby") or {}]
    return shell, dok


def _odcisk(p: dict) -> str:
    """Zmienia się z planem i z dniem (bieżący tydzień): telefon pobiera ponownie tylko to, co się zmieniło."""
    return hashlib.md5((date.today().isoformat() + json.dumps(p, sort_keys=True)).encode()).hexdigest()[:10]


def _plan_na_liste(shell, p: dict, biezacy: str) -> dict:
    from vald.training import daty_planu, ensure_sessions, ma_cwiczenia
    tyg = max(int(p.get("weeks") or 4), 1)
    dni = [(s, w) for s in ensure_sessions(p) for w in range(1, tyg + 1) if ma_cwiczenia(s, w)]
    return {"id": p.get("id", ""), "h": _odcisk(p), "n": p.get("name", ""), "k": daty_planu(p), "t": tyg,
            "z": sum(str(w) in (s.get("done_weeks") or {}) for s, w in dni), "w": len(dni), **({} if shell._ile_treningow(p) else {"pusty": True}),
            "s": "teraz" if p.get("id") == biezacy else "potem" if (p.get("start_date") or "") > date.today().isoformat() else ""}


def _tydzien(p: dict) -> dict:
    """Na kafelku osoby: który tydzień i które dni w nim zrobione."""
    from vald.training import ensure_sessions, litera_treningu, ma_cwiczenia, nr_tygodnia, tydzien_osoby
    w = tydzien_osoby(p)
    return {"w": nr_tygodnia(p, w), "dni": [
        {"l": litera_treningu(s, i), "s": "ok" if str(w) in (s.get("done_weeks") or {}) else "tok" if str(w) in (s.get("started_weeks") or {}) else ""}
        for i, s in enumerate(ensure_sessions(p)) if ma_cwiczenia(s, w)]}


def start(k: dict) -> dict:
    from vald import plany_tel, profiles, roster
    from vald.training import get_all_plans, is_current
    shell, dok = _wejdz(k)
    d, plany, testy = shell.build_data("start"), get_all_plans(), dok.get("osoby") or {}
    osoby, czyje = [], {}
    puste, pelne = [], []                                    # plan bez ćwiczeń, dopiero zakładany: podopieczny go nie widzi i nie jest „teraz”
    for x in plany:
        (pelne if shell._ile_treningow(x) else puste).append(x)
    for r in d["roster"]:
        p, vald = roster.profil(r["name"], pelne), (profiles.get_profile(r["name"]) or {}).get("vald") or r["name"]
        biezacy = p["current"] or {}
        lista = [_plan_na_liste(shell, x, biezacy.get("id")) for x in [*(x for x in puste if (x.get("athlete") or "").strip() == r["name"]), *p["plans"]]]
        otworz = next((x["id"] for s in ("teraz", "", "potem") for x in lista if x["s"] == s and not x.get("pusty")), "")
        o = {"n": r["name"], "sport": r["sport"], "plany": lista, "plan": otworz, "testy": vald if vald in testy else ""}
        if biezacy and is_current(biezacy):
            o["teraz"] = _tydzien(biezacy)
        osoby.append(o)
        czyje[vald] = r["name"]
    return {"kiedy": time.strftime("%d.%m, %H:%M"), "testy_kiedy": dok.get("kiedy") or "", "metryki": dok.get("metryki") or "", "imie": d["imie"], "powiadomienia": d["powiadomienia"], "zadania": d["zadania"], "osoby": osoby, "push": _push(k), "kopia": plany_tel.jest_kopia(),
            "testy": [{"n": czyje.get(n, n), "vald": n, "d": w["ostatni"]} for n, w in testy.items()]}


def plan(k: dict, pid: str) -> dict | None:
    """Plan z wykonaniem dla tego samego widoku co na laptopie (views/app_shell)."""
    from vald.training import get_all_plans
    shell, _ = _wejdz(k)
    p = next((x for x in shell._plany_trenera(get_all_plans()) if x.get("id") == pid), None)
    if p is None:
        return None
    return {**shell._przebieg(p), "h": _odcisk(p), "weeks": int(p.get("weeks") or 4), "puste": [], "athlete": "", "status": shell._status(p),
            "range": "", "obok": [None, None], "in_base": None, "skad": "start"}


def _moj_plan(k: dict, pid: str) -> dict | None:
    from vald.training import get_all_plans
    shell, _ = _wejdz(k)
    return next((x for x in shell._plany_trenera(get_all_plans()) if x.get("id") == pid), None)


def _do_zmiany(p: dict) -> dict:
    """Plan dla ekranu „Zmień” i ostatnia zmiana, którą można cofnąć."""
    from vald import zmiany_tel
    z = zmiany_tel.ostatnia(p)
    return {**zmiany_tel.do_zmiany(p), "ids": p.get("zmiany_tel") or [], "ostatnia": z and {x: z[x] for x in ("id", "kiedy", "opis")}}


def zmiana_planu(k: dict, cialo: dict) -> dict:
    """„Zapisz” albo „Cofnij” z ekranu „Zmień”; `uklad`: nazwa, daty i dni planu."""
    from vald import store, zmiany_tel
    shell, _ = _wejdz(k)
    pid, moj = str(cialo.get("plan") or ""), lambda p: bool(shell._plany_trenera([p]))
    with _zapis("training_plans", zmiany_tel.DZIENNIK):
        if "cofnij" in cialo:
            p = zmiany_tel.cofnij(pid, cialo.get("id"), str(cialo["cofnij"]), moj)
        elif "uklad" in cialo:
            p = zmiany_tel.zapisz_uklad(pid, cialo.get("id"), cialo["uklad"], moj)
        else:
            p = zmiany_tel.zapisz(pid, cialo.get("id"), cialo.get("zmiany"), cialo.get("h") if isinstance(cialo.get("h"), dict) else {}, moj)
    store.invalidate(zmiany_tel.DZIENNIK)
    return {"ok": True, "plan": plan(k, pid), "edycja": _do_zmiany(p)}


def rob(k: dict, cialo: dict) -> dict:
    """Praca bez laptopa (vald/plany_tel.py). Po zapisie telefon dostaje od razu świeże dane ekranu głównego."""
    from vald import plany_tel
    shell, _ = _wejdz(k)
    zrob, dokumenty = plany_tel.ROBI.get(str(cialo["rob"])) or (None, ())
    if zrob is None:
        raise plany_tel.Odmowa(400, "Zły format")
    with _zapis(*dokumenty):
        wynik = zrob(shell, cialo)
    return {"ok": True, **wynik, **({} if "pytania" in wynik or cialo["rob"] == "kopia" else {"start": start(k)})}


# ── powiadomienia na telefon (vald/push.py) ──────────────────────────────────
def _telefony(stan: dict | None, klucz: str) -> list:
    return [t for t in (stan or {}).get("telefony") or [] if t["k"] == klucz]          # po zmianie hasła dawne odpadają


def _push(k: dict) -> dict:
    """Klucz, którym telefon włącza powiadomienia, i końcówki adresów telefonów, które już je mają."""
    from vald import push, store
    klucz = push.publiczny(push.klucz_serwera(k["skrot"]))
    return {"klucz": klucz, "tel": [t["e"][-16:] for t in _telefony(store.kv_get(PUSH), klucz)]}


def _klucz_pow(n: dict) -> str:
    """Ten sam klucz, po którym telefon pamięta, co już widział (app.js: klucz)."""
    return "|".join(str(x) for x in (n["plan_id"], n.get("sid", ""), n["wk"], max(1, n.get("raz") or 0), "p" if n.get("powtarza") else ""))


def _tresci(nowe: list, plany: dict) -> list:
    """„Ewa Nowak: Day B · Week 3”, pod spodem „Cały Week 3 zrobiony · 1 uwaga”. nowe: od najstarszego."""
    from vald.training import dopisek_powtorki, ensure_sessions, ma_cwiczenia
    ile = lambda n, a, b, c: f"{n} {a if n == 1 else b if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else c}"
    # dzień opcjonalny nie liczy się do całego tygodnia, tak jak na linku
    dni = lambda p, w: {s["id"]: str(w) in (s.get("done_weeks") or {}) for s in ensure_sessions(p)
                        if ma_cwiczenia(s, w) and "opcjonaln" not in str(s.get("title") or "").lower()}
    ostatni = {(n["plan_id"], n["wk"]): i for i, n in enumerate(nowe) if n.get("sid") in dni(plany[n["plan_id"]], n["wk"])}
    out = []
    for i, n in enumerate(nowe):
        p, week = plany[n["plan_id"]], f"Week {n['week']}"
        if n.get("powtarza"):
            t, b = f"{n['athlete']}: powtarza {week}", str(n["powod"] or "")
        else:
            t = f"{n['athlete']}: {n['trening']} · {week}{dopisek_powtorki(n['raz'] or 1)}"
            caly = ostatni.get((n["plan_id"], n["wk"])) == i and all(dni(p, n["wk"]).values())
            b = " · ".join(x for x in (
                "Cały plan zrobiony" if caly and all(all(dni(p, w).values()) for w in range(1, int(p.get("weeks") or 1) + 1))
                else f"Cały {week} zrobiony" if caly else "Trening zrobiony" + (f" {n['date']}" if n["date"] != n["doszlo"] else ""),
                n["nie"] and ile(n["nie"], "ćwiczenie niewykonane", "ćwiczenia niewykonane", "ćwiczeń niewykonanych"),
                n["uwagi"] and ile(n["uwagi"], "uwaga", "uwagi", "uwag")) if x)
        out.append({"k": _klucz_pow(n), "t": t[:90], "b": b[:160]})
    return out


def _przesylki(stan: dict, d: int, klucz: str, teraz: int) -> list:
    """(telefon, treść, podpis) dla każdego telefonu; podpisy zostają w `stan` (Apple: nowy nie częściej niż co godzinę).
    Telefonowi bez internetu Apple trzyma jedno powiadomienie, zwykle ostatnie, więc każde niesie też wcześniejsze z tygodnia,
    a telefon pokazuje te, których jeszcze nie miał (sw.js)."""
    from vald import push
    podpisy = stan["podpisy"] = {a: x for a, x in (stan.get("podpisy") or {}).items() if x["k"] == klucz and x["do"] > teraz + 3600}
    out = []
    for t in stan["telefony"]:
        a = push.dokad(t["e"])
        if a not in podpisy:
            podpisy[a] = {"k": klucz, "do": teraz + 12 * 3600, "t": push.podpis(d, a, ADRES, teraz + 12 * 3600)}
        n = [{x: w[x] for x in "ktb"} for w in stan["wyslane"] if "t" in w and w["o"] >= max(t["od"], teraz - 7 * 86400)][-8:]
        while len(json.dumps(n, ensure_ascii=False).encode()) > 3500:       # Apple przyjmuje najwyżej 4 KB razem z szyfrowaniem
            n.pop(0)
        out.append((t, {"n": n}, podpisy[a]["t"]))
    return out


def _wyslij(przesylki: list, klucz: str, sekund: int) -> list:
    """Kody odpowiedzi, po jednym na telefon."""
    from vald import push
    do = time.monotonic() + sekund
    with ThreadPoolExecutor(8) as w:
        return list(w.map(lambda x: push.wyslij(*x, klucz, do), przesylki))


def _bez_telefonow(adresy: set, klucz: str) -> None:
    from vald import store
    with _zapis(PUSH):
        store.kv_scal(PUSH, lambda s: {**(s or {}), "telefony": [t for t in _telefony(s, klucz) if t["e"] not in adresy]})


def push_telefon(k: dict, cialo: dict) -> tuple[int, dict]:
    """„Włącz powiadomienia” z próbnym powiadomieniem albo wyłączenie na tym telefonie."""
    from vald import push, store
    d, teraz = push.klucz_serwera(k["skrot"]), int(time.time())
    klucz = push.publiczny(d)
    if cialo["push"] == "wylacz":
        _bez_telefonow({str(cialo.get("e"))}, klucz)
        return 200, {"ok": True}
    tel = push.telefon(cialo.get("tel"))
    if tel is None:
        return 400, {"blad": "Tego telefonu nie obsłużę"}
    shell, _ = _wejdz(k)
    byly = [_klucz_pow(n) for n in shell.build_data("start")["powiadomienia"]]
    przesylka = []

    def zloz(s):
        nonlocal przesylka
        s = dict(s or {})
        tele, wyslane = _telefony(s, klucz), s.get("wyslane") or []
        inne, ja = [t for t in tele if t["e"] != tel["e"]], [t for t in tele if t["e"] == tel["e"]]
        if not tele:                                         # pierwszy telefon: treningi sprzed włączenia już nie przychodzą
            wyslane = [*wyslane, *({"k": x, "o": teraz} for x in byly if x not in {w["k"] for w in wyslane})]
        s.update(telefony=[*inne[-5:], ja[0] if ja else {**tel, "k": klucz, "od": teraz}], wyslane=wyslane)
        przesylka = _przesylki(s, d, klucz, teraz)[-1:]
        return s
    with _zapis(PUSH):
        store.kv_scal(PUSH, zloz)
    if not cialo.get("proba"):
        return 200, {"ok": True}
    t, _, podpis = przesylka[0]
    kod = _wyslij([(t, {"n": [{"k": "proba", "t": "Powiadomienia działają", "b": "Tak dam znać, gdy ktoś skończy trening."}]}, podpis)], klucz, 10)[0]
    if 200 <= kod < 300:
        return 200, {"ok": True}
    _bez_telefonow({tel["e"]}, klucz)
    return 502, {"blad": f"Próbne powiadomienie nie wyszło (kod {kod}). Spróbuj jeszcze raz."}


def powiadom(token: str) -> int:
    """Podopieczny skończył trening albo powtarza tydzień: powiadomienie o wszystkim, czego z jego planów jeszcze nie było.
    Zwraca, na ile telefonów poszło."""
    from vald import push, shell, store, telefon_trenera, ui_training
    from vald.training import get_all_plans, osoba_linku
    with _ZAMEK:
        store.set_workspace("")
        store.invalidate()
        k = _konto()
        d = push.klucz_serwera(k["skrot"]) if k else 0
        klucz = push.publiczny(d) if k else ""
        if not _telefony(store.kv_get(PUSH), klucz):
            return 0
        store.kv_get_many([telefon_trenera.KLUCZ, *shell._KLUCZE])
        if not osoba_linku(token):
            return 0
        _wejdz(k)
        ids, plany, teraz = ui_training._plany_linku(token), {p.get("id"): p for p in get_all_plans()}, int(time.time())
        lista = [n for n in reversed(shell.build_data("start")["powiadomienia"]) if n["plan_id"] in ids]
        nowe = lambda s: [n for n in lista if _klucz_pow(n) not in {w["k"] for w in (s or {}).get("wyslane") or []}]
        if not nowe(store.kv_get(PUSH)):
            return 0
        przesylki = []

        def zloz(s):                                         # najpierw zapis „wysłane”, potem wysyłka: dwa żądania naraz nie wyślą tego samego
            nonlocal przesylki
            s = dict(s or {})
            dochodza = [{**x, "o": teraz} for x in _tresci(nowe(s), plany)]
            s.update(telefony=_telefony(s, klucz), wyslane=[w for w in s.get("wyslane") or [] if teraz - w["o"] < 15 * 86400] + dochodza)
            przesylki = _przesylki(s, d, klucz, teraz) if dochodza else []
            return s
        with _zapis(PUSH):
            store.kv_scal(PUSH, zloz)
    kody = _wyslij(przesylki, klucz, 18)                     # już poza blokadą; funkcja na serwerze ma 30 s
    nie_ma = {t["e"] for (t, _, _), kod in zip(przesylki, kody) if kod in (404, 410)}
    if nie_ma:
        with _ZAMEK:
            _bez_telefonow(nie_ma, klucz)
    return sum(200 <= x < 300 for x in kody)


def testy(k: dict) -> dict:
    _, dok = _wejdz(k)
    return {"osoby": dok.get("osoby") or {}, "kiedy": dok.get("kiedy") or ""}


# ── HTTP ─────────────────────────────────────────────────────────────────────
def odpowiedz(h, kod: int, cialo: dict, ciastka: tuple = ()) -> None:
    dane = json.dumps(cialo, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    h.send_response(kod)
    for n, w in (("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-store"),
                 ("X-Content-Type-Options", "nosniff"), ("Content-Length", str(len(dane)))):
        h.send_header(n, w)
    for c in ciastka:
        h.send_header("Set-Cookie", c)
    h.end_headers()
    h.wfile.write(dane)


def _get(h) -> None:
    from vald import plany_tel, shell, store, telefon_trenera, zmiany_tel
    q = {a: b[0] for a, b in parse_qs(urlparse(h.path).query).items()}
    store.set_workspace("")
    store.invalidate("konta")
    wszedl = zalogowany(h)                                   # czyta samo konto; resztę bazy dopiero, gdy podpis się zgadza
    if wszedl is None:
        return odpowiedz(h, 401, {"blad": "Wpisz hasło"})
    store.invalidate()
    if "metryki" in q:                                       # „Wybierz metrykę”: cały katalog, raz po nowych testach
        return odpowiedz(h, 200, store.kv_get(telefon_trenera.KLUCZ_M) or {})
    store.kv_get_many(["konta", telefon_trenera.KLUCZ, PUSH, plany_tel.KOPIE, *(() if "testy" in q else shell._KLUCZE), *([zmiany_tel.DZIENNIK] if {"zmien", "e"} & q.keys() else [])])
    k, waznosc = wszedl
    if "testy" in q:
        return odpowiedz(h, 200, testy(k))
    if "nazwy" in q:                                         # podpowiedzi z Bazy przy zamianie i dodawaniu ćwiczenia, z filmami
        from vald import exlib
        from vald.ui_training import _trk_film, _trk_nazwy
        _wejdz(k)
        return odpowiedz(h, 200, {"nazwy": _trk_nazwy(), "filmy": {e["name"].strip(): u for e in exlib.exercises() if e.get("name") and (u := _trk_film(e.get("url")))}})
    for co in ("nowy", "link", "instrukcja"):                # formularz nowego planu, link podopiecznego i tekst dla Claude: samo czytanie
        if co in q:
            shell, _ = _wejdz(k)
            try:
                return odpowiedz(h, 200, {"nowy": plany_tel.formularz, "link": plany_tel.link, "instrukcja": plany_tel.instrukcja}[co](shell, q[co]))
            except zmiany_tel.Odmowa as e:
                return odpowiedz(h, e.kod, {"blad": e.tekst})
    if "plan" in q:
        p = plan(k, q["plan"])
        if p and "e" in q:                                   # do pamięci telefonu: „Zmień” otwiera się wtedy także bez zasięgu
            p["edycja"] = _do_zmiany(_moj_plan(k, q["plan"]))
        return odpowiedz(h, 200, p) if p else odpowiedz(h, 404, {"blad": "Nie ma już tego planu"})
    if "zmien" in q:
        p = _moj_plan(k, q["zmien"])
        return odpowiedz(h, 200, _do_zmiany(p)) if p else odpowiedz(h, 404, {"blad": "Nie ma już tego planu"})
    # ciasteczko odnawia się samo, więc hasło wpisuje się raz
    odpowiedz(h, 200, start(k), _wpusc(h, k) if waznosc - time.time() < WAZNE - 30 * 86400 else ())


def _cialo(h) -> dict | None:
    try:
        n, ile = int(h.headers.get("Content-Length") or 0), 60_000 if _z_ciastek(h, CIASTKO) else 2000
        cialo = json.loads(h.rfile.read(n).decode("utf-8")) if 0 < n <= ile else None
    except ValueError:
        cialo = None
    # formularz na obcej stronie nie umie wysłać tego typu, a wylogowywał nim telefon (przegląd 2026-12-29)
    json_ = (h.headers.get("Content-Type") or "").startswith("application/json")
    return cialo if json_ and isinstance(cialo, dict) else None


def _post(h, cialo: dict | None) -> None:
    from vald import konta, store
    store.set_workspace("")
    if cialo is None:
        return odpowiedz(h, 400, {"blad": "Zły format"})
    if cialo.get("wyloguj"):
        try:                                                 # powiadomienia znikają razem z wejściem; wylogować da się zawsze
            wszedl = zalogowany(h) if cialo.get("e") else None
            if wszedl:
                push_telefon(wszedl[0], {"push": "wylacz", "e": cialo["e"]})
        except (RuntimeError, OSError) as e:
            print("wylogowanie:", type(e).__name__, file=sys.stderr)
        return odpowiedz(h, 200, {"ok": True}, (_ciastko(h, CIASTKO),))
    store.invalidate("konta")
    if "rob" in cialo:                                       # praca bez laptopa; przed „plan”, bo też go podaje
        wszedl = zalogowany(h)
        if wszedl is None:
            return odpowiedz(h, 401, {"blad": "Wpisz hasło"})
        from vald import plany_tel, shell, telefon_trenera, zmiany_tel
        store.invalidate()
        store.kv_get_many(["konta", telefon_trenera.KLUCZ, PUSH, plany_tel.KOPIE, *shell._KLUCZE])
        try:
            return odpowiedz(h, 200, rob(wszedl[0], cialo))
        except zmiany_tel.Odmowa as e:
            return odpowiedz(h, e.kod, {"blad": e.tekst})
    if "plan" in cialo:                                      # zmiana planu: tylko zalogowany telefon
        wszedl = zalogowany(h)
        if wszedl is None:
            return odpowiedz(h, 401, {"blad": "Wpisz hasło"})
        from vald import shell, telefon_trenera, zmiany_tel
        store.invalidate()
        store.kv_get_many(["konta", telefon_trenera.KLUCZ, zmiany_tel.DZIENNIK, *shell._KLUCZE])
        try:
            return odpowiedz(h, 200, zmiana_planu(wszedl[0], cialo))
        except zmiany_tel.Odmowa as e:                       # 409: telefon dostaje od razu to, co jest teraz w planie
            p = _moj_plan(wszedl[0], str(cialo["plan"])) if e.kod == 409 else None
            return odpowiedz(h, e.kod, {"blad": e.tekst, **({"edycja": _do_zmiany(p)} if p else {})})
    if "push" in cialo:
        wszedl = zalogowany(h)
        if wszedl is None:
            return odpowiedz(h, 401, {"blad": "Wpisz hasło"})
        store.invalidate()
        return odpowiedz(h, *push_telefon(wszedl[0], cialo))
    k = _konto()
    ile = _czekaj("znany" if k and _znany(h, k) else "obcy")
    if ile:
        return odpowiedz(h, 429, {"blad": f"Za dużo prób. Spróbuj za {ile} s."})
    if not (k and konta.sprawdz(KTO, str(cialo.get("haslo") or "")[:200])):
        return odpowiedz(h, 401, {"blad": "Złe hasło"})
    odpowiedz(h, 200, {"ok": True}, _wpusc(h, k))


def obsluz(h, metoda: str) -> None:
    from vald import store
    cialo = _cialo(h) if metoda == "POST" else None
    try:
        if not store.enabled():
            raise RuntimeError("brak kluczy bazy")
        with _ZAMEK:
            _post(h, cialo) if metoda == "POST" else _get(h)
    except (RuntimeError, OSError) as e:
        print("apka trenera:", type(e).__name__, str(e)[:120], file=sys.stderr)
        odpowiedz(h, 503, {"blad": "Baza nie odpowiada"})


def obsluz_powiadom(h) -> None:
    """POST /api/powiadom?plan=<token>: strona podopiecznego daje znać po „Zakończ trening” i na nic nie czeka, więc
    odpowiedź jest zawsze ta sama, a błąd widać tylko w logu serwera."""
    q = {a: b[0] for a, b in parse_qs(urlparse(h.path).query).items()}
    try:
        from vald import plany_tel, store
        if store.enabled() and q.get("plan") and not q.get("ws"):       # ?ws=: podopieczny z przestrzeni innego trenera
            powiadom(q["plan"].strip())
            with _ZAMEK, _zapis(*plany_tel.ROBI["kopia"][1]):              # w dniu, w którym trener nie otworzył apki
                plany_tel.kopia()
    except Exception as e:
        print("powiadomienie:", type(e).__name__, str(e)[:120], file=sys.stderr)
    odpowiedz(h, 200, {"ok": True})

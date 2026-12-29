"""
Apka trenera na telefonie Filipa: /trener/ na tym samym Vercelu co linki podopiecznych.

Filip 2026-12-29: „mam całe APH z wszystkimi podopiecznymi i widzę wykonane treningi”, „przejrzyście, bo to jednak telefon”.
Dane liczą te same funkcje co na laptopie (vald/shell.py) z własnej kopii vald obok tego pliku (tools/telefon_trenera.py),
więc wgranie apki trenera nie rusza strony podopiecznych i odwrotnie.

Tylko odczyt: plany, Baza i profile są stąd nie do ruszenia, zapisuje się jedynie licznik prób hasła. Wchodzi się hasłem
konta Filipa; ciasteczko widzi tylko serwer (HttpOnly), a zmiana hasła je unieważnia.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import threading
import time
from datetime import date
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, urlparse

TU = os.path.dirname(os.path.abspath(__file__))              # vercel/trener
sys.path[:0] = [TU, os.path.dirname(TU)]                     # kopia vald stąd przed kopią podopiecznych, atrapa streamlit z vercel/
if not os.path.isdir(os.path.join(TU, "vald")):              # u Filipa na laptopie: vald z repo
    sys.path.append(os.path.dirname(os.path.dirname(TU)))

KTO = "filip"                                                # jedyne konto, które tu wchodzi
PROBY = "trener_telefon_proby"
CIASTKO, ZNANY, WAZNE = "aph_trener", "aph_trener_zna", 365 * 86400
LIMIT, OKNO, ODSTEP = 10, 15 * 60, 30                        # jak na laptopie (vald/brama.py): 10 prób na kwadrans, potem co 30 s


_ZAMEK = threading.Lock()      # sesja atrapy streamlit jest jedna na proces, a Vercel bywa, że puszcza dwa żądania naraz


class TylkoOdczyt(RuntimeError):
    pass


def przygotuj() -> None:
    """Raz na start funkcji: polska data (serwer stoi w UTC) i zamknięty zapis do bazy."""
    os.environ["TZ"] = "CET-1CEST,M3.5.0,M10.5.0/3"
    time.tzset()
    from vald import store

    def tylko_proby(zapis):
        def f(nazwa, *a, **k):
            if nazwa != PROBY:
                raise TylkoOdczyt(f"apka na telefonie nie zapisuje: {nazwa}")
            return zapis(nazwa, *a, **k)
        return f
    store.kv_put, store._zamien = tylko_proby(store.kv_put), tylko_proby(store._zamien)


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
            "z": sum(str(w) in (s.get("done_weeks") or {}) for s, w in dni), "w": len(dni),
            "s": "teraz" if p.get("id") == biezacy else "potem" if (p.get("start_date") or "") > date.today().isoformat() else ""}


def _tydzien(p: dict) -> dict:
    """Na kafelku osoby: który tydzień i które dni w nim zrobione."""
    from vald.training import ensure_sessions, litera_treningu, ma_cwiczenia, nr_tygodnia, tydzien_osoby
    w = tydzien_osoby(p)
    return {"w": nr_tygodnia(p, w), "dni": [
        {"l": litera_treningu(s, i), "s": "ok" if str(w) in (s.get("done_weeks") or {}) else "tok" if str(w) in (s.get("started_weeks") or {}) else ""}
        for i, s in enumerate(ensure_sessions(p)) if ma_cwiczenia(s, w)]}


def start(k: dict) -> dict:
    from vald import profiles, roster
    from vald.training import get_all_plans, is_current
    shell, dok = _wejdz(k)
    d, plany, testy = shell.build_data("start"), get_all_plans(), dok.get("osoby") or {}
    osoby, czyje = [], {}
    for r in d["roster"]:
        p, vald = roster.profil(r["name"], plany), (profiles.get_profile(r["name"]) or {}).get("vald") or r["name"]
        biezacy = p["current"] or {}
        lista = [_plan_na_liste(shell, x, biezacy.get("id")) for x in p["plans"] if shell._ile_treningow(x)]
        otworz = next((x["id"] for s in ("teraz", "", "potem") for x in lista if x["s"] == s), "")
        o = {"n": r["name"], "sport": r["sport"], "plany": lista, "plan": otworz, "testy": vald if vald in testy else ""}
        if biezacy and is_current(biezacy):
            o["teraz"] = _tydzien(biezacy)
        osoby.append(o)
        czyje[vald] = r["name"]
    return {"kiedy": time.strftime("%d.%m, %H:%M"), "testy_kiedy": dok.get("kiedy") or "", "imie": d["imie"], "powiadomienia": d["powiadomienia"], "zadania": d["zadania"], "osoby": osoby,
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
    from vald import shell, store, telefon_trenera
    q = {a: b[0] for a, b in parse_qs(urlparse(h.path).query).items()}
    store.set_workspace("")
    store.invalidate("konta")
    wszedl = zalogowany(h)                                   # czyta samo konto; resztę bazy dopiero, gdy podpis się zgadza
    if wszedl is None:
        return odpowiedz(h, 401, {"blad": "Wpisz hasło"})
    store.invalidate()
    store.kv_get_many(["konta", telefon_trenera.KLUCZ, *(() if "testy" in q else shell._KLUCZE)])
    k, waznosc = wszedl
    if "testy" in q:
        return odpowiedz(h, 200, testy(k))
    if "plan" in q:
        p = plan(k, q["plan"])
        return odpowiedz(h, 200, p) if p else odpowiedz(h, 404, {"blad": "Nie ma już tego planu"})
    # ciasteczko odnawia się samo, więc hasło wpisuje się raz
    odpowiedz(h, 200, start(k), _wpusc(h, k) if waznosc - time.time() < WAZNE - 30 * 86400 else ())


def _cialo(h) -> dict | None:
    try:
        n = int(h.headers.get("Content-Length") or 0)
        cialo = json.loads(h.rfile.read(n).decode("utf-8")) if 0 < n <= 2000 else None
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
        return odpowiedz(h, 200, {"ok": True}, (_ciastko(h, CIASTKO),))
    store.invalidate("konta")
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

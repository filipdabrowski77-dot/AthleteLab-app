"""
Link zawodnika na Vercelu — wspólna logika dla api/plan.py i api/zapisz.py.

Ten sam kod co w apce Streamlita: plan z tokenu (`ui_training._plan_zawodnika`),
dane dla komponentu telefonu (`_trk_dane`) i zapis operacji z telefonu
(`_trk_zastosuj` → `upsert_plan` ze scalaniem 3-way). Zapis idzie do TEGO
SAMEGO dokumentu `training_plans` w Supabase, który czyta panel trenera —
trener widzi wpisy zawodnika jak dotąd.

Strona (public/index.html) rysuje tygodnie, treningi i nagłówek, a listę
ćwiczeń z seriami rysuje nietknięty komponent views/trener_panel/index.html
(public/panel.html) — strona udaje mu hosta Streamlita (streamlit:render /
setComponentValue).
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date

KORZEN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # vercel/
if KORZEN not in sys.path:
    sys.path.insert(0, KORZEN)                 # atrapa streamlit + kopia vald
if not os.path.isdir(os.path.join(KORZEN, "vald")):
    # lokalny dev: vald leży w repo obok, kopię robi dopiero sync_coach_repo.sh
    _repo = os.path.dirname(KORZEN)
    if _repo not in sys.path:
        sys.path.append(_repo)

TYPY_ZAWODNIKA = ("cwiczenie", "koniec", "powtorz")


def _ws(ws: str) -> None:
    """Przestrzeń z linku (?ws=…) — jak w athlete_app.py. Pusta = domyślna
    instancji (env APH_WORKSPACE). Ustawiana przy KAŻDYM żądaniu: ciepła
    funkcja obsługuje kolejne żądania w tym samym procesie."""
    from vald import store
    czysta = "".join(c for c in (ws or "") if c.isalnum() or c in "-_").lower()
    store.set_workspace(czysta)


def _swieze_plany(ws: str) -> None:
    """„Pokaż plan” i „zapisz trening” to na Vercelu osobne serwery, każdy pamięta plany przez 15 s: po wysłaniu treningu telefon
    dostawał plan sprzed wysłania, czyli pusty dzień „w toku” (symulacja 2026-12-29). Każde żądanie czyta plany od nowa."""
    _ws(ws)
    from vald import store
    for n in ("training_plans", "training_plans_kosz"):
        store.invalidate(n)


def _poprzednie(plan: dict, plany: list) -> list:
    """Inne plany tej osoby, które mają ćwiczenia — od najnowszego. Rozpisany z góry plan, który
    jeszcze się nie zaczął, nie jest „wykonany” (2026-12-26), także taki, który czeka na koniec powtórki."""
    from vald.training import czeka_na_poprzedni
    return sorted((p for p in plany if p.get("id") != plan.get("id")
                   and str(p.get("start_date") or "") <= str(date.today()) and not czeka_na_poprzedni(p, plany)
                   and any(s_.get("items") for s_ in (p.get("sessions") or []))),
                  key=lambda p: str(p.get("start_date") or ""), reverse=True)


def _testy(plan: dict) -> dict | None:
    try:
        from vald import testy_link
        w = testy_link.czytaj(plan)
        return {k: v for k, v in w.items() if k != "plany"} if w else None
    except Exception:
        return None


def _opcja(s: dict) -> bool:
    return "opcjonaln" in str(s.get("title") or "").lower()


def _pominiete(sesje: list, s: dict, n_tyg: int) -> list:
    """Tygodnie, w których dzień opcjonalny przestał czekać: reszta tygodnia zrobiona i zaczął się następny tydzień
    kalendarza (Filip 2026-12-27: „trening C będzie opcjonalny, jeżeli nie będzie miał meczu w weekend, to będzie to robił”)."""
    from vald.training import ma_cwiczenia
    out = []
    for w in range(1, n_tyg + 1) if _opcja(s) else ():
        daty = [str((x.get("done_weeks") or {}).get(str(w)) or "")[:10] for x in sesje if not _opcja(x) and ma_cwiczenia(x, w)]
        if str(w) not in (s.get("done_weeks") or {}) and daty and all(daty) \
                and date.fromisoformat(max(daty)).isocalendar()[:2] < date.today().isocalendar()[:2]:
            out.append(str(w))
    return out


def ladunek(token: str, ws: str = "", stary: str = "", trwa: str = "") -> dict | None:
    """Wszystko, czego strona zawodnika potrzebuje: plan, tygodnie, treningi
    i dane komponentu dla KAŻDEGO treningu × tygodnia (zmiana tygodnia na
    telefonie nie idzie po sieci). None = link nieaktywny.
    stary: id jednego z poprzednich planów tej osoby — ten sam kształt,
    `tylko_odczyt` (zawodnik ogląda, nie wpisuje; Filip 2026-12-24).
    trwa: id planu, z którego właśnie trenuje: dostaje go do końca treningu, choćby ruszył już nowszy."""
    _ws(ws)
    from vald import ui_training as ut
    from vald.training import current_week, daty_planu, ensure_sessions, ktory_raz, mozna_cofnac, nr_tygodnia, plan_end
    plan, info = ut._plan_zawodnika(token)
    if not plan:
        return None
    plany = ut._plany_tej_osoby(plan)
    if trwa and not stary:
        plan = next((p for p in ut._plany_z_linku(token) if p.get("id") == trwa), plan)
    poprzednie = _poprzednie(plan, plany)
    kolejka = ut._klucz_kolejki(plan)
    if stary:
        plan = next((p for p in poprzednie if p.get("id") == stary), None)
        if plan is None:
            return None
    sesje = ensure_sessions(plan)
    n_tyg = max(int(plan.get("weeks") or 4), 1)
    dzis = date.today()
    koniec = plan_end(plan)
    cw = current_week(plan)
    if cw is None:
        cw = n_tyg if (koniec and dzis > koniec) else 1
    treningi = []
    for i, s in enumerate(sesje):
        treningi.append({
            "id": s.get("id") or "",
            "litera": ut._tr_litera_treningu(s, i),
            "tytul": ut._tr_nazwa_dnia(s, i),
            "ma_cw": bool(s.get("items")),
            "done": sorted(str(k) for k in (s.get("done_weeks") or {})),
            "started": sorted(str(k) for k in (s.get("started_weeks") or {})),
            "opcja": _opcja(s), "pomin": _pominiete(sesje, s, n_tyg),
        })
    dane = {}
    for s in sesje:
        for wk in range(1, n_tyg + 1):
            try:
                dane[f"{s.get('id')}|{wk}"] = ut._trk_dane(plan, s, wk, plany, zawodnik=True)
            except Exception:                # zepsute ćwiczenie: ten dzień się nie otworzy, reszta planu tak (symulacja 2026-12-29)
                continue
    osoba = (plan.get("athlete") or "").strip()
    return {
        "plan": {"id": plan.get("id", ""), "nazwa": plan.get("name", ""),
                 "imie": osoba.split(" ")[0], "osoba": osoba,
                 "tygodnie": n_tyg, "od": nr_tygodnia(plan, 1), "start": str(plan.get("start_date") or ""),
                 "okres": daty_planu(plan)},
        "baner": {},   # bez komunikatów o datach planu (Filip 2026-11-11)
        "biezacy_tydzien": cw,
        "treningi": treningi,
        # tygodnie robione od nowa: który raz i czy da się jeszcze cofnąć
        "powtorki": {str(w): {"raz": ktory_raz(plan, w), "cofnij": mozna_cofnac(plan, w)}
                     for w in range(1, n_tyg + 1) if ktory_raz(plan, w) > 1},
        "kolejka": kolejka,
        "dane": dane,
        "tylko_odczyt": bool(stary),
        # kafelek „Performance tests”: gotowe liczby z aplikacji trenera (vald/testy_link.py)
        "testy": None if stary else _testy(plan),
        # lista do kafelka „Poprzednie plany”; sam plan dociąga ?stary=<id>
        "poprzednie": [] if stary else [{
            "id": p.get("id", ""), "nazwa": p.get("name", ""), "okres": daty_planu(p),
            "tygodnie": max(int(p.get("weeks") or 4), 1),
            "treningi": sum(1 for s_ in (p.get("sessions") or []) if s_.get("items")),
            "zrobione": sum(len(s_.get("done_weeks") or {}) for s_ in (p.get("sessions") or [])),
        } for p in poprzednie],
    }


def zapisz(token: str, ops: list, ws: str = "") -> dict | None:
    """Operacje z telefonu → plany (ta sama droga co _trk_konsumuj w apce).
    Dozwolone: tylko plany tej osoby i tylko serie / „Zakończ trening” / „Powtórz Week N”.
    Funkcja jest bezstanowa, więc lista zastosowanych id jest pusta —
    operacja „cwiczenie” niesie pełny stan, „koniec” nie przesuwa daty,
    ponowienie po zgubionym ack niczego nie psuje."""
    _ws(ws)
    from vald import ui_training as ut
    if not ut.osoba_linku(token):
        return None
    dozw = {"plan_id": ut._plany_linku(token), "typy": TYPY_ZAWODNIKA}
    ops = [op for op in (ops if isinstance(ops, list) else []) if isinstance(op, dict)][:200]
    wynik = ut._trk_zastosuj(ops, [], dozw)
    from vald import store
    if store.enabled() and wynik.get("ack"):
        # plany to jeden dokument: zapis trenera z tej samej chwili (przeczytał przed wynikami, zapisał po nich) zdejmował
        # trening bez śladu, a telefon miał już potwierdzenie. Po chwili to samo na świeżych planach; gdy wyniki są, nic
        # się drugi raz nie zapisuje (Filip 2026-12-27: „najważniejsze: dostaję powiadomienie i widzę to po treningu”)
        time.sleep(1.2)
        ut._trk_zastosuj([op for op in ops if str(op.get("id")) in wynik["ack"]], [], dozw)
    return wynik


# ── HTTP (BaseHTTPRequestHandler, jak chce Vercel) ───────────────────────────
def _zapytanie(path: str) -> dict:
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(path).query)
    return {k: (v[0] if v else "") for k, v in q.items()}


def odpowiedz(h, kod: int, cialo: dict) -> None:
    dane = json.dumps(cialo, ensure_ascii=False).encode("utf-8")
    h.send_response(kod)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Content-Length", str(len(dane)))
    h.end_headers()
    h.wfile.write(dane)


def _bez_bazy(h) -> bool:
    """Brak kluczy bazy w środowisku = każdy link wyglądałby na nieaktywny
    (tryb plikowy bez pliku). Mówię wprost, że to konfiguracja."""
    from vald import store
    if store.enabled() or not os.environ.get("VERCEL"):   # lokalnie i w testach: pliki
        return False
    # które zmienne środowisko widzi (same tak/nie, bez wartości)
    odpowiedz(h, 503, {"blad": "Brak połączenia z bazą (konfiguracja serwera).",
                       "widzi": {n: bool((os.environ.get(n) or "").strip())
                                 for n in ("SUPABASE_URL", "SUPABASE_KEY")},
                       "ack": [], "odrzucone": []})
    return True


def obsluz_plan(h) -> None:
    if _bez_bazy(h):
        return
    q = _zapytanie(h.path)
    _swieze_plany(q.get("ws") or "")
    try:
        wynik = ladunek((q.get("plan") or "").strip(), q.get("ws") or "",
                        (q.get("stary") or "").strip()[:40], (q.get("trwa") or "").strip()[:40])
    except (RuntimeError, OSError) as e:
        odpowiedz(h, 503, {"blad": "Nie mogę teraz wczytać planu.", "szczegoly": str(e)[:200]})
        return
    if wynik is None:
        # link dobry, tylko trener nie ma jeszcze planu dla tej osoby: telefon mówi to wprost i sam sprawdza dalej
        from vald.training import osoba_linku
        odpowiedz(h, 404, {"blad": "Ten link jest nieaktywny", "kod": "brak_planu" if osoba_linku((q.get("plan") or "").strip()) else ""})
        return
    odpowiedz(h, 200, wynik)


def obsluz_zyje(h) -> None:
    """Raz dziennie z `crons` w vercel.json: odczyt planów z bazy. Darmowy Supabase usypia projekt po
    tygodniu bez ruchu i wtedy nie działa żaden link (Filip 2026-12-25: „żeby to nie wyparowało”)."""
    if _bez_bazy(h):
        return
    _ws("")
    from vald import store
    try:
        store.kv_get("training_plans")
    except (RuntimeError, OSError) as e:
        odpowiedz(h, 503, {"blad": "Baza nie odpowiada.", "szczegoly": str(e)[:200]})
        return
    odpowiedz(h, 200, {"ok": True})


def obsluz_zapisz(h) -> None:
    if _bez_bazy(h):
        return
    q = _zapytanie(h.path)
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n > 2_000_000:
        odpowiedz(h, 413, {"blad": "Za duża wysyłka"})
        return
    try:
        cialo = json.loads(h.rfile.read(n).decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        odpowiedz(h, 400, {"blad": "Zły format"})
        return
    token = (q.get("plan") or (cialo.get("plan") if isinstance(cialo, dict) else "") or "").strip()
    ws = q.get("ws") or ""
    ops = cialo.get("ops") if isinstance(cialo, dict) else []
    _swieze_plany(ws)
    try:
        wynik = zapisz(token, ops, ws)
        if wynik is None:
            odpowiedz(h, 404, {"blad": "Ten link jest nieaktywny"})
            return
        # plan, który telefon ma na ekranie: po „Zakończ” przeskakiwał na stary, gdy w kolejce były jeszcze jego wpisy (2026-12-29)
        swieze = ladunek(token, ws, trwa=(q.get("trwa") or "").strip() or next((str(op.get("plan_id") or "") for op in ops or [] if isinstance(op, dict)), "")) or {}
    except (RuntimeError, OSError) as e:
        odpowiedz(h, 503, {"blad": "Nie mogę teraz zapisać.", "szczegoly": str(e)[:200],
                           "ack": [], "odrzucone": []})
        return
    swieze.update(ack=list(wynik.get("ack") or []),
                  odrzucone=list(wynik.get("odrzucone") or []),
                  blad=wynik.get("blad") or "")
    odpowiedz(h, 200, swieze)

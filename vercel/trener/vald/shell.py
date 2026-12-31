"""
App shell — powłoka aplikacji jako custom component (paczka Claude Design 4).

`render_shell()` rysuje Start / Training Plans / Plan zawodnika / Bazę ćwiczeń
przez `views/app_shell/index.html`; Python podaje dane (`build_data`) i obsługuje
akcje (`handle_action`). Performance testing zostaje w dotychczasowym widoku
Streamlit (Filip 2026-09-02: „nie chcę z Performance testing na razie").

Wartość komponentu trwa między rerunami — każda akcja jest deduplikowana po
`seq` (ta sama pułapka, co w panelu planu).
"""
from __future__ import annotations

import base64
import json
import html
import re
import socket
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from . import coaches
from . import library, roster, exlib, todos, wyglad
from .library import LIBRARY_DIR, get_athletes_summary
from .profiles import (coach_of, get_profile, hidden_names, load_profiles,
                       names_for_coach, podpiete, rename_profile, save_profile,
                       set_coach, set_hidden, set_info, _klucz)
from .training import (_kosz_load, _kosz_save,
                       create_plan, delete_plan, duplicate_as_next_block,
                       daty_planu, restore_plan, zostaw_link,
                       ensure_sessions, folder_osoby, get_all_plans,
                       get_or_create_share_token, is_current, new_id,
                       plan_end, regenerate_share_token, tydzien_osoby, upsert_plan,
                       upsert_plans)

RECENT_PATH = LIBRARY_DIR / "recent_plans.json"
GROUPS_PATH = LIBRARY_DIR / "plan_groups.json"

# grupa = filtr i kolor badge'a w Bazie. Podział Filipa (2026-09-02):
# przygotowanie → plyometria → wzorce ruchu → staw/mięsień.
_WZORCE = {"Horizontal press", "Horizontal pull", "Vertical press",
           "Vertical pull", "Squat bilateral", "Squat unilateral",
           "Hinge bilateral", "Hinge unilateral"}
# Hip lock jest własną kategorią (nie podkategorią Hip) — decyzja Filipa
_STAWY = {"Hip lock", "Deep tier", "Hip", "Ankle", "Shoulder", "Knee", "Quad", "Hamstring",
          "Core", "Spine", "Neck", "Wrist",
          "Biceps", "Triceps"}


def _grupa(cat: str) -> str:
    c = (cat or "").strip()
    if c in ("Movement Prep", "Plyometrics", "Jump", "Throws", "Run",
             "Sled variation", "Isometrics", "Nieprzypisane"):
        return c
    if c in _WZORCE:
        return "Wzorce ruchu"
    if c in _STAWY:
        return "Staw / mięsień"
    return "Nieprzypisane"

CHROME_CSS = """<style>
header[data-testid="stHeader"]{display:none!important}
.stApp .st-key-aph_ack{display:none}
.stApp div[data-testid="stMainBlockContainer"],
.stApp div[data-testid="stAppViewBlockContainer"],
.stApp [data-testid="block-container"],
.stApp .block-container, .stApp .main .block-container
  {padding:0!important;max-width:100%!important}

section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
[data-testid="collapsedControl"]{display:none!important}
.stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"]{background:var(--aph-page)!important}
[data-testid="stCustomComponentV1"]{display:block}
[data-testid="stMain"] [data-testid="stVerticalBlock"]{gap:0!important}
[data-testid="stToast"]{font-family:Archivo,system-ui,sans-serif}
/* u góry dymek stawał na przyciskach „＋ Nowy plan”, „PDF”, „Telefon”, „Udostępnij” */
[data-testid="stToastContainer"]{top:auto!important;bottom:16px!important}
</style>"""

# ciemny: pola w oknach nad powłoką i w panelu Tools, których nie obejmuje vald/wyglad.py
CHROME_CIEMNY = """<style>
html [data-testid="stNumberInputContainer"]{border-color:var(--aph-line)!important}
html [data-testid="stNumberInputContainer"] button,html [data-testid="stFileUploader"] button{
  background:var(--aph-line)!important;border-color:var(--aph-line-h)!important;color:var(--aph-ink)!important}
html [data-testid="stFileUploaderFileName"]{color:var(--aph-ink)!important}
html [data-testid="stDownloadButton"] button[kind="secondary"]{background:var(--aph-card)!important;border-color:var(--aph-line-h)!important}
html [data-testid="stCaptionContainer"] code,html [data-testid="stMarkdownContainer"] code{background:var(--aph-tint)!important}
html [data-baseweb="calendar"] [role="gridcell"]>div{background:transparent}
html [data-baseweb="calendar"] [role="gridcell"]:not([aria-label^="Selected"])::after{background:var(--aph-tint)}
html [data-baseweb="calendar"] [role="gridcell"]:not([aria-label])::after{background:transparent}
html [data-baseweb="calendar"] [aria-label^="Selected"]>div{color:#fff!important}
div[data-testid='stDialog'] div[role='dialog']:has(.aph-pyt-zapis){background:var(--aph-card)!important;
  border:1px solid var(--aph-line)!important;box-shadow:0 18px 48px rgba(0,0,0,.6)!important}
div[data-testid='stDialog'] div[role='dialog']:has(.aph-pyt-zapis)>div{background:transparent!important}
</style>"""


# ---------------------------------------------------------------- pomocnicze
def dymek(tekst: str, icon: str | None = None, duration: str = "short") -> None:
    """Komunikat przed st.rerun(). Zwykły st.toast znikał razem z przebiegiem, po
    0,05 s; ten pokazuje następny przebieg (app.py, main) i raz (2026-12-24)."""
    st.session_state.setdefault("_dymek", []).append(
        {"body": tekst, "icon": icon, "duration": duration})


def _d(iso: str, fmt: str = "%d.%m.%Y") -> str:
    try:
        return pd.Timestamp(iso).strftime(fmt)
    except Exception:
        return ""


def _initials(name: str) -> str:
    parts = [p for p in (name or "").split() if p]
    return "".join(p[0].upper() for p in parts[:2]) or "—"


def _status(p: dict) -> str:
    reczny = (p.get("status_set") or "").strip()
    if reczny and reczny != "Auto":
        return reczny
    if is_current(p):
        return "Trwa"
    end = plan_end(p)
    if end and end < date.today():
        return "Zamknięty"
    return "Szkic"


def _treningi(n: int) -> str:
    if n == 1:
        return "1 trening"
    if 2 <= n <= 4:
        return f"{n} treningi"
    return f"{n} treningów"


_GROUPS_KEY = "plan_groups"


def _groups_defined() -> list[str]:
    """Nazwy folderów zapisane wprost. Foldery są wspólne dla obu paneli,
    tak jak baza planów; pusty folder też ma prawo istnieć (Filip
    2026-09-02: „dodaj folder")."""
    from . import store
    if store.enabled():
        d = store.kv_get(_GROUPS_KEY) or {}
        return [str(x) for x in (d.get("groups") or []) if str(x).strip()]
    try:
        d = json.load(open(GROUPS_PATH, encoding="utf-8"))
    except Exception:
        return []
    return [str(x) for x in (d.get("groups") or []) if str(x).strip()]


_POMINIETE_KEY = "film_pominiete"
POMINIETE_PATH = LIBRARY_DIR / "film_pominiete.json"


def _pominiete() -> list[str]:
    """Ćwiczenia, do których Filip świadomie nie doda filmu — znikają
    z katalogu „Bez filmu", ale zostają w rozpiskach (2026-09-05)."""
    from . import store
    if store.enabled():
        d = store.kv_get(_POMINIETE_KEY) or {}
        return [str(x) for x in (d.get("names") or []) if str(x).strip()]
    try:
        d = json.load(open(POMINIETE_PATH, encoding="utf-8"))
    except Exception:
        return []
    return [str(x) for x in (d.get("names") or []) if str(x).strip()]


def _groups_save(names: list[str]) -> None:
    from . import store
    czyste, widziane = [], set()
    for n in names:
        n = " ".join(str(n).split())
        if n and n.lower() not in widziane:
            widziane.add(n.lower())
            czyste.append(n)
    if store.enabled():
        store.kv_put(_GROUPS_KEY, {"groups": czyste})
    else:
        GROUPS_PATH.parent.mkdir(parents=True, exist_ok=True)
        json.dump({"groups": czyste}, open(GROUPS_PATH, "w", encoding="utf-8"),
                  ensure_ascii=False)


def _foldery() -> list[str]:
    """Wszystkie foldery: z zapisanej listy i te, które są tylko w planach."""
    w_planach = [(pl.get(k) or "").strip() for pl in get_all_plans()
                 for k in ("group", "group2")]
    return _groups_defined() + [g for g in w_planach if g]


def _folder(nazwa: str, poza: str = "") -> str:
    """Wpisana nazwa → pisownia folderu, który już jest: „triathlon” zakładał
    drugi obok „Triathlon” (2026-12-24). Gdy takiego nie ma — sama nazwa.
    `poza`: folder, którego nazwę właśnie zmieniamy."""
    n = " ".join((nazwa or "").split())
    sa = [g for g in _foldery() if g != poza]
    if n in sa:
        return n
    return next((g for g in sa if " ".join(g.split()).lower() == n.lower()), n)


_RECENT_KEY = "recent_plans"


def _recent_all() -> dict:
    """{coach_id: [plan_id, …]} — wspólny magazyn, żeby lista przetrwała
    restart w chmurze; osobna per panel trenera."""
    from . import store
    if store.enabled():
        d = store.kv_get(_RECENT_KEY) or {}
        return d if isinstance(d, dict) else {}
    try:
        d = json.load(open(RECENT_PATH, encoding="utf-8"))
    except Exception:
        return {}
    if isinstance(d, list):          # stary format (jedna lista) = Filip
        return {"filip": d}
    return d if isinstance(d, dict) else {}


def _load_recent() -> list[str]:
    v = _recent_all().get(coaches.current()) or []
    return [i for i in v if isinstance(i, str)]


def _recent_save(d: dict) -> None:
    from . import store
    if store.enabled():
        store.kv_put(_RECENT_KEY, d)
        return
    try:
        RECENT_PATH.parent.mkdir(parents=True, exist_ok=True)
        json.dump(d, open(RECENT_PATH, "w", encoding="utf-8"))
    except Exception:
        pass


def touch_recent(plan_id: str) -> None:
    """Ślad edycji — TYLKO na liście trenera, który właśnie zapisuje.
    Panele nie mieszają się nawzajem, choć baza planów jest wspólna."""
    d = _recent_all()
    ids = [i for i in (d.get(coaches.current()) or []) if i != plan_id]
    ids.insert(0, plan_id)
    d[coaches.current()] = ids[:8]
    _recent_save(d)


def _wroc_do_rozpiski(pick: dict | None) -> None:
    """Z Bazy ćwiczeń z powrotem do treningu, z którego przyszliśmy."""
    ss = st.session_state
    ss.pop("exlib_pick", None)
    ss.pop("exlib_pick_n", None)
    if pick:
        plan = next((p for p in get_all_plans()
                     if p["id"] == pick["plan"]), None)
        ss["tr_athlete_pending"] = plan.get("athlete", "") if plan else ""
        ss["tr_open_plan"] = pick["plan"]
        ss["tr_reopen_workout"] = (pick["plan"], pick["sid"])
    ss["app_mode"] = "training"


def forget_recent(plan_id: str) -> None:
    """Usunięty plan znika z list obu trenerów — inaczej zostaje martwy
    wpis, który zjada miejsce w „Ostatnio edytowane"."""
    if not plan_id:
        return
    d = _recent_all()
    zmiana = False
    for c, ids in list(d.items()):
        czyste = [i for i in (ids or []) if i != plan_id]
        if len(czyste) != len(ids or []):
            d[c] = czyste
            zmiana = True
    if zmiana:
        _recent_save(d)


_SHARE_BASE: list[str] = []
# publiczna strona z samym planem: Vercel (folder vercel/ w repo AthleteLab-app).
# Do 2026-11-11 był tu https://aph-trening.streamlit.app (athlete_app.py) —
# stare linki działają dalej, te same tokeny i ta sama baza; Vercel nie zasypia.
LINK_CHMURA = "https://athlete-lab-app.vercel.app"


def _share_base() -> str:
    """Adres apki do linków. Sekret i plik czytam przy każdym użyciu:
    runner zapisuje do share_base_url.txt nowy adres tunelu przy każdym
    jego starcie, a adres zapamiętany raz na proces dawał linki na martwy
    tunel aż do restartu apki. Raz na proces liczę tylko adres z sieci
    lokalnej (bez sekretu i pliku szło przez socket do 8.8.8.8 przy każdym
    renderze ekranu planu)."""
    from .store import share_base
    base = share_base()
    if not base:
        try:
            base = (LIBRARY_DIR / "share_base_url.txt").read_text().strip().rstrip("/")
        except Exception:
            pass
    if not base and Path("/mount/src").is_dir():
        # apka w Streamlit Cloud (tam repo leży w /mount/src) bez sekretu:
        # linki zawodników na stałą publiczną apkę — adres lokalny chmury
        # byłby martwy (Filip 2026-10-01: link ma działać bez Maca)
        base = LINK_CHMURA
    if not base and _SHARE_BASE:
        return _SHARE_BASE[0]
    if not base:
        ip = "localhost"
        try:
            s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s_.connect(("8.8.8.8", 80))
            ip = s_.getsockname()[0]
            s_.close()
        except Exception:
            pass
        base = f"http://{ip}:8501"
        _SHARE_BASE.append(base)
    return base


_PODGLAD_PORT = 8517


def _podglad_lokalny() -> int:
    """Port strony zawodnika dla przycisku „Telefon”, serwowanej z TEGO kodu
    (vercel/dev_server.py --podglad). Bez niej podgląd pokazywał wersję
    wdrożoną na Vercelu — stary wygląd, dopóki zmiany nie są wypchnięte
    (Filip 2026-12-24). 0 = nie ma jej: chmura (serwer nie jedzie z kodem
    apki) i testy; wtedy podgląd bierze adres z linku zawodnika."""
    import os
    serwer = Path(__file__).resolve().parent.parent / "vercel" / "dev_server.py"
    if (not serwer.is_file() or Path("/mount/src").is_dir()
            or os.environ.get("PYTEST_CURRENT_TEST")):
        return 0
    try:
        socket.create_connection(("127.0.0.1", _PODGLAD_PORT), timeout=0.2).close()
        return _PODGLAD_PORT                       # już działa
    except OSError:
        pass
    import subprocess
    import sys
    from . import store
    env = dict(os.environ)
    klucze = store._creds()                        # atrapa Streamlita w vercel/ nie czyta secrets.toml
    if klucze:
        env["SUPABASE_URL"], env["SUPABASE_KEY"] = klucze
    if store.domyslna_ws():
        env["APH_WORKSPACE"] = store.domyslna_ws()
    try:
        subprocess.Popen([sys.executable, str(serwer), str(_PODGLAD_PORT), "--podglad"],
                         cwd=str(serwer.parent.parent), env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return 0
    return _PODGLAD_PORT


def _share_qr(url: str) -> str:
    """Kod QR linku jako data-URI (PNG) — zawodnik na sali skanuje telefonem
    zamiast dostawać link na czacie. Bez biblioteki `qrcode` pusty string."""
    try:
        import base64
        import io
        import qrcode
        q = qrcode.QRCode(border=1, box_size=4)
        q.add_data(url)
        q.make(fit=True)
        buf = io.BytesIO()
        q.make_image(fill_color="#0F1722", back_color="white").save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _share_url(plan: dict) -> str:
    """Link dla zawodnika. W instancji gościa doklejam &ws=<przestrzeń>:
    apka zawodnika czyta domyślną przestrzeń i bez tego nie znajdowała planu
    („Ten link jest nieaktywny", choć token był dobry) — audyt 2026-09-20."""
    from .store import WS_GLOWNA, domyslna_ws, workspace
    url = f"{_share_base()}/?plan={get_or_create_share_token(plan)}"
    ws = workspace()
    if ws:
        return f"{url}&ws={ws}"
    # konto z pustą przestrzenią (Coach Filip) w instancji z inną domyślną:
    # bez znacznika link szukał planu w przestrzeni Maćka (2026-09-30)
    return f"{url}&ws={WS_GLOWNA}" if domyslna_ws() else url


def _all_names() -> list[str]:
    """Zawodnicy AKTYWNEGO trenera. Plany są wspólne, więc nie dociągam
    nazwisk z planów — inaczej panele widziałyby swoich podopiecznych
    nawzajem (Filip 2026-09-02)."""
    return names_for_coach(coaches.current(), vald_names=_z_testow())


def _z_testow() -> set[str]:
    # nazwiska z testów VALD to zawodnicy Filipa — tylko w jego przestrzeni;
    # konto trenera (i podgląd admina) na apce Filipa ich nie widzi
    from . import store as _st
    return set() if _st.workspace() else {a["name"] for a in get_athletes_summary()}


def _nazwy_osob() -> dict[str, str]:
    """{zajęta nazwa: osoba}. Nazwa z testów kogoś, kto w planach nazywa się
    inaczej, prowadzi do tej osoby — to nie jest druga osoba."""
    profile = load_profiles()
    return {**{n: n for n in [*_all_names(), *profile]}, **podpiete(profile)}


def _goly(t: str) -> str:
    t = unicodedata.normalize("NFD", " ".join((t or "").split()).lower().replace("ł", "l"))
    return "".join(c for c in t if not unicodedata.combining(c))


def _osoba(nazwa: str) -> str:
    """Kto już ma tę nazwę, „” gdy nikt. „filip  dabrowski” to Filip Dąbrowski:
    wielkość liter, spacje i polskie litery bez znaczenia (tak samo ktoMa w JS)."""
    nazwy, n = _nazwy_osob(), _goly(nazwa)
    return nazwy.get(" ".join((nazwa or "").split())) or next(
        (o for k, o in nazwy.items() if _goly(k) == n), "")


def _daj_plan(plan: dict, kto: str) -> None:
    """Plan przechodzi na osobę `kto`, a link zostaje przy tej, która go dostała: z nim otworzyłaby plan
    i wyniki testów innej osoby (2026-12-26). Poprawiona pisownia go nie rusza."""
    if plan.get("athlete") and _goly(plan["athlete"]) != _goly(kto) and plan.get("share_token"):
        zostaw_link(plan, plan["share_token"])
        plan["share_token"] = ""
    plan["athlete"] = kto


def _przepnij_testy(stara: str, nowa: str) -> str:
    """Testy i decyzje o próbach pod nową nazwą. Oddaje powód, gdy się nie da — wtedy nic się nie zmieniło."""
    from . import pt_dane
    try:
        pt_dane._czytaj_osoby()         # uszkodzony plik decyzji wychodzi tutaj, zanim cokolwiek ruszone
        library.rename_athlete(stara, nowa)
    except (ValueError, OSError) as e:
        return str(e)
    pt_dane.zmien_nazwe(stara, nowa)
    if st.session_state.get("loaded_from_library") == stara:       # otwarta w Performance testing
        st.session_state["loaded_from_library"] = nowa
    return ""


def _przepnij_osobe(stara: str, nowa: str) -> None:
    """Co trzyma osobę po nazwie, idzie za jej zmianą: plany (także w koszu, bo
    „Cofnij” oddałoby plan komuś spoza listy), „Do rozpisania”, skoki z VALD
    i wyniki testów na linku zawodnika."""
    from . import store as _st
    from .testy_link import _klucz_osoby
    plany = [pl for pl in get_all_plans() if (pl.get("athlete") or "").strip() == stara]
    kosz, kolejka = _kosz_load(), todos._load()
    w_koszu = [pl for pl in kosz if (pl.get("athlete") or "").strip() == stara]
    w_kolejce = [t for t in kolejka["todos"] if (t.get("osoba") or "").strip() == stara]
    for pl in plany + w_koszu:
        pl["athlete"] = nowa
    for t in w_kolejce:
        t["osoba"] = nowa
        if (t.get("text") or "").startswith(stara):      # tekst zaczyna się od osoby
            t["text"] = nowa + t["text"][len(stara):]
    upsert_plans(plany)
    if w_koszu:
        _kosz_save(kosz)
    if w_kolejce:
        todos._save(kolejka)
    skoki = _st.kv_get("testy_skoki") or {}
    if stara in skoki:
        skoki[nowa] = skoki.pop(stara)
        _st.kv_put("testy_skoki", skoki)
    link = _st.kv_get("testy_link") or {}
    wyniki, z, na = link.get("osoby") or {}, _klucz_osoby(stara), _klucz_osoby(nowa)
    moje = [k for k in wyniki if k.startswith(z)]        # klucz: „osoba|folder”
    for k in moje:
        wyniki[na + k[len(z):]] = wyniki.pop(k)
    if moje:
        _st.kv_put("testy_link", link)


def _przypisz_zawodnika(name: str) -> None:
    """Nowa osoba wpisana w formularzu planu — profil trafia do panelu
    trenera, który ją dodał (inaczej zniknęłaby z jego listy)."""
    name = " ".join((name or "").split())
    if not name:
        return
    if get_profile(name):
        if not coach_of(name):
            set_coach(name, coaches.current())
    else:
        save_profile(name, coach=coaches.current())


# ---------------------------------------------------------------- dane
_KLUCZE = ("training_plans", "exercise_library", "athlete_profiles",
           "plan_todos", "recent_plans", "plan_groups", "film_pominiete", "sciagi",
           "exercise_aliases")


def rozgrzej_magazyn() -> None:
    """Klucze ekranu trenera jednym zapytaniem na początku przebiegu. Po
    wygaśnięciu cache (15 s) konta, dane przestrzeni i nakładki Bazy szły
    po kolei: 3 zapytania u trenera, 6 u admina, 0,5-1 s na klik (audyt
    2026-09-28). Lista przestrzeni do nakładek z poprzedniego odczytu kont."""
    from . import konta as _konta, store as _st
    if not _st.enabled() or not st.session_state.get(_konta.S_ZALOGOWANY):
        return
    klucze = ["konta", *_KLUCZE, "exercise_library_own"]
    if not _st.workspace():
        stare = ((_st._cache.get("konta") or (0, None))[1] or {}).get("konta") or []
        for k in stare:
            ws = _st._czysta_ws((k.get("workspace") or "") if isinstance(k, dict) else "")
            if ws:
                klucze.append(f"ws/{ws}/exercise_library_own")
    ev = st.session_state.get("aph_shell")
    if isinstance(ev, dict) and ev.get("action") == "odswiez" and ev.get("seq") != st.session_state.get("shell_seq"):
        for k in klucze:          # powrót do karty: plan dopisany przed chwilą z czatu, więc nie z cache
            _st.invalidate(k)
    _st.kv_get_many(klucze)


def _planow(n: int) -> str:
    if n == 1:
        return "plan"
    return "plany" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "planów"


def _plany_trenera(plans: list[dict]) -> list[dict]:
    """Plany widoczne w panelu aktywnego trenera.

    Baza planów jest wspólna (jeden magazyn), ale każdy panel ma pokazywać
    tylko swoje — inaczej lista puchnie o cudze rozpiski (Filip 2026-09-05).
    Przypisanie idzie po zawodniku: profil bez znacznika trenera należy do
    Filipa, więc plany klubowe i osób sprzed podziału zostają u niego.
    """
    from . import profiles as _pr
    kto = (coaches.current() or "").strip().lower()
    trener_by = {n.strip().lower(): (p.get("coach") or "").strip().lower()
                 for n, p in _pr.load_profiles().items()}

    def moj(plan: dict) -> bool:
        c = trener_by.get((plan.get("athlete") or "").strip().lower(), "")
        return c == kto or (not c and kto == "filip")

    return [p for p in plans if moj(p)]


def _profil_karta(name: str, plans: list[dict]) -> dict:
    """Kafelek na liście podopiecznych — tyle, ile widać bez wchodzenia."""
    d = roster.profil(name, plans)
    biez = d["current"]
    return {
        "name": name,
        "initials": _initials(name),
        "plans_n": len(d["plans"]),
        "tests_n": sum(bool(t["result"]) or not (t["date"] and t["date"] >= date.today().isoformat()) for t in d["tests"]),
        "current": (biez or {}).get("name", ""),
        "current_id": (biez or {}).get("id", ""),
        "last": _d(d["plans"][0].get("start_date") or d["plans"][0].get("created") or "")
                if d["plans"] else "",
    }


def _wykonanie_profilu(plany: list[dict]) -> list[dict]:
    """Co zawodnik odklikał na telefonie — do panelu trenera, najnowsze pierwsze.

    Jeden wpis = jeden trening w jednym tygodniu: serie z ciężarem i powtórzeniami
    plus to, czego zawodnik świadomie nie zrobił (Filip 2026-09-18)."""
    from .training import ktory_raz, nr_tygodnia, podejscia, przecinek_dziesietny, wykonanie_sesji
    from .ui_training import _tr_nazwa_dnia
    out = []
    for p in plany:
        for i, s in ((i, y) for i, x in enumerate(ensure_sessions(p)) for y in podejscia(x)):
            dzien = _tr_nazwa_dnia(s, i)
            zrobione = s.get("done_weeks") or {}
            zaczete = s.get("started_weeks") or {}
            for wk in range(1, int(p.get("weeks") or 4) + 1):
                poz = wykonanie_sesji(s, wk)
                # ćwiczenie usunięte z planu zostaje w historii (removed_items
                # było tylko zapisywane — wyniki znikały z Wykonania, A4-04)
                for x in wykonanie_sesji({"items": s.get("removed_items") or []}, wk):
                    x["exercise"] = f"{x['exercise']} (usunięte)"
                    poz.append(x)
                if not poz:
                    continue
                # „67.5” z telefonu obok „62,5” z trybu trenera (audyt A2-14)
                for x in poz:
                    for sr in x["serie"]:
                        sr["kg"] = przecinek_dziesietny(sr["kg"])
                        sr["kg_l"] = przecinek_dziesietny(sr.get("kg_l"))
                        sr["rpe"] = przecinek_dziesietny(sr["rpe"])
                iso = zrobione.get(str(wk)) or zaczete.get(str(wk)) or ""
                out.append({
                    "sekcje": _wykonanie_sekcje(s, wk),
                    "plan": p.get("name", ""),
                    "plan_id": p.get("id", ""), "sid": s.get("id", ""), "wk": wk,
                    "trening": dzien,
                    "week": nr_tygodnia(p, wk),
                    # tydzień powtórzony: który to raz; 0 = robiony raz
                    "raz": s.get("nr") or (ktory_raz(p, wk) if ktory_raz(p, wk) > 1 else 0),
                    "date": _d(iso) if iso else "—",
                    "iso": iso,
                    "status": ("zapisany" if str(wk) in zrobione
                               else "w toku" if str(wk) in zaczete else "wpisy"),
                    "zrobione": sum(x["zrobione"] for x in poz),
                    "pominiete": sum(x["pominiete"] for x in poz),
                    "ocena": (s.get("ocena_weeks") or {}).get(str(wk)) or 0,
                    "uwaga": str((s.get("uwaga_weeks") or {}).get(str(wk)) or ""),
                    "pozycje": poz,
                })
    out.sort(key=lambda r: (r["iso"], r["week"]), reverse=True)
    # bez limitu: 12 wpisów przy 3 treningach w tygodniu gubiło W1 już po
    # czterech tygodniach, a licznik „(12)” udawał całość (audyt A4-02)
    return out


def _ponad_rozpiske(rpe, plan: str) -> bool:
    """Seria cięższa, niż miała być: „9” przy rozpisanym 8 (z „7-8” i „7/8” liczy się wyższe)."""
    try:
        gora = max(float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", plan or ""))
        return float(str(rpe).replace(",", ".")) > gora
    except ValueError:                    # bez RPE w planie albo we wpisie
        return False


def _wykonanie_sekcje(s: dict, wk: int, nazwy: dict = {}, bez_filmu=None) -> list[dict]:
    """Trening z tygodnia wk ułożony jak na telefonie (Filip 2026-09-30):
    sekcje z kolorami, w każdej ćwiczenia z dawką, zrobionymi seriami
    i notatką zawodnika; ćwiczenie bez wpisu też jest — widać, czego nie
    zrobił (poza tym, którego w tym tygodniu nie ma). Usunięte z planu tylko z wpisami, z dopiskiem.
    „id” łączy to samo ćwiczenie między tygodniami i podejściami; nazwy = {dawna nazwa: obecna}."""
    from .training import TESTY_CM, poza_tygodniem, przecinek_dziesietny, stan_serii, week_params
    from .ui_training import (_PV_SEKCJE, _TRK_KOLEJNOSC, _pv_etykiety, _pv_sekcja_kolory, _trk_dawka_pelna,
                              _trk_kg_txt, _trk_max_kg, _trk_rpe_plan, _trk_serie_plan)
    pozycje = [(it, False) for it in (s.get("items") or [])]
    pozycje += [(it, True) for it in (s.get("removed_items") or [])]
    obecne = []
    for it, _ in pozycje:
        if (it.get("section") or "Main") not in obecne:
            obecne.append(it.get("section") or "Main")
    kolejnosc = sorted(obecne, key=lambda x: (_TRK_KOLEJNOSC.index(x) if x in _TRK_KOLEJNOSC
                                              else len(_TRK_KOLEJNOSC), obecne.index(x)))
    out = []
    for sec in kolejnosc:
        acc, tint = _pv_sekcja_kolory(sec)
        # te same numery co na telefonie zawodnika
        numery = iter(_pv_etykiety([(0, it) for it, usuniete in pozycje if not usuniete and (it.get("section") or "Main") == sec
                                    and not poza_tygodniem(it, wk)], sec))
        wiersze, bylo = [], []
        for it, usuniete in pozycje:
            if (it.get("section") or "Main") != sec:
                continue
            n = str(it.get("exercise") or "").strip().lower()
            bylo.append((nazwy.get(n, n), usuniete))        # ukryte w tym tygodniu też liczą się do numeru
            if not usuniete and poza_tygodniem(it, wk):
                continue
            slot, p = "" if usuniete else next(numery), week_params(it, wk)
            # ciężar prawa/lewa jednym napisem („P 27,5 L 32,5”) — kafelek
            # w Wykonaniu dokleja „kg × powt.” jak dotąd
            wpis = [x for x in (p.get("sets_done") or []) if isinstance(x, dict)]
            rpe = _trk_rpe_plan(it, wk, len(wpis))
            serie = [{"kg": _trk_kg_txt(x),
                      "reps": str(x.get("reps") or "").strip(),
                      "rpe": przecinek_dziesietny(x.get("rpe")), "stan": stan_serii(x),
                      **({"ponad": True} if rpe and _ponad_rozpiske(x.get("rpe"), rpe[i]) else {})}
                     for i, x in enumerate(wpis)]
            serie = [x for x in serie if x["stan"] or x["kg"] or x["reps"] or x["rpe"]]
            nota = str(p.get("session_note") or "").strip()
            nazwa = str(p.get("wpisana_nazwa") or "").strip()
            if (usuniete or not n) and not (serie or nota):
                continue
            stany, w_planie = [x["stan"] for x in serie], _trk_serie_plan(it, wk)[0]
            ok = [x for x in wpis if stan_serii(x) == "ok"]
            wiersze.append({
                "slot": slot, "exercise": it.get("exercise", "") + (" (usunięte)" if usuniete else ""),
                # „Core”: zawodnik wpisuje, co zrobił, i w każdym tygodniu może to być co innego
                "wpisana": nazwa, "dawka": _trk_dawka_pelna(p), "serie": serie, "note": nota,
                "t": str(it.get("tempo") or "").strip(), "uw": str(it.get("note") or "").strip(),
                "cm": n in TESTY_CM,            # skok w dal: wynik w cm, nie ciężar (Filip 2026-12-28)
                "bf": bool(bez_filmu and not usuniete and bez_filmu(it)),
                # zaczęte i niedokończone („1/4 serii”): 0, gdy całe, nietknięte albo pominięte serie są oznaczone
                "serii": w_planie if 0 < stany.count("ok") + stany.count("skip") < w_planie else 0,
                "id": f"{'usunięte ' if usuniete else ''}{bylo[-1][0]}|{bylo.count(bylo[-1])}",
                "top": _trk_max_kg(ok),
                # osobny ciężar na stronę: zmiana też osobno, inaczej postęp słabszej nogi wychodził „0 %”
                "strony": [_trk_max_kg([{"kg": x.get(s_)} for x in ok]) for s_ in ("kg", "kg_l")] if any(
                    x.get("kg_l") for x in ok) else None})
        if wiersze:
            out.append({"key": sec, "tytul": _PV_SEKCJE.get(sec, (0, 0, sec))[2],
                        "acc": acc, "tint": tint, "pozycje": wiersze,
                        # zrobione w całości: bez wpisu, z pominiętą albo brakującą serią się nie liczą
                        "cale": sum({x["stan"] for x in w["serie"]} & {"ok", "skip"} == {"ok"} and not w["serii"] for w in wiersze)})
    return out


def _przebieg(p: dict, bez_filmu=None) -> dict:
    """Cały plan dla trenera: rozpiska i obok wpisy zawodnika (Filip 2026-12-27: „po kliknięciu w powiadomienie widzę
    ten trening, przeklikuję tydzień po tygodniu i A B C”, „widoczność całego planu z planem i wykonaną częścią”).
    dni = treningi planu, w każdym kol = tydzień (powtarzany tydzień: każde podejście osobno); puste = bez ćwiczeń."""
    from .training import _ma_wpisy, ktory_raz, nr_tygodnia, podejscia
    from .ui_training import _tr_nazwa_dnia
    sesje, tygodni, dni, puste = ensure_sessions(p), int(p.get("weeks") or 4), [], []
    # plan skrócony po treningu: tydzień z wpisami dalej da się otworzyć (prowadzi do niego powiadomienie)
    tygodni = max([tygodni, *(wk for wk in range(tygodni + 1, 21) for s in sesje if any(_ma_wpisy(y, wk) for y in podejscia(s)))])
    powody = {(r["wk"], r["nr"] + 1): r.get("powod") or "" for s in sesje for r in s.get("powtorki") or []}
    for i, s in enumerate(sesje):
        nazwy = {str(b).strip().lower(): str(it.get("exercise") or "").strip().lower()
                 for it in s.get("items") or [] for b in it.get("bylo") or []}
        for it in s.get("items") or []:         # dawna nazwa, którą nosi dziś inne ćwiczenie, należy do niego
            nazwy.pop(str(it.get("exercise") or "").strip().lower(), None)
        kol = []
        for wk in range(1, tygodni + 1):
            k, razy = str(wk), ktory_raz(p, wk)
            for y in podejscia(s):
                if y is not s and y["wk"] != wk:
                    continue
                sek = _wykonanie_sekcje(y, wk, nazwy, bez_filmu)
                cw = [w for x in sek for w in x["pozycje"]]
                zrob, zacz = (y.get("done_weeks") or {}).get(k), (y.get("started_weeks") or {}).get(k)
                wpisy = any(w["serie"] or w["note"] for w in cw)
                raz = y.get("nr") or (razy if razy > 1 else 0)
                kol.append({
                    "wk": wk, "week": nr_tygodnia(p, wk), "raz": raz, "powod": powody.get((wk, raz), ""),
                    "iso": zrob or zacz or "", "date": _d(zrob or zacz, "%d.%m") if zrob or zacz else "",
                    "status": "zapisany" if zrob else "w toku" if zacz else "wpisy" if wpisy else "",
                    "ocena": (y.get("ocena_weeks") or {}).get(k) or 0,
                    "czas": (y.get("czas_weeks") or {}).get(k) or 0,
                    "uwaga": str((y.get("uwaga_weeks") or {}).get(k) or ""),
                    "cw": len(cw), "cale": sum(x["cale"] for x in sek),
                    "nie": sum(any(x["stan"] == "skip" for x in w["serie"]) for w in cw),
                    "noty": sum(bool(w["note"]) for w in cw),
                    "sekcje": sek})
        dzien = {"sid": s.get("id", ""), "nazwa": _tr_nazwa_dnia(s, i)}
        if any(c["sekcje"] for c in kol):
            dni.append({**dzien, "kol": kol})
        else:
            puste.append(dzien)
    koniec, teraz = plan_end(p), tydzien_osoby(p) if is_current(p) else 0
    # daty tygodni z daty startu; po powtórzonym tygodniu dalsze idą później, więc bez dat
    daty = {}
    if koniec and not powody:
        pon = date.fromisoformat(p["start_date"])
        daty = {str(wk): f"{pon + timedelta(days=7 * wk - 7):%d.%m} – {pon + timedelta(days=7 * wk - 1):%d.%m}"
                for wk in range(1, int(p.get("weeks") or 4) + 1)}
    # po końcu planu ostatni tydzień, przed startem pierwszy — jak w linku zawodnika
    return {"id": p.get("id", ""), "name": p.get("name", ""), "weeks": tygodni, "od": nr_tygodnia(p, 1), "dni": dni,
            "puste": puste, "daty": daty, "teraz": teraz, "tydz": teraz or (tygodni if koniec and date.today() > koniec else 1)}


def _ile_treningow(p: dict) -> int:
    """Treningi planu, w których są ćwiczenia: pusty, dodany i zostawiony, to jeszcze nie trening."""
    return sum(any((it.get("exercise") or "").strip() for it in s.get("items") or []) for s in ensure_sessions(p))


# Przegląd osoby: trendy głównych metryk z platform (Filip 2026-12-23). Liczy je
# warstwa Performance testing (pt_dane: wynik dnia = najlepsza próba, RSI-mod
# z Imp-Mom, asymetria = (P − L) / większa × 100) — tu tylko wybór wierszy.
# Squat jump bez własnej karty: wchodzi przez EUR we wskaźnikach.
# Przegląd podopiecznego — ogólny zarys, głębsza analiza zostaje w Performance testing
# (Filip 2026-12-23): DJ bez Peak Drive-Off, Squat Jump tylko jako EUR we wskaźnikach.
# Od 2026-12-25: CMJ bez asymetrii, z Eccentric Peak Velocity; ASH samo Peak Force; Ankle i Knee ISO push;
# Drop Jump: czas kontaktu i wysokość z tego samego skoku co RSI, jak na Przeglądzie w Performance testing
# Od 2026-12-26 testy siły to te same słupki 3D z progami; asymetria nóg stoi przy sile, bez osobnego wiersza
_TRENDY = [
    ("CMJ", ("jh", "rsimod", "epv")),
    ("SLJ", ("jh", "rsimod")),
    ("DJ", ("rsi", "ctk", "jh", "a:Peak Drop Landing Force")),
    ("HJ", ("rsi",)),
    ("IMTP", ("pfn", "pfbw", "f100", "f200", "a:Peak Force")),
    ("ISOSQT", ("pfn", "pfbw", "f100", "f200")),
    ("RSAIP", ("pfbw",)),
    ("RSKIP", ("pfbw",)),
    ("SLHNTI", ("pfmax",)),
    ("SLHNNI", ("pfmax",)),
    ("SHLDISOI", ("pfkg",)),
    ("SHLDISOY", ("pfkg",)),
    ("SHLDISOT", ("pfkg",)),
]


def _trendy(name: str) -> dict | None:
    """Karty trendów osoby albo None (brak testów, konto bez Performance testing).
    Osoba z planów może mieć w VALD inne nazwisko — profil trzyma je w `vald`."""
    from . import pt_dane, profiles, zalecenia, store as _st
    from .testy_link import _strefy_rsi, tabela_stref
    # biblioteka VALD to zawodnicy Filipa — w cudzej przestrzeni jej nie pokazuję
    # (tak samo _all_names)
    if _st.tylko_plany() or _st.workspace():
        return None
    try:
        vald = (profiles.get_profile(name) or {}).get("vald") or name
        prof = profiles.get_profile(vald) or {}
        plec = (prof.get("sex") or "").lower()
        # te same argumenty co w Performance testing — wynik wspólny, liczony raz
        dane = pt_dane.zbuduj(vald, strefy_rsi=_strefy_rsi(plec), strefy_eur=tabela_stref("EUR_ZONES"),
                              strefy_dsi=tabela_stref("DSI_ZONES"),
                              plec={"male": "M", "female": "K"}.get(plec), notatki=prof.get("test_notes"))
        testy = dane["testy"]
        if not testy:
            return None

        def obce(*typy: str) -> set:
            """Dni, w których na platformie ważył się ktoś inny (pt_dane: `inna_masa`)
            — to zwykle cudzy test w profilu, nie wynik osoby."""
            return {d for typ in typy for d in (testy.get(typ) or {}).get("inna_masa") or []}

        def pkt(v: dict, bez: set = frozenset()) -> list:
            return [{"d": d, "v": v[d]} for d in sorted(v) if v[d] is not None and d not in bez]

        def ost(zm: dict | None, v: dict, punkty: list, bez: set):
            """Δ % ostatniego dnia do poprzedniego (liczy pt_dane). Brak, gdy poprzedni
            dzień z wynikiem był cudzy — zmiana byłaby policzona do nie tej osoby."""
            if len(punkty) < 2:
                return None
            wczesniej = [d for d in sorted(v) if v[d] is not None and d < punkty[-1]["d"]]
            if wczesniej and wczesniej[-1] in bez:
                return None
            return (zm or {}).get(punkty[-1]["d"])

        def metryka(t: dict, wid: str, bez: set) -> dict | None:
            w = next((w for w in t.get("przeglad", []) + t["wiersze"] if w["id"] == wid), None)
            if not w:
                return None
            m = {"nazwa": w["nazwa"], "j": w["j"], "dec": w["dec"], "kier": w["kier"],
                 "regula": w["regula"]}
            if w["typ"] == "asym":
                m.update(typ="asym", nazwa="Asymetria " + w["nazwa"], prog=w.get("prog", 10),
                         prog2=15 if w.get("prog", 10) == 10 else None,
                         pkt=pkt(w["v"], bez))
            elif w["typ"] == "lp":
                L, P = pkt(w["L"], bez), pkt(w["P"], bez)
                m.update(typ="lp", L=L, P=P, zmL=ost(w.get("zmL"), w["L"], L, bez),
                         zmP=ost(w.get("zmP"), w["P"], P, bez))
                m["pkt"] = L or P
                if t["rodzina"].startswith("iso"):
                    m.update({"as": pkt(w["as"], bez), "cele": pt_dane.podpisy_progow(w)})
            else:
                m.update(typ="v", pkt=pkt(w["v"], bez))
                m["zm"] = ost(w.get("zm"), w["v"], m["pkt"], bez)
                if w.get("n") and m["pkt"]:          # IMTP: obok × masy ciała także N
                    n = w["n"].get(m["pkt"][-1]["d"])
                    m["dop"] = f"{n:.0f} N" if n else ""
                sk = m["pkt"] and not w.get("skrzynia") and (w.get("skok") or {}).get(m["pkt"][-1]["d"])
                if sk:                               # Hop Test: przy RSI kontakt i wysokość tego skoku
                    m["dop"] = f"{sk[0]:.0f} ms · {sk[1]:.1f} cm".replace(".", ",")
                if w.get("strefa") and m["pkt"]:     # RSI: strefa ostatniego wyniku
                    m["strefa"] = w["strefa"].get(m["pkt"][-1]["d"])
                if w.get("skrzynia") and m["pkt"]:   # Drop Jump: przy innej skrzyni nie ma zmiany w %
                    cm = ["–".join(dict.fromkeys(f"{x:.0f}" for x in w["skrzynia"][p["d"]]))
                          for p in m["pkt"][-2 if m["zm"] is None else -1:] if w["skrzynia"].get(p["d"])]
                    m["dop"] = f"skrzynia {' → '.join(dict.fromkeys(cm))} cm" if cm else ""
            return m if m.get("pkt") else None

        def z_najlepszego(t: dict) -> dict:
            """Drop Jump: czas kontaktu i wysokość skoku, z którego jest RSI dnia (średnie z 3 prób
            zostają na stronie testu)."""
            rsi = next(w for w in t["wiersze"] if w["id"] == "rsi")
            skok = {d: next((p["w"] for p in t["proby"][d] if p["id"] == i), {}) for d, i in t["naj"].items()}

            def wiersz(w):
                if w["id"] not in ("ctk", "jh"):
                    return w
                v = {d: x.get(w["id"]) for d, x in skok.items()}
                return {**w, "v": v, "regula": rsi["regula"],
                        "zm": pt_dane._zmiany(v, w["dec"], lambda a, b: rsi["zm"].get(a) is not None)[0]}
            return {**t, "wiersze": [wiersz(w) for w in t["wiersze"]]}

        karty = []
        for typ, wiersze in _TRENDY:
            t = testy.get(typ)
            if not t:
                continue
            if typ == "DJ":
                t = z_najlepszego(t)
            if typ + ":as" in dane["ukryte"]:       # asymetria IMTP tylko u tych, którym ją włączono
                wiersze = wiersze[:-1]
            met = [m for m in (metryka(t, w, obce(typ)) for w in wiersze) if m]
            if met:
                # nagłówek z dni, które mają pokazany wynik — nie z dni z samymi próbami
                dni_m = sorted({q["d"] for m in met for k in ("pkt", "L", "P")
                                for q in m.get(k) or []})
                karty.append({"test": typ, "nazwa": t["nazwa"], "pl": t["pl"], "sila": t["rodzina"].startswith("iso"),
                              "dni": len(dni_m), "ostatni": dni_m[-1], "metryki": met})

        dj = next((k["ostatni"] for k in karty if k["test"] == "DJ"), "")
        # Hop Test starszy niż Drop Jump zostaje w swojej zakładce, tak samo jak na Przeglądzie
        karty = [k for k in karty if not (k["test"] == "HJ" and k["ostatni"] < dj)]

        def tabela(klucz: str) -> list:
            """Tabela stref: nazwa, zakres, barwa, co strefa oznacza, nad czym pracować."""
            return [{"n": z["name"], "z": z["label"], "k": z["color"], "co": z.get("opis") or z.get("desc") or "",
                     "rob": z.get("krotko") or ""} for z in dane["strefy"][klucz]]

        wsk = []
        for w in dane["wskazniki"]:        # EUR (dni SJ) i DSI (dni IMTP), te same co w Performance testing
            # DSI: CMJ z dnia IMTP albo z najbliższego (Filip 2026-12-24)
            eur, z = w["id"] == "eur", w.get("cmj_dzien") or {}
            bez = obce("SJ" if eur else "IMTP") | {d for d in w["v"] if z.get(d, d) in obce("CMJ")}
            p = pkt(w["v"], bez)
            if not p:
                continue
            o = p[-1]["d"]
            wsk.append({"nazwa": w["nazwa"], "test": "SJ" if eur else "IMTP", "dec": w["dec"], "kier": w["kier"],
                        "opis": ("najlepszy CMJ ÷ SJ, " if eur else "Concentric Peak Force z CMJ ÷ Peak Force z IMTP, ")
                                + (f"CMJ z {z[o][8:]}.{z[o][5:7]}" if o in z else "ten sam dzień"),
                        "pkt": p, "zm": ost(w.get("zm"), w["v"], p, bez),
                        "strefy": tabela(w["id"]), "strefa": w["strefa"].get(o)})
        # same testy spoza przeglądu (np. Squat): kart nie ma, ale kafelek
        # Performance testing dalej prowadzi do analizy
        return {"karty": karty, "wskazniki": wsk, "rsi": {"plec": dane["osoba"]["plec"], "strefy": tabela("rsi")},
                "dni": len(dane["dni"]),
                "ostatni": dane["dni"][-1]["d"] if dane["dni"] else "",
                "vald": vald, "trener": zalecenia.dla_trenera(dane)}
    except Exception:
        import logging
        logging.getLogger("vald.shell").exception("trendy testów: %s", name)
        return None


def _starty_osoby(name: str) -> list:
    """Starty przed nami, najbliższy pierwszy. Dokładna data znika dzień po
    starcie (zawody kilkudniowe: po ostatnim dniu), szacunkowa („przełom maja
    i czerwca") miesiąc po swojej dacie."""
    from . import profiles
    dzis = date.today()
    out = []
    for s_ in profiles.starty(name):
        try:
            d_ = date.fromisoformat(s_.get("data") or "")
        except ValueError:
            d_ = None
        try:
            do_ = date.fromisoformat(s_.get("do") or "")
        except ValueError:
            do_ = d_
        if d_ and (dzis - (do_ or d_)).days > (31 if s_.get("szac") else 0):
            continue
        # bez daty: „lato" to dalej szacunek, ale brak wpisu albo „31.02" nie
        kiedy_ = s_.get("kiedy") or ""
        brak = "" if d_ else ("bez daty" if not kiedy_ else
                              "sprawdź datę" if re.search(r"\d\.\d", kiedy_) else "")
        out.append({"id": s_.get("id", ""), "nazwa": s_.get("nazwa", ""), "brak": brak,
                    "kiedy": s_.get("kiedy", ""), "szac": bool(s_.get("szac")),
                    "dni": (d_ - dzis).days if d_ and not s_.get("szac") else None,
                    "_k": d_.isoformat() if d_ else "9999"})
    out.sort(key=lambda x: x.pop("_k"))
    return out


def _profil_pelny(name: str, plans: list[dict]) -> dict:
    """Cały profil jednej osoby: plan bieżący, historia, testy z datami."""
    d = roster.profil(name, plans)
    biez_id = (d["current"] or {}).get("id", "")

    def _plan(p: dict) -> dict:
        return {
            "id": p.get("id", ""),
            "name": p.get("name", ""),
            "date": daty_planu(p),
            "weeks": int(p.get("weeks") or 4),
            "workouts": _treningi(_ile_treningow(p)),
            "stan": "akt" if p.get("id") == biez_id else "zapl" if (p.get("start_date") or "") > date.today().isoformat() else "stary",
            "group": (p.get("group") or "").strip(),
        }

    # skoki z VALD (tools/testy_skoki.py): CMJ najwyższy skok + jego RSI-mod,
    # SJ najwyższy skok — jeden wiersz na dzień testów (Filip 2026-10-22)
    try:
        from . import store as _st
        skoki = (_st.kv_get("testy_skoki") or {}).get(name) or []
    except RuntimeError:
        skoki = []

    def _pl(x, n: int) -> str:
        return "—" if x is None else f"{x:.{n}f}".replace(".", ",")

    # tydzień bieżącego planu („tydzień 3 z 4") i dni do jego końca
    biez_tydz = None
    if d["current"] and is_current(d["current"]):
        biez_tydz = {"nr": tydzien_osoby(d["current"]), "z": int(d["current"].get("weeks") or 4),
                     "zostalo": (plan_end(d["current"]) - date.today()).days}
    prof = get_profile(name) or {}
    # dyscyplina = folder najnowszego planu z folderem (Football, MMA…)
    folder = next(((p.get("group") or "").strip() for p in d["plans"]
                   if (p.get("group") or "").strip()), "")

    return {
        "name": name,
        "initials": _initials(name),
        "folder": folder,
        **{k: prof.get(k) or "" for k in ("sex", "sport", "notes")},
        "biez_tydz": biez_tydz,
        "starty": _starty_osoby(name),
        "vald": _trendy(name),
        # od najnowszego; kafelek otwiera ten pierwszy na ekranie jego planu
        "wykonanie": [{k: w[k] for k in ("iso", "date", "plan_id", "sid", "wk", "raz")} for w in _wykonanie_profilu(d["plans"])],
        "current": _plan(d["current"]) if d["current"] else None,
        # datami, od najnowszego (Filip 2026-12-27)
        "plans": [_plan(p) for p in sorted(d["plans"], key=lambda p: p.get("start_date") or p.get("created") or "", reverse=True)],
        "tests": [{
            "exercise": t["exercise"],
            "part": t.get("part", "Inne"),
            "date": _d(t["date"]) if t["date"] else "—",
            "iso": t["date"],
            "rm": t["rm"],
            "dose": t["dose"],
            "result": t["result"],
            "plan": t["plan"],
            "plan_id": t["plan_id"],
            "week": t["week"],
            "future": bool(t["date"] and t["date"] >= date.today().isoformat()),
        } for t in d["tests"]],
        "skoki": [{"date": _d(w.get("date", "")), "cmj": _pl(w.get("cmj"), 1),
                   "rsi": _pl(w.get("rsi"), 2), "sj": _pl(w.get("sj"), 1)} for w in skoki],
    }


def _zmien_nazwe_cwiczenia(stara: str, nowa: str) -> tuple[int, str]:
    """Nowa nazwa wchodzi do Bazy i do wszystkich rozpisek.

    Lista „Bez filmu” jest budowana z nazw w planach, więc sama poprawka
    w Bazie nic by nie dała — pozycja wróciłaby ze starą nazwą (Filip
    2026-09-05). Zwraca (ile pozycji w planach, komunikat o Bazie).
    """
    exs = exlib.exercises()
    wpis = next((e for e in exs
                 if (e.get("name") or "").strip().lower() == stara.lower()), None)
    kolizja = next((e for e in exs
                    if (e.get("name") or "").strip().lower() == nowa.lower()
                    and (wpis is None or e.get("id") != wpis.get("id"))), None)
    info = ""
    if kolizja:
        info = f'w Bazie było już „{kolizja.get("name")}” — rozpiski idą na ten wpis'
    elif wpis:
        e2 = dict(wpis)
        e2["name"] = nowa
        exlib.upsert_exercise(e2)
    else:
        info = "tego ćwiczenia nie ma w Bazie — poprawione tylko w rozpiskach"
    return _przepnij_rozpiski(stara, nowa), info


def _przepnij_rozpiski(stara: str, nowa: str) -> int:
    """Nazwa ćwiczenia stara → nowa we wszystkich rozpiskach, jednym
    zapisem planów. Film jest szukany po nazwie, więc pozycja ze starą
    nazwą traci link. Zwraca, ile pozycji zmieniono."""
    from .dyktando import intensywnosc, przepnij_aliasy
    from .training import podejscia, zapamietaj_nazwe

    def klucz(n):
        return " ".join((n or "").split()).lower()
    # „X (medium)” bez własnego wpisu w Bazie to dalej X (exlib.film), a zostawało ze starą
    # nazwą i bez filmu. Stara nazwa dołożona, bo w Bazie stoi już nowa (2026-12-24)
    baza = {klucz(n): klucz(n) for n in [stara, *(e.get("name") for e in exlib.exercises())]}

    def po_zmianie(n):
        if exlib.film(baza, klucz(n)) != klucz(stara):
            return n
        nawias = intensywnosc(n)[1]
        return nowa if klucz(n) == klucz(stara) else f"{intensywnosc(nowa)[0]} {nawias}".strip()

    ile, zmienione = 0, []
    for pl in get_all_plans():
        zmiana = False
        for sesja in (y for x in (pl.get("sessions") or []) for y in podejscia(x)):
            for it in (sesja.get("items") or []):
                byla = it.get("exercise") or ""
                if po_zmianie(byla) != byla:
                    it["exercise"] = po_zmianie(byla)
                    zapamietaj_nazwe(it, byla)
                    zmiana = True
                    ile += 1
        if zmiana:
            zmienione.append(pl)
    upsert_plans(zmienione)
    przepnij_aliasy(po_zmianie)
    return ile


def _narzedzia() -> list[dict]:
    """TOOLS w menu: najpierw tabele rysowane w apce (vald/narzedzia.py), potem
    obrazy dodane przez trenera (vald/sciagi.py) — tytuły, treść po kliknięciu.
    Obraz o tym samym tytule co tabela wbudowana jest pomijany (zastąpiony)."""
    from . import narzedzia, sciagi
    wbud = [{"id": n["id"], "tytul": n["tytul"]} for n in narzedzia.NARZEDZIA]
    tytuly = {n["tytul"].strip().lower() for n in wbud}
    try:
        obrazy = [{"id": x["id"], "tytul": x["tytul"]} for x in sciagi.lista()
                  if x["tytul"].strip().lower() not in tytuly]
    except RuntimeError:
        obrazy = []
    return wbud + obrazy


_TODO_DASH: dict = {}


def _todo_dashboardu() -> list[dict]:
    """Otwarte pozycje „Praca" z TO DO Personal Dashboardu na tym samym komputerze
    (Filip 2026-12-23: plany wpisane tam mają się pojawiać tutaj, z terminem).
    Tylko odczyt pliku stanu — odhacza się tam. Brak pliku (chmura) = []."""
    sciezka = Path.home() / "PersonalDashboard" / "dane" / "stan.json"
    try:
        sta = sciezka.stat()
    except OSError:
        return []
    odcisk = (sta.st_mtime_ns, sta.st_size)
    if _TODO_DASH.get("odcisk") != odcisk:
        try:
            stan = json.loads(sciezka.read_text("utf-8")).get("stan")
            stan = json.loads(stan) if isinstance(stan, str) else stan
            lista = ((stan or {}).get("settings") or {}).get("todo") or []
            lista = [{"id": str(t.get("id") or ""), "tekst": " ".join(str(t.get("tekst") or "").split()),
                      "termin": str(t.get("termin") or "")[:10]}
                     for t in lista if isinstance(t, dict) and t.get("kol") == "praca"
                     and not t.get("zrobione") and str(t.get("tekst") or "").strip()]
        except (OSError, ValueError, AttributeError):
            lista = []
        _TODO_DASH.update(odcisk=odcisk, lista=lista)
    return _TODO_DASH["lista"]


def _osoba_z_tekstu(tekst: str, osoby: list[str]) -> str:
    """Podopieczny, o którym mówi pozycja TO DO. Imię i nazwisko stoi przed
    myślnikiem („Gosia — wysłać…") albo po nim („Plan — Alina: Day B"); pasuje
    tylko osoba, która ma WSZYSTKIE te słowa w nazwie, i tylko gdy jest jedna —
    samo wspólne imię nie wystarcza („Jan Nowak" to nie Jan Kowalski)."""
    import re
    czesci = re.split(r"\s+[—–-]\s+", tekst, maxsplit=1)
    if len(czesci) < 2:
        return ""
    kto = czesci[1] if re.match(r"(?i)(plan|plany|praca domowa)$", czesci[0].strip()) else czesci[0]
    slowa = [w.lower() for w in re.split(r"[:(]", kto)[0].split()]
    if not slowa or len(slowa) > 3:
        return ""
    # jednoznaczność liczę na wszystkich profilach, także ukrytych: „Kuba" przy
    # trzech Kubach w bazie nie jest nikim konkretnym
    wszyscy = set(osoby) | set(load_profiles())
    trafione = [o for o in wszyscy if set(slowa) <= {c.lower() for c in o.split()}]
    return trafione[0] if len(trafione) == 1 and trafione[0] in osoby else ""


def _kto_co(tekst: str) -> tuple[str, str]:
    """Pozycja TO DO rozbita na tytuł i podpis wiersza na Starcie — sam układ, słowa
    zostają: „Plan — Alina: Day B" → („Alina", „Plan · Day B"), „Gosia — wysłać
    rozgrzewkę" → („Gosia", „wysłać rozgrzewkę"); bez myślnika całość jest tytułem."""
    import re
    cz = re.split(r"\s+[—–-]\s+", tekst.strip(), maxsplit=1)
    if len(cz) < 2:
        return tekst.strip(), ""
    lewa, prawa = cz[0].strip(), cz[1].strip()
    if re.match(r"(?i)(plan|plany|praca domowa)$", lewa):
        kto, _, reszta = prawa.partition(":")
        return kto.strip(), lewa + (" · " + reszta.strip() if reszta.strip() else "")
    return lewa, prawa


def _zadania(moje_plany: list[dict], osoby: list[str], kolejka: list[dict],
             z_dashboardu: bool) -> list[dict]:
    """Start → „Do zrobienia": jedna lista, najpilniejsze pierwsze. Plan, który
    kończy się w 7 dni albo skończył się do 14 dni temu i nie ma następnego;
    kolejka „Do rozpisania"; pozycje „Praca" z Personal Dashboardu."""
    dzis = date.today()
    out = []
    ostatni: dict = {}
    for p in moje_plany:
        koniec = plan_end(p)
        kto = p.get("athlete", "")
        if koniec and kto and (kto not in ostatni or koniec > ostatni[kto][0]):
            ostatni[kto] = (koniec, p)
    for kto, (koniec, p) in ostatni.items():
        dni = (koniec - dzis).days
        if -14 <= dni <= 7 and (p.get("start_date") or "") <= dzis.isoformat():
            out.append({"typ": "konczy", "osoba": kto, "plan_id": p["id"],
                        "tekst": p.get("name", ""), "dni": dni, "termin": f"{koniec:%d.%m}",
                        "iso": koniec.isoformat()})
    for t in kolejka:
        dni = todos.dni_do(t.get("due") or "")
        kto = t.get("osoba") or ""          # wolny tekst: do profilu tylko gdy jest na liście
        out.append({"typ": "rozpisz", "id": t["id"], "osoba": kto if kto in osoby else "",
                    "kto": kto, "iso": t.get("due") or "",
                    "tekst": t.get("plan") or t.get("text") or "", "dni": dni,
                    "termin": _d(t.get("due"), "%d.%m") if t.get("due") else ""})
    if z_dashboardu:
        for t in _todo_dashboardu():
            dni = todos.dni_do(t["termin"]) if t["termin"] else None
            kto, co = _kto_co(t["tekst"])
            out.append({"typ": "dash", "osoba": _osoba_z_tekstu(t["tekst"], osoby),
                        "tekst": t["tekst"], "kto": kto, "co": co, "dni": dni,
                        "iso": t["termin"] or "",
                        "termin": _d(t["termin"], "%d.%m") if t["termin"] else ""})
    # jedna osoba = jeden wiersz: koniec planu dokleja się do jej zadania — ale tylko
    # do zadania z terminem w 7 dni; dalsze są na Starcie zwinięte i koniec planu by znikł
    for k in [z for z in out if z["typ"] == "konczy"]:
        inne = [z for z in out if z["typ"] != "konczy" and z["osoba"] == k["osoba"]
                and z["dni"] is not None and z["dni"] <= 7]
        if inne:
            inne[0]["koniec"] = {"dni": k["dni"], "termin": k["termin"]}
            out.remove(k)
    out.sort(key=lambda z: (z["dni"] is None, z["dni"] if z["dni"] is not None else 0))
    return out


def build_data(screen: str) -> dict:
    # jedno zapytanie zamiast sześciu — reszta funkcji czyta z cache
    from . import store as _st
    from .ui_training import _tr_nazwa_dnia
    if _st.enabled():
        _st.kv_get_many(list(_KLUCZE))
    plans = get_all_plans()
    yt = exlib.url_map()
    exs = exlib.exercises()
    # raz na render — wcześniej _pominiete() leciało w pętli po każdej nazwie
    pominiete = {n.lower() for n in _pominiete()}

    _c = coaches.current()
    # instancja gościa (workspace + tylko_plany) ma JEDEN panel — przełącznik
    # „Coach Filip / Coach Kuba" to panele Filipa i nie ma go co pokazywać
    _ws = _st.workspace()
    _solo = bool(_ws) and _st.tylko_plany()
    from . import konta as _konta
    _zal = _konta.zalogowane()
    if _zal:
        # konta (Filip 2026-09-28): stopka = kto się zalogował; przełącznik
        # kont tylko u admina, stary przełącznik paneli znika
        _nazwa = _zal.get("name") or _zal["id"]
        _ini = _konta.inicjaly(_nazwa)
        _solo = True
    elif _ws:
        # w przestrzeni gościa stopka pokazywała „Coach Filip" — czyli
        # drugiego trenera cudzym nazwiskiem
        _nazwa = _st.coach_name() or f"Coach {_ws.capitalize()}"
        # inicjały z imienia i nazwiska, bez tytułu: „Coach Jan Kowalski" → JK
        _slowa = [w for w in _nazwa.split()
                  if w.lower() not in ("coach", "trener")] or _nazwa.split()
        _ini = "".join(w[0] for w in _slowa[:2]).upper() or "?"
    else:
        _nazwa, _ini = coaches.name(_c), coaches.info(_c)["initials"]
    data: dict = {"user": {"name": _nazwa, "initials": _ini},
                  "coaches": [] if _solo else coaches.as_data(), "coach": _c}
    if _zal:
        data["konta"] = _konta.do_przelacznika()
        data["konto"] = _konta.ogladane_id()
        data["wyloguj"] = True
        # konto bez Performance testing może mieć własny napis pod tą pozycją
        # menu (Filip 2026-09-28, żart dla Maćka) — tekst w danych konta
        data["pt_komunikat"] = str(_zal.get("pt_komunikat") or "") if not _zal.get("pt") else ""
    # Start to pulpit JEDNEGO trenera (Filip 2026-09-02): liczby liczą tylko
    # jego podopiecznych i ich plany. Baza planów w Training Plans zostaje
    # wspólna — tam widać wszystko.
    moi = set(_all_names())
    moje_plany = [p for p in plans if p.get("athlete", "") in moi]
    # plany kończące się w ciągu 7 dni (Filip 2026-09-29: „wypisz mi tę
    # osobę") — bez tych, którzy mają już rozpisany następny plan
    dzis = date.today()
    konczace = []
    for p in moje_plany:
        koniec = plan_end(p)
        if not (koniec and is_current(p) and (koniec - dzis).days <= 7):
            continue
        if any(q.get("athlete") == p.get("athlete")
               and (q.get("start_date") or "") > (p.get("start_date") or "")
               for q in moje_plany):
            continue
        konczace.append({"id": p["id"], "athlete": p.get("athlete", ""),
                         "dni": (koniec - dzis).days, "_k": koniec})
    konczace.sort(key=lambda k: k.pop("_k"))
    data["konczace"] = konczace
    # Powiadomienia (Filip 2026-09-30): kto zakończył który trening —
    # „Zakończ trening” (done_weeks) z ostatnich 14 dni, najnowsze pierwsze
    # także osoby zdjęte z listy podopiecznych albo bez profilu: mają plan i link, więc trening może przyjść
    # (Filip 2026-12-27: „przede wszystkim ja mam dostawać powiadomienie”); profil otwiera się po kliknięciu
    powiad = []
    from .training import ktory_raz, nr_tygodnia, podejscia
    for p in _plany_trenera(plans):
        for i, s in ((i, y) for i, x in enumerate(ensure_sessions(p)) for y in podejscia(x)):
            for wk, iso in (s.get("done_weeks") or {}).items():
                try:
                    d_ = date.fromisoformat(str(iso)[:10])
                    # trening wysłany po czasie wchodzi na górę w dniu, w którym doszedł, z datą treningu
                    doszedl = max(d_, date.fromisoformat((s.get("przyszlo_weeks") or {}).get(str(wk)) or str(d_)))
                except ValueError:
                    continue
                # -1: data z telefonu o dzień do przodu (strefa czasowa serwera)
                if not -1 <= (dzis - doszedl).days <= 14 or not str(wk).isdigit():
                    continue
                raz = s.get("nr") or ktory_raz(p, wk)
                powiad.append({"athlete": p.get("athlete", ""),
                               "plan_id": p["id"], "sid": s.get("id", ""), "wk": int(wk),
                               "trening": _tr_nazwa_dnia(s, i),
                               "week": nr_tygodnia(p, wk), "date": f"{d_:%d.%m}", "doszlo": f"{doszedl:%d.%m}",
                               "raz": raz if s.get("nr") or raz > 1 else 0,
                               "_k": (doszedl.isoformat(), d_.isoformat(), int(wk), 2 * raz), "_s": s, "_wk": int(wk)})
        # podopieczny kliknął „Powtórz Week N” (Filip 2026-12-26: „po kliknięciu ja dostaję info”)
        for r in {(r["wk"], r["nr"]): r for s in ensure_sessions(p) for r in s.get("powtorki") or []}.values():
            d_ = date.fromisoformat(r["kiedy"])
            if -1 <= (dzis - d_).days <= 14:
                powiad.append({"athlete": p.get("athlete", ""), "week": nr_tygodnia(p, r["wk"]),
                               "plan_id": p["id"], "wk": r["wk"],
                               "date": f"{d_:%d.%m}", "raz": r["nr"] + 1, "powtarza": True,
                               "powod": r["powod"], "_k": (r["kiedy"], r["kiedy"], int(r["wk"]), 2 * r["nr"] + 1), "_s": None, "_wk": r["wk"]})
    powiad.sort(key=lambda n: n.pop("_k"), reverse=True)
    # wszystkie z 14 dni, ekran pokazuje 3 i „Więcej”: przy kilku osobach na linkach obcięta lista
    # gubiła treningi sprzed dwóch, trzech dni (Filip 2026-12-27: „mam dostawać powiadomienie po treningu”)
    powiad = powiad[:100]
    # Filip 2026-12-27: krótko, „Filip Dąbrowski wykonał Day C Week 0”, „ikonka x na czerwono i liczba niewykonanych
    # ćwiczeń” i „uwagi jako pomarańczowa ikonka i też liczba”; te same liczby co na kafelku dnia, treść po kliknięciu
    for n in powiad:
        s, nr = n.pop("_s"), n.pop("_wk")
        cw = [] if s is None else [w for sek in _wykonanie_sekcje(s, nr) for w in sek["pozycje"]]
        n["nie"] = sum(any(x["stan"] == "skip" for x in w["serie"]) for w in cw)
        n["uwagi"] = sum(bool(w["note"]) for w in cw) + bool(s and (s.get("uwaga_weeks") or {}).get(str(nr)))
    data["powiadomienia"] = powiad
    data["queue"] = [{
        "id": t["id"],
        "date": _d(t.get("due"), "%d.%m") if t.get("due") else "—",
        "name": t.get("osoba") or t.get("text") or "",
        "plan": t.get("plan") or "",
    } for t in todos.list_todos(coach=_c)]
    # jedna lista „Do zrobienia" na Starcie; TO DO z Personal Dashboardu tylko
    # we własnym panelu Filipa (nie w przestrzeni ani podglądzie innego trenera)
    data["zadania"] = _zadania(
        moje_plany, list(moi), todos.list_todos(coach=_c),
        z_dashboardu=not _ws and _c == "filip" and (not _zal or _zal.get("id") == "filip"))
    data["imie"] = next((w for w in _nazwa.split() if w.lower() not in ("coach", "trener")), "")
    by_id = {p["id"]: p for p in plans}
    # „Ostatnio edytowane przez Ciebie" — 3 plany, które ten trener
    # ostatnio zapisywał (nie: otwierał)
    data["recent"] = [{
        "initials": _initials(by_id[i].get("athlete", "")),
        "plan": by_id[i].get("name", ""),
        "meta": f"{by_id[i].get('athlete', '')} · "
                f"{_treningi(_ile_treningow(by_id[i]))}",
        "id": i,
    } for i in _load_recent() if i in by_id][:3]
    data["athletes_list"] = _all_names()
    data["undo"] = st.session_state.get("cofnij_usuniety") or None
    # instancja drugiego trenera: powłoka ma nie rysować Performance testing
    data["tylko_plany"] = _st.tylko_plany()

    # Podopieczni: profil = plan bieżący + historia + testy siły z rozpisek.
    # Zawsze (koszt ~10 ms): powłoka rysuje ekran od razu po kliknięciu, więc
    # bez tego pierwsze wejście w Podopiecznych pokazywało pustą listę, dopóki
    # Python nie odpowiedział (2026-09-10).
    _prof = load_profiles()
    _r = [{**_profil_karta(n, plans), **{k: (_prof.get(_klucz(_prof, n)) or {}).get(k) or "" for k in ("sex", "sport", "notes")}}
          for n in _all_names()]
    _r.sort(key=lambda k: (0 if k["current"] else 1, _goly(k["name"])))
    data["roster"] = _r
    kto = st.session_state.get("profil_osoby") or ""
    # zdjęci z listy — bez tego usunięcie byłoby nieodwracalne
    data["hidden"] = hidden_names()
    data["nazwy"] = _nazwy_osob()       # okno podopiecznego: zajęta nazwa nie zamyka okna
    data["narzedzia"] = _narzedzia()
    # profil tylko z przestrzeni oglądanego konta: nazwisko z innej
    # (stara sesja, podgląd admina) nie może się pokazać (audyt 2026-09-28)
    if kto and kto not in ({r["name"] for r in _r} | set(data["hidden"])
                           | {p.get("athlete", "") for p in plans}):
        st.session_state.pop("profil_osoby", None)
        kto = ""
    data["athlete"] = _profil_pelny(kto, plans) if kto else None
    # lista planów: od najnowszego; „group" = folder klubu (Filip 2026-09-02)
    widoczne_plany = _plany_trenera(plans)
    data["plans"] = [{
        "date": _d(p.get("created") or p.get("start_date") or ""),
        "name": p.get("name", ""), "athlete": p.get("athlete", ""),
        "status": _status(p), "id": p["id"],
        "group": (p.get("group") or "").strip(),
        # drugi folder tego samego planu (Filip 2026-12-24: „dodaj do Ślepska
        # i Shoulder rehab"); link zawodnika i profil patrzą tylko na „group"
        "group2": (p.get("group2") or "").strip(),
        "status_set": (p.get("status_set") or "").strip() or "Auto",
        "in_base": p.get("in_base"),
    } for p in sorted(widoczne_plany, key=lambda p: (p.get("created")
                                            or p.get("start_date") or ""),
                      reverse=True)]
    uzyte = {(p.get(k) or "").strip() for p in plans
             for k in ("group", "group2") if (p.get(k) or "").strip()}
    # kolejność z zapisanej listy folderów: najpierw kluby, potem dyscypliny
    # (Filip 2026-12-23); folder spoza listy na końcu, alfabetycznie
    kolej = {g: i for i, g in enumerate(_groups_defined())}
    data["groups"] = sorted(uzyte | set(kolej),
                            key=lambda g: (kolej.get(g, len(kolej)), g.lower()))
    # ile planów zmieni usunięcie folderu: wszystkie, nie tylko tego trenera
    data["groups_n"] = {g: sum(g in ((p.get("group") or "").strip(), (p.get("group2") or "").strip())
                               for p in plans) for g in data["groups"]}

    pid = st.session_state.get("tr_open_plan")
    plan = by_id.get(pid) if pid else None
    if plan is not None:
        end = plan_end(plan)
        rng = ""
        try:
            rng = (f"{pd.Timestamp(plan.get('start_date')):%d.%m} – "
                   f"{end:%d.%m.%Y}") if end else ""
        except Exception:
            pass

        def bez_filmu(it):
            # bez uwagi przy ćwiczeniu, które Filip świadomie zdjął z katalogu (2026-09-06)
            return (not exlib.film(yt, it["exercise"])
                    and it["exercise"].strip().lower() not in pominiete)
        # sąsiednie plany tej osoby, po dacie: do przejścia z planu do planu
        jego = roster.profil(plan.get("athlete", ""), plans)["plans"] if plan.get("athlete") else []
        jego = sorted(jego, key=lambda p: (p.get("start_date") or p.get("created") or "", p.get("created") or ""))
        gdzie = next((i for i, p in enumerate(jego) if p["id"] == plan["id"]), None)
        obok = [] if gdzie is None else [jego[gdzie - 1] if gdzie else None, jego[gdzie + 1] if gdzie + 1 < len(jego) else None]
        data["plan"] = {
            **_przebieg(plan, bez_filmu), "weeks": int(plan.get("weeks") or 4),
            "athlete": plan.get("athlete", ""), "status": _status(plan), "range": rng,
            "obok": [p and {"id": p["id"], "name": p.get("name", "")} for p in obok],
            "share_url": _share_url(plan),
            "podglad_port": _podglad_lokalny(),
            "share_qr": _share_qr(_share_url(plan)),
            "in_base": plan.get("in_base"),
            "skad": st.session_state.get("plan_skad") or "plans",
        }

    # Baza ćwiczeń — pełna taksonomia Filipa, grupa tylko do koloru badge'a
    data["categories"] = [{"name": c, "subs": list(subs)}
                          for c, subs in exlib.CATEGORIES.items()]
    from .ui_training import _yt_thumb
    data["exercises"] = [{
        "id": e.get("id", ""), "name": e.get("name", ""),
        "cat": e.get("cat") or "Nieprzypisane",
        "group": _grupa(e.get("cat") or "Nieprzypisane"),
        "cat2": e.get("cat2") or "",
        "group2": _grupa(e["cat2"]) if (e.get("cat2") or "").strip() else "",
        "cat3": e.get("cat3") or "",
        "group3": _grupa(e["cat3"]) if (e.get("cat3") or "").strip() else "",
        "cat4": e.get("cat4") or "",
        "group4": _grupa(e["cat4"]) if (e.get("cat4") or "").strip() else "",
        "sub": e.get("sub", "") or "", "url": e.get("url", "") or "",
        "intensity": e.get("sub", "") or "—",
        "has_film": bool((e.get("url") or "").strip()),
        "thumb": _yt_thumb(e.get("url", "")) or "",
    } for e in sorted(exs, key=lambda e: e.get("name", "").lower())]
    data["exercises_total"] = len(exs)
    # admin: ćwiczenia dodane przez innych trenerów (zakładka „Od trenerów")
    data["ex_trenerzy"] = [{
        "name": e.get("name", ""), "cat": e.get("cat") or "Nieprzypisane",
        "group": _grupa(e.get("cat") or "Nieprzypisane"),
        "sub": e.get("sub", "") or "", "url": e.get("url", "") or "",
        "has_film": bool((e.get("url") or "").strip()),
        "thumb": _yt_thumb(e.get("url", "")) or "", "dodal": e["dodal"],
        "w_bazie": (e.get("name") or "").strip().lower() in {
            (x.get("name") or "").strip().lower() for x in exs},
    } for e in exlib.dodatki_trenerow()]
    # plany podajemy tylko po to, żeby pytanie przed usunięciem ćwiczenia
    # mówiło, z czego dokładnie zniknie (Filip 2026-09-05)
    bezkat = [e for e in exs if e.get("cat") == "Nieprzypisane"]
    uzycia: dict[str, list[str]] = {}
    for pl in plans:
        for sesja in (pl.get("sessions") or []):
            for it in (sesja.get("items") or []):
                n = (it.get("exercise") or "").strip().lower()
                if n and pl["name"] not in uzycia.setdefault(n, []):
                    uzycia[n].append(pl["name"])
    data["no_cat"] = [{"name": e.get("name", ""), "id": e.get("id", ""),
                       "plany": uzycia.get((e.get("name") or "").strip().lower(), [])}
                      for e in sorted(bezkat, key=lambda e: e.get("name", "").lower())]
    data["no_cat_total"] = len(bezkat)

    # tryb wyboru z edytora treningu („Baza ćwiczeń" w sekcji)
    pick = st.session_state.get("exlib_pick")
    if pick and screen == "exercises":
        pp = by_id.get(pick.get("plan"))
        if pp is not None:
            ses = ensure_sessions(pp)
            sidx = next((i for i, s in enumerate(ses)
                         if s.get("id") == pick.get("sid")), 0)
            data["pick"] = {
                "plan_name": pp.get("name", ""),
                "session_title": _tr_nazwa_dnia(ses[sidx] if sidx < len(ses) else {}, sidx),
                "section": st.session_state.get("exlib_pick_sec", "Main"),
                "added": st.session_state.get("exlib_pick_n", 0),
            }
        else:
            st.session_state.pop("exlib_pick", None)
    if screen == "help":
        # tekst do wklejenia w instrukcje projektu w Claude trenera
        try:
            data["instrukcja_claude"] = (
                Path(__file__).with_name("instrukcja_claude.txt").read_text("utf-8"))
        except OSError:
            data["instrukcja_claude"] = ""
    return data


# ---------------------------------------------------------------- akcje
def _open_workout(plan_id: str, sid: str) -> None:
    """Edytor treningu na CALA strone (Filip 2026-09-02: „duza przestrzen
    pracy", bez okna z innym tlem) — stan + rerun, rysuje render_shell."""
    from .ui_training import _pp_reset
    _pp_reset(plan_id, sid)
    st.session_state.pop("ppbez", None)      # wiersze bez nazwy z poprzedniej edycji
    st.session_state["tr_open_workout"] = (plan_id, sid)
    st.rerun()


def _download(pdf: bytes, name: str) -> None:
    st.session_state["shell_download"] = {
        "b64": base64.b64encode(pdf).decode(), "name": name,
        "mime": "application/pdf", "nonce": new_id(),
    }


def _pick_add(pick: dict, name: str, section: str) -> None:
    """Dopisz ćwiczenie z Bazy do treningu (logika jak w starym widoku)."""
    from .ui_training import _bazowa_dawka
    plan_ = next((p for p in get_all_plans() if p["id"] == pick["plan"]), None)
    if plan_ is None:
        return
    sess_ = ensure_sessions(plan_)
    s_ = next((x for x in sess_ if x.get("id") == pick.get("sid")),
              sess_[0] if sess_ else None)
    if s_ is None:
        return
    bd = _bazowa_dawka(name)
    s_.setdefault("items", []).append({
        "section": section, "slot": "", "exercise": name, "note": "",
        "weeks": ({"1": {"sets_n": bd["sets_n"], "reps": bd["reps"],
                         "intent": "", "rest": ""}} if bd else {}),
    })
    upsert_plan(plan_)
    kk = f"{pick['plan']}_{pick['sid']}"
    for k_ in list(st.session_state):
        if k_.startswith("trg_") and k_.endswith(kk):
            st.session_state.pop(k_, None)
    st.session_state.pop(f"ppw_{kk}", None)
    st.session_state["exlib_pick_n"] = st.session_state.get("exlib_pick_n", 0) + 1
    dymek(f"＋ {name} → {section}", icon="✅")


def _zamknij_plan(ss) -> None:
    """„← …" na ekranie planu wraca tam, skąd plan został otwarty."""
    ss.pop("tr_open_plan", None)
    ss.pop("tr_open_workout", None)
    skad = ss.pop("plan_skad", "") or "plans"
    if skad == "athletes" and ss.get("profil_osoby"):
        ss["app_mode"] = "athletes"
    elif skad == "start":
        ss["app_mode"] = "home"
    else:
        ss["app_mode"] = "training"


def _st_nazwa_panelu() -> str:
    from . import konta as _konta, store as _st
    return _st.coach_name() if _konta.zalogowane() else coaches.name()


def handle_action(ev: dict) -> None:
    from .ui_training import _tr_copy_plan_dialog, _tr_edit_plan_dialog
    a = ev.get("action")
    ss = st.session_state

    if a == "wyloguj":
        from . import konta as _konta
        _konta.wyloguj()
        st.rerun()

    elif a == "odswiez":
        pass        # co minutę na Starcie i po powrocie do karty: świeże dane wczytał rozgrzej_magazyn

    elif a == "sciaga":
        # TOOLS w menu (Filip 2026-10-16): ściąga w dużym oknie na każdej stronie
        _sciaga_duza(str(ev.get("id") or ""))

    elif a == "przejmij_cwiczenie":
        # admin przenosi ćwiczenie trenera do swojej (wspólnej) Bazy
        from . import konta as _konta
        e = next((x for x in exlib.dodatki_trenerow()
                  if x.get("name") == ev.get("name")), None) if _konta.jest_admin() else None
        if e and exlib.add_exercise(e["name"], e.get("cat") or "Nieprzypisane",
                                    e.get("sub", ""), e.get("url", "")):
            dymek(f"Dodane do Twojej Bazy: {e['name']}", icon="✅")
        elif e:
            dymek("Już jest w Twojej Bazie.", icon="ℹ️")
        st.rerun()

    elif a == "switch_coach":
        from . import konta as _konta
        if _konta.zalogowane():
            # admin: podgląd danych innego konta (inna przestrzeń magazynu)
            if not _konta.podglad(ev.get("id", "")):
                return
        else:
            coaches.set_current(ev.get("id", ""))
        # czysty start w nowym panelu: bez otwartego planu, edytora i trybu
        # wyboru z Bazy; JS też wraca na Start, więc app_mode musi to gonić
        ss["app_mode"] = "home"
        # profil_osoby też: bez niego podgląd konta trenera pokazywał profil
        # zawodnika z przestrzeni Filipa (audyt 2026-09-28)
        for k in ("tr_open_plan", "tr_open_workout", "exlib_pick",
                  "exlib_pick_sec", "exlib_pick_n", "tr_reopen_workout",
                  "tr_athlete", "tr_athlete_pending", "profil_osoby",
                  "plan_skad", "wk_exit_ask", "pp_dirty", "pp_zapisz_i_wyjdz"):
            ss.pop(k, None)
        dymek(f"Panel: {_st_nazwa_panelu()}", icon="✅")
        st.rerun()

    elif a == "navigate":
        to = ev.get("to")
        # Menu przełącza MODUŁ i wraca do niego tam, gdzie w nim byłem
        # (Filip 2026-09-05: „zostajesz w tym samym momencie, gdzie byłeś").
        # Otwarty plan zostaje — zamyka go własny przycisk „← Plany".
        # Podopieczni zawsze od listy (Filip 2026-12-23: menu otwierało ostatni
        # profil i trzeba było klikać drugi raz). Czyścimy też stan tymczasowy:
        # otwarty edytor, tryb wyboru ćwiczenia z Bazy i pytanie o zapis.
        # Bez tego (audyt 2026-09-05) tryb wyboru wyciekał poza Bazę — klik
        # w ćwiczenie dopisywał je do treningu sprzed kilku kliknięć — a dialog
        # „Zapisać zmiany?" zostawał otwarty nad kolejnymi ekranami.
        for k in ("tr_open_workout", "exlib_pick", "exlib_pick_sec",
                  "wk_exit_ask", "pp_dirty", "pp_zapisz_i_wyjdz"):
            ss.pop(k, None)
        if to == "athletes":
            ss.pop("profil_osoby", None)
        if to == "plans" and ss.get("tr_open_plan"):
            # przyszedłeś z bocznego menu — powrót ma prowadzić na listę,
            # nie do profilu, z którego plan otwarto wcześniej
            ss["plan_skad"] = "plans"
        ss["app_mode"] = {"start": "home", "plans": "training",
                          "exercises": "exlib", "testing": "tests",
                          "athletes": "athletes", "help": "help"}.get(to, "home")
        from . import store as _st
        if ss["app_mode"] == "tests" and _st.tylko_plany():
            # konto bez Performance testing: napis zamiast testów. Python musi
            # o nim wiedzieć — inaczej echo renderu cofało powłokę na ekran
            # sprzed kliknięcia (z Instrukcji i Bazy, audyt 2026-09-28)
            ss["app_mode"] = "brak_pt"
        st.rerun()

    elif a == "close_plan":
        _zamknij_plan(ss)
        st.rerun()

    elif a == "miejsce":
        # Wstecz / Dalej przeglądarki: miejsce zapisane przez powłokę w historii
        # (audyt 2026-09-28: Wstecz wyprowadzał z apki)
        cel = ev.get("cel") or {}
        ekran = cel.get("screen") or "start"
        for k in ("tr_open_workout", "exlib_pick", "exlib_pick_sec",
                  "wk_exit_ask", "pp_dirty", "pp_zapisz_i_wyjdz"):
            ss.pop(k, None)
        plan = next((p for p in get_all_plans() if p.get("id") == cel.get("plan")),
                    None) if ekran == "plan" else None
        if plan:
            ss["tr_athlete_pending"] = plan.get("athlete", "")
            ss["tr_open_plan"] = plan["id"]
            ss.setdefault("plan_skad", "plans")
            ss["app_mode"] = "training"
            st.rerun()
        ss.pop("tr_open_plan", None)
        if ekran == "athletes" and cel.get("athlete"):
            ss["profil_osoby"] = str(cel["athlete"])
        elif ekran == "athletes":
            ss.pop("profil_osoby", None)
        from . import store as _st
        ss["app_mode"] = {"start": "home", "plans": "training",
                          "exercises": "exlib", "athletes": "athletes",
                          "help": "help"}.get(ekran, "home")
        if ekran == "brak_pt" and _st.tylko_plany():
            ss["app_mode"] = "brak_pt"
        st.rerun()

    elif a in ("open_plan", "queue_open"):
        ss.pop("tr_open_workout", None)
        # skąd otwarto plan — „← …" na jego ekranie wraca dokładnie tam
        ss["plan_skad"] = "start" if a == "queue_open" else (ev.get("skad") or "plans")
        pid = ev.get("id")
        if a == "queue_open":
            it = ev.get("item") or {}
            kto, jaki = (it.get("name") or "").strip(), (it.get("plan") or "").strip()
            kto = _osoba(kto) or kto
            cands = [p for p in get_all_plans()
                     if p.get("athlete", "").lower() == kto.lower()]
            hit = next((p for p in cands
                        if jaki and p.get("name", "").lower() == jaki.lower()),
                       None)
            if hit is None and cands and not jaki:
                hit = sorted(cands, key=lambda p: p.get("created", ""),
                             reverse=True)[0]
            if hit is None:
                # nie ma takiego planu → formularz nowego planu z wypełnioną osobą
                ss["app_mode"] = "training"
                ss.pop("tr_open_plan", None)
                ss["shell_prefill"] = {"athlete": kto, "name": jaki,
                                       "nonce": new_id()}
                st.rerun()
            pid = hit["id"]
        plan = next((p for p in get_all_plans() if p["id"] == pid), None)
        if plan is None:
            dymek("Plan nie istnieje.")
            st.rerun()
        ss["tr_athlete_pending"] = plan.get("athlete", "")
        ss["tr_open_plan"] = pid
        ss["app_mode"] = "training"
        st.rerun()

    elif a == "save_athlete":
        stara = (ev.get("old") or "").strip()
        nowa = " ".join((ev.get("name") or "").split())
        trener = (ev.get("coach") or coaches.current() or "").strip().lower()
        przypisz = [x for x in (ev.get("plans") or []) if x]

        if not nowa:
            dymek("Podaj imię i nazwisko.")
            st.rerun()
        jest = _osoba(nowa)
        ukryta = jest if not stara and jest in hidden_names() else ""
        if not stara and jest and not ukryta:
            dymek(f"„{jest}” już jest na liście.")
            st.rerun()

        if ukryta:                          # dodany od nowa wraca na listę ze swoim profilem
            nowa = ukryta
            set_hidden(nowa, False)
            set_coach(nowa, trener)
        elif not stara:                     # nowy podopieczny
            save_profile(nowa, coach=trener)
        else:
            # profil może nie istnieć — zawodnik znany tylko z testów VALD
            if not get_profile(stara):
                save_profile(stara, coach=trener)
            if nowa != stara:
                testy = _z_testow()
                # chmura ma tylko odbitkę biblioteki: testy zostają pod starą nazwą, a profil ją pamięta
                odbitka = library.LIBRARY_DIR != library._LOCAL_DIR
                vald = stara if odbitka and stara in testy else ""
                if jest not in ("", stara) or {stara, nowa} <= testy or not rename_profile(stara, nowa, vald):
                    dymek(f"Nie zmieniłem nazwy — „{nowa}” już istnieje.")
                    nowa = stara
                elif stara in testy and not odbitka and (powod := _przepnij_testy(stara, nowa)):
                    rename_profile(nowa, stara)
                    dymek(f"Nie zmieniłem nazwy — {powod}")
                    nowa = stara
                else:
                    _przepnij_osobe(stara, nowa)
            set_coach(nowa, trener)
            if st.session_state.get("profil_osoby") == stara:
                st.session_state["profil_osoby"] = nowa
        # w edycji puste pole czyści; przy dodawaniu nie kasuje tego, co ma osoba wracająca na listę
        pola = {k: str(ev[k] or "") for k in ("sex", "sport", "notes") if k in ev and (stara or ev[k])}
        if pola:
            set_info(nowa, **pola)

        if przypisz:
            wsz = {p["id"]: p for p in get_all_plans()}
            zmienione = []
            for pid in przypisz:
                pl = wsz.get(pid)
                if pl is not None and (pl.get("athlete") or "").strip() != nowa:
                    _daj_plan(pl, nowa)
                    zmienione.append(pl)
            upsert_plans(zmienione)

        ile = len(przypisz)
        dymek(f"Zapisano: {nowa}"
              + (f" · przypisano {ile} {_planow(ile)}" if ile else ""))
        st.rerun()

    elif a == "hide_athlete":
        kto = (ev.get("name") or "").strip()
        if not get_profile(kto):
            save_profile(kto, coach=coaches.current())
        set_hidden(kto, True)
        if st.session_state.get("profil_osoby") == kto:
            st.session_state.pop("profil_osoby", None)
        dymek(f"{kto} zniknął z listy. Plany zostały.")
        st.rerun()

    elif a == "unhide_athlete":
        set_hidden((ev.get("name") or "").strip(), False)
        st.rerun()

    elif a == "open_athlete":
        ss["profil_osoby"] = (ev.get("name") or "").strip()
        ss["app_mode"] = "athletes"
        st.rerun()

    elif a == "close_athlete":
        ss.pop("profil_osoby", None)
        st.rerun()

    elif a == "start_add":
        # najbliższe starty w przeglądzie osoby (Filip 2026-12-23)
        from . import profiles as _prof
        it = ev.get("item") or {}
        if ss.get("profil_osoby"):
            ile = len(_starty_osoby(ss["profil_osoby"]))
            _prof.dodaj_start(ss["profil_osoby"], it.get("nazwa") or "",
                              it.get("kiedy") or "", bool(it.get("szac")))
            if len(_starty_osoby(ss["profil_osoby"])) == ile:
                dymek("Ta data już minęła — kalendarz pokazuje tylko nadchodzące starty")
        st.rerun()

    elif a == "start_del":
        from . import profiles as _prof
        if ss.get("profil_osoby") and ev.get("id"):
            _prof.usun_start(ss["profil_osoby"], str(ev["id"]))
        st.rerun()

    elif a == "open_testing":
        # z przeglądu osoby prosto do jej testów w Performance testing
        from . import profiles as _prof, store as _st
        kto = ss.get("profil_osoby") or ""
        if kto and not _st.tylko_plany() and not _st.workspace():
            ss["_pending_athlete_open"] = (_prof.get_profile(kto) or {}).get("vald") or kto
            if ev.get("test"):              # klik w kartę: od razu ten test
                ss["_pending_tab"] = str(ev["test"])
            ss["app_mode"] = "tests"
        st.rerun()

    elif a == "tryb_trenera":
        # prowadzenie treningu z telefonu (Filip 2026-09-27); ?mode=gym zostaje
        # w adresie, plan opcjonalnie (przycisk w profilu zawodnika)
        ss["app_mode"] = "gym"
        ss["_qp_mode_consumed"] = True
        st.query_params["mode"] = "gym"
        for k in ("p", "t", "w"):
            st.query_params.pop(k, None)
        if ev.get("plan_id"):
            st.query_params["p"] = str(ev["plan_id"])
        st.rerun()

    elif a == "queue_add":
        it = ev.get("item") or {}
        if (it.get("name") or "").strip():
            todos.add_todo(osoba=it.get("name", ""), plan=it.get("plan", ""),
                           due=(it.get("date") or "").strip(),
                           coach=coaches.current())
        st.rerun()

    elif a == "queue_del":
        if ev.get("id"):
            todos.set_done(ev["id"])
        st.rerun()

    elif a == "open_workout":
        _open_workout(ev.get("plan_id"), ev.get("sid"))

    elif a == "create_plan":
        f = ev.get("form") or {}
        kto = (f.get("new_athlete") or "").strip()
        if not kto:
            sel = (f.get("athlete") or "").strip()
            kto = "" if sel.startswith("wybierz") else sel
        kto = _osoba(kto) or " ".join(kto.split())     # wpisana ręcznie bywa już na liście
        nazwa = (f.get("name") or "").strip()
        if not kto or not nazwa:
            st.toast("Podaj zawodnika i nazwę planu.")
            return
        try:
            start = date.fromisoformat((f.get("start") or "").strip())
            if not (2000 <= start.year <= 2100):
                start = date.today()
        except Exception:
            start = date.today()
        try:
            weeks = max(1, min(52, int(str(f.get("weeks") or "4").strip())))
        except Exception:
            weeks = 4
        _przypisz_zawodnika(kto)
        # zawodnik ma już plany w folderze klubowym →
        # nowy plan ląduje tam sam, bez klikania
        grupa = _folder(f.get("group") or "") or folder_osoby(kto)
        plan = create_plan(kto, nazwa, start, weeks, group=grupa)
        # pelny znacznik czasu — lista sortuje po "created", sama data
        # ladowalaby pod planami z godzina z tego samego dnia
        import datetime as _dt
        plan["created"] = _dt.datetime.now().isoformat(timespec="seconds")
        plan["sessions"] = [
            {"id": new_id(), "title": "", "items": [], "done_date": "",
             "pp_seed": True} for _ in range(2)]
        upsert_plan(plan)
        ss["tr_athlete_pending"] = kto
        ss["tr_open_plan"] = plan["id"]
        ss["app_mode"] = "training"
        touch_recent(plan["id"])
        st.rerun()

    elif a in ("pdf", "pdf_kartka"):
        plan = next((p for p in get_all_plans() if p["id"] == ev.get("plan_id")), None)
        if plan is None:
            return
        fn = (plan.get("name", "plan").replace(" ", "_") + "_"
              + plan.get("athlete", "").split(" ")[0])
        # Zielony szablon i tylko on (Filip 2026-09-20). Dawniej awaria
        # podmieniała go po cichu na PDF zapasowy — wyglądem inny plan
        # szedł do zawodnika, a w apce był tylko toast.
        try:
            if a == "pdf_kartka":
                from .plan_pdf_kartka import build_plan_pdf_kartka
                pdf, fn = build_plan_pdf_kartka(plan), fn + "_kartka"
            else:
                from .plan_pdf_adapter import build_plan_pdf_green
                pdf = build_plan_pdf_green(plan, exlib.url_map())
        except Exception as e:
            # toast, nie st.error — ten rysował się pod ramką, poza ekranem
            st.toast(f"Nie zrobiłem PDF-u planu: {str(e)[:200]}", icon="⚠️", duration="long")
            return
        _download(pdf, fn + ".pdf")
        st.rerun()

    elif a == "dyktando":
        from .ui_training import _tr_dyktando_dialog
        _tr_dyktando_dialog()

    elif a == "copy_link":
        st.toast("Link skopiowany", icon="✅")

    elif a == "regen_link":
        plan = next((p for p in get_all_plans() if p["id"] == ev.get("plan_id")), None)
        if plan is not None:
            regenerate_share_token(plan)
            dymek("Nowy link — stary przestał działać")
        st.rerun()

    elif a == "add_workout":
        plan = next((p for p in get_all_plans() if p["id"] == ev.get("plan_id")), None)
        if plan is None:
            return
        touch_recent(plan["id"])
        sessions = ensure_sessions(plan)
        # litera od razu w tytule: brana z kolejności powtarzała „Day C” po usunięciu
        # wcześniejszego dnia (2026-12-24)
        from .dyktando import _dodaj_dzien, nowy_tytul
        new_s = {"id": new_id(), "title": nowy_tytul(sessions), "items": [], "done_date": "",
                 "pp_seed": True}
        _dodaj_dzien(sessions, new_s)
        upsert_plan(plan)
        ss["tr_reopen_workout"] = ss["nowy_trening"] = (plan["id"], new_s["id"])
        st.rerun()

    elif a == "edit_plan":
        touch_recent(ev.get("plan_id", ""))
        _tr_edit_plan_dialog(ev.get("plan_id"))

    elif a == "add_group":
        n = _folder(ev.get("name") or "")
        if not n:
            dymek("Podaj nazwę folderu.")
        elif n in _foldery():
            dymek(f'Folder „{n}” już jest.')
        else:
            _groups_save(_groups_defined() + [n])
            dymek(f"Folder: {n}", icon="✅")
        st.rerun()

    elif a == "rename_group":
        # dokładnie ten folder, który trener kliknął: porównanie bez wielkości
        # liter zmieniało też plany w „Triathlon”, gdy kliknął „triathlon” (2026-12-24)
        stara = (ev.get("old") or "").strip()
        nowa = " ".join((ev.get("name") or "").split())
        if nowa != stara:
            nowa = _folder(nowa, poza=stara)    # dubel dołącza do właściwego folderu
        if not (stara and nowa) or stara == nowa:
            st.rerun()
        elif nowa in _foldery() and nowa.lower() != " ".join(stara.split()).lower():
            dymek(f'Folder „{nowa}” już jest.')
            st.rerun()
        else:
            _groups_save([nowa if g == stara else g
                          for g in _groups_defined()] + [nowa])
            w_folderze = [pl for pl in get_all_plans() if stara in
                          {(pl.get(k) or "").strip() for k in ("group", "group2")}]
            for pl in w_folderze:
                for k in ("group", "group2"):
                    if (pl.get(k) or "").strip() == stara:
                        pl[k] = nowa
                if pl.get("group2") == pl.get("group"):
                    pl.pop("group2", None)
            upsert_plans(w_folderze)
            ile = len(w_folderze)
            if ss.get("plans_group") == stara:
                ss["plans_group"] = nowa
            dymek(f"{stara} → {nowa} ({ile} {_planow(ile)})", icon="✅")
            st.rerun()

    elif a == "delete_group":
        n = (ev.get("name") or "").strip()
        _groups_save([g for g in _groups_defined() if g != n])
        w_folderze = [pl for pl in get_all_plans()   # plany zostają, tracą przypisanie
                      if n in {(pl.get(k) or "").strip() for k in ("group", "group2")}]
        for pl in w_folderze:
            drugi = (pl.pop("group2", "") or "").strip()
            if (pl.get("group") or "").strip() == n:
                pl["group"] = drugi
        upsert_plans(w_folderze)
        ile = len(w_folderze)
        dymek(f'Usunięto folder „{n}” — {ile} {_planow(ile)} bez folderu', icon="🗑")
        st.rerun()

    elif a == "plan_in_base":
        # „w bazie planów" = plan widoczny na liście „Wszystkie". Bez tego
        # zostaje w swoim folderze i w profilu zawodnika (Filip 2026-09-05).
        plan = next((p for p in get_all_plans() if p["id"] == ev.get("plan_id")), None)
        if plan is not None:
            plan["in_base"] = bool(ev.get("yes"))
            upsert_plan(plan)
            dymek("Plan w bazie planów" if plan["in_base"]
                  else "Plan zostaje tylko w folderze", icon="✅")
        if ev.get("zamknij"):
            _zamknij_plan(ss)
        st.rerun()

    elif a == "save_plan_meta":
        plan = next((p for p in get_all_plans()
                     if p["id"] == ev.get("plan_id")), None)
        if plan is None:
            st.rerun()
        nazwa = " ".join((ev.get("name") or "").split())
        kto = " ".join((ev.get("athlete") or "").split())
        if not nazwa:
            dymek("Podaj nazwę planu.")
            st.rerun()
        plan["name"] = nazwa
        if kto and kto != plan.get("athlete"):
            _daj_plan(plan, kto)
            _przypisz_zawodnika(kto)
        plan["group"] = _folder(ev.get("group") or "")
        if not plan["group"] or plan["group"] == plan.get("group2"):
            plan.pop("group2", None)
        st_ = (ev.get("status") or "Auto").strip()
        plan["status_set"] = "" if st_ == "Auto" else st_
        upsert_plan(plan)
        touch_recent(plan["id"])
        dymek(f"Zapisano: {nazwa}", icon="✅")
        st.rerun()

    elif a == "set_group":
        # plan_id przychodzi z otwartego planu albo z wiersza listy
        plan = next((p for p in get_all_plans() if p["id"] == ev.get("plan_id")), None)
        if plan is not None:
            # „Shoulder rehab, Ślepsk Suwałki" = plan widoczny w obu folderach
            f_ = [_folder(x) for x in (ev.get("group") or "").split(",") if x.strip()]
            plan["group"] = f_[0] if f_ else ""
            plan.pop("group2", None)
            if len(f_) > 1 and f_[1].lower() != f_[0].lower():
                plan["group2"] = f_[1]
            upsert_plan(plan)
            touch_recent(plan["id"])
            dymek(f"Folder: {' i '.join(f_[:2]) or 'brak'}", icon="✅")
        st.rerun()

    elif a == "copy_plan":
        _tr_copy_plan_dialog(ev.get("plan_id"))

    elif a == "dup_plan":
        plan = next((p for p in get_all_plans() if p["id"] == ev.get("plan_id")), None)
        if plan is not None:
            new = duplicate_as_next_block(plan)
            if (plan.get("group") or "").strip() and not (new.get("group") or "").strip():
                new["group"] = plan["group"]
                upsert_plan(new)
            ss["tr_open_plan"] = new["id"]
            touch_recent(new["id"])
        st.rerun()

    elif a == "delete_plan":
        ss.pop("pp_dirty", None)
        ss.pop("wk_exit_ask", None)
        pid = ev.get("plan_id")
        nazwa = next((p.get("name", "") for p in get_all_plans()
                      if p.get("id") == pid), "")
        forget_recent(pid)
        delete_plan(pid)
        # plan trafia do kosza — powłoka pokazuje pasek „Cofnij"
        ss["cofnij_usuniety"] = {"id": pid, "name": nazwa}
        ss.pop("tr_open_plan", None)
        st.rerun()

    elif a == "undo_delete_plan":
        wrocil = restore_plan(ss.get("cofnij_usuniety", {}).get("id", ""))
        ss.pop("cofnij_usuniety", None)
        if wrocil:
            dymek(f"Przywrócono plan {wrocil.get('name', '')}", icon="↩️")
        st.rerun()

    elif a == "zamknij_cofnij":
        ss.pop("cofnij_usuniety", None)
        st.rerun()

    elif a == "pick_exercise":
        pick = ss.get("exlib_pick")
        if pick:
            sec = ev.get("section") or "Main"
            ss["exlib_pick_sec"] = sec
            _pick_add(pick, ev.get("name", ""), sec)
            # Filip 2026-09-03: po kliknięciu ćwiczenia wracamy OD RAZU do
            # rozpiski — bez szukania przycisku powrotu
            _wroc_do_rozpiski(pick)
        st.rerun()

    elif a == "pick_back":
        pick = ss.pop("exlib_pick", None)
        ss.pop("exlib_pick_n", None)
        _wroc_do_rozpiski(pick)
        st.rerun()

    elif a == "usun_cwiczenie":
        # z panelu porządkowego kasujemy wszędzie: wpis w Bazie i pozycje
        # w rozpiskach. Sam wpis by nie wystarczył — listy są budowane
        # z nazw w planach, więc ćwiczenie zaraz by wróciło.
        nazwa = (ev.get("name") or "").strip()
        if not nazwa:
            st.rerun()
        ist = next((e for e in exlib.exercises()
                    if e["name"].strip().lower() == nazwa.lower()), None)
        if ist:
            exlib.delete_exercise(ist["id"])
        ile, zmienione = 0, []
        for pl in get_all_plans():
            zmiana = False
            for sesja in (pl.get("sessions") or []):
                items = sesja.get("items") or []
                zostaje = [it for it in items
                           if (it.get("exercise") or "").strip().lower() != nazwa.lower()]
                if len(zostaje) != len(items):
                    sesja["items"] = zostaje
                    ile += len(items) - len(zostaje)
                    zmiana = True
            if zmiana:
                zmienione.append(pl)
        upsert_plans(zmienione)
        czesci = ["z Bazy"] if ist else []
        if ile:
            czesci.append(f"{ile} z rozpisek")
        dymek(f'Usunięto „{nazwa}”' + (" — " + " i ".join(czesci) if czesci else ""),
              icon="🗑")
        st.rerun()

    elif a == "save_cat":
        stara = (ev.get("name") or "").strip()
        nazwa = " ".join((ev.get("newname") or "").split()) or stara
        cat = (ev.get("cat") or "").strip()
        kat23 = [(ev.get(k) or "").strip() for k in ("cat2", "cat3")]
        kat23 = [c for c in kat23 if c in exlib.CATEGORIES and c != cat]

        czesci = []
        if stara and (nazwa.lower() != stara.lower() or nazwa != stara):
            ile, info = _zmien_nazwe_cwiczenia(stara, nazwa)
            czesci.append(f'„{stara}” → „{nazwa}”'
                          + (f" ({ile} w rozpiskach)" if ile else ""))
            if info:
                czesci.append(info)

        if nazwa and cat and cat in exlib.CATEGORIES:
            ist = next((e for e in exlib.exercises()
                        if e["name"].strip().lower() == nazwa.lower()), None)
            if ist:
                e2 = dict(ist)
                e2["cat"], e2["sub"] = cat, (ev.get("sub") or "").strip()
                e2["cat2"] = kat23[0] if len(kat23) > 0 else ""
                e2["cat3"] = kat23[1] if len(kat23) > 1 else ""
                exlib.upsert_exercise(e2)
                czesci.append(" + ".join([cat] + kat23))
                dymek(" · ".join(czesci), icon="✅")
            else:
                # Do Bazy wchodzą tylko ćwiczenia z filmem (Filip 2026-09-05).
                # Bez tego każda nazwa wpisana w planie — także wariant różniący
                # się dwiema literami albo pozycja użyta raz — zakładała nowy
                # wpis bez linku i lista puchła.
                dymek(f'„{nazwa}” nie ma filmu — dodaj go przez ✎ w Bazie.')
        elif czesci:
            dymek(" · ".join(czesci), icon="✅")
        else:
            dymek("Wybierz kategorię albo popraw nazwę.")
        st.rerun()

    elif a == "save_exercise":
        f = ev.get("form") or {}
        ex_id = (f.get("id") or "").strip() or None
        # nazwa sprzed zapisu: film jest szukany po nazwie, więc zmiana
        # tylko w Bazie odcinała go w planach (audyt 2026-09-24)
        stara = next(((e.get("name") or "").strip() for e in exlib.exercises()
                      if ex_id and e.get("id") == ex_id), "")
        ok = exlib.upsert_exercise({
            "id": ex_id,
            "name": f.get("name", ""), "cat": f.get("cat") or "Nieprzypisane",
            "sub": f.get("sub", ""), "cat2": f.get("cat2", ""),
            "cat3": f.get("cat3", ""), "cat4": f.get("cat4", ""),
            "url": f.get("film", "")})
        if ok:
            nowa = (f.get("name") or "").strip()
            ile = _przepnij_rozpiski(stara, nowa) if stara and nowa != stara else 0
            dymek(f"Zapisano: {f.get('name', '')}"
                  + (f" ({ile} w rozpiskach)" if ile else ""), icon="✅")
        else:
            dymek("Pusta nazwa albo taka nazwa już jest w bazie.", icon="⚠️")
        st.rerun()

    elif a == "delete_exercise":
        if ev.get("id"):
            exlib.delete_exercise(ev["id"])
        st.rerun()


# ---------------------------------------------------------------- widok
EDITOR_CSS = """<style>
.stApp .st-key-wk_back button{min-height:34px!important;height:34px!important;
  padding:0 14px!important;border-radius:6px!important;border:1px solid var(--aph-line-h)!important;
  background:var(--aph-card)!important;font-size:13px!important;font-weight:600!important;color:var(--aph-ink)!important}
.stApp .st-key-wk_back button:hover{background:var(--aph-tint)!important}
.stApp .st-key-wk_bar{padding:18px 40px 0}
.aph-wk-eyebrow{font-family:Archivo,system-ui,sans-serif;font-size:12.5px;font-weight:700;
  letter-spacing:.08em;text-transform:uppercase;color:var(--aph-mute);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stApp .st-key-wk_bar [data-testid="stMarkdownContainer"]{margin-bottom:0}
.aph-wk-warn{font-family:Archivo,system-ui,sans-serif;font-size:13px;font-weight:600;
  color:#a8452f;padding-top:9px}
/* Ściągi (Filip 2026-10-16): lewa kolumna obok edytora, przyklejona przy przewijaniu */
.stApp .st-key-wk_sciagi button{min-height:34px!important;height:34px!important;
  padding:0 14px!important;border-radius:6px!important;border:1px solid var(--aph-line-h)!important;
  background:var(--aph-card)!important;font-size:13px!important;font-weight:700!important;color:var(--aph-ink)!important}
.stApp .st-key-wk_sciagi button:hover{background:var(--aph-tint)!important}
.stApp .st-key-wk_sciagi.otwarte button{background:#1c1b18!important;border-color:#1c1b18!important;color:#fff!important}
.stApp .st-key-sc_panel{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto;
  margin:12px 0 0 40px;width:calc(100% - 40px)!important;box-sizing:border-box;padding:14px;
  border:1px solid var(--aph-line);border-radius:14px;background:var(--aph-card)}
.stApp .st-key-sc_panel button{border-radius:10px!important;justify-content:flex-start!important;
  text-align:left!important}
.stApp .st-key-sc_panel [data-testid="stImage"],.stApp .st-key-sc_panel [data-testid="stImage"] img{width:100%!important;height:auto!important}
.stApp .st-key-sc_panel [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:8px!important}
.stApp .st-key-sc_panel [data-testid="stHorizontalBlock"] [data-testid="stColumn"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
.stApp .st-key-sc_panel [data-testid="stHorizontalBlock"] [data-testid="stColumn"]:has(.st-key-sc_zamknij){flex:0 0 44px!important}
.aph-sc-tyt{font-family:Archivo,system-ui,sans-serif;font-size:12.5px;font-weight:800;
  letter-spacing:.1em;text-transform:uppercase;color:var(--aph-ink)}
.stApp .st-key-sc_panel [data-testid="stImage"] img{border-radius:8px;border:1px solid #f0eee8}
@media (max-width:700px){
  .stApp .st-key-sc_panel{position:static;max-height:none;margin:12px 14px 0;width:calc(100% - 28px)!important}
  /* audyt telefonu 2026-09-29: pasek nad edytorem w jednej linii, przyciski
     pobierania z marginesem */
  .stApp .st-key-wk_bar{padding:12px 14px 0}
  .stApp .st-key-wk_bar [data-testid="stColumn"]:nth-child(2){display:none}
  .stApp .st-key-wk_bar [data-testid="stHorizontalBlock"]{flex-wrap:nowrap;justify-content:space-between}
  .stApp .st-key-wk_bar [data-testid="stColumn"]{min-width:0;width:auto;flex:0 0 auto}
  .stApp [data-testid="stDownloadButton"]{padding:0 14px}
}
</style>"""


@st.dialog("Zapisać zmiany?")
def _pytanie_o_zapis() -> None:
    """Wyjście z edytora nie może po cichu wyrzucić rozpiski."""
    # zdejmujemy flagę od razu: zamknięcie okna krzyżykiem ma wrócić
    # do edytora, a nie otwierać to samo pytanie w kółko
    st.session_state.pop("wk_exit_ask", None)
    # edytor ustawia WSZYSTKIM dialogom 96vw (dla podglądu PDF) — to okno
    # ma być wąskie, więc celujemy w nie po znaczniku w treści
    st.markdown(
        "<span class='aph-pyt-zapis'></span><style>"
        "div[data-testid='stDialog'] div[role='dialog']:has(.aph-pyt-zapis)"
        "{max-width:min(420px,92vw)!important;width:min(420px,92vw)!important;"
        "margin-top:14vh!important;border-radius:14px!important;"
        "box-shadow:0 18px 48px rgba(28,27,24,.18)!important}</style>",
        unsafe_allow_html=True)
    st.write("Masz niezapisane zmiany.")
    c1, c2 = st.columns(2)
    if c1.button("Zapisz", key="wk_save_back", type="primary",
                 use_container_width=True):
        st.session_state["pp_zapisz_i_wyjdz"] = True
        st.rerun()
    if c2.button("Nie zapisuj", key="wk_drop", use_container_width=True):
        st.session_state["pp_dirty"] = False
        st.session_state.pop("tr_open_workout", None)
        st.rerun()


def _render_workout_page(plan_id: str, sid: str) -> None:
    """Edytor treningu na pelnej szerokosci strony, z paskiem powrotu."""
    from .ui_training import _tr_nazwa_dnia, _tr_workout_body
    plan = next((p for p in get_all_plans() if p["id"] == plan_id), None)
    if plan is None:
        st.session_state.pop("tr_open_workout", None)
        st.rerun()
    ses = ensure_sessions(plan)
    idx = next((i for i, s_ in enumerate(ses) if s_.get("id") == sid), None)
    if idx is None:
        st.session_state.pop("tr_open_workout", None)
        st.rerun()
    st.markdown(EDITOR_CSS, unsafe_allow_html=True)
    otwarte = bool(st.session_state.get("sciagi_otwarte"))
    pasek = st.container(key="wk_bar")
    # najpierw edytor, potem przyciski nad nim: wpis z pola, w którym stał kursor, przychodzi razem
    # z kliknięciem i „← Wróć do planu” zamykało edytor bez pytania (symulacja 2026-12-29)
    if otwarte:
        # przycisk pełny, gdy panel otwarty
        st.markdown("<style>.stApp .st-key-wk_sciagi button{background:var(--aph-glowny)!important;"
                    "border-color:var(--aph-glowny-l)!important}.stApp .st-key-wk_sciagi button,"
                    ".stApp .st-key-wk_sciagi button *{color:#fff!important}</style>",
                    unsafe_allow_html=True)
        lewa, prawa = st.columns([1.05, 2.6], gap="small")
        with lewa:
            _render_sciagi_panel()
        with prawa:
            _tr_workout_body(plan_id, sid)
    else:
        _tr_workout_body(plan_id, sid)
    brudny = bool(st.session_state.get("pp_dirty"))
    if brudny and st.session_state.get("wk_exit_ask"):
        _pytanie_o_zapis()
    with pasek:
        c1, c2, c3 = st.columns([1.3, 6, 1], vertical_alignment="center")
        if c1.button("← Wróć do planu", key="wk_back"):
            if brudny:
                st.session_state["wk_exit_ask"] = True
            else:
                st.session_state.pop("tr_open_workout", None)
            st.rerun()
        c2.markdown(
            # escape: nazwa planu z iframe srcdoc wykonywała skrypt (audyt XSS-1)
            f"<div class='aph-wk-eyebrow'>{html.escape(plan.get('athlete', ''))} · "
            f"{html.escape(plan.get('name', ''))} · "
            f"{html.escape(_tr_nazwa_dnia(ses[idx], idx))}</div>",
            unsafe_allow_html=True)
        if c3.button("Tools", key="wk_sciagi", use_container_width=True):
            st.session_state["sciagi_otwarte"] = not otwarte
            st.rerun()


def _sciaga_duza(id_: str) -> None:
    """Narzędzie z TOOLS w dużym oknie. Tytuł okna = nazwa narzędzia
    (Filip 2026-10-17: bez słowa „ściąga”), więc treść idzie bez <h2>."""
    tytul = next((n["tytul"] for n in _narzedzia() if n["id"] == id_), "")
    st.dialog(_tytul_okna(tytul) or "Tools", width="large")(_okno_narzedzia)(id_)


def _tytul_okna(t: str) -> str:
    """Streamlit renderuje tytuł okna jako Markdown etykiety i zdejmuje listy,
    nagłówki i cytaty („1. Rozgrzewka” → „Rozgrzewka”, „2024.” → pusto) —
    znak na początku tytułu własnego obrazu poprzedzamy backslashem."""
    import re
    t = re.sub(r"^(\s*\d+)([.)])", r"\1\\\2", t)
    return re.sub(r"^(\s*)([#>+\-*=_])", r"\1\\\2", t)


def _okno_narzedzia(id_: str) -> None:
    from . import narzedzia, sciagi
    # tytuł okna w stylu nagłówka tabel (Archivo Black), nie domyślny Streamlita
    st.markdown("<style>div[role='dialog'] > div:first-child h2,"
                "div[role='dialog'] > div:first-child [data-testid='stMarkdownContainer'] p"
                "{font-family:'Archivo Black',Archivo,sans-serif!important;"
                "font-size:clamp(18px,2vw,24px)!important;letter-spacing:-.02em;line-height:1.15}</style>",
                unsafe_allow_html=True)
    # okno jak karta na przyciemnionej apce, na środku ekranu w pionie i poziomie
    # (Filip 2026-12-24: „elegancko wyśrodkowane, wkomponowane w ciemny design strony”;
    # wcześniej pełna plansza w kolorze tła z tabelą w lewym górnym rogu)
    st.markdown("<style>div[data-testid='stDialog']{background:rgba(6,7,9,.74)!important}"
                "div[data-testid='stDialog'] > div:has(> div[role='dialog'])"
                "{background:transparent!important;padding:16px 0!important;box-sizing:border-box!important}"
                "div[data-testid='stDialog'] div[role='dialog']{margin:auto!important;"
                "border:1px solid var(--aph-line)!important;border-radius:16px!important;"
                "box-shadow:0 30px 80px -30px rgba(0,0,0,.75)!important}"
                "div[role='dialog'] > div:first-child{padding:18px 24px 0!important}"
                "div[role='dialog'] > div:nth-child(2){padding:6px 24px 20px!important}</style>",
                unsafe_allow_html=True)
    if narzedzia.jest(id_):
        # tabela rysowana w apce: okno szerokie jak tabela (najwyżej 96 % ekranu —
        # ma się zmieścić na ekranie laptopa i iPada bez przewijania, Filip 2026-10-16);
        # kontenery elementów w oknie kurczyły się do 0 px (pomiar 2026-10-16)
        st.markdown(f"<style>div[role='dialog']{{width:min(96vw,{narzedzia.szer(id_) + 50}px)!important;"
                    "max-width:96vw!important}"
                    "div[role='dialog'] [data-testid='stElementContainer'],"
                    "div[role='dialog'] [data-testid='stHtml']{width:100%!important;max-width:100%!important}</style>",
                    unsafe_allow_html=True)
        st.markdown(narzedzia.css(wyglad.tryb() == "ciemny"), unsafe_allow_html=True)
        rm = seria = None
        if id_ == "nz-1rm":           # 1RM wpisany na górze przelicza całą tabelę na kilogramy (Filip 2026-12-25)
            st.markdown("<style>.st-key-nz_rm_pola{gap:8px 14px!important}"
                        "div[role='dialog'] .st-key-nz_rm_pola [data-testid='stElementContainer'],"
                        "div[role='dialog'] .st-key-nz_rm_pola [data-testid='stHtml']{width:auto!important;flex:none}"
                        ".st-key-nz_rm_pola [data-testid='stTextInput']{display:flex;flex-direction:row;align-items:center;gap:8px;width:auto!important}"
                        ".st-key-nz_rm_pola label{flex:none;width:auto!important;margin:0!important;min-height:0!important}"
                        ".st-key-nz_rm_pola [data-testid='stTextInputRootElement']{flex:none;width:68px!important}"
                        ".st-key-nz_rm_pola .st-key-nz_1rm [data-testid='stTextInputRootElement'],"
                        ".st-key-nz_rm_pola .st-key-nz_s_kg [data-testid='stTextInputRootElement']{width:96px!important}"
                        ".st-key-nz_s_kg{border-left:1px solid var(--aph-line);padding-left:18px;margin-left:4px}"
                        "div[role='dialog'] [data-testid='stElementContainer']:has(> iframe){position:absolute}</style>",
                        unsafe_allow_html=True)
            # kalkulator: seria (ciężar, powtórzenia, RPE) → szacowany 1RM, który od razu wchodzi do tabeli
            # (Filip 2026-12-26); 1RM wpisany ręką czyści serię, więc zawsze liczy się to, co wpisane ostatnio
            pola = ("nz_s_kg", "nz_s_powt", "nz_s_rpe")
            z_pol = lambda: narzedzia.z_serii(*(st.session_state.get(k) for k in pola))

            def _policzona():
                if s := z_pol():
                    st.session_state["nz_1rm"] = str(s["rm"])

            with st.container(key="nz_rm_pola", horizontal=True, vertical_alignment="center"):
                rm = narzedzia.kg(st.text_input("1RM (kg)", placeholder="np. 120", key="nz_1rm",
                                                on_change=lambda: st.session_state.update(dict.fromkeys(pola, ""))))
                for k, nazwa, np in zip(pola, ("Seria: ciężar (kg)", "powt.", "RPE"), ("np. 100", "3", "9")):
                    st.text_input(nazwa, placeholder=np, key=k, on_change=_policzona)
                seria = z_pol()
                st.html(narzedzia.wynik_serii(seria))
            # przelicza już przy pisaniu: Streamlit czeka na Enter, więc 0,4 s po ostatniej cyfrze Enter idzie sam
            import streamlit.components.v1 as components
            components.html("""<script>
let t;
parent.document.addEventListener("input", (e) => { const pole = e.target;
  if (pole.closest(".st-key-nz_rm_pola")) { clearTimeout(t); t = setTimeout(() =>
    pole.dispatchEvent(new parent.KeyboardEvent("keypress", { key: "Enter", charCode: 13, bubbles: true })), 400); } });
</script>""", height=0)
        st.html(narzedzia.tresc(id_, naglowek=False, rm=rm, proc_serii=seria and seria["proc"]))
        return
    ob = sciagi.obraz(id_)
    # st.image(width="stretch") kurczył kontener do 16 px (pomiar 2026-10-16) —
    # obraz zawsze na pełną szerokość okna
    st.markdown("<style>[role='dialog'] [data-testid='stElementContainer']:has([data-testid='stImage']),"
                "[role='dialog'] [data-testid='stFullScreenFrame'],[role='dialog'] [data-testid='stImage'],"
                "[role='dialog'] [data-testid='stImageContainer'],[role='dialog'] [data-testid='stImage'] img"
                "{width:100%!important;max-width:100%!important;height:auto!important}</style>",
                unsafe_allow_html=True)
    if ob:
        st.image(ob[0], width="stretch")
    else:
        st.caption("Tego już nie ma w Tools.")


def _render_sciagi_panel() -> None:
    """Lista ściąg, podgląd wybranej, powiększenie, dodawanie i usuwanie
    (vald/sciagi.py). Klucze widżetów z nonce — Streamlit wskrzesza wartość
    widżetu po pop (pole tytułu i plik po dodaniu mają być puste)."""
    from . import sciagi
    with st.container(key="sc_panel"):
        h1, h2 = st.columns([5, 1], vertical_alignment="center")
        h1.markdown("<div class='aph-sc-tyt'>Tools</div>", unsafe_allow_html=True)
        if h2.button("✕", key="sc_zamknij", help="Zamknij panel"):
            st.session_state["sciagi_otwarte"] = False
            st.rerun()
        try:
            items = sciagi.lista()
        except RuntimeError as e:
            st.error(f"Nie mogę wczytać Tools. {e}")
            return
        from . import narzedzia
        for n in narzedzia.NARZEDZIA:          # tabele rysowane w apce — otwierają duże okno
            if st.button(n["tytul"], key=f"sc_nz_{n['id']}", use_container_width=True):
                _sciaga_duza(n["id"])
        tytuly_nz = {n["tytul"].strip().lower() for n in narzedzia.NARZEDZIA}
        items = [x for x in items if x["tytul"].strip().lower() not in tytuly_nz]
        ids = [x["id"] for x in items]
        wyb = st.session_state.get("sc_wybrana")
        if wyb not in ids:
            wyb = ids[0] if ids else None
        if not items:
            st.caption("Własne obrazy dodasz niżej.")
        for x in items:
            if st.button(x["tytul"], key=f"sc_poz_{x['id']}", use_container_width=True,
                         type="primary" if x["id"] == wyb else "secondary"):
                st.session_state["sc_wybrana"] = x["id"]
                st.session_state.pop("sc_usun_pewny", None)
                st.rerun()
        if wyb:
            ob = sciagi.obraz(wyb)
            if ob:
                st.image(ob[0], width="stretch")
            b1, b2 = st.columns(2)
            if b1.button("Powiększ", key="sc_powieksz", use_container_width=True):
                _sciaga_duza(wyb)
            pewny = st.session_state.get("sc_usun_pewny") == wyb
            if b2.button("Na pewno usuń" if pewny else "Usuń", key="sc_usun",
                         use_container_width=True):
                if pewny:
                    sciagi.usun(wyb)
                    st.session_state.pop("sc_usun_pewny", None)
                    st.session_state.pop("sc_wybrana", None)
                else:
                    st.session_state["sc_usun_pewny"] = wyb
                st.rerun()
        n = st.session_state.get("sc_nonce", 0)
        with st.expander("+ Dodaj obraz", expanded=not items):
            tytul = st.text_input("Tytuł", key=f"sc_tytul_{n}",
                                  placeholder="np. Tabela %1RM")
            plik = st.file_uploader("Obraz (PNG, JPG, WEBP)", key=f"sc_plik_{n}",
                                    type=["png", "jpg", "jpeg", "webp", "gif"])
            if st.button("Dodaj", key=f"sc_dodaj_{n}", type="primary"):
                if plik is None:
                    st.warning("Wybierz obraz.")
                else:
                    try:
                        wpis = sciagi.dodaj(tytul, plik.getvalue(), plik.type or "")
                    except ValueError as e:
                        st.warning(str(e))
                    else:
                        st.session_state["sc_wybrana"] = wpis["id"]
                        st.session_state["sc_nonce"] = n + 1
                        st.rerun()


def _bez_pustego(plan_id: str, sid: str) -> None:
    """„＋ Dodaj trening” zapisuje trening od razu. Zostawiony bez ćwiczeń stał w planie jako „Day A · 0 ćwiczeń”
    i liczył się do treningów (2026-12-27), więc po wyjściu z edytora znika; ostatni w planie zostaje."""
    plan = next((p for p in get_all_plans() if p["id"] == plan_id), None)
    ses = ensure_sessions(plan) if plan else []
    s = next((x for x in ses if x.get("id") == sid), None)
    if s and len(ses) > 1 and not any(s.get(k) for k in ("items", "removed_items", "powtorki", "done_weeks", "started_weeks")):
        plan["sessions"] = [x for x in ses if x is not s]
        upsert_plan(plan)


def render_shell() -> None:
    from views.app_shell import app_shell
    from .ui_training import _pp_reset

    st.markdown(CHROME_CSS + (CHROME_CIEMNY if wyglad.tryb() == "ciemny" else ""),
                unsafe_allow_html=True)
    mode = st.session_state.get("app_mode", "home")

    # powrot z Bazy cwiczen / nowy trening → od razu edytor
    rw = st.session_state.pop("tr_reopen_workout", None)
    if rw and mode == "training":
        _pp_reset(rw[0], rw[1])
        st.session_state["tr_open_workout"] = (rw[0], rw[1])
    ow = st.session_state.get("tr_open_workout")
    if ow and mode == "training":
        _render_workout_page(ow[0], ow[1])
        return
    # nie w trakcie wybierania ćwiczeń z Bazy do tego treningu
    if st.session_state.get("nowy_trening") and not (ow or st.session_state.get("exlib_pick")):
        _bez_pustego(*st.session_state.pop("nowy_trening"))
    screen = {"home": "start", "training": "plans", "exlib": "exercises",
              "athletes": "athletes", "help": "help",
              "brak_pt": "brak_pt"}.get(mode, "start")
    if mode == "training" and st.session_state.get("tr_open_plan"):
        if not any(p["id"] == st.session_state["tr_open_plan"] for p in get_all_plans()):
            st.session_state.pop("tr_open_plan", None)
        else:
            screen = "plan"

    data = build_data(screen)
    extra = {}
    dl = st.session_state.pop("shell_download", None)
    if dl:
        extra["download"] = dl
    pf = st.session_state.pop("shell_prefill", None)
    if pf:
        extra["prefill"] = pf

    # widok Bazy (zakładka, filtr, szukajka) wraca do komponentu po rerunie
    exview = st.session_state.get("shell_exview")
    if exview:
        extra["exview"] = exview

    ev = app_shell(screen=screen, data=data, tryb=wyglad.tryb(), height=980, key="aph_shell", po_kolei=True, **extra)

    if isinstance(ev, dict) and ev.get("seq") \
            and ev.get("seq") != st.session_state.get("shell_seq"):
        st.session_state["shell_seq"] = ev["seq"]
        if isinstance(ev.get("exview"), dict):
            st.session_state["shell_exview"] = ev["exview"]
        handle_action(ev)
    # numer wykonanego kliknięcia: powłoka wysyła następne dopiero po nim (SEND w index.html)
    with st.container(key="aph_ack"):
        st.markdown(f"<i class='aph-ack'>{html.escape(str(st.session_state.get('shell_seq') or ''))}</i>",
                    unsafe_allow_html=True)

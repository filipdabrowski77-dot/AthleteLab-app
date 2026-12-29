"""
Wspólny magazyn danych (plany + baza ćwiczeń) — jeden „mózg" dla Maca
Filipa i zawsze-włączonej apki w chmurze (Streamlit Cloud).

Backend wybierany automatycznie:
- są klucze Supabase (st.secrets["supabase"] albo env SUPABASE_URL/SUPABASE_KEY)
  → czytamy/piszemy do Supabase (tabela `kv`: key text PK, value jsonb).
  Mac i chmura współdzielą TE SAME dane → korekta trenera widoczna u
  zawodnika od razu, bez zależności od tego, czy Mac jest włączony.
- brak kluczy → None; wołający używa swojego zapisu do plików JSON
  (lokalny dev, testy i tryb offline działają DOKŁADNIE jak dotąd).

Bez nowych zależności — czysty urllib (stdlib), więc requirements i
Streamlit Cloud bez zmian.

Tabela w Supabase (SQL Editor, raz):
    create table if not exists kv (
        key text primary key,
        value jsonb not null,
        updated_at timestamptz not null default now()
    );
"""
from __future__ import annotations

import gzip
import http.client
import json
import logging
import os
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timezone

_TABLE = "kv"
# s — własne zapisy odświeżają cache od razu (kv_put), więc TTL dotyczy
# wyłącznie zmian z INNEGO urządzenia: drugiego trenera albo telefonu
# zawodnika. 1.5 s oznaczało, że każde kliknięcie szło po sieci na nowo
# (8 kluczy × 100-800 ms = ponad sekunda na akcję).
_TTL = 15.0
_cache: dict[str, tuple] = {}          # klucz → (kiedy, wartość, wersja)
_odczyt = threading.local()            # .wpisy: {klucz: wpis cache, który ten wątek ostatnio przeczytał}


def _kopia(v):
    """Głęboka kopia wartości JSON. Cache NIE może dzielić obiektów
    z wołającym: plan zmieniony w miejscu (odklik serii, edytor) zmieniał
    cache, a z nim bazę scalania w training._scal_plany — i scalanie
    przywracało wartość z serwera (z telefonu dochodziła jedna seria,
    audyt 2026-09-24). Sama rekurencja po dict/list: ~3,5× szybsza niż
    copy.deepcopy (1,7 vs 5,8 ms na 229 KB), bo JSON nie potrzebuje memo."""
    if isinstance(v, dict):
        return {k: _kopia(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_kopia(x) for x in v]
    return v


def _creds() -> tuple[str, str] | None:
    """(url, key) z sekretów Streamlit albo env; None gdy brak konfiguracji.

    PUŁAPKA (2026-09-20): skrypt odpalony z katalogu repo widzi
    .streamlit/secrets.toml i pisze do PRODUKCYJNEGO Supabase, nawet gdy env
    wskazuje mocka — tak trafiły tam dwa śmieciowe plany. APH_STORE_OFF=1
    wyłącza magazyn twardo, niezależnie od sekretów.
    """
    if (os.environ.get("APH_STORE_OFF") or "").strip() in ("1", "true", "tak"):
        return None
    url = key = ""
    try:  # st.secrets rzuca, gdy nie ma secrets.toml — łapiemy
        import streamlit as st
        sec = st.secrets.get("supabase", {})
        url = (sec.get("url") or "").strip()
        key = (sec.get("key") or "").strip()
    except Exception:
        pass
    if not (url and key):
        url = (os.environ.get("SUPABASE_URL") or "").strip()
        key = (os.environ.get("SUPABASE_KEY") or "").strip()
    if url and key:
        return url.rstrip("/"), key
    return None


def enabled() -> bool:
    """Czy używamy wspólnego magazynu (są klucze)."""
    return _creds() is not None


def _secret(name: str) -> str:
    """Wartość z st.secrets ([supabase] albo top-level) lub env APH_<NAME>."""
    try:
        import streamlit as st
        sec = st.secrets.get("supabase", {})
        v = (sec.get(name) if hasattr(sec, "get") else None)
        if not v:
            v = st.secrets.get(name)
        if v:
            return str(v).strip()
    except Exception:
        pass
    return (os.environ.get("APH_" + name.upper()) or "").strip()


_WS_KEY = "_aph_workspace"
_WS_OVERRIDE: str | None = None
# ?ws=_ w linku zawodnika = przestrzeń Filipa (pusta nazwa) w instancji, której
# domyślna przestrzeń jest inna — konto Coach Filip w chmurze Maćka
WS_GLOWNA = "_"


def _czysta_ws(w: str) -> str:
    return "".join(c for c in (w or "") if c.isalnum() or c in "-_").lower()


def set_workspace(name: str) -> None:
    """Przełącz przestrzeń w trakcie działania (apka zawodnika bierze ją
    z linku ?ws=…). Sekrety wygrywają z env, więc APH_WORKSPACE tego nie
    zrobi. Trzymam to w session_state, bo jeden proces obsługuje wielu
    zawodników — globalna zmienna przełączyłaby magazyn wszystkim.
    Cache jest kluczowany prefiksem przestrzeni, więc nie czyszczę go."""
    nowa = _czysta_ws(name)
    try:
        import streamlit as st
        st.session_state[_WS_KEY] = nowa
        return
    except Exception:
        pass
    global _WS_OVERRIDE
    _WS_OVERRIDE = nowa or None


def workspace() -> str:
    """Przestrzeń robocza drugiego trenera na tym samym Supabase: sekret
    `workspace` albo env APH_WORKSPACE. Pusty = przestrzeń domyślna."""
    try:
        import streamlit as st
        w = st.session_state.get(_WS_KEY)
        if w:
            return "" if w == WS_GLOWNA else str(w)
        # zalogowane konto (vald/konta.py) — pusta nazwa to przestrzeń Filipa,
        # więc liczy się sama obecność klucza, nie jego wartość
        if "_aph_ws_konto" in st.session_state:
            return _czysta_ws(st.session_state["_aph_ws_konto"])
    except Exception:
        pass
    if _WS_OVERRIDE:
        return "" if _WS_OVERRIDE == WS_GLOWNA else _WS_OVERRIDE
    return domyslna_ws()


def domyslna_ws() -> str:
    """Przestrzeń instancji bez zalogowanego konta i bez linku (sekret)."""
    return _czysta_ws(_secret("workspace"))


def coach_name() -> str:
    """Nazwa trenera w instancji gościa (sekret `coach_name`). Pusta = apka
    wyliczy ją z nazwy przestrzeni — bez tego drugi trener widział w stopce
    „Coach Filip" jako siebie."""
    try:
        import streamlit as st
        n = st.session_state.get("_aph_konto_nazwa")   # zalogowane konto
        if n:
            return str(n)
    except Exception:
        pass
    return _secret("coach_name")


def share_base() -> str:
    """Adres apki do linków dla zawodnika (sekret `share_base_url`)."""
    return _secret("share_base_url").rstrip("/")


def tylko_plany() -> bool:
    """Instancja bez Performance testing: sekret `tylko_plany` albo env
    APH_TYLKO_PLANY. Drugi trener układa plany i uzupełnia Bazę ćwiczeń,
    wyników z płyt nie ogląda (Filip 2026-09-18). Zalogowane konto bez
    prawa do Performance testing (vald/konta.py, pole `pt`) też to włącza."""
    if _secret("tylko_plany").lower() in ("1", "true", "tak", "yes", "on"):
        return True
    try:
        import streamlit as st
        if "_aph_konto_pt" in st.session_state:
            return not st.session_state["_aph_konto_pt"]
    except Exception:
        pass
    return False


# Baza ćwiczeń jest WSPÓLNA do ODCZYTU: drugi trener widzi całą bibliotekę
# Filipa i każdy jego nowy wpis (Filip 2026-09-18). Od 2026-09-20 jego własne
# dodatki i poprawki idą do prefiksowanej nakładki `exercise_library_own`
# (vald/exlib.py) — wspólnej Bazy instancja gościa nie rusza. Plany, profile
# i roster zostają osobne: to dane podopiecznych.
# `konta` (vald/konta.py) też bez prefiksu — logowanie musi je znaleźć,
# zanim wiadomo, do której przestrzeni należy osoba przy ekranie
_WSPOLNE_KEYS = {"exercise_library", "konta"}


def _kv_name(name: str) -> str:
    w = workspace()
    if name in _WSPOLNE_KEYS:
        return name
    return f"ws/{w}/{name}" if w else name


# zrywy sieci/TLS: SSLError i ConnectionError to OSError, ale NIE URLError —
# bez tego traceback leciał na ekran zamiast komunikatu (Filip 2026-09-20)
# http.client.HTTPException: ucięta odpowiedź (IncompleteRead) nie dziedziczy
# po OSError i szła tracebackiem do niezalogowanego gościa (przegląd 2026-10-03)
_SIEC = (urllib.error.URLError, TimeoutError, ValueError, OSError,
         http.client.HTTPException)


def _z_ponowieniem(op, opis: str):
    """Jedna próba ponowienia — zerwane TLS zwykle działa za drugim razem."""
    for ostatnia in (False, True):
        try:
            return op()
        except _SIEC as e:
            if ostatnia:
                raise RuntimeError(f"Magazyn Supabase nieosiągalny {opis}: {e}") from e
            time.sleep(0.4)


def _czytaj(r) -> bytes:
    """Treść odpowiedzi, rozpakowana z gzip. urllib domyślnie prosi
    o „identity”, więc baza planów szła bez kompresji: 270 KB zamiast 30 KB
    przy każdym pobraniu (audyt 2026-10-04)."""
    dane = r.read()
    naglowki = getattr(r, "headers", None) or {}
    if (naglowki.get("Content-Encoding") or "").lower() == "gzip":
        try:
            dane = gzip.decompress(dane)
        except (OSError, EOFError, zlib.error) as e:
            raise ValueError(f"uszkodzona odpowiedź gzip: {e}") from e
    return dane


def _headers(key: str, extra: dict | None = None) -> dict:
    h = {"apikey": key, "Authorization": f"Bearer {key}",
         "Content-Type": "application/json"}
    if extra:
        h.update(extra)
    return h


def kv_get(name: str) -> dict | None:
    """Wartość spod klucza (dict) albo None, gdy brak wpisu / brak magazynu.
    Rzuca RuntimeError, gdy magazyn skonfigurowany, ale nieosiągalny —
    lepiej głośno niż po cichu pokazać/utrwalić pustkę."""
    creds = _creds()
    if creds is None:
        return None
    name = _kv_name(name)
    hit = _cache.get(name)
    if hit and (time.monotonic() - hit[0]) < _TTL:
        _zapamietaj_odczyt(name, hit)
        return _kopia(hit[1])
    url, key = creds

    def _fetch(k: str):
        def _raz():
            req = urllib.request.Request(
                f"{url}/rest/v1/{_TABLE}?key=eq.{k}&select=value,updated_at",
                headers=_headers(key, {"Accept-Encoding": "gzip"}), method="GET")
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(_czytaj(r).decode("utf-8"))
        rows = _z_ponowieniem(_raz, f"przy odczycie '{k}'")
        return (rows[0]["value"], rows[0].get("updated_at")) if rows else (None, None)

    val, wersja = _fetch(name)
    # brak wpisu też trafia do cache: nowy trener nie ma jeszcze większości
    # kluczy i każdy ekran pytał o nie od nowa (14 zapytań, ~2,5 s na
    # kliknięcie u Maćka, 2026-09-28). Własny zapis nadpisuje to w kv_put.
    hit = _cache[name] = (time.monotonic(), val, wersja)
    _zapamietaj_odczyt(name, hit)
    return _kopia(val)


def _zapamietaj_odczyt(name: str, hit: tuple) -> None:
    _odczyt.wpisy = {**getattr(_odczyt, "wpisy", {}), name: hit}


def _moj_odczyt(name: str) -> tuple:
    """Wpis, który przeczytał ten wątek; druga karta mogła już podmienić cache na nowszy stan."""
    name = _kv_name(name)
    return getattr(_odczyt, "wpisy", {}).get(name) or _cache.get(name) or ()


def _wersja(name: str) -> str | None:
    """updated_at z ostatniego odczytu."""
    return next(iter(_moj_odczyt(name)[2:]), None)


def kv_get_many(names: "list[str]") -> dict:
    """Pobierz wiele kluczy JEDNYM zapytaniem (Supabase: key=in.(...)).
    Osiem osobnych round-tripów kosztowało ponad sekundę na każdą akcję —
    tyle samo danych w jednym locie schodzi do jednego opóźnienia sieci.
    Zwraca {nazwa: wartość} tylko dla znalezionych; resztę czyta wołający."""
    creds = _creds()
    if creds is None:
        return {}
    swieze = time.monotonic()
    braki = [n for n in names
             if not (_cache.get(_kv_name(n))
                     and (swieze - _cache[_kv_name(n)][0]) < _TTL)]
    if not braki:
        return {n: _kopia(_cache[_kv_name(n)][1]) for n in names
                if _kv_name(n) in _cache and _cache[_kv_name(n)][1] is not None}
    url, key = creds
    pelne = [_kv_name(n) for n in braki]
    lista = ",".join(urllib.parse.quote(k, safe="") for k in pelne)
    req = urllib.request.Request(
        f"{url}/rest/v1/{_TABLE}?key=in.({lista})&select=key,value,updated_at",
        headers=_headers(key, {"Accept-Encoding": "gzip"}), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            wiersze = json.loads(_czytaj(r).decode("utf-8"))
    except _SIEC:
        return {}          # cicho — wołający pobierze klucze pojedynczo
    teraz = time.monotonic()
    for k in pelne:                 # nieznalezione = pusty wpis w cache
        _cache[k] = (teraz, None, None)
    for w in wiersze:
        _cache[w["key"]] = (teraz, w["value"], w.get("updated_at"))
    return {n: _kopia(_cache[_kv_name(n)][1]) for n in names
            if _kv_name(n) in _cache and _cache[_kv_name(n)][1] is not None}


def kv_put(name: str, value: dict) -> None:
    """Zapisz (upsert) wartość pod kluczem. No-op, gdy brak magazynu."""
    creds = _creds()
    if creds is None:
        return
    url, key = creds
    name, wersja = _kv_name(name), _nowa_wersja()
    body = json.dumps([{"key": name, "value": value, "updated_at": wersja}]).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/rest/v1/{_TABLE}?on_conflict=key",
        data=body, method="POST",
        headers=_headers(key, {"Prefer": "resolution=merge-duplicates"}))
    def _raz():
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read()
    _z_ponowieniem(_raz, f"przy zapisie '{name}'")
    _cache[name] = (time.monotonic(), _kopia(value), wersja)


def _nowa_wersja() -> str:
    return datetime.now(timezone.utc).isoformat()


def _zamien(name: str, value: dict) -> bool:
    """Zapis tylko do wersji, którą ten wątek przed chwilą odczytał. False = ktoś zapisał w międzyczasie i nic nie zmieniłem.
    Bez numeru wersji (pusty klucz) albo gdy serwer nie przyjmuje takiego zapisu: zwykły zapis."""
    creds, pelna, byla = _creds(), _kv_name(name), _wersja(name)
    if creds is None or not byla:
        kv_put(name, value)
        return True
    url, key = creds
    wersja = _nowa_wersja()
    req = urllib.request.Request(
        f"{url}/rest/v1/{_TABLE}?key=eq.{pelna}&updated_at=eq.{urllib.parse.quote(byla, safe='')}&select=key",
        data=json.dumps({"value": value, "updated_at": wersja}).encode("utf-8"), method="PATCH",
        headers=_headers(key, {"Prefer": "return=representation"}))

    def _raz():
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(_czytaj(r).decode("utf-8"))
    try:
        wiersze = _z_ponowieniem(_raz, f"przy zapisie '{pelna}'")
    except RuntimeError as e:
        if not isinstance(e.__cause__, urllib.error.HTTPError):
            raise
        logging.getLogger(__name__).warning("zapis warunkowy odrzucony, zwykły zapis: %s", e)
        kv_put(name, value)
        return True
    if not wiersze:
        return False
    _cache[pelna] = (time.monotonic(), _kopia(value), wersja)
    return True


def kv_scal(name: str, zloz) -> dict:
    """Zapis połączony ze świeżym stanem: zloz(wartość z magazynu albo None) → to, co ma zostać zapisane (zwracane).
    Zapis z telefonu trafiający dokładnie między ten odczyt a zapis był nadpisywany bez śladu (2026-12-29): teraz czytam
    i łączę jeszcze raz. Po ośmiu takich zderzeniach zwykły zapis."""
    odbita = None
    for proba in range(9):
        if proba:
            time.sleep(random.uniform(0, .1 * proba))      # dwa programy zapisujące równo rozjeżdżają się
        invalidate(name)
        wartosc = zloz(kv_get(name))
        wersja = _wersja(name)
        if proba == 8 or (proba and wersja == odbita):     # to drugie: odbity, choć nikt nie zapisał
            kv_put(name, wartosc)
        elif not _zamien(name, wartosc):
            odbita = wersja
            continue
        return wartosc


_BRAK = object()


def scal_slowniki(baza: dict, moje: dict, swieze: dict) -> dict:
    """Dokument zmieniony w dwóch miejscach: klucz, który zmieniłem od odczytu (`baza`), zostaje
    mój, reszta idzie z magazynu. Schodzi w głąb zagnieżdżonych słowników."""
    out = {}
    for k in dict.fromkeys([*swieze, *moje]):
        b, m, s = (d.get(k, _BRAK) for d in (baza, moje, swieze))
        if isinstance(m, dict) and isinstance(s, dict):
            v = scal_slowniki(b if isinstance(b, dict) else {}, m, s)
        else:
            v = s if m == b else m
        if v is not _BRAK:
            out[k] = v
    return out


def surowy(name: str) -> dict | None:
    """Stan z ostatniego odczytu, bez kopii — tylko do porównań, nie zmieniać."""
    hit = _moj_odczyt(name)
    return hit[1] if hit else None


def swiezy(name: str, sekundy: float) -> bool:
    """Wpis w cache młodszy niż `sekundy` — pobrany przed chwilą (np. przez
    rozgrzej_magazyn na początku tego samego przebiegu)."""
    hit = _cache.get(_kv_name(name))
    return bool(hit) and (time.monotonic() - hit[0]) < sekundy


def invalidate(name: str | None = None) -> None:
    """Wyrzuć cache (po zapisie z innego procesu / test)."""
    if name is None:
        _cache.clear()
        _odczyt.wpisy = {}
    else:
        _cache.pop(_kv_name(name), None)
        getattr(_odczyt, "wpisy", {}).pop(_kv_name(name), None)


# Codzienna kopia na dysku (2026-12-29): plany z wynikami, Baza i profile leżą tylko w chmurze, a każdy zapis
# wymienia cały dokument. Kont i kluczy nie kopiuję.
_DO_KOPII = ("training_plans", "training_plans_kosz", "exercise_library", "exercise_aliases", "athlete_profiles",
             "plan_groups", "plan_todos", "film_pominiete", "testy_skoki")


def _chmura() -> bool:
    """Prawdziwa baza w chmurze, nie próbna z testów."""
    creds = _creds()
    return creds is not None and creds[0].endswith(".supabase.co")


def kopia_dnia():
    """Raz dziennie dokumenty trenera z chmury do <ValdLibrary>/backups/chmura.RRRRMMDD.json; zostaje 30 ostatnich dni.
    Tylko prawdziwa baza i główna przestrzeń. Kłopot z siecią albo dyskiem nie zatrzymuje apki: ponowię przy następnym wejściu."""
    from datetime import date
    from . import library
    kat = library.LIBRARY_DIR / "backups"
    plik = kat / f"chmura.{date.today():%Y%m%d}.json"
    if plik.exists() or not library.LIBRARY_DIR.is_dir() or not _chmura() or workspace():
        return None
    dane = kv_get_many(list(_DO_KOPII))
    if not (dane.get("training_plans") or {}).get("plans"):
        return None
    try:
        kat.mkdir(exist_ok=True)
        tmp = plik.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(dane, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, plik)
        for stary in sorted(kat.glob("chmura.*.json"))[:-30]:
            stary.unlink()
    except OSError:
        return None
    return plik

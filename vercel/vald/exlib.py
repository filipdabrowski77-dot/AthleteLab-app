"""
Baza ćwiczeń (exercise library) — taksonomia Filipa + linki YouTube.

Model: <ValdLibrary>/exercise_library.json →
  {"exercises": [{"id": str, "name": "Pogo jumps",
                  "cat": "Plyometrics", "sub": "",
                  "cat2": "", "cat3": "", "cat4": "",   # dodatkowe kategorie
                  "url": "https://youtu.be/…"}]}

`cat2`, `cat3` i `cat4` obsługują ćwiczenia należące do kilku kategorii naraz
(Filip 2026-09-02: „Neck hip trust" ma być i w Hip, i w Neck; 2026-09-03:
wszystko z ISO w nazwie dostaje „Isometrics" jako kolejną). Puste = jedna
kategoria. Filtry i badge w Bazie uwzględniają wszystkie trzy.

Kategorie GŁÓWNE wg systemu Filipa; część ma podkategorie (Hip, Shoulder,
Trunk, Ankle, Knee). Nazwy ćwiczeń unikalne (case-insensitive) — nazwa
w planie treningowym jest kluczem do linku YT i sugestii wariacji.
"""
from __future__ import annotations

import json
import os
import re
import uuid

from .library import LIBRARY_DIR

EXLIB_PATH = LIBRARY_DIR / "exercise_library.json"

# Kategoria główna → podkategorie (pusta lista = bez podpodziału)
CATEGORIES: dict[str, list[str]] = {
    # Taksonomia Filipa 2026-09-02: bez nadrzednych „Movement Prep /
    # Main Strength". Przygotowanie, skoki (Jump = jeden maksymalny,
    # Plyometrics = reaktywne i z ladowaniem), rzuty, wzorce ruchu,
    # potem staw/miesien — bez podpodzialow.
    "Movement Prep": [],
    # bez podkategorii — intensywność skoku wpisuje się w planie,
    # nie przy ćwiczeniu (Filip 2026-09-02)
    "Plyometrics": [],
    # pojedynczy skok maksymalny (CMJ, broad, box, step-up jump)
    "Jump": [],
    # medball throws i slamy
    "Throws": [],
    # bieg: przyspieszenia, hamowania, zmiany kierunku, wariacje
    "Run": [],
    # praca z saniami — osobno od biegu
    "Sled variation": [],
    # wszystko, co izometryczne — zwykle jako druga/trzecia kategoria
    "Isometrics": [],
    # wzorce ruchu
    "Horizontal press": [],
    "Horizontal pull": [],
    "Vertical press": [],
    "Vertical pull": [],
    "Squat bilateral": [],
    "Squat unilateral": [],
    "Hinge bilateral": [],
    "Hinge unilateral": [],
    # hip lock — wlasna kategoria, nie podkategoria Hip
    "Hip lock": [],
    # deep tier — jak hip lock: wlasna kategoria, zwykle druga
    # (np. Plyometrics + Deep tier)
    "Deep tier": [],
    # staw / miesien
    "Hip": [],
    "Ankle": [],
    "Shoulder": [],
    "Knee": [],
    "Quad": [],
    "Hamstring": [],
    "Core": [],
    "Spine": [],
    "Neck": [],
    "Wrist": [],
    "Biceps": [],
    "Triceps": [],
    # Cwiczenia wpisane wprost w planie ladujace tu automatycznie —
    # w panelu Bazy przenosisz je do wlasciwej kategorii.
    "Nieprzypisane": [],
}


_STORE_KEY = "exercise_library"
# Nakładka drugiego trenera. Klucz NIE jest w store._WSPOLNE_KEYS, więc
# magazyn prefiksuje go przestrzenią: `ws/maciek/exercise_library_own`.
# Filip 2026-09-20: „mógłby dodać ćwiczenie, które on widzi, a ja nie".
# Instancja gościa czyta wspólną Bazę, ale NIGDY do niej nie pisze:
# dodatki, poprawki i ukrycia lądują wyłącznie w jego nakładce.
_WLASNE_KEY = "exercise_library_own"
# id-y z ostatniego odczytu — potrzebne, żeby przy zapisie odróżnić „skasowałem
# to ćwiczenie" od „ktoś dodał swoje, gdy ja miałem bazę otwartą"
_ostatni_odczyt: dict[str, dict] = {}


def _z_nakladka(wspolne: dict, wlasne: dict) -> dict:
    """Wspólna Baza + prywatne wpisy przestrzeni. Wpis własny o tym samym
    id przesłania wspólny, id z `ukryte` znika z widoku gościa."""
    ukryte = set(wlasne.get("ukryte") or [])
    moje = [e for e in (wlasne.get("exercises") or []) if isinstance(e, dict)]
    po_id = {e.get("id"): e for e in moje if e.get("id")}
    out = [po_id.get(e.get("id"), e) for e in wspolne.get("exercises", [])
           if e.get("id") not in ukryte]
    znane = {e.get("id") for e in out}
    out += [e for e in moje if e.get("id") not in znane]
    return {"exercises": out}


def _load_all() -> dict:
    from . import store
    if store.enabled():
        data = store.kv_get(_STORE_KEY) or {"exercises": []}
        if not (isinstance(data, dict)
                and isinstance(data.get("exercises"), list)):
            raise RuntimeError(
                "Baza ćwiczeń w magazynie ma nieoczekiwaną strukturę.")
        if store.workspace():
            wlasne = store.kv_get(_WLASNE_KEY) or {}
            data = _z_nakladka(data, wlasne if isinstance(wlasne, dict) else {})
        _zapamietaj(data)
        return data
    if not EXLIB_PATH.exists():
        return {"exercises": []}
    try:
        with open(EXLIB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        # plik JEST, ale nieczytelny — głośno, bo cichy pusty stan +
        # kolejny zapis nadpisałby całą bazę ćwiczeń
        raise RuntimeError(
            f"{EXLIB_PATH.name} jest uszkodzony — przywróć kopię z "
            f"{EXLIB_PATH.parent / 'backups'}/") from e
    if not (isinstance(data, dict)
            and isinstance(data.get("exercises"), list)):
        raise RuntimeError(
            f"{EXLIB_PATH.name} ma nieoczekiwaną strukturę — przywróć "
            f"kopię z {EXLIB_PATH.parent / 'backups'}/")
    return data


def _zapamietaj(data: dict) -> None:
    odczyt = {e["id"]: dict(e) for e in data.get("exercises", []) if e.get("id")}
    _ostatni_odczyt.clear()
    _ostatni_odczyt.update(odczyt)


def _scal(swieze: dict, moje: dict) -> dict:
    """Bazę ćwiczeń dzielą wszystkie przestrzenie, a magazyn zapisuje CAŁY
    dokument — bez scalania zapis drugiego trenera skasowałby ćwiczenie
    dodane w międzyczasie (Filip 2026-09-18, wyścig zapisu z 08.2026).
    Wpis, którego nie ruszałem, idzie z magazynu: film podmieniony z czatu wracał do starego,
    gdy w ciągu 15 s (cache) apka zapisała cokolwiek innego w Bazie (2026-12-29)."""
    moje_ex = moje.get("exercises", [])
    moje_id = {e.get("id") for e in moje_ex}
    skasowane = set(_ostatni_odczyt) - moje_id
    w_magazynie = {e.get("id"): e for e in swieze.get("exercises", [])}
    moje_ex = [w_magazynie.get(e["id"]) if e.get("id") and e == _ostatni_odczyt.get(e["id"]) else e
               for e in moje_ex]
    moje_ex = [e for e in moje_ex if e is not None]      # None = ktoś obok usunął wpis
    obce = [e for e in swieze.get("exercises", [])
            if e.get("id") not in moje_id and e.get("id") not in skasowane]
    out = dict(moje)
    out["exercises"] = moje_ex + obce
    return out


def _save_all(data: dict) -> None:
    from . import store
    if store.enabled():
        if store.workspace():
            store.invalidate(_STORE_KEY)
            swieze = store.kv_get(_STORE_KEY) or {"exercises": []}
            store.invalidate(_WLASNE_KEY)
            store.kv_put(_WLASNE_KEY, _tylko_moje(swieze, data))
            _zapamietaj(data)
            return
        _zapamietaj(store.kv_scal(_STORE_KEY, lambda swieze: _scal(swieze or {"exercises": []}, data)))
        return
    from .library import daily_backup
    daily_backup(EXLIB_PATH)
    EXLIB_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = EXLIB_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, EXLIB_PATH)


def _tylko_moje(wspolne: dict, widok: dict) -> dict:
    """Różnica: co z widoku gościa jest jego własne (nowe albo poprawione)
    i które wpisy wspólne schował. Wspólnej Bazy to nie dotyka."""
    baza = {e.get("id"): e for e in wspolne.get("exercises", []) if e.get("id")}
    moje = [e for e in widok.get("exercises", []) if isinstance(e, dict)]
    widoczne = {e.get("id") for e in moje}
    return {"exercises": [e for e in moje
                          if e.get("id") not in baza or e != baza[e["id"]]],
            "ukryte": [i for i in baza if i not in widoczne]}


def dodatki_trenerow() -> list[dict]:
    """Ćwiczenia dodane przez innych trenerów w ich przestrzeniach (nakładki
    `ws/<nazwa>/exercise_library_own`), z polem `dodal` = nazwa konta.
    Tylko dla admina w jego własnej przestrzeni (Filip 2026-09-28: „chcę
    widzieć, co dodał Coach Maciek, z filtrem"). Tylko odczyt — do wspólnej
    Bazy trafia dopiero, gdy admin je przejmie (add_exercise)."""
    from . import konta, store
    if not store.enabled() or store.workspace() or not konta.jest_admin():
        return []
    wspolne = {e.get("id") for e in (store.kv_get(_STORE_KEY) or {}).get("exercises", [])}
    out: list[dict] = []
    for k in konta.wszystkie():
        ws = store._czysta_ws(k.get("workspace") or "")
        if not ws:
            continue
        try:
            wl = store.kv_get(f"ws/{ws}/{_WLASNE_KEY}") or {}
        except (RuntimeError, OSError):
            continue
        for e in (wl.get("exercises") or []):
            if isinstance(e, dict) and e.get("name") and e.get("id") not in wspolne:
                out.append(dict(e, dodal=k.get("name") or k["id"]))
    return sorted(out, key=lambda e: (e["dodal"], e["name"].lower()))


def exercises(cat: str | None = None) -> list[dict]:
    exs = _load_all()["exercises"]
    if cat:
        exs = [e for e in exs
               if cat in (e.get("cat"), e.get("cat2") or "",
                          e.get("cat3") or "", e.get("cat4") or "")]
    return sorted(exs, key=lambda e: (e.get("sub", ""),
                                      e.get("name", "").lower()))


def all_names() -> list[str]:
    """Unikalne nazwy do sugestii w planach (sort alfabetyczny)."""
    seen: dict[str, str] = {}
    for e in _load_all()["exercises"]:
        n = (e.get("name") or "").strip()
        if n and n.lower() not in seen:
            seen[n.lower()] = n
    return sorted(seen.values(), key=str.lower)


def url_map() -> dict[str, str]:
    """name.lower() → url (tylko wpisy z linkiem)."""
    out: dict[str, str] = {}
    for e in _load_all()["exercises"]:
        n = (e.get("name") or "").strip().lower()
        u = (e.get("url") or "").strip()
        if n and u:
            out[n] = u
    return out


def kat_map() -> dict[str, str]:
    """name.lower() → kategoria główna."""
    return {(e.get("name") or "").strip().lower(): e.get("cat") or "" for e in _load_all()["exercises"]}


_INTENSYWNOSC = re.compile(r"\s*\((?:easy|medium|high)\)\s*$", re.I)


def film(mapa: dict[str, str], nazwa: str) -> str:
    """Film dla nazwy z planu (mapa = url_map()).

    Intensywność skoku w nawiasie — (easy), (medium), (high) — to dalej to samo
    ćwiczenie i nie dostaje osobnego wpisu w Bazie (Filip 2026-11-13), więc
    „Pogo jumps in place (medium)” bierze film „Pogo jumps in place”.
    Dokładna nazwa zawsze ma pierwszeństwo."""
    n = (nazwa or "").strip().lower()
    if mapa.get(n):
        return mapa[n]
    bez = _INTENSYWNOSC.sub("", n)
    for k in (bez, bez + " (easy)", bez + " (medium)", bez + " (high)"):
        if k != n and mapa.get(k):
            return mapa[k]
    return ""


def filmy_czesci(mapa: dict[str, str], nazwa: str) -> list[tuple[str, str]]:
    """[(część, film)] kompleksu „Power clean complex (hang clean high pull + hang power clean)”: jedno ćwiczenie
    i film do każdej części (Filip 2026-12-28: „i dajesz 2 linki, w jednym ćwiczeniu”). Pusto, gdy to nie kompleks
    albo którejś części nie ma w Bazie."""
    m = re.search(r"\(([^()]*\s\+\s[^()]*)\)", nazwa or "")
    czesci = [(c.strip(), film(mapa, c)) for c in m.group(1).split(" + ")] if m else []
    return czesci if czesci and all(u for _, u in czesci) else []


def add_exercise(name: str, cat: str, sub: str = "", url: str = "") -> bool:
    """Dodaj wpis (False gdy nazwa już istnieje — case-insensitive)."""
    name = (name or "").strip()
    if not name:
        return False
    data = _load_all()
    if any((e.get("name") or "").strip().lower() == name.lower()
           for e in data["exercises"]):
        return False
    data["exercises"].append({
        "id": uuid.uuid4().hex[:10], "name": name,
        "cat": cat, "sub": (sub or "").strip(), "url": (url or "").strip(),
    })
    _save_all(data)
    return True


def sync_from_plan(entries: list[tuple[str, str]], poprawki: dict | None = None) -> None:
    """(nazwa, link) z zapisywanego treningu → baza: nieznana nazwa jest
    dodawana TYLKO gdy ma niepusty link (decyzja Filipa 2026-07-21 —
    wpis roboczy bez linku nie zaśmieca Bazy); znana nazwa z NIEPUSTYM
    linkiem dostaje aktualizację linku. Puste linki niczego nie kasują.
    `poprawki` {była: jest} — literówka poprawiona w tej samej edycji, w której wpis
    powstał: zmieniam jego nazwę, zamiast zakładać drugi (2026-12-24)."""
    data = _load_all()
    by_name = {(e.get("name") or "").strip().lower(): e
               for e in data["exercises"]}
    changed = False
    for byla, jest in (poprawki or {}).items():
        jest = (jest or "").strip()
        e = by_name.get((byla or "").strip().lower())
        if e is not None and jest and jest.lower() not in by_name:
            del by_name[(byla or "").strip().lower()]
            e["name"] = jest
            by_name[jest.lower()] = e
            changed = True
    for name, url in entries:
        name = (name or "").strip()
        url = (url or "").strip()
        if not name:
            continue
        e = by_name.get(name.lower())
        if e is None:
            if not url:
                continue
            # link odziedziczony po wersji podstawowej („… (medium)”) wraca
            # z edytora przy każdym zapisie — to nie jest nowe ćwiczenie
            if film({n: x.get("url") or "" for n, x in by_name.items()},
                    name) == url:
                continue
            e = {"id": uuid.uuid4().hex[:10], "name": name,
                 "cat": "Nieprzypisane", "sub": "", "url": url}
            data["exercises"].append(e)
            by_name[name.lower()] = e
            changed = True
        elif url and e.get("url") != url:
            e["url"] = url
            changed = True
    if changed:
        _save_all(data)


def upsert_exercise(ex: dict) -> bool:
    """Zapisz po id (nowe id = dodaj). False, gdy nazwa koliduje z INNYM
    wpisem (case-insensitive) albo jest pusta."""
    name = (ex.get("name") or "").strip()
    if not name:
        return False
    data = _load_all()
    for e in data["exercises"]:
        if (e.get("id") != ex.get("id")
                and (e.get("name") or "").strip().lower() == name.lower()):
            return False
    # brak klucza "cat2" w wejściu = stary formularz; zachowaj to, co jest
    # w bazie, żeby edycja z innego ekranu cicho nie kasowała 2. kategorii
    stary = next((e for e in data["exercises"]
                  if e.get("id") == ex.get("id")), {})
    cat2 = ((ex.get("cat2") if "cat2" in ex else stary.get("cat2")) or "").strip()
    cat3 = ((ex.get("cat3") if "cat3" in ex else stary.get("cat3")) or "").strip()
    cat4 = ((ex.get("cat4") if "cat4" in ex else stary.get("cat4")) or "").strip()
    rec = {"id": ex.get("id") or uuid.uuid4().hex[:10], "name": name,
           "cat": ex.get("cat") or "Nieprzypisane",
           "sub": (ex.get("sub") or "").strip(),
           "cat2": cat2 if cat2 != (ex.get("cat") or "") else "",
           "cat3": cat3 if cat3 not in ((ex.get("cat") or ""), cat2) else "",
           "cat4": cat4 if cat4 not in ((ex.get("cat") or ""), cat2, cat3) else "",
           "url": (ex.get("url") or "").strip()}
    data["exercises"] = [e for e in data["exercises"]
                         if e.get("id") != rec["id"]] + [rec]
    _save_all(data)
    return True


def delete_exercise(ex_id: str) -> None:
    data = _load_all()
    data["exercises"] = [e for e in data["exercises"]
                         if e.get("id") != ex_id]
    _save_all(data)

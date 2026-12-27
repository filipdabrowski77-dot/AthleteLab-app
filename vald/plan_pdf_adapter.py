"""
Most: plan z aplikacji → zielony szablon PDF Filipa (vald/plan_pdf_green.py,
ten sam, którym robił wcześniejsze plany — reportlab, A4 poziomo,
jeden trening = jedna strona, klikalne FILM, auto-skalowanie).

Mapowanie sekcji na bloki szablonu:
  Prep          → blok „MOVEMENT PREP" w układzie prostym
                  (Ćwiczenie | Serie × powtórzenia | FILM)
  Prep 2        → blok „MOVEMENT PREP 2" z kolumnami WEEK 1..N
  Plyo & Power  → blok „PLYO & POWER" z kolumnami WEEK 1..N
  Main          → blok „MAIN STRENGTH" z kolumnami WEEK 1..N
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from .exlib import film
from .training import (ensure_sessions, nazwa_dnia, normalize_slots,
                       plan_end, week_params)

# Arial nie ma glifu ⚠ (wychodzi kwadracik) — podmiana przy renderze
_GLIF = {"⚠": "(!)", "🎬": "", "✅": "", "→": "-", "≥": ">=", "≤": "<="}


# skróty, które zostają WIELKIMI literami na początku nazwy
_SKROTY = {"sl": "SL", "cmj": "CMJ", "rdl": "RDL", "iso": "ISO",
           "db": "DB", "bb": "BB", "kb": "KB", "mb": "MB", "ohp": "OHP",
           "ff": "FF", "gh": "GH", "th": "TH", "ywt": "YWT",
           "rfess": "RFESS"}


def _kap(nazwa: str) -> str:
    """Nazwa ćwiczenia z wielkiej litery (Filip 2026-08-23);
    skrót na początku zostaje w całości wielkimi (sl → SL)."""
    n = (nazwa or "").strip()
    if not n:
        return n
    pierwsze = n.split()[0]
    if pierwsze.lower() in _SKROTY:
        return _SKROTY[pierwsze.lower()] + n[len(pierwsze):]
    return n[0].upper() + n[1:]


def _txt(s: str) -> str:
    out = s or ""
    for bad, good in _GLIF.items():
        out = out.replace(bad, good)
    # reportlab parsuje markup: gołe "&" w "Clamshell up&down" udaje encję
    out = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+);)", "&amp;", out)
    # „<b>” albo „<x i >” w nazwie wywracało PDF lub znikało bez śladu
    out = out.replace("<", "&lt;").replace(">", "&gt;")
    return " ".join(out.split())

# Nagłówek planu: jak łączyć superserie + skala RPE i intensywność skoków
# (przeniesione 1:1 z Exceli Filipa)
_WSTEP = ""

# Skala RPE jako tabelka z gradientem (czerwień przy 10 -> jasne przy 1-4),
# obok niej krótkie wskazówki. Bez długich myślników i AI-owego stylu.
# Skala tylko 10-6 (Filip 2026-12-24: „tabelkę RPE skróćmy do 6-10"); połówek
# w planach nie używa, niższe wartości to pojedyncze serie. Kolory wg jego wzoru.
_RPE = [("10", "Zero powtórzeń w rezerwie", "#D9655D"),
        ("9", "Jedno powtórzenie w rezerwie", "#E0A85C"),
        ("8", "Dwa powtórzenia w rezerwie", "#DD8CB6"),
        ("7", "Trzy powtórzenia w rezerwie", "#7FA9DD"),
        ("6", "Cztery powtórzenia w rezerwie", "#80C9C1")]
_HDR = "#44603F"

# Notatki skrócone, sens bez zmian (Filip 2026-12-24)
_SUPERSERIE = ("<b>Superserie.</b> Ćwiczenia z tą samą cyfrą (1a/1b) łączysz: "
               "1a → ok. 30 sek przerwy → 1b → 2-3 min przerwy.<br/>"
               "W blokach 3 i 4 przerwa może być krótsza, według odczuć.")

_CIEZAR = ("<b>Ciężar.</b> RPE mówi, ile powtórzeń zostaje Ci w zapasie. "
           "Dobierz ciężar tak, żeby trafić w RPE przy serii.")

# Intensywność skoków — ten sam blok w każdym planie
_INT_TYTUL = "INTENSYWNOŚĆ SKOKÓW</b> (słowo w nawiasie przy nazwie skoku)<b>"
_INT = [("easy", "60% intencji, niskie skoki, szybki kontakt z ziemią",
         "#8DCA80"),
        ("medium", "80% intencji", "#E0C263"),
        ("high / max", "100% intencji, szybko od ziemi, maksymalna wysokość",
         "#D9655D")]


def _int_tabela():
    b = lambda t: f'<b><font color="#1A1A1A">{t}</font></b>'
    d = lambda t: f'<font color="#1A1A1A">{t}</font>'
    return {"wiersze": [[b(k), d(v)] for k, v, _ in _INT],
            "bg": [[hx, hx] for _, _, hx in _INT],
            "kolw": [0.16, 0.84]}


def _rpe_tabela():
    b = lambda t: f'<b><font color="#1A1A1A">{t}</font></b>'
    d = lambda t: f'<font color="#1A1A1A">{t}</font>'
    w = lambda t: f'<b><font color="#FFFFFF">{t}</font></b>'
    wiersze = [[w("RPE"), w("Znaczenie")]]
    bg = [[_HDR, _HDR]]
    for rpe, zn, hx in _RPE:
        wiersze.append([b(rpe), d(zn)])
        bg.append([hx, hx])
    return {"wiersze": wiersze, "bg": bg, "kolw": [0.12, 0.88]}


def _prep_tabela(rows):
    """Movement prep jako tabelka w nagłówku (Filip 2026-08-24): nazwa
    ćwiczenia + dawka, bez kolumny FILM."""
    b = lambda t: f'<b><font color="#1A1A1A">{t}</font></b>'
    d = lambda t: f'<font color="#1A1A1A">{t}</font>'
    w = lambda t: f'<b><font color="#FFFFFF">{t}</font></b>'
    wiersze = [[w("ĆWICZENIE"), w("DAWKA")]]
    bg = [[_HDR, _HDR]]
    for i, (nazwa, dawka) in enumerate(rows):
        wiersze.append([b(nazwa), d(dawka)])
        tlo = "#EFF4E4" if i % 2 == 0 else "#F7F9F3"
        bg.append([tlo, tlo])
    return {"wiersze": wiersze, "bg": bg, "kolw": [0.56, 0.44]}


def _legenda(prep_rows=None, cond_rows=None):
    """Nagłówek planu: skala RPE po lewej. Po prawej domyślnie trzy
    wskazówki (superserie, ciężar, intensywność skoków), a gdy plan trzyma
    prep w nagłówku — tabelka MOVEMENT PREP, obok niej CONDITIONING."""
    if prep_rows or cond_rows:
        rzad = []
        if prep_rows:
            rzad.append({"tytul": "MOVEMENT PREP",
                         "tabela": _prep_tabela(prep_rows), "udzial": 0.62})
        if cond_rows:
            rzad.append({"tytul": "CONDITIONING",
                         "tabela": _prep_tabela(cond_rows), "udzial": 0.38})
        return [{"tytul": "SKALA RPE", "tabela": _rpe_tabela(), "szer": 0.40,
                 "obok": [rzad if len(rzad) > 1 else rzad[0]]}]
    return [{"tytul": "SKALA RPE", "tabela": _rpe_tabela(), "szer": 0.40,
             "obok": [_SUPERSERIE, _CIEZAR,
                      {"tytul": _INT_TYTUL,
                       "tabela": _int_tabela()}]}]

# Prep 2 (rozpiski klubowe) — własny blok z tygodniami, bo edytor rozpisuje
# go per tydzień; wykluczony z Main, więc bez tej linii znikał z PDF-u
_SEC_BLOKI = (("Prep", "MOVEMENT PREP", True),
              ("Prep 2", "MOVEMENT PREP 2", False),
              ("Plyo & Power", "PLYO & POWER", False),
              ("Main", "MAIN STRENGTH", False))


def _dawka(it: dict, wk: int) -> str:
    """„3×6 @ rpe 8" — dokładnie to, co widać w siatce Tygodnie."""
    p = week_params(it, wk)
    s, r = p.get("sets_n", ""), p.get("reps", "")
    out = f"{s}×{r}" if s and r else (r or s)
    if out and p.get("intent"):
        out += f" @ {p['intent']}"
    # dawki tekstowe (top set, druga część „+ 2 x 5”) też z „×” jak reszta
    # (audyt 2026-09-28: „top set 1 x 3 @ rpe 9 + 2 x” łamało się w komórce)
    return re.sub(r"(\d)\s*x\s*(?=[\d(])", r"\1×", out)


def _sec_items(items: list, section: str) -> list:
    if section == "Main":
        return [it for it in items
                if it.get("section") not in ("Prep", "Prep 2", "Plyo & Power",
                                             "Conditioning")]
    return [it for it in items if it.get("section") == section]


def _uwagi(it: dict) -> str:
    """Uwagi ćwiczenia, a na końcu przerwa: osobnej kolumny REST nie ma, bo zwykle stała pusta (Filip 2026-12-27)."""
    rest = str(week_params(it, 1).get("rest") or "").strip()
    if re.fullmatch(r"[\d\s\-–]+", rest):          # sama liczba to sekundy
        rest += " sec"
    return _txt(" ".join(x for x in ((it.get("note") or "").strip(), rest and f"Przerwa {rest}.") if x))


def build_plan_pdf_green(plan: dict, url_map: dict | None = None) -> bytes:
    """PDF planu w zielonym szablonie. Zwraca bajty (jak build_plan_pdf)."""
    from . import plan_pdf_green as G

    url_map = url_map or {}
    weeks_n = max(int(plan.get("weeks", 4)), 1)
    sessions = ensure_sessions(plan) or []

    # plan może trzymać movement prep w nagłówku (tabelka obok skali RPE)
    # zamiast jako blok w tabeli — decyzja per plan, flaga w danych
    prep_w_nag = bool(plan.get("prep_w_naglowku"))

    dni, linki = [], {}
    # pusty trening (formularz zakłada A i B) dawał w PDF stronę z samym
    # tytułem (audyt 2026-09-28); gdy puste są wszystkie — stara plansza
    pomin_puste = any(s.get("items") for s in sessions)
    for i, sess in enumerate(sessions):
        if pomin_puste and not sess.get("items"):
            continue
        # normalizacja przy renderze: samotne „3a" → „3" także w planach
        # zapisanych przed wprowadzeniem reguły (kopia, nie ruszamy danych)
        items = normalize_slots([dict(it) for it in (sess.get("items") or [])])
        def _naglowkowe(sec):
            out = []
            for it in _sec_items(items, sec):
                dawka = _txt(_dawka(it, 1))
                uw = _txt(it.get("note") or "")
                out.append((_kap(_txt(it.get("exercise") or "")),
                            f"{dawka}, {uw}" if dawka and uw
                            else (dawka or uw)))
            return out

        # conditioning zawsze ląduje w nagłówku (mała tabelka obok prepu)
        cond_rows = _naglowkowe("Conditioning")
        prep_rows = _naglowkowe("Prep") if prep_w_nag else []
        bloki = []
        for section, tytul, prosty in _SEC_BLOKI:
            if prep_w_nag and section == "Prep":
                continue
            secit = _sec_items(items, section)
            if not secit:
                continue
            wiersze = []
            for it in secit:
                nazwa = (it.get("exercise") or "").strip()
                url = film(url_map, nazwa)
                if url:
                    # klucz MUSI być po _kap/_txt — szablon szuka linku po
                    # nazwie, którą drukuje. Bez tego „Bound & Land" (po _txt
                    # „Bound &amp; Land") gubiło FILM w PDF.
                    linki[_kap(_txt(nazwa))] = url
                _slot = (it.get("slot") or "").strip()
                w = {"nr": "" if section == "Plyo & Power" else _slot,
                     "grupa": _slot,
                     "cw": _kap(_txt(nazwa)),
                     "uw": _txt(it.get("note") or "") if prosty else _uwagi(it),
                     "tempo": _txt(it.get("tempo") or "")}
                if prosty:
                    # blok prosty: cała dawka ląduje w kolumnie „serie ×
                    # powtórzenia" (prep nie ma progresji tygodniowej),
                    # uwagi we własnej kolumnie (Filip 2026-11-13)
                    w["dawka"] = _txt(_dawka(it, 1))
                    w["tyg"] = []
                else:
                    w["tyg"] = [_txt(_dawka(it, k))
                                for k in range(1, weeks_n + 1)]
                wiersze.append(w)
            blok = {"t": tytul, "w": wiersze}
            if prosty:
                blok["prosty"] = True
            bloki.append(blok)
        # nagłówek = sama nazwa treningu, bez myślników i dopisków
        # (Filip 2026-08-23); dzień bez własnej nazwy tak jak w apce: „Day A"
        tytul_dnia = _txt(nazwa_dnia(sess, i))
        # legenda (RPE + wskazówki) TYLKO nad pierwszym treningiem —
        # nie powtarzamy jej na stronie B, C…
        dzien = {"nr": tytul_dnia, "bloki": bloki}
        if not dni and not plan.get("bez_legendy"):
            dzien["wstep"] = _WSTEP
            # tabelka intensywności tylko tam, gdzie Filip jej używa
            dzien["legenda"] = _legenda(prep_rows, cond_rows)
        dni.append(dzien)

    if not dni:
        dni = [{"nr": "Day A", "bloki": [
            {"t": "PLAN", "prosty": True,
             "w": [{"nr": "", "cw": "Plan nie ma jeszcze treningów",
                    "uw": "", "tyg": []}]}]}]

    start_txt = plan.get("start_date") or ""
    # prawy górny róg: sama nazwa planu (Filip: bez daty, bez dublowania
    # nazwiska — nazwa planu i tak je zawiera)
    naglowek = _txt(plan.get("name", "")) or _txt(plan.get("athlete", ""))

    with tempfile.TemporaryDirectory() as tmp:
        out = str(Path(tmp) / "plan.pdf")
        G.buduj(dni, linki, out, zawodnik=naglowek,
                okres="", start=None, n_tygodni=weeks_n,
                od_tygodnia=plan.get("pdf_od_tygodnia", 1))
        return Path(out).read_bytes()

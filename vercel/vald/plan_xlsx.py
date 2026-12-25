"""Eksport planu treningowego do xlsx — arkusz na trening, kolumny
Nr | Ćwiczenie | Week 1..N | Tempo (tylko Main) | Uwagi | Film.

Zasady Filipa: bez wypełnień kolorem i bez conditional formatting,
bold tylko w nagłówkach. Dawki tygodni pokazujemy EFEKTYWNE (pusty
tydzień dziedziczy z poprzedniego — jak w edytorze i w PDF).
"""
from __future__ import annotations

import html
import io
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from .exlib import film
from .plan_pdf_adapter import _kap, _txt
from .training import ensure_sessions, nazwa_dnia, week_params

_SEKCJE = (("Prep", "MOVEMENT PREP"),
           ("Plyo & Power", "PLYO & POWER"),
           ("Main", "MAIN STRENGTH"))


def _tekst(s: str) -> str:
    """`_txt` szykuje tekst pod PDF, gdzie „&” musi być encją — w komórce
    Excela „Bound &amp; Land” widać dosłownie."""
    return html.unescape(_txt(s))


def _dawka(it: dict, wk: int) -> str:
    p = week_params(it, wk)
    s_n, r = str(p.get("sets_n") or ""), str(p.get("reps") or "")
    out = f"{s_n} x {r}" if s_n and r else (r or s_n)
    if out and p.get("intent"):
        out += f" @ {p['intent']}"
    return out


def build_plan_xlsx(plan: dict, url_map: dict | None = None) -> bytes:
    yt = url_map or {}
    weeks_n = max(int(plan.get("weeks", 1) or 1), 1)
    wb = Workbook()
    wb.remove(wb.active)
    naglowek = Font(bold=True)
    srodek = Alignment(horizontal="center")

    sessions = ensure_sessions(plan) or []
    for idx, sess in enumerate(sessions):
        dzien = _tekst(nazwa_dnia(sess, idx))
        # Excel: do 31 znaków i bez []:*?/\\ w nazwie arkusza
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "-", dzien)[:31])
        ws.append([_tekst(plan.get("name", "")), "",
                   _tekst(plan.get("athlete", ""))])
        ws["A2"] = dzien
        ws["A1"].font = ws["A2"].font = naglowek
        wiersz = 3

        items = sess.get("items") or []
        tempo = int(any((it.get("tempo") or "").strip() for it in items
                        if it.get("section") not in ("Prep", "Plyo & Power")))
        for sec_key, sec_tytul in _SEKCJE:
            if sec_key == "Main":
                sec_items = [it for it in items
                             if it.get("section") not in
                             ("Prep", "Plyo & Power")]
            else:
                sec_items = [it for it in items
                             if it.get("section") == sec_key]
            sec_items = [it for it in sec_items
                         if (it.get("exercise") or "").strip()]
            if not sec_items:
                continue
            ws.cell(row=wiersz, column=1, value=sec_tytul).font = naglowek
            wiersz += 1
            kol = ["Nr", "Ćwiczenie"] \
                + [f"Week {k}" for k in range(1, weeks_n + 1)] \
                + ["Tempo" if sec_key == "Main" else ""] * tempo + ["Uwagi", "Film"]
            for c, v in enumerate(kol, start=1):
                kom = ws.cell(row=wiersz, column=c, value=v)
                kom.font = naglowek
                if 3 <= c <= 2 + weeks_n:
                    kom.alignment = srodek
            wiersz += 1
            for it in sec_items:
                nazwa = _kap(_tekst(it.get("exercise") or ""))
                ws.cell(row=wiersz, column=1,
                        value=it.get("slot", "") or "")
                ws.cell(row=wiersz, column=2, value=nazwa)
                for k in range(1, weeks_n + 1):
                    kom = ws.cell(row=wiersz, column=2 + k,
                                  value=_dawka(it, k) or "—")
                    kom.alignment = srodek
                if tempo and sec_key == "Main":
                    ws.cell(row=wiersz, column=3 + weeks_n,
                            value=_tekst(it.get("tempo") or ""))
                ws.cell(row=wiersz, column=3 + weeks_n + tempo,
                        value=_tekst(it.get("note") or ""))
                url = film(yt, it.get("exercise"))
                if url:
                    kom = ws.cell(row=wiersz, column=4 + weeks_n + tempo,
                                  value="FILM")
                    kom.hyperlink = url
                    kom.font = Font(color="0563C1", underline="single")
                wiersz += 1
            wiersz += 1

        ws.column_dimensions["A"].width = 6
        ws.column_dimensions["B"].width = 34
        for k in range(1, weeks_n + 1):
            ws.column_dimensions[get_column_letter(2 + k)].width = 20
        if tempo:
            ws.column_dimensions[get_column_letter(3 + weeks_n)].width = 24
        ws.column_dimensions[get_column_letter(3 + weeks_n + tempo)].width = 36
        ws.column_dimensions[get_column_letter(4 + weeks_n + tempo)].width = 8

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

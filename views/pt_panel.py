"""
Performance testing — profil testów jednej osoby jako Streamlit custom component.

Cały widok (Przegląd, dni, testy, skoki z krzywą siły lewa–prawa, asymetria)
rysuje `pt_panel/index.html` z jednego słownika — kontraktu z `vald/pt_dane.py`.
Klikanie dzieje się w przeglądarce, bez rundy do serwera; do Pythona wraca tylko
decyzja o próbie („nie licz” / „licz”).

Struktura katalogów (index.html musi leżeć w podfolderze):

    views/
      pt_panel.py
      pt_panel/
        index.html
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

import streamlit.components.v1 as components

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pt_panel")
_component = components.declare_component("pt_panel", path=_DIR)


def pt_panel(
    dane: Dict[str, Any],
    *,
    sygnatura: str,
    start: Optional[str] = None,
    nonce: str = "",
    tryb: str = "jasny",
    key: str = "pt_panel",
    height: int = 900,
) -> Optional[Dict[str, Any]]:
    """
    dane:      kontrakt v1 z `vald.pt_dane.zbuduj`
    sygnatura: skrót danych — panel rysuje od nowa tylko, gdy się zmieni
               (Streamlit odsyła te same argumenty po każdej zmianie wysokości)
    start:     trasa do otwarcia, np. "#/test/CMJ/wyniki"; użyta raz na `nonce`
    tryb:      „jasny” albo „ciemny” (vald.wyglad)

    Zwraca None albo {"akcja": "proba", "id", "liczona", "seq"} — ostatnią
    akcję, przy każdym przebiegu tę samą; wykonać raz na `seq`.
    """
    return _component(dane=dane, sygnatura=sygnatura, start=start, nonce=nonce, tryb=tryb,
                      default=None, height=height, key=key)

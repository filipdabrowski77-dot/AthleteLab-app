"""
Wygląd całej strony: jasny albo ciemny (Filip 2026-12-23) i rama Performance testing.

Ciemny tryb podmienia zmienne `--aph-*` z arkusza w app.py; panel testów i powłoka
dostają go osobno, jako argument `tryb`, bo są w ramkach. Wybór siedzi w pliku
<LIBRARY_DIR>/wyglad.json — jeden dla wszystkich otwartych kart.
"""
from __future__ import annotations

import json
import os

from .library import LIBRARY_DIR


def _plik():
    return LIBRARY_DIR / "wyglad.json"


def tryb() -> str:
    """„ciemny” albo „jasny” (także gdy pliku nie ma albo jest uszkodzony)."""
    try:
        wybor = json.loads(_plik().read_text(encoding="utf-8")).get("tryb")
    except (OSError, ValueError, AttributeError):
        wybor = None
    return "ciemny" if wybor == "ciemny" else "jasny"


def przelacz() -> str:
    nowy = "jasny" if tryb() == "ciemny" else "ciemny"
    p = _plik()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"tryb": nowy}), encoding="utf-8")
    os.replace(tmp, p)
    return nowy


# ── Performance testing: menu boczne takie samo jak w powłoce, nagłówek i lista osób ──
# te same ikony co IKONY w views/app_shell/index.html
_IKONY = {
    "home": "M3 9.4 10 3.8l7 5.6V16a1 1 0 0 1-1 1h-3.4v-4.6H7.4V17H4a1 1 0 0 1-1-1Z",
    "training": "M6 3.2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-10a2 2 0 0 1 2-2ZM7.4 7.6h5.2M7.4 10.6h5.2M7.4 13.6h3",
    "exlib": "M6.2 6v8M13.8 6v8M3.6 8v4M16.4 8v4M6.2 10h7.6",
    "tests": "M2.6 10.6h3.1l2-5.6 3.7 10 2.2-6 .9 1.6h2.9",
    "athletes": "M4.8 7a2.8 2.8 0 1 0 5.6 0 2.8 2.8 0 1 0-5.6 0M2.6 16.4c.4-2.7 2.4-4.2 5-4.2s4.6 1.5 5 4.2"
                "M13.2 4.6a2.6 2.6 0 0 1 0 4.9M14.9 12.5c1.4.5 2.3 1.8 2.6 3.9",
    "jasny": "M6.4 10a3.6 3.6 0 1 0 7.2 0 3.6 3.6 0 1 0-7.2 0M10 1.8v1.7M10 16.5v1.7M1.8 10h1.7M16.5 10h1.7"
             "M4.2 4.2l1.2 1.2M14.6 14.6l1.2 1.2M15.8 4.2l-1.2 1.2M5.4 14.6l-1.2 1.2",
    "ciemny": "M16.6 12.1A7.2 7.2 0 0 1 7.9 3.4a7.2 7.2 0 1 0 8.7 8.7Z",
}


def _ikona(nazwa: str) -> str:
    return ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 20 20' fill='none' "
            "stroke='%23000' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'%3E"
            f"%3Cpath d='{_IKONY[nazwa]}'/%3E%3C/svg%3E\")")


# okna spoza .stApp (dymki, menu „…”): napis dymka był w kolorze jego tła, „✓ Tak” w kolorze przycisku
_WSPOLNE = """
html [data-baseweb="tooltip"] *{background:transparent!important}
html body [data-testid="stPopoverBody"] button[kind="primary"] *{color:#fff!important}
"""

_RAMA = """
html [data-baseweb="tag"]{background-color:var(--aph-ini)!important}
html [data-baseweb="tag"] *{color:var(--aph-ink)!important}
@media (min-width:769px){
  .stApp [data-testid="stSidebar"][aria-expanded="true"]{width:224px!important;min-width:224px!important;max-width:224px!important}
}
.stApp [data-testid="stSidebar"]{border-right:0!important;box-shadow:1px 0 0 var(--aph-hair),4px 0 16px rgba(28,27,24,.05)}
.stApp [data-testid="stSidebarContent"]{padding:0 14px!important}
.stApp [data-testid="stSidebarHeader"]{position:absolute;top:41px;right:14px;height:24px;margin:0;padding:0;z-index:2}
.stApp [data-testid="stSidebarCollapseButton"]{visibility:visible!important;display:block!important}
.stApp [data-testid="stSidebarHeader"] button{width:24px!important;height:24px!important;min-height:0!important;padding:0!important;
  border:1px solid var(--aph-line-h)!important;border-radius:6px!important;background:var(--aph-card)!important}
.stApp [data-testid="stSidebarHeader"] button *{display:none}
.stApp [data-testid="stSidebarHeader"] button::before{content:"‹";font:400 14px/1 var(--aph-text);color:var(--aph-dim)}
.stApp [data-testid="stSidebarHeader"] button:hover{background:var(--aph-tint)!important}
.stApp [data-testid="stSidebarUserContent"]{padding:26px 0 24px!important}
/* zwinięte menu: ten sam „›” co w reszcie apki (app.py chowa pasek, w którym Streamlit go trzyma) */
@media (min-width:769px){
  html body .stApp:has([data-testid="stExpandSidebarButton"]) header[data-testid="stHeader"],
  html body .stApp:has([data-testid="stExpandSidebarButton"]) header [data-testid="stToolbar"]{display:block!important;visibility:visible!important;background:transparent!important}
  html body .stApp header :is([data-testid="stToolbarActions"],[data-testid="stAppDeployButton"],[data-testid="stMainMenu"]){display:none!important}
  html body .stApp [data-testid="stExpandSidebarButton"]{position:fixed!important;left:14px;top:14px;z-index:99999;width:28px!important;height:28px!important;min-height:0!important;padding:0!important;
    display:grid!important;place-items:center;visibility:visible!important;border:1px solid var(--aph-line-h)!important;border-radius:6px!important;background:var(--aph-card)!important}
  html body .stApp [data-testid="stExpandSidebarButton"] *{display:none}
  html body .stApp [data-testid="stExpandSidebarButton"]::before{content:"›";font:400 15px/1 var(--aph-text);color:var(--aph-dim)}
  html body .stApp [data-testid="stExpandSidebarButton"]:hover{background:var(--aph-tint)!important}
  html body .stApp:has([data-testid="stExpandSidebarButton"]) [data-testid="stMainBlockContainer"]{padding-left:56px!important}
}
.stApp [data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]{gap:1px!important}
.stApp [data-testid="stSidebarUserContent"] [data-testid="stMarkdownContainer"]{margin-bottom:0!important}
.stApp .st-key-marka{padding:0 30px 14px 0;border-bottom:1px solid var(--aph-hair)}
.stApp .st-key-marka button{position:relative;justify-content:flex-start!important;gap:10px!important;width:100%!important;min-height:46px!important;
  padding:4px 6px 4px 4px!important;border:0!important;border-radius:11px!important;background:transparent!important;box-shadow:none!important}
.stApp .st-key-marka button:hover{background:var(--aph-hov)!important}
.stApp .st-key-marka button::before{content:"APH";box-sizing:border-box;flex:none;width:38px;height:38px;padding-bottom:5.5px;border-radius:10px;
  display:grid;place-items:center;background:linear-gradient(#f2c230,#f2c230) 50% 26px/17px 2.5px no-repeat #131312;color:#fff;
  font:800 12.5px/1 var(--aph-text);letter-spacing:.03em}
.stApp .st-key-marka button p,.stApp .st-key-marka button strong{margin:0!important;font-family:var(--aph-text)!important;font-size:13px!important;
  font-weight:800!important;letter-spacing:-.01em;line-height:1.2!important;text-align:left;color:var(--aph-ink)!important}
.stApp .rsek{font-family:var(--aph-text);font-size:10.5px;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
  color:var(--aph-faint)!important;line-height:11px;padding:21px 6px 6px}
.stApp [data-testid="stElementContainer"]:has(.st-key-marka)+[data-testid="stElementContainer"] .rsek,.stApp .st-key-marka+* .rsek{padding-top:17px}
.stApp [data-testid="stSidebar"] [class*="st-key-nav_"] button{position:relative;justify-content:flex-start!important;gap:10px!important;
  min-height:33px!important;padding:6px 10px!important;border:0!important;border-radius:9px!important;
  background:transparent!important;box-shadow:none!important;color:var(--aph-dim)!important}
.stApp [data-testid="stSidebar"] [class*="st-key-nav_"] button:hover{background:var(--aph-hov)!important}
.stApp [data-testid="stSidebar"] [class*="st-key-nav_"] button p,
.stApp [data-testid="stSidebar"] [class*="st-key-nav_"] button strong{margin:0;font-family:var(--aph-text)!important;font-size:13.5px!important;
  font-weight:600!important;line-height:1.3;text-align:left;color:var(--aph-dim)!important}
.stApp [data-testid="stSidebar"] [class*="st-key-nav_"] button::before{content:"";flex:none;width:17px;height:17px;background:currentColor;opacity:.7}
.stApp [data-testid="stSidebar"] [class*="st-key-nav_tool_"] button{padding-left:37px!important}
.stApp [data-testid="stSidebar"] [class*="st-key-nav_tool_"] button::before{display:none}
.stApp [data-testid="stSidebar"] .st-key-nav_wyglad{margin-top:14px;padding-top:12px;border-top:1px solid var(--aph-hair)}
.stApp [data-testid="stSidebar"] .st-key-navtools_tog{margin-top:20px}
.stApp [data-testid="stSidebar"] .st-key-navtools_tog button{justify-content:space-between!important;min-height:28px!important;
  padding:4px 6px!important;border:0!important;border-radius:6px!important;background:transparent!important;box-shadow:none!important}
.stApp [data-testid="stSidebar"] .st-key-navtools_tog button::after{content:"▾";font:700 11px/1 var(--aph-text);color:var(--aph-faint);transform:rotate(-90deg)}
.stApp [data-testid="stSidebar"] .st-key-navtools_tog button:hover{background:var(--aph-hov)!important}
.stApp [data-testid="stSidebar"] .st-key-navtools_tog button p{margin:0;font-family:var(--aph-text)!important;font-size:10.5px!important;
  font-weight:700!important;letter-spacing:.1em;text-transform:uppercase;color:var(--aph-faint)!important}

.stApp [data-testid="stVerticalBlock"]:has(>[data-testid="stElementContainer"] .aph-v2-athlete-card-head){
  min-height:0!important;border-radius:14px!important;box-shadow:var(--aph-cien)!important}
.stApp [data-testid="stVerticalBlock"]:has(>[data-testid="stElementContainer"] .aph-v2-athlete-card-head):hover{
  border-color:var(--aph-line-h)!important;box-shadow:var(--aph-cien2)!important}
.stApp [data-testid="stVerticalBlock"]:has(>[data-testid="stElementContainer"] .aph-card-open-mode):has(button:focus-visible){
  outline:2px solid var(--aph-ink);outline-offset:2px}
.stApp [data-testid="stMarkdownContainer"]:has(>.aph-v2-athlete-card-head){margin-bottom:0!important}
.stApp .aph-v2-athlete-card-head{gap:12px;margin:0;flex-direction:row!important;align-items:center!important}
.stApp .aph-v2-athlete-mini-avatar{width:38px;height:38px;border-radius:11px;box-shadow:none;background:var(--aph-ini);color:var(--aph-ini-t)!important;
  font-family:var(--aph-text);font-size:13px;font-weight:700;letter-spacing:0}
.stApp .aph-v2-athlete-name{font-family:var(--aph-text);font-size:14px;font-weight:650;line-height:1.3;letter-spacing:0;white-space:normal}
.stApp .aph-v2-athlete-name small{display:block;font-size:12.5px;font-weight:400;color:var(--aph-dim)!important}
.stApp .aph-v2-athlete-chevron{color:var(--aph-faint)!important}
.stApp .aphx-meta,.stApp .st-key-pt_wczytaj p,.stApp [data-testid="stMain"] .stButton button p,.stApp [data-testid="stMain"] [data-testid="stPopover"] button p,
html :is([data-testid="stAlert"],[data-testid="stToast"],[data-baseweb="tooltip"],[data-baseweb="popover"]) :is(p,p :not([role="img"])){font-family:var(--aph-text)!important}
body:has([data-testid="stPopover"] [aria-expanded="true"]:hover) [data-baseweb="tooltip"]{display:none}      /* dymek przycisku zasłaniał pierwszą pozycję otwartego menu */
.stApp .aph-roster-title{font-family:var(--aph-text);font-size:30px;font-weight:800;letter-spacing:-.015em;line-height:1.1}
.stApp .st-key-aph_lista{padding:0 0 18px;gap:10px 12px!important}
@media (min-width:641px) and (max-width:1100px){      /* iPad: po dwa kafelki w rzędzie, cztery łamały nazwiska */
  .stApp .aph-roster-title{font-size:24px}
  .stApp [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head){flex-wrap:wrap}
  .stApp [data-testid="stHorizontalBlock"]:has(.aph-v2-athlete-card-head)>[data-testid="stColumn"]{flex:1 1 calc(50% - 1rem)!important;min-width:calc(50% - 1rem)!important}
}
.stApp .st-key-aph_lista>*{flex:0 0 auto!important;width:auto!important}
.stApp .st-key-aph_lista .st-key-pt_lista_start{display:none}
@media (max-width:768px){       /* telefon: menu jest schowane, na Start wraca domek — jak w profilu */
  .stApp .st-key-aph_lista .st-key-pt_lista_start{display:block}
  .stApp .st-key-aph_lista .st-key-pt_lista_start button{width:36px!important;height:36px!important;padding:0!important;justify-content:center!important;border-color:transparent!important;background:transparent!important}
  .stApp .aph-roster-title{font-size:24px}
}
.stApp .st-key-aph_lista [data-testid="stMarkdownContainer"]{margin-bottom:0!important}
.stApp .st-key-aph_lista .st-key-roster_manage_toggle{margin-left:auto}
.stApp .st-key-aph_lista button{min-height:34px!important;height:34px!important;padding:0 14px!important;border-radius:9px!important}
.stApp .st-key-aph_lista button p{font-size:13px!important;font-weight:650!important}
.stApp .st-key-aph_lista [data-testid="stPopoverButton"]{width:36px!important;padding:0!important;justify-content:center!important;
  border:1px solid var(--aph-line)!important;background:var(--aph-card)!important;box-shadow:none!important}
.stApp .st-key-aph_lista [data-testid="stPopoverButton"]>div:last-child:not(:first-child){display:none}
""" + "".join(
    f'.stApp [data-testid="stSidebar"] .st-key-nav_{n} button::before{{-webkit-mask:{_ikona(n)} center/17px no-repeat;'
    f'mask:{_ikona(n)} center/17px no-repeat}}\n' for n in ("home", "training", "exlib", "tests", "athletes"))


def menu(pozycja: str, narzedzia: bool) -> str:
    """Zaznaczona pozycja menu, strzałka rozwiniętych Tools i ikona przełącznika wyglądu."""
    p = f'.stApp [data-testid="stSidebar"] .st-key-nav_{pozycja} button'
    i = _ikona("jasny" if tryb() == "ciemny" else "ciemny")
    return (f"<style>{p}{{background:var(--aph-tint)!important}}"
            f"{p} strong{{color:var(--aph-ink)!important;font-weight:700!important}}"
            f"{p}::before{{background:var(--aph-ink);opacity:1}}"
            f"{p}::after{{content:'';position:absolute;left:-14px;top:7px;bottom:7px;width:3px;border-radius:0 3px 3px 0;background:#f2c230}}"
            + (".stApp [data-testid='stSidebar'] .st-key-navtools_tog button::after{transform:none}" if narzedzia else "") +
            f'.stApp [data-testid="stSidebar"] .st-key-nav_tryb button::before{{-webkit-mask:{i} center/17px no-repeat;'
            f"mask:{i} center/17px no-repeat}}</style>")


# ── jasny: tło i linie jak w powłoce ──────────────────────────────────────────
_JASNY = """
:root{--aph-glowny:var(--aph-ink);--aph-glowny-l:var(--aph-ink);--aph-page:#f6f5f1;--aph-line:#e2dfd6;--aph-ini:#eceae3;--aph-ini-t:#5c5949;--aph-cien2:0 2px 4px rgba(28,27,24,.07),0 18px 26px -15px rgba(28,27,24,.42)}
"""

# ── ciemny: grafitowe tło, kafelki o ton jaśniejsze od niego ──────────────────
_CIEMNY = """
:root{
  --aph-pdf-test:#f4f2ed;--aph-page:#14161a;--aph-panel:#1a1d22;--aph-card:#202329;--aph-tint:#2b2f36;--aph-hov:#262a30;
  --aph-ink:#f4f2ed;--aph-ink-2:#d3d0c8;--aph-dim:#a8a49b;--aph-mute:#a29e95;--aph-faint:#8f8b84;--aph-bone:#17191d;
  --aph-line:#3a3e47;--aph-line-2:#2f333b;--aph-line-h:#5b606b;--aph-hair:#2f333b;
  --aph-ini:#343841;--aph-ini-t:#d3d0c8;--aph-glowny:#454c5a;--aph-glowny-l:#737b8b;
  --aph-accent:#62a5f6;--aph-accent-deep:#9cc8fb;--aph-good:#5fce9a;--aph-bad:#f7a093;
  --aph-pop-ink:#f4f2ed;--aph-pop-bg:#202329;--aph-pop-hov:#2f343c;
  --aph-shadow:0 1px 2px rgba(0,0,0,.35);
  --aph-cien:inset 0 1px 0 rgba(255,255,255,.05),0 1px 2px rgba(0,0,0,.35),0 10px 18px -10px rgba(0,0,0,.65);
  --aph-cien2:inset 0 1px 0 rgba(255,255,255,.08),0 2px 5px rgba(0,0,0,.4),0 18px 26px -13px rgba(0,0,0,.8);
}
.stApp{color-scheme:dark}
.stApp iframe{color-scheme:light}      /* inaczej przeglądarka podkłada pod ramkę białe tło */
html body .stApp,html body [data-testid="stAppViewContainer"],html body [data-testid="stMain"]{background:var(--aph-page)!important}
.stApp [data-testid="stSidebar"]{box-shadow:1px 0 0 var(--aph-hair)}
.stApp [data-testid="stSidebar"] button{transition:none!important}      /* inaczej menu przy otwieraniu strony przechodzi z bieli */
:is(html,#aph) button[kind^="primary"]{background:var(--aph-glowny)!important;border-color:var(--aph-glowny-l)!important}      /* :is(#…) = ważniejsze niż każda reguła z app.py */
:is(html,#aph) button[kind^="primary"]:hover{background:#596173!important}
:is(html,#aph) button[kind^="primary"] *{color:#fff!important}
html label[data-baseweb="checkbox"]:has(input[aria-checked="false"])>div:first-child{background:#737b8b!important}
html [data-testid="stDownloadButton"] button{background:var(--aph-tint)!important;border-color:var(--aph-line-h)!important}
html [data-testid="stDownloadButton"] button:hover{background:#373c45!important}
html [data-testid="stDownloadButton"] button *{color:var(--aph-ink)!important}
html [data-baseweb="tooltip"],html [data-testid="stToast"]{background:#343841!important;border-color:#5b606b!important}
html [data-baseweb="tooltip"] *,html [data-testid="stToast"] *{color:var(--aph-ink)!important}
html [data-testid="stToast"] *{background:transparent!important}
html [data-baseweb="input"],html [data-baseweb="base-input"],html [data-baseweb="textarea"],html [data-baseweb="select"]>div{
  background-color:var(--aph-tint)!important;border-color:var(--aph-line)!important}
html [data-baseweb="input"] input,html [data-baseweb="textarea"] textarea{background:transparent!important}
html input::placeholder,html textarea::placeholder{color:var(--aph-mute)!important}
html [data-baseweb="calendar"],html [data-baseweb="calendar"] *{background-color:var(--aph-card);color:var(--aph-ink)!important}
html [data-testid="stCode"] pre,html [data-testid="stCode"] code{background:var(--aph-tint)!important;color:var(--aph-ink)!important}
html [data-testid="stCode"] code *{color:inherit!important}
html [data-testid="stAlertContainer"]{background:var(--aph-tint)!important}
html [data-testid="stToast"]{border:1px solid var(--aph-line)!important}
html ::-webkit-scrollbar-thumb{background:rgba(255,255,255,.18)!important}
.stTabs::after{background:linear-gradient(to right,transparent,var(--aph-page))!important}
"""


def css(rama: bool) -> str:
    """Arkusz do wstawienia za stylami z app.py; `rama` = ekran Performance testing."""
    return ("<style>@import url('https://fonts.googleapis.com/css2?family=Archivo:wght@800&display=swap');"
            + _WSPOLNE + (_RAMA if rama else "") + (_CIEMNY if tryb() == "ciemny" else _JASNY)
            + "</style>")

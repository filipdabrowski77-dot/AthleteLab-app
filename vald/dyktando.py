"""
Dyktando planu → dane apki (Filip 2026-09-10).

Trzy rzeczy, które psuły rozpisywanie z głosu:
1. Nazwy ćwiczeń — dyktafon przekręca („rumuński pociąg"), Filip mówi
   synonimami („rumuński martwy ciąg" = Barbell RDL). `dopasuj_nazwe`
   szuka w Bazie po aliasach i podobieństwie; potwierdzone przekręcenia
   zapisuje `dodaj_alias`, więc następnym razem trafiają od razu.
2. Zapis dawek — pięć systemów Filipa, zawsze w tej samej notacji, którą
   edytor (views/plan_panel) czyta do sets_n / reps / intent:
     powtórzenia   2 x 10-15 @ rpe 9
     czas          2 x 30-45 sec
     top set       top set 1 x 3 @ rpe 9 + 2 x 5 @ rpe 7
     cluster       cluster 3 x (2 x 1) / 30 s
     test siły     test 3RM
   Dodatkowo: serie po serii (1 x 5 @ rpe 9 + 2 x 5 @ rpe 8) i AMRAP.
   „3 serie po 6" to 3 x 6, a „2x5 -10%" to 2 x 5 @ -10%.
3. Tempo vs uwagi — „3 sec ecc" to tempo (kolumna w Main), „do upadku",
   „na przepalenie" to uwagi. W Prep i Plyo uwaga zawsze zostaje uwagą.

Format pliku dyktanda (to, co asystent spisuje z tego, co Filip mówi):

    plan: Jan Kowalski | GPP 1 | 2026-09-14 | 4 | folder: Klub
    trening: A
    prep
    - 90/90 | 1x8-10
    - hip airplane | 1x10-12 | uwagi: powoli
    plyo
    - 1a broad jump | 2x3 | 2x4 | 2x5
    main
    - 1a rumuński martwy ciąg => Barbell RDL | top set 1x3 rpe 9 + 2x5 rpe 7 | tempo: 3 sec ecc
    - 1b swiss ball leg curl | 2x10-15 rb 9 | uwagi: do upadku

Nagłówek: zawodnik i nazwa planu, dalej w dowolnej kolejności start
(„2026-09-14", „14.09.2026", „14.09" = najbliższy taki dzień, „dziś"),
tygodnie („4", „4 tyg.", „tygodnie: 4") i folder. Pod każdym `trening:`
najpierw linia sekcji: prep, plyo, main, akcesoria albo conditioning.
Trening bez nazwy dostaje pierwszą wolną literę.

Kolejne `|` z dawką to kolejne tygodnie (W1, W2, …); pusty tydzień
dziedziczy w apce sam. `=> Nazwa` to jawne wskazanie wpisu z Bazy — zapis
planu utrwala je jako alias. `!` na końcu nazwy = ćwiczenie nowe, wpisz
dosłownie, nie szukaj w Bazie. „(easy)", „(medium)", „(high)" po nazwie to
intensywność tego samego ćwiczenia: w Bazie wystarczy nazwa bez nawiasu.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from datetime import date, timedelta

from .exlib import _INTENSYWNOSC
from .library import LIBRARY_DIR

# ---------------------------------------------------------------- liczebniki
_LICZ = {
    "zero": 0, "jeden": 1, "jedna": 1, "jedno": 1, "dwa": 2, "dwie": 2, "trzy": 3,
    "cztery": 4, "pięć": 5, "piec": 5, "sześć": 6, "szesc": 6, "siedem": 7,
    "osiem": 8, "dziewięć": 9, "dziewiec": 9, "dziesięć": 10, "dziesiec": 10,
    "jedenaście": 11, "dwanaście": 12, "trzynaście": 13, "czternaście": 14,
    "piętnaście": 15, "pietnascie": 15, "szesnaście": 16, "siedemnaście": 17,
    "osiemnaście": 18, "dziewiętnaście": 19, "dwadzieścia": 20, "dwadziescia": 20,
    "trzydzieści": 30, "trzydziesci": 30, "czterdzieści": 40, "czterdziesci": 40,
    "pięćdziesiąt": 50, "piecdziesiat": 50, "sześćdziesiąt": 60, "szescdziesiat": 60,
    "siedemdziesiąt": 70, "osiemdziesiąt": 80, "dziewięćdziesiąt": 90, "sto": 100,
    "piątka": 5, "piatka": 5, "trójka": 3, "trojka": 3, "szóstka": 6, "ósemka": 8,
    "dziesiątka": 10, "dwunastka": 12,
}
_LICZ_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _LICZ), key=len,
                                                reverse=True)) + r")\b", re.I)
_DZIESIATKI = re.compile(r"\b({}) ({})\b".format(
    "|".join(k for k, v in _LICZ.items() if 20 <= v <= 90),
    "|".join(k for k, v in _LICZ.items() if 1 <= v <= 9 and not k.endswith("ka"))), re.I)


def _slowa_na_liczby(t: str) -> str:
    """„dwadzieścia pięć" → 25, „dwa" → 2. Dziesiątki + jedności sklejamy."""
    # tylko ze słów: „1x20 1x20” czytało się jako 1 x 21 x 20 (2026-12-25)
    t = _DZIESIATKI.sub(lambda m: str(_LICZ[m.group(1).lower()] + _LICZ[m.group(2).lower()]), t)
    return _LICZ_RE.sub(lambda m: str(_LICZ[m.group(1).lower()]), t)


def _oczysc(t: str) -> str:
    t = (t or "").strip()
    t = _slowa_na_liczby(t)
    t = t.replace("–", "-").replace("—", "-").replace("×", "x")
    t = re.sub(r"\brazy\b", "x", t, flags=re.I)
    # „myślnik” między liczbami dyktafon pisze na kilkanaście sposobów (dyktanda 2026)
    t = re.sub(r"(?<=\d)[\s,.-]*(?:myśl\w*|mieszki|mięśni|mysznic|śnieg|sink|machining|=)[\s,.-]*(?=\d)", "-", t, flags=re.I)
    t = re.sub(r"\bmyślnik\b|\bmyslnik\b", "-", t, flags=re.I)
    t = re.sub(r"\b(rb|rpe|rpo|rpa|arp|rp|erpe)(?=\d|\b)\.?\s*", "rpe ", t, flags=re.I)
    # „8 RPM, 7” to przekręcone RPE, a „45 RPM” na rowerku to obroty: RPE tylko wtedy, gdy
    # zaraz dalej stoi 1-10 bez jednostki, a przed nim nie ma liczby obrotów (2026-12-25)
    t = re.sub(r"(?<![4-9]\d)(?<![4-9]\d )(?<!\d{3})(?<!\d{3} )\brp[ms]\b[\s.,]*"
               r"(?=(?:10|[1-9])(?!\d)(?!\s*(?:sek|min|m\b|x|km)))", "rpe ", t, flags=re.I)
    t = re.sub(r"\b(sekund|sekundy|sekundę|sek|s)\b\.?", "sec", t, flags=re.I)
    # przy liczbie („3x8 powtórzeń”) słowo jest zbędne, w opisie („1 x ciężka na powt.
    # z gumą”) to treść, której nie wolno zgubić (2026-12-25)
    t = re.sub(r"(?<=\d)\s*(?:powtórzeń|powtórzenia|powtórzenie|powt|reps?)\b\.?"
               r"|\b(?:powtórzeń|powt|reps?)\b\.?(?=\s*\d)", "", t, flags=re.I)
    # „3 serie 6 powtórzeń”, „trzy serie po osiem”, „3 serie do upadku” → 3 x 6, 3 x 8, 3 x do
    # upadku: bez „x” telefon pokazywał jedną serię. Bez powtórzeń („3 serie”, „+ 1 seria ISO”)
    # słowo zostaje za liczbą, bo samo „3” czytało się jako 1 x 3 (2026-12-24)
    t = re.sub(r"(\d)\s*(?:serie|serii|seria)\b[\s,:]*(?:x\s*)?(?:po\s+)?(?=\d|do\b|max)",
               r"\1 x ", t, flags=re.I)
    t = re.sub(r"(?<!\d )\b(?:serie|serii|seria)\b[\s:]*(?=\d)", "", t, flags=re.I)
    # procent po powtórzeniach to nie zakres: „2x5 -10%” dawało 5-10 powtórzeń, „3x5 70%”
    # 5-70, a „rpe 7 -10%” RPE 7-10 (2026-12-24)
    t = re.sub(r"(x\s*\d+(?:-\d+)?)(?:\s*(-)\s*|[\s,]+)(\d+(?:\s*-\s*\d+)?\s*(?:%|procent))",
               lambda m: f"{m.group(1)} @ {m.group(2) or ''}{m.group(3)}", t, flags=re.I)
    t = re.sub(r"(?:@\s*)?(rpe \d+(?:[.,]\d)?(?:[-/]\d+(?:[.,]\d)?)?)\s*-\s*(\d+(?:\s*-\s*\d+)?\s*(?:%|procent))",
               lambda m: f"@ {m.group(1).replace('.', ',')} (-{m.group(2)})", t, flags=re.I)
    t = re.sub(r"(?<=\d)\s*-\s*(?=\d)", "-", t)      # 10 - 15 → 10-15; „seria -10%” zostaje
    t = re.sub(r"(\d)\s*x\s*(\d)", r"\1 x \2", t, flags=re.I)
    t = re.sub(r"(?<= x )80?12\b", "8-12", t)  # „2x812”, „2x8012”
    t = re.sub(r"(\d)x", r"\1 x", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.")
    return t


# Zakres, który dyktafon rozbił (policzone na dyktandach, 2026-12-24):
#   „3x10, 15" / „2x8x12" / „1x8 12" → 10-15 / 8-12 / 8-12
#   „2x18, 12" (od 8 do 12) → 8-12
# Druga liczba przed „sec" to zwykle tempo („2x 5,4 sekundy ekscentryki"),
# a „1x 5x4 sec" to pięć razy po 4 sekundy — zakres czasu dopiero od 15 sekund.
_ROZBITY = re.compile(r"^(\d+) x ([1-9]\d?)(?:\s*,\s*|\s*x\s*|\s+)(\d{1,2})(?![\d.,:]*\d|:|\s*,\s*\d|\s*(?:x|kg|kilo)\b)"
                      r"(\s*sec\b)?", re.I)


def _sklej_zakres(t: str) -> str:
    def zam(m):
        a, b, sec = int(m.group(2)), int(m.group(3)), m.group(4) or ""
        if 16 <= a <= 19 and a - 10 < b < a and not sec:
            a -= 10
        if a >= b or (sec and a < 15):
            return m.group(0)
        return f"{m.group(1)} x {a}-{b}{sec}"
    t = _ROZBITY.sub(zam, t)
    t = re.sub(r"\s*,\s*(?=(?:@\s*)?rpe\b)", " ", t, flags=re.I)      # „3x8, RPE 8"
    t = re.sub(r"\brpe\s*,\s*(?=\d)", "rpe ", t, flags=re.I)          # „12 RP, 8"
    return re.sub(r"[\s,@]+(\d{2,3})\s*%\s*(?:inten\w*)$", r" @ \1% intencji", t, flags=re.I)


_ZAKRES = r"\d+(?:-\d+)?"
_RPE = r"rpe\s*(\d+(?:[.,]\d)?(?:-\d+(?:[.,]\d)?)?(?:/\d+(?:[.,]\d)?)?)"      # połówki: „8,5”, „7,5-8,5”


def _dawka_prosta(t: str) -> str | None:
    """N x reps [sec] [@ rpe R] — systemy 1 i 2 (powtórzenia / czas)."""
    m = re.match(rf"^({_ZAKRES}) x ({_ZAKRES})\s*(sec)?\s*(?:(?:@\s*)?{_RPE}|@\s*(.+))?$",
                 t, flags=re.I)
    if not m:
        return None
    serie, reps, sec, rpe, inny = m.groups()
    out = f"{serie} x {reps}" + (" sec" if sec else "")
    if rpe:
        out += f" @ rpe {rpe.replace('.', ',')}"
    elif inny:
        out += f" @ {inny.strip()}"
    return out


def normalizuj_dawke(tekst: str) -> str:
    """Jedna notacja dawki dla edytora i PDF. Nierozpoznane → tekst po
    oczyszczeniu (liczby, x, rpe), żeby nic nie ginęło."""
    t = _sklej_zakres(_oczysc(tekst))
    if not t:
        return ""
    low = t.lower()

    # 5. test siły: „dojście do 3RM", „test 3 RM", „3RM"
    m = re.search(r"(?:(?:dojście do|dojscie do|test)\s+)?\b(\d+)\s*rm\b", t, re.I)
    if m and not re.search(r"\bx\b", low):
        # RPE przy teście zostaje („test 5RM @ rpe 9" — Filip 2026-09-16
        # dyktuje próg bezpieczeństwa razem z testem), tak samo reszta słów
        po = re.sub(r"^[\s,@]*(?=rpe\b)", " @ ", t[m.end():], flags=re.I)
        return f"{t[:m.start()]}test {m.group(1)}RM{po}"

    # 4. cluster — w edytorze to jedno pole opisowe („3 x (3 x 1) / 20 s"),
    #    więc zapis „3x(2x1)/30s" ujednolicamy, a dyktowany opis („3 serie
    #    2 powt 30 sec przerwy") zostaje słowami, tylko z liczbami i sec
    if low.startswith("cluster"):
        m = re.match(r"^cluster\s*(\d+)\s*x\s*\(\s*(\d+)\s*x\s*(\d+)\s*\)\s*/\s*(\d+)\s*(?:sec|s)?$",
                     low)
        if m:
            return "cluster {} x ({} x {}) / {} s".format(*m.groups())
        opis = _slowa_na_liczby(tekst.strip())
        opis = re.sub(r"\b(sekund|sekundy|sekundę|sek)\b\.?", "sec", opis, flags=re.I)
        opis = re.sub(r"\b(powtórzeń|powtórzenia|powtórzenie)\b", "powt", opis, flags=re.I)
        opis = re.sub(r"^cluster[:\s]*", "", opis, flags=re.I)
        return "cluster " + " ".join(opis.split())

    # 3. top set + back-off
    if low.startswith("top set") or low.startswith("topset"):
        reszta = re.sub(r"^top\s*set\s*", "", t, flags=re.I)
        # przecinek w „rpe 8,5” to połówka; serie rozdziela tylko ten, po którym nie stoi sama cyfra
        czesci = re.split(r"\s*(?:\+|,(?!\d(?![\d-]*\s*x))|back[- ]?off|back set|backoff)\s*", reszta, flags=re.I)
        czesci = [c for c in czesci if c.strip()]
        znorm = [_dawka_prosta(c.strip()) or c.strip() for c in czesci]
        return "top set " + " + ".join(znorm)

    # AMRAP
    if low.startswith("amrap"):
        return "AMRAP " + t[5:].strip()

    # serie po serii: „1 x 5 rpe 9 + 2 x 5 rpe 8", „ciężka 5 rpe 9"
    t = re.sub(r"^(?:ciężka|ciezka|ciężkie|ciezkie)\s+(\d+)\b(?!\s*x\b)", r"1 x \1", t, flags=re.I)
    czesci = [c.strip() for c in re.split(r"\s*\+\s*", t) if c.strip()]
    znorm = [_dawka_prosta(c) for c in czesci]
    if len(czesci) > 1 and all(znorm):
        return " + ".join(znorm)
    # część serii opisana słowami („2 x 5 rpe 8 + 1 x 30 sec ISO”): opis zostaje dosłownie.
    # Plus bez spacji („2 x 3+3”) to powtórzenia na stronę, nie kolejne serie
    czesci = [c.strip() for c in re.split(r"\s\+\s", t) if c.strip()]
    if len(czesci) > 1:
        return " + ".join(_dawka_prosta(c) or c for c in czesci)

    # 1 i 2: powtórzenia / czas
    d = _dawka_prosta(t)
    if d:
        return d
    # „30 sec" bez serii → 1 x 30 sec; „5 rpe 8" → 1 x 5 @ rpe 8
    m = re.match(rf"^({_ZAKRES})\s*(sec)?\s*(?:{_RPE})?$", t, flags=re.I)
    if m:
        reps, sec, rpe = m.groups()
        return f"1 x {reps}" + (" sec" if sec else "") + (f" @ rpe {rpe.replace('.', ',')}" if rpe else "")
    return t


# ---------------------------------------------------------------- tempo / uwagi
# słowa z kolumny Tempo w planach (142 wpisy, 2026-12-25): „4 sec opuszczania”, „pauza 3 sec na dole”
_TEMPO_RE = re.compile(r"^\s*(?:\d+(?:[-,.]\d+)?\s*(?:sec|s|sek)?\s*(?:ecc\w*|exc\w*|ekscentr\w*|iso|izo|conc\w*"
                       r"|konc\w*|pauz\w*|pause|opuszcz\w*|w dół|do dołu|dół)|pauz\w*\s+\d+(?:-\d+)?\s*sec)\b", re.I)


def tempo_czy_uwaga(tekst: str) -> tuple[str, str]:
    """(tempo, uwaga): „3 sec ecc" → tempo; „do upadku" → uwaga; „3 sec ecc, 1 sec
    pauzy, do upadku" → tempo do ostatniego przecinka, reszta zostaje uwagą."""
    reszta, tempo = (tekst or "").strip(), []
    while reszta:
        m = re.match(r"(.*?)(?:[,;.]\s+|[,;.]?$)", reszta, re.S)
        if not _TEMPO_RE.match(_oczysc(m.group(1))):
            break
        tempo.append(_oczysc(m.group(1)))
        reszta = reszta[m.end():].strip()
    return ", ".join(tempo), reszta


# ---------------------------------------------------------------- nazwy
# synonimy z dyktanda → tokeny, jakimi posługuje się Baza
_SYNONIMY = {
    "martwy ciąg": "dl", "martwyciąg": "dl", "martwe ciągi": "dl",
    "rumuński": "rdl", "rumunski": "rdl", "romanian": "rdl",
    "jednonóż": "sl", "jednonoz": "sl", "single leg": "sl", "na jednej nodze": "sl",
    "wykrok": "lunge", "przysiad": "squat", "hantle": "db", "hantla": "db",
    "sztanga": "barbell", "kettel": "kettlebell", "kettla": "kettlebell",
    "guma": "band", "gumą": "band", "z gumą": "band", "medball": "medball",
    "piłka lekarska": "medball", "overhead press": "ohp", "wyciskanie nad głowę": "ohp",
    "podciąganie": "pull up", "pompka": "push up", "pompki": "push up",
    "deska": "plank", "plank bokiem": "side plank", "łydki": "calf", "łydka": "calf",
    "wspięcia": "calf raise", "hip lift off": "hip flexor lift off",
    "half kneeling": "half kneeling", "klęk": "kneeling",
    "bułgarski": "bulgarian split squat", "bulgarski": "bulgarian split squat",
    "przysiad bułgarski": "bulgarian split squat", "wykrok tylny": "reverse lunge",
    "wykrok w tył": "reverse lunge", "wykrok boczny": "lateral lunge",
    "mostek": "bridge", "mostek biodrowy": "hip thrust", "brzuszki": "sit-up",
    "kołyska": "deadbug", "wyskok": "jump", "skok w dal": "broad jump",
    "przysiad ze sztangą": "back squat", "przysiad przedni": "front squat",
    # kierunki — Filip dyktuje po polsku, Baza ma angielskie (2026-09-16)
    "do tyłu": "backward", "w tył": "backward", "tyłem": "backward",
    "do przodu": "forward", "w przód": "forward", "przód": "forward",
    "w bok": "lateral", "na boki": "lateral", "boczny": "lateral",
    "boczne": "lateral", "w miejscu": "in place",
}
# słowa przekręcane przez dyktafon wielokrotnie (dyktanda maj–grudzień 2026, 876 przekręceń).
# Tylko do porównania z Bazą: wynik i tak ma pewność < 1, więc Filip go potwierdza.
_PRZEKRECENIA = {
    "river's": "reverse", "river’s": "reverse", "rivers": "reverse", "angel": "angels",
    "uncle": "ankle", "crusty": "curtsy", "krasty": "curtsy", "lunch": "lunge", "launch": "lunge",
    "lugne": "lunge", "skład": "squat", "scott": "squat", "squad": "squat", "fries": "calf raise",
    "half nie link": "half kneeling", "halwnięk": "half kneeling", "halving": "half kneeling",
    "hiploc": "hip lock", "barcrow": "bear crawl", "berkroll": "bear crawl", "bar crawl": "bear crawl",
    "dead back": "dead bug", "deadbug": "dead bug", "waited": "weighted", "skopu dla": "scapula",
    "madball": "medball", "medbon": "medball", "warhead": "overhead", "trolls": "throws",
    "red lift": "dl", "deadlift": "dl", "trapper": "trap bar", "trab bar": "trap bar",
    "izopuszeb": "push up iso hold", "i zopusz": "iso push", "zoholt": "iso hold", "isohold": "iso hold",
    "aizo": "iso", "iso oldu": "iso hold", "copenhagen": "kopenhagen", "single client": "sl",
    "single arm": "1-arm", "single-arm": "1-arm", "pogodzam": "pogo jumps", "inwertydro": "inverted row",
    "reaktywne": "reactive", "deficyt": "deficit", "dendhang": "dead hang", "latearl": "lateral",
    "ywt": "literki y t w", "cemiotkę": "cmj", "cmiotka": "cmj", "bstenz": "b stance",
}
# dawka doklejona do nazwy („Uncle Cars, jeden x osiem dziesięć”) — ucinana przed porównaniem
_OGON_DAWKI = re.compile(r"[\s,:.(]*\b\d+\s*(?:x|×|serie?|serii)\s*\d.*$|[\s,:]+(?:rpe|r p)\b.*$", re.I)


def _do_porownania(tekst: str) -> str:
    """Nazwa z dyktanda bez dawki i z poprawionymi przekręceniami — wyłącznie do szukania w Bazie."""
    t = _slowa_na_liczby((tekst or "").lower())
    t = _OGON_DAWKI.sub("", t).strip(" ,.:") or (tekst or "").lower()
    for a, b in sorted(_PRZEKRECENIA.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(rf"(?<!\w){re.escape(a)}(?!\w)", b, t)
    return t


_STOP = {"na", "z", "w", "do", "i", "the", "with", "of", "&", "+", "-"}


def _tokeny(nazwa: str) -> list[str]:
    t = (nazwa or "").lower()
    t = t.replace("'", "").replace("’", "")
    for a, b in sorted(_SYNONIMY.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(rf"\b{re.escape(a)}\b", b, t)
    t = re.sub(r"[()/,.:;]", " ", t)
    return [x for x in t.split() if x and x not in _STOP]


def _podobienstwo(a: str, b: str) -> float:
    ta, tb = _tokeny(a), _tokeny(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    jacc = len(sa & sb) / len(sa | sb)
    seq = difflib.SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    zlepek = difflib.SequenceMatcher(None, "".join(ta), "".join(tb)).ratio()
    # tokeny podobne literowo (przekręcenie dyktafonu) liczą się połowicznie
    blisko = sum(1 for x in sa if x not in sb and
                 any(difflib.SequenceMatcher(None, x, y).ratio() >= 0.8 for y in sb))
    jacc2 = (len(sa & sb) + 0.5 * blisko) / len(sa | sb)
    wynik = max(jacc, jacc2) * 0.6 + seq * 0.4
    if zlepek >= 0.7:                 # „hiberplane" ↔ „hipairplane" = 0.76
        wynik = max(wynik, zlepek * 0.8)
    return wynik


def intensywnosc(nazwa: str) -> tuple[str, str]:
    """„Pogo jumps lateral (Medium)” → („Pogo jumps lateral”, „(medium)”); bez nawiasu „”."""
    m = _INTENSYWNOSC.search(nazwa)
    return (nazwa[:m.start()], m.group().strip().lower()) if m else (nazwa, "")


def dopasuj_nazwe(tekst: str, nazwy: list[str], aliasy: dict | None = None,
                  ile: int = 3) -> dict:
    """{'nazwa': str, 'pewnosc': float, 'kandydaci': [(nazwa, pewnosc), …],
    'zrodlo': 'baza'|'alias'|'podobne'|'brak'}. Pewność 1.0 tylko przy
    trafieniu dosłownym albo przez alias."""
    t = " ".join((tekst or "").split())
    low = t.lower()
    aliasy = aliasy or {}
    # spacje złożone po obu stronach: wpis Bazy z podwójną spacją gubił swój alias
    po_nazwie = {" ".join(n.split()).lower(): n for n in nazwy}
    if low in po_nazwie:
        return {"nazwa": po_nazwie[low], "pewnosc": 1.0, "kandydaci": [], "zrodlo": "baza"}
    # „(easy)/(medium)/(high)” to intensywność tego samego ćwiczenia (jak w exlib.film):
    # szukam nazwy bez nawiasu, a nawias wraca taki, jak podyktowany. Podobieństwo całej
    # nazwy podsuwało inną intensywność albo inne ćwiczenie (2026-12-24)
    rdzen, nawias = intensywnosc(t)
    if nawias:
        al = {intensywnosc(k)[0]: intensywnosc(v)[0] for k, v in aliasy.items()}
        r = dopasuj_nazwe(rdzen, list(dict.fromkeys(intensywnosc(n)[0] for n in nazwy)), al, ile)
        return {**r, "nazwa": f"{r['nazwa']} {nawias}",
                "kandydaci": [(f"{n} {nawias}", s) for n, s in r["kandydaci"]]}
    cel = " ".join(aliasy.get(low, "").split()).lower()
    if cel and cel in po_nazwie:
        return {"nazwa": po_nazwie[cel], "pewnosc": 1.0, "kandydaci": [], "zrodlo": "alias"}
    bez_dawki = _OGON_DAWKI.sub("", _slowa_na_liczby(low)).strip(" ,.:")
    if bez_dawki in po_nazwie:       # nazwa z Bazy z doklejoną dawką: bez poprawiania przekręceń
        return {"nazwa": po_nazwie[bez_dawki], "pewnosc": 0.99,
                "kandydaci": [(po_nazwie[bez_dawki], 0.99)], "zrodlo": "podobne"}
    popr = _do_porownania(t)
    oceny = sorted(((n, max(_podobienstwo(t, n), min(_podobienstwo(popr, n), 0.99))) for n in nazwy),
                   key=lambda x: -x[1])[:ile]
    oceny = [(n, round(s, 2)) for n, s in oceny if s > 0.3]
    if not oceny:
        return {"nazwa": t, "pewnosc": 0.0, "kandydaci": [], "zrodlo": "brak"}
    return {"nazwa": oceny[0][0], "pewnosc": oceny[0][1], "kandydaci": oceny,
            "zrodlo": "podobne"}


# ---------------------------------------------------------------- aliasy
_ALIAS_KEY = "exercise_aliases"
ALIAS_PATH = LIBRARY_DIR / "exercise_aliases.json"


def aliasy() -> dict:
    from . import store
    if store.enabled():
        d = store.kv_get(_ALIAS_KEY) or {}
    else:
        try:
            d = json.load(open(ALIAS_PATH, encoding="utf-8"))
        except Exception:
            d = {}
    return {str(k).lower(): str(v) for k, v in (d.get("aliasy") or {}).items()}


def _zapisz_aliasy(d: dict) -> None:
    from . import store
    if store.enabled():
        store.kv_put(_ALIAS_KEY, {"aliasy": d})
    else:
        ALIAS_PATH.parent.mkdir(parents=True, exist_ok=True)
        json.dump({"aliasy": d}, open(ALIAS_PATH, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)


def dodaj_alias(alias: str, nazwa: str) -> None:
    alias = " ".join((alias or "").split()).lower()
    nazwa = " ".join((nazwa or "").split())
    if intensywnosc(alias)[1]:      # alias uczy ćwiczenia, a nie jego intensywności (2026-12-24)
        alias, nazwa = intensywnosc(alias)[0], intensywnosc(nazwa)[0]
    if not alias or not nazwa or alias == nazwa.lower():
        return
    d = aliasy()
    d[alias] = nazwa
    _zapisz_aliasy(d)


def przepnij_aliasy(po_zmianie) -> None:
    """Ćwiczenie zmieniło nazwę w Bazie: nauczone nazwy prowadzą do nowej, bo ze starą
    Dyktafon pytał o nie od początku (2026-12-24). po_zmianie: nazwa → nazwa."""
    d = aliasy()
    nowe = {k: po_zmianie(v) for k, v in d.items()}
    if nowe != d:
        _zapisz_aliasy(nowe)


# ---------------------------------------------------------------- parser pliku
_SEKCJE = {"prep": "Prep", "movement prep": "Prep", "rozgrzewka": "Prep",
           "plyo": "Plyo & Power", "plyo & power": "Plyo & Power", "plyo and power": "Plyo & Power",
           "power": "Plyo & Power", "main": "Main", "część główna": "Main", "glowna": "Main",
           "główna": "Main", "conditioning": "Conditioning", "kondycja": "Conditioning",
           "akcesoria": "Main"}


_TYGODNIE = re.compile(r"(?:(?:tygodnie|tygodni|tydzie[nń]|tyg)\.?\s*:?\s*)?(\d+)"
                       r"(?:\s*(?:tygodnie|tygodni|tydzie[nń]|tyg|weeks?)\.?)?", re.I)


def _data_naglowka(p: str) -> date | None:
    """Start planu: „2026-12-28”, „28.12.2026”, „28.12” (najbliższy taki dzień), „dziś”,
    także z „data:” albo „start” z przodu. None = to nie data; ValueError = nie ma takiego dnia."""
    t = re.sub(r"^(?:data|start)\b[\s:]*", "", p.lower())
    dzis = date.today()
    if t in ("dziś", "dzis", "dzisiaj"):
        return dzis
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return date.fromisoformat(t)
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4})?)?", t)
    if not m:
        return None
    d, mies = int(m.group(1)), int(m.group(2))
    if m.group(3):
        return date(int(m.group(3)), mies, d)
    for n in range(366):
        for x in (dzis + timedelta(n), dzis - timedelta(n)):
            if (x.day, x.month) == (d, mies):
                return x
    raise ValueError(p)


def parsuj_dyktando(tekst: str) -> dict:
    """Plik dyktanda → {'plan': {...}, 'treningi': [{'title', 'items': [...]}],
    'tygodnie': liczba podana w nagłówku albo 0}.
    Pozycja: {'section','slot','tekst','wskazana','nowe','dawki':[…],'tempo','note'}."""
    plan = {"athlete": "", "name": "", "start": "", "weeks": 4, "group": ""}
    treningi: list[dict] = []
    sekcja = ""
    tygodnie = nagl = 0          # podane w nagłówku; linia nagłówka
    for nr, linia in enumerate(tekst.splitlines(), 1):
        l = linia.strip()
        if not l or l.startswith("#"):
            continue
        low = l.lower()
        if low.startswith("plan:"):
            # drugi nagłówek podmieniał zawodnika, a treningi pierwszego
            # lądowały w jego planie (2026-12-24)
            if nagl:
                raise ValueError(f"linia {nr}: drugi nagłówek „plan:” (pierwszy w linii {nagl}) — "
                                 "wklejaj po jednym planie")
            nagl = nr
            pola = [p.strip() for p in l[5:].split("|")]
            for i, p in enumerate(pola):
                # „folder Klub” bez dwukropka, „start …” i „4 tyg.” — tak nagłówek
                # drukuje raport(), więc skopiowany musi się wczytać (2026-12-24)
                if p.lower().startswith("folder:") or (i > 1 and p.lower().startswith("folder ")):
                    plan["group"] = p[6:].lstrip(" :")
                elif i == 0:
                    plan["athlete"] = " ".join(p.split())
                elif i == 1:
                    plan["name"] = p
                elif (m := _TYGODNIE.fullmatch(p)):
                    plan["weeks"] = tygodnie = int(m.group(1))
                elif p:          # nieczytelne pole znikało po cichu i plan ruszał od dziś
                    try:
                        start = _data_naglowka(p)
                    except ValueError:
                        raise ValueError(f"linia {nr}: nie ma takiej daty: „{p}”") from None
                    if start is None:
                        raise ValueError(f"linia {nr}: nie rozumiem „{p}” w nagłówku planu "
                                         "(data: 2026-12-28 albo 28.12.2026, tygodnie: 4)")
                    plan["start"] = start.isoformat()
            continue
        if low.startswith("trening:"):
            tytul = l.split(":", 1)[1].strip()
            if tytul and klucz_dnia(tytul) in [klucz_dnia(t["title"], i) for i, t in enumerate(treningi)]:
                raise ValueError(f"linia {nr}: drugi trening o nazwie „{tytul}”")
            treningi.append({"title": tytul, "items": []})
            sekcja = ""
            continue
        if low in _SEKCJE:
            sekcja = _SEKCJE[low]
            continue
        if l.startswith("-"):
            if not treningi:
                treningi.append({"title": "", "items": []})
            pola = [p.strip() for p in l[1:].split("|")]
            glowa = pola[0]
            # numer ćwiczenia kończy się na 19: „120 plank”, „45 back extension” to już nazwa (2026-12-26)
            m = re.match(r"^(1?\d[a-hA-H]?)\s+(.+)$", glowa)
            slot, nazwa = (m.group(1), m.group(2)) if m else ("", glowa)
            wskazana = ""
            if "=>" in nazwa:
                nazwa, wskazana = [x.strip() for x in nazwa.split("=>", 1)]
            nowe = nazwa.endswith("!")
            nazwa = nazwa.rstrip("!").strip()
            if not nazwa:
                raise ValueError(f"linia {nr}: brak nazwy ćwiczenia: {linia!r}")
            # cały dzień bez linii „main” szedł po cichu do Prepu, a na telefonie Prep
            # jest z góry odhaczony (2026-12-24)
            if not sekcja:
                raise ValueError(f"linia {nr}: nie wiem, do jakiej sekcji należy „{nazwa}” — "
                                 "dopisz nad nim linię prep, plyo albo main")
            it = {"section": sekcja, "slot": slot, "tekst": nazwa, "wskazana": wskazana,
                  "nowe": nowe, "dawki": [], "tempo": "", "note": "", "linia": nr}
            for p in pola[1:]:
                pl = p.lower()
                if pl.startswith("tempo:"):
                    it["tempo"] = p.split(":", 1)[1].strip()
                elif pl.startswith("uwagi:") or pl.startswith("uwaga:"):
                    it["note"] = p.split(":", 1)[1].strip()
                elif pl.startswith("przerwa:"):
                    it["rest"] = p.split(":", 1)[1].strip()
                elif pl.startswith("w") and re.match(r"^w\d+\s*:", pl):
                    # jawny tydzień: „w3: 3 x 5"
                    nr_t = int(re.match(r"^w(\d+)", pl).group(1))
                    while len(it["dawki"]) < nr_t:
                        it["dawki"].append("")
                    it["dawki"][nr_t - 1] = p.split(":", 1)[1].strip()
                else:
                    it["dawki"].append(p)
            # dawki ponad liczbę tygodni zapisywały się, ale nikt ich nie widział
            ile = max([n for n, d in enumerate(it["dawki"], 1) if d] or [0])
            if tygodnie and ile > tygodnie:
                raise ValueError(f"linia {nr}: „{nazwa}” ma dawki na {ile} tyg., a plan {tygodnie}")
            plan["weeks"] = max(plan["weeks"], ile)
            treningi[-1]["items"].append(it)
            continue
        raise ValueError(f"linia {nr}: nie rozumiem: {linia!r}")
    return {"plan": plan, "treningi": treningi, "tygodnie": tygodnie}


# ---------------------------------------------------------------- budowa planu
def rozstrzygnij(pozycje: list[dict], nazwy: list[str], aliasy_: dict) -> list[dict]:
    """Dopisuje do każdej pozycji 'nazwa', 'pewnosc', 'kandydaci', 'zrodlo'."""
    for it in pozycje:
        if it.get("nowe"):
            it.update({"nazwa": it["tekst"], "pewnosc": 1.0, "kandydaci": [], "zrodlo": "nowe"})
        elif it.get("wskazana"):
            w = dopasuj_nazwe(it["wskazana"], nazwy)      # też „X (medium)”, gdy w Bazie jest X
            if w["zrodlo"] != "baza":
                it.update({"nazwa": it["wskazana"], "pewnosc": 0.0, "kandydaci": [],
                           "zrodlo": "wskazana-brak"})
            else:
                it.update({"nazwa": w["nazwa"], "pewnosc": 1.0,
                           "kandydaci": [], "zrodlo": "wskazana"})
        else:
            it.update(dopasuj_nazwe(it["tekst"], nazwy, aliasy_))
        it["dawki_norm"] = [normalizuj_dawke(d) if d else "" for d in it["dawki"]]
        # edytor ma kolumnę Tempo tylko w Main; w Prep i Plyo uwaga znikała tam trenerowi
        # z oczu, a w PDF brakowało jej wcale (2026-12-24)
        if it["section"] == "Main" and not it.get("tempo") and it.get("note"):
            tmp, uw = tempo_czy_uwaga(it["note"])
            if tmp:
                it["tempo"], it["note"] = tmp, uw
    return pozycje


def _dawka_na_tydzien(d: str) -> dict:
    """Ten sam podział, co textToDose w edytorze: „N x reps @ intent"."""
    m = re.match(r"^(\d+(?:-\d+)?)\s*x\s*([^@]*?)\s*(?:@\s*(.+))?$", d)
    if m:
        return {"sets_n": m.group(1), "reps": m.group(2).strip(),
                "intent": (m.group(3) or "").strip(), "rest": ""}
    return {"sets_n": "", "reps": d, "intent": "", "rest": ""}


def zbuduj_items(pozycje: list[dict]) -> list[dict]:
    from .training import normalize_slots
    items = []
    for it in pozycje:
        weeks = {}
        for i, d in enumerate(it["dawki_norm"], 1):
            if d:
                weeks[str(i)] = _dawka_na_tydzien(d)
                if it.get("rest"):
                    weeks[str(i)]["rest"] = it["rest"]
        items.append({"section": it["section"], "slot": it.get("slot", ""),
                      "exercise": it["nazwa"], "note": it.get("note", ""),
                      "tempo": it.get("tempo", ""), "weeks": weeks})
    return normalize_slots(items)


def osoba(athlete: str) -> str:
    """Pisownia osoby, która już jest w apce. „Filip Dabrowski” to „Filip Dąbrowski”:
    różnica tylko w polskich literach, wielkości liter albo spacjach zakładała drugą
    osobę i drugi plan (2026-12-24). Nazwa z VALD to osoba, do której testy są podpięte: inaczej
    jej stały link nie dostawał planu (2026-12-26). Nikt taki albo kilka osób → zostaje, jak podano."""
    from .profiles import load_profiles, podpiete
    from .shell import _all_names
    from .training import get_all_plans

    def klucz(t):
        t = unicodedata.normalize("NFD", (t or "").lower().replace("ł", "l"))
        return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())

    athlete = next((o for t, o in podpiete(load_profiles()).items() if klucz(t) == klucz(athlete)), athlete)
    znane = {*_all_names(), *((p.get("athlete") or "").strip() for p in get_all_plans())}
    pasuja = [athlete] if athlete in znane else [o for o in znane if klucz(o) == klucz(athlete)]
    return pasuja[0] if len(pasuja) == 1 else athlete


def istniejacy_plan(athlete: str, name: str) -> dict | None:
    """Plan tego zawodnika o tej nazwie (bez rozróżniania wielkości liter)."""
    from .training import get_all_plans
    a, n = (athlete or "").strip().lower(), (name or "").strip().lower()
    if not (a and n):
        return None
    return next((p for p in sorted(get_all_plans(), key=lambda p: p.get("created", ""), reverse=True)
                 if (p.get("athlete") or "").strip().lower() == a
                 and (p.get("name") or "").strip().lower() == n), None)


def _ma_wykonanie(items: list[dict]) -> bool:
    """Czy zawodnik coś już w tych pozycjach odhaczył / wpisał."""
    for it in items or []:
        for w in (it.get("weeks") or {}).values():
            if not isinstance(w, dict):
                continue
            if (w.get("load") or w.get("session_note") or w.get("wpisana_nazwa")
                    or any(isinstance(s, dict) and (s.get("stan") or s.get("kg") or s.get("reps"))
                           for s in (w.get("sets_done") or []))):
                return True
    return False


# dawki bez „N x”, które są w porządku: metody trenera, sam czas lub dystans, kreska
_BEZ_SERII = re.compile(r"-$|(?:cluster|test|amrap)\b|\d+(?:-\d+)?\s*(?:sec|min|m|km|dług\w*)\b", re.I)
_ILE_SERII = re.compile(r"(?<!x )(?<!rpe )\b(\d+)(?:-\d+)?(?= x |\s*seri| (?:po )?\d)")
_POWTORZENIA = re.compile(r" x (\d+)(?:-(\d+))?(?![\d%-]|\s*(?:sec|min|m|km|metr\w*|krok\w*|skok\w*|kontakt\w*)\b)")


def _dawka_niejasna(d: str) -> bool:
    """Telefon pokaże z niej mniej serii, niż w niej stoi („3 po 6” to tam jedna), albo
    powtórzenia skleił dyktafon („3 x 810”). Próg z 4021 dawek w planach (2026-12-24):
    bez jednostki powyżej 20 są tylko 25, 30, 35, 40, 45, 50 i 60."""
    from .ui_training import _trk_serie_plan
    if _BEZ_SERII.match(d):
        return False
    serie = _trk_serie_plan({"weeks": {"1": _dawka_na_tydzien(d)}}, 1)[0]
    podane = sum(int(n) for n in _ILE_SERII.findall(d))
    powt = [int(n) for m in _POWTORZENIA.finditer(d) for n in m.groups() if n]
    return (serie < podane or (serie == 1 and not podane)
            or any(n > 60 or (n > 20 and n % 5) for n in powt))


def dawki_do_sprawdzenia(dane: dict) -> list[str]:
    """„linia 5: OHP — 3 x 810” dla dawek, na które trener ma spojrzeć (po rozstrzygnij)."""
    return [f"linia {it['linia']}: {it['nazwa']} — {d}" for tr in dane["treningi"] for it in tr["items"]
            for d in dict.fromkeys(it["dawki_norm"]) if d and _dawka_niejasna(d)]


def _dawka_tekst(w: dict) -> str:
    """Odwrotność _dawka_na_tydzien: {sets_n, reps, intent} → „3 x 8 @ rpe 8”."""
    if not isinstance(w, dict):
        return ""
    s, r, i = (str(w.get("sets_n") or "").strip(), str(w.get("reps") or "").strip(),
               str(w.get("intent") or "").strip())
    d = f"{s} x {r}" if s and r else (r or s)
    return f"{d} @ {i}" if d and i else d


def plan_do_tekstu(plan: dict) -> str:
    """Plan z apki → format dyktanda (ten sam, który czyta parsuj_dyktando).
    Claude dostaje tak kontekst „co zawodnik ma teraz”, a trener może
    poprawić plan słowami zamiast od zera."""
    from .training import ensure_sessions
    sek_na_naglowek = {"Prep": "prep", "Plyo & Power": "plyo", "Main": "main",
                       "Conditioning": "conditioning"}
    linie = [f"plan: {plan.get('athlete', '')} | {plan.get('name', '')} | "
             f"{plan.get('start_date', '')} | {plan.get('weeks', 1)}"
             + (f" | folder: {plan['group']}" if plan.get("group") else "")]
    for s in ensure_sessions(plan):
        linie.append(f"trening: {s.get('title', '')}")
        sek = None
        for it in s.get("items") or []:
            if it.get("section") != sek:
                sek = it.get("section")
                linie.append("prep" if (sek or "").startswith("Prep") else sek_na_naglowek.get(sek, "main"))
            weeks = it.get("weeks") or {}
            n = max([int(k) for k in weeks if str(k).isdigit()] or [0])
            dawki = [_dawka_tekst(weeks.get(str(k), {})) for k in range(1, n + 1)]
            while len(dawki) > 1 and not dawki[-1]:
                dawki.pop()
            pola = [f"{it.get('slot', '')} {it.get('exercise', '')}".strip()] + dawki
            if it.get("tempo"):
                pola.append(f"tempo: {it['tempo']}")
            if it.get("note"):
                pola.append(f"uwagi: {it['note']}")
            linie.append("- " + " | ".join(pola))
    return "\n".join(linie)


# tytuł, który mówi tylko „który to dzień”: „B”, „Trening B”, „Dzień B”, „Day B”
TYLKO_DZIEN = re.compile(r"(?:(?:TRENING|DZIE[NŃ]|DAY)\s+)?([A-Z])")


def klucz_dnia(tytul: str, i: int = 0) -> str:
    """Ten sam dzień pod różnym zapisem: „B” = „Trening B” = „Dzień B” = „Day B”.
    Bez tytułu litera z kolejności, jak na ekranie; własny tytuł małymi literami."""
    t = " ".join((tytul or "").split())
    m = TYLKO_DZIEN.fullmatch(t.upper())
    return m.group(1) if m else t.lower() or chr(65 + i)


def nowy_tytul(sesje: list[dict], zajete=()) -> str:
    """Tytuł nowego dnia: pierwsza litera, której nie pokazuje na ekranie żaden inny dzień,
    zapisana tak, jak plan już je nazywa („Trening C”, „Dzień C”, „Day C” albo „C”). „Main lower”
    też ma literę, z kolejności: bez tego zawodnik widział dwa razy „DAY A” (2026-12-24)."""
    from .training import litera_treningu
    zajete = {litera_treningu(s, i) for i, s in enumerate(sesje)} | set(zajete)
    litera = next(x for x in (litera_treningu({}, i) for i in range(len(zajete) + 1)) if x not in zajete)
    wzor = next((t for t in ((s.get("title") or "").strip() for s in sesje)
                 if TYLKO_DZIEN.fullmatch(t.upper())), "Trening X")
    return wzor[:-1] + litera


def _dodaj_dzien(sesje: list[dict], nowa: dict) -> None:
    """Nowy dzień na koniec planu. Własny tytuł pokazuje literę ze swojego miejsca, więc gdy
    na końcu powtarzałby literę innego dnia („Main lower” po samym „Trening B”), wchodzi
    w ostatnie miejsce, w którym litery się nie powtarzają (2026-12-24)."""
    from .training import litera_treningu

    def powtorzone(ses):
        litery = [litera_treningu(s, i) for i, s in enumerate(ses)]
        return len(litery) - len(set(litery))
    uklad = min(([*sesje[:g], nowa, *sesje[g:]] for g in range(len(sesje), -1, -1)), key=powtorzone)
    if powtorzone(uklad) > powtorzone(sesje):
        raise ValueError(f"trening „{nowa['title']}” miałby na ekranie literę innego dnia — "
                         f"podyktuj „trening: {klucz_dnia(nowy_tytul(sesje))}”")
    sesje[:] = uklad


def _tylko_pewne(dane: dict, prog: float) -> list[str]:
    """Nazwy z Bazy; ValueError, gdy któreś ćwiczenie nie jest rozstrzygnięte."""
    from . import exlib
    nazwy, al, niepewne = [e["name"] for e in exlib.exercises()], aliasy(), []
    for tr in dane["treningi"]:
        rozstrzygnij(tr["items"], nazwy, al)
        niepewne += [it for it in tr["items"] if it["pewnosc"] < prog]
    if niepewne:
        raise ValueError("nierozstrzygnięte nazwy: " + ", ".join(
            f"{it['tekst']!r} (linia {it['linia']})" for it in niepewne))
    return nazwy


def _nowe_dni(dane: dict) -> list[dict]:
    from .training import new_id
    podane = {klucz_dnia(tr["title"]) for tr in dane["treningi"] if tr["title"]}
    sesje: list = []
    for tr in dane["treningi"]:
        _dodaj_dzien(sesje, {
            "id": new_id(), "title": tr["title"] or nowy_tytul(sesje, podane),
            "items": zbuduj_items(tr["items"]), "done_date": "", "plan_date": ""})
    return sesje


def plan_do_pdf(dane: dict, prog: float = 0.999) -> dict:
    """Plan z dyktanda na sam PDF, w apce nic nie powstaje (Filip 2026-12-26: „pytaj mnie, czy PDF,
    czy aplikacja, żeby nie robić bezsensownej roboty”)."""
    _tylko_pewne(dane, prog)
    p = dane["plan"]
    return {"athlete": p["athlete"], "name": p["name"], "weeks": int(p["weeks"] or 4),
            "start_date": p["start"] or date.today().isoformat(), "sessions": _nowe_dni(dane)}


def zapisz_plan(dane: dict, prog: float = 0.999) -> dict:
    """Tworzy plan w bazie apki. Gdy zawodnik ma już plan o tej nazwie,
    DOPISUJE do niego treningi (nowy tytuł = nowy trening; ten sam tytuł =
    podmiana rozpiski, o ile zawodnik nic tam jeszcze nie odhaczył) — tak
    Filip dokłada dzień A do planu, w którym jest już dzień C, bez
    zakładania drugiego planu. Rzuca ValueError, gdy któraś nazwa nie jest
    rozstrzygnięta (pewność < prog) — najpierw popraw plik (`=> Nazwa` albo `!`)."""
    from .shell import _folder, _przypisz_zawodnika
    from .training import create_plan, folder_osoby, litera_treningu, new_id, upsert_plan
    p = dane["plan"]
    p["athlete"] = osoba(p["athlete"])
    if not (p["athlete"] and p["name"]):
        raise ValueError("nagłówek 'plan:' musi mieć zawodnika i nazwę planu")
    nazwy = _tylko_pewne(dane, prog)
    import datetime as _dt
    podane = {klucz_dnia(tr["title"]) for tr in dane["treningi"] if tr["title"]}
    plan = istniejacy_plan(p["athlete"], p["name"])
    if plan is not None:
        from .training import ensure_sessions
        ile = max([n for tr in dane["treningi"] for it in tr["items"]
                   for n, d in enumerate(it["dawki"], 1) if d] or [0])
        if ile > int(plan.get("weeks") or 4):
            raise ValueError(f"dyktando ma dawki na {ile} tyg., a plan „{plan['name']}” ma "
                             f"{int(plan.get('weeks') or 4)} — dodaj tydzień w edytorze albo skróć dawki")
        sesje = ensure_sessions(plan)
        for tr in dane["treningi"]:
            dni = [klucz_dnia(s.get("title"), i) for i, s in enumerate(sesje)]
            # bez nazwy = kolejny wolny dzień; litera z liczby treningów trafiała
            # w istniejący „Trening B” i podmieniała jego rozpiskę (2026-12-24)
            tytul = tr["title"] or nowy_tytul(sesje, podane)
            klucz = klucz_dnia(tytul)
            stara = sesje[dni.index(klucz)] if klucz in dni else None
            if stara is None:
                litery = [litera_treningu(s, i) for i, s in enumerate(sesje)]
                if klucz in litery:
                    wlasny = sesje[litery.index(klucz)]["title"]
                    raise ValueError(f"trening „{tytul}”: literę {klucz} ma już „{wlasny}” — "
                                     f"podyktuj „trening: {wlasny}” albo inną literę")
                _dodaj_dzien(sesje, {"id": new_id(), "title": tytul, "items": zbuduj_items(tr["items"]),
                                     "done_date": "", "plan_date": ""})
            # zakończony trening bez wpisanych serii też jest zrobiony: podmiana zostawiała datę,
            # ocenę i uwagę przy ćwiczeniach, których zawodnik nie robił (2026-12-24)
            elif _ma_wykonanie(stara.get("items")) or any(
                    stara.get(k) for k in ("done_weeks", "ocena_weeks", "uwaga_weeks", "powtorki")):
                raise ValueError(f"trening „{tytul}” ma już wpisy zawodnika — "
                                 "popraw go w edytorze, nie z dyktanda")
            else:
                # znaczniki z apki (strony, nazwa do wpisania) zostają przy tym
                # samym ćwiczeniu — dyktando ich nie zna
                znaczniki = {(o.get("exercise") or "").strip().lower(): o
                             for o in stara.get("items") or []}
                nowe = zbuduj_items(tr["items"])
                for it in nowe:
                    o = znaczniki.get((it.get("exercise") or "").strip().lower()) or {}
                    for f in ("strony", "nazwa_do_wpisania"):
                        if o.get(f):
                            it[f] = True
                stara["items"] = nowe
        plan["sessions"] = sesje
        upsert_plan(plan)
    else:
        start = date.fromisoformat(p["start"]) if p["start"] else date.today()
        sesje = _nowe_dni(dane)  # dni przed create_plan: ono już zapisuje, a odmowa ma nie zostawić pustego planu
        plan = create_plan(p["athlete"], p["name"], start, int(p["weeks"] or 4),
                           group=_folder(p.get("group", "")) or folder_osoby(p["athlete"]))      # „triathlon” to folder „Triathlon”
        plan["created"] = _dt.datetime.now().isoformat(timespec="seconds")
        plan["in_base"] = None
        plan["sessions"] = sesje
        upsert_plan(plan)
    # profil zawodnika — bez niego plan nie pokazuje się w Podopiecznych ani
    # w profilu, do którego zawodnik odklikuje treningi (2026-09-18:
    # plany z dyktanda były niewidoczne na liście podopiecznych)
    _przypisz_zawodnika(plan["athlete"])
    # utrwal potwierdzone dopasowania: „=> Nazwa" i aliasy z dyktanda
    for tr in dane["treningi"]:
        for it in tr["items"]:
            if it["zrodlo"] == "wskazana" and it["tekst"].lower() != it["nazwa"].lower():
                # „=> Broad jump (medium)”, a w Bazie sam „Broad jump”: alias prowadzi do wpisu
                dodaj_alias(it["tekst"], it["nazwa"] if it["nazwa"] in nazwy
                            else intensywnosc(it["nazwa"])[0])
    return plan


def raport(dane: dict) -> str:
    """Tabela do potwierdzenia: co usłyszałem → co wybrałem → pewność → dawki."""
    from . import exlib
    nazwy = [e["name"] for e in exlib.exercises()]
    al = aliasy()
    linie = []
    p = dane["plan"]
    linie.append(f"PLAN: {osoba(p['athlete'])} | {p['name']} | start {p['start'] or 'dziś'} | "
                 f"{p['weeks']} tyg." + (f" | folder {p['group']}" if p['group'] else ""))
    for tr in dane["treningi"]:
        rozstrzygnij(tr["items"], nazwy, al)
        linie.append(f"\nTRENING {tr['title'] or '?'}")
        sek = None
        for it in tr["items"]:
            if it["section"] != sek:
                sek = it["section"]
                linie.append(f"  [{sek}]")
            znak = {"baza": "=", "alias": "≈", "wskazana": "→", "nowe": "+",
                    "podobne": "≈" if it["pewnosc"] >= 0.999 else "?", "brak": "✗", "wskazana-brak": "✗"}[it["zrodlo"]]
            kand = ""
            if it["zrodlo"] == "podobne":
                kand = "   kandydaci: " + ", ".join(f"{n} ({s})" for n, s in it["kandydaci"])
            dawki = " | ".join(d or "·" for d in it["dawki_norm"]) or "—"
            extra = (f"   tempo: {it['tempo']}" if it["tempo"] else "") + \
                    (f"   przerwa: {it['rest']}" if it.get("rest") else "") + \
                    (f"   uwagi: {it['note']}" if it["note"] else "")
            linie.append(f"  {it.get('slot') or ' ':>3} {znak} {it['tekst']:<38} → "
                         f"{it['nazwa']:<38} {it['pewnosc']:.2f}   {dawki}{extra}{kand}")
    linie.append("\nznaki: = w Bazie, ≈ alias albo pewne, → wskazane, + nowe, ? podobne (potwierdź), ✗ brak")
    dawki = dawki_do_sprawdzenia(dane)
    if dawki:
        linie.append("\nsprawdź dawki:\n  " + "\n  ".join(dawki))
    return "\n".join(linie)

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

Kolejny tydzień albo poprawka w planie, który już jest (podopieczny może mieć wpisy):

    plan: Jan Kowalski | GPP 1
    tydzien: 2
    trening: A
    main
    - 1 Back squat | 4x5 rpe 8
    - 2b Pull up | -
    - 3 Front squat | 3x5 rpe 7 | zamiast: Leg press

Pierwsza dawka to Week 2, następna Week 3. Ćwiczenie z pliku dostaje nową dawkę, nowe dochodzi
od Week 2, „-” zdejmuje je od Week 2, `zamiast:` podmienia. Czego w pliku nie ma, zostaje jak było.
Nazwy szukam najpierw w tym dniu planu (wystarczy początek: „Power clean complex”), potem w Bazie.
"""
from __future__ import annotations

import difflib
import hashlib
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
    t = re.sub(r"(?<=\d x)(?=\(|amrap|max)", " ", t, flags=re.I)      # „4 x(2+2)”, „1 xAMRAP”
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
        # powtórzenia inne niż sama liczba („(2+2)”, „5/str”, „do odcinki”, „10 m”) i na końcu RPE
        # albo procent: bez „@” intensywność zostawała w polu powtórzeń (2026-12-29)
        m = re.match(rf"^({_ZAKRES}) x ([^@%]*?[^@%\s,])[\s,]+({_RPE}|{_ZAKRES}\s?%)$", t, flags=re.I)
        if not m or re.search(r"\brpe\b|\s\+\s", m.group(2), re.I):
            return None
        return f"{m.group(1)} x {m.group(2)} @ " + (f"rpe {m.group(4).replace('.', ',')}" if m.group(4) else m.group(3))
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


_INT_OPIS = {"easy": ("60% intencji", "szybki kontakt z ziemią, niska wysokość"),
             "medium": ("80% intencji", "szybki kontakt z ziemią, średnia wysokość"),
             "high": ("max intencja", "jak najszybszy kontakt z ziemią, jak najwyższe odbicie")}


def opis_intensywnosci(nazwa: str) -> str:
    """Zdanie do skoku z „(easy)”, „(medium)” albo „(high)” w nazwie (Filip 2026-12-28: „wyjaśniaj easy, medium
    i high tak, jak było w PDF-ach zawsze”). Deep tier i hamowanie mają być miękko, więc tam sam procent."""
    ile = _INT_OPIS.get(intensywnosc(nazwa or "")[1].strip("()"))
    if not ile:
        return ""
    slowo = intensywnosc(nazwa)[1].strip("()").capitalize()
    miekko = re.search(r"deep tier|decel|landing|\bstick\b", nazwa, re.I)
    return f"{slowo} intensity: {ile[0] if miekko else ', '.join(ile)}."


def uwagi_ze_zdaniem(it: dict) -> str:
    """Uwagi ćwiczenia, a za nimi zdanie o intensywności, jeśli jeszcze go tam nie ma."""
    uw, zd = str(it.get("note") or "").strip(), opis_intensywnosci(it.get("exercise") or "")
    if not zd or re.search(r"\b(?:easy|medium|high) intensity\b", uw, re.I):
        return uw
    return f"{uw}{'' if uw[-1:] in '.!?' else '.'} {zd}" if uw else zd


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


_OD_TYGODNIA = re.compile(r"(?:tydzie[nń]|week)\s*:?\s*(\d{1,2})", re.I)


def parsuj_dyktando(tekst: str) -> dict:
    """Plik dyktanda → {'plan': {...}, 'treningi': [{'title', 'items': [...]}],
    'tygodnie': liczba podana w nagłówku albo 0, 'od_tygodnia': N z linii „tydzien: N” albo 0}.
    Pozycja: {'section','slot','tekst','wskazana','nowe','dawki':[…],'tempo','note'}."""
    plan = {"athlete": "", "name": "", "start": "", "weeks": 4, "group": ""}
    treningi: list[dict] = []
    sekcja = ""
    tygodnie = nagl = od = 0     # podane w nagłówku; linia nagłówka; „tydzien: N”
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
        if m := _OD_TYGODNIA.fullmatch(l):
            od = int(m.group(1))
            if not od or any(t["items"] for t in treningi):
                raise ValueError(f"linia {nr}: „{l}” wpisz raz, przed pierwszym ćwiczeniem (od Week 1 w górę)")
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
                  "nowe": nowe, "dawki": [""] * (od - 1), "tempo": "", "note": "", "linia": nr}
            for p in pola[1:]:
                pl = p.lower()
                if pl.startswith("tempo:"):
                    it["tempo"] = p.split(":", 1)[1].strip()
                elif pl.startswith("uwagi:") or pl.startswith("uwaga:"):
                    it["note"] = p.split(":", 1)[1].strip()
                elif pl.startswith("przerwa:"):
                    it["rest"] = p.split(":", 1)[1].strip()
                elif pl.startswith("zamiast:"):
                    if not od:
                        raise ValueError(f"linia {nr}: „zamiast:” działa z linią „tydzien: N” nad ćwiczeniami")
                    it["zamiast"] = p.split(":", 1)[1].strip()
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
            if any(it["dawki"][:max(od - 1, 0)]):
                raise ValueError(f"linia {nr}: „{nazwa}” ma dawkę na tydzień sprzed Week {od}")
            if tygodnie and ile > tygodnie:
                raise ValueError(f"linia {nr}: „{nazwa}” ma dawki na {ile} tyg., a plan {tygodnie}")
            plan["weeks"] = max(plan["weeks"], ile)
            treningi[-1]["items"].append(it)
            continue
        raise ValueError(f"linia {nr}: nie rozumiem: {linia!r}")
    return {"plan": plan, "treningi": treningi, "tygodnie": tygodnie, "od_tygodnia": od}


# ---------------------------------------------------------------- budowa planu
_ILE_PRZERWY = r"(\d+(?:\s*[-–]\s*\d+)?\s*(?:sekund\w*|sek|sec|s|minut\w*|min)\b\.?)"
_PRZERWA = re.compile(rf"[\s,;]+(?:{_ILE_PRZERWY}\s*przerw\w*|przerw\w*\s*:?\s*{_ILE_PRZERWY})\s*$", re.I)


def _z_dnia(tekst: str, w_dniu: list[str], nazwy: list[str]) -> str:
    """Ćwiczenie, które już stoi w tym dniu planu: ta sama nazwa (także spoza Bazy albo bez „(easy)”) lub skrócona,
    gdy pasuje tylko do jednego: „Power clean complex” → „Power clean complex (hang clean high pull + …)”.
    Pełna nazwa innego wpisu z Bazy zostaje tym wpisem (`nazwy`)."""
    male = lambda t: " ".join((t or "").lower().split())
    rozne = list(dict.fromkeys(w_dniu))
    for rowne in ([n for n in rozne if male(n) == male(tekst)], [n for n in rozne if male(intensywnosc(n)[0]) == male(tekst)]):
        if len(rowne) == 1:
            return rowne[0]
    slowa = set(_tokeny(tekst))
    if not slowa or male(tekst) in {male(n) for n in nazwy}:
        return ""
    pasuja = [n for n in rozne if slowa <= set(_tokeny(n))]
    return pasuja[0] if len(pasuja) == 1 else ""


def cwiczenia_dnia(dane: dict, tr: dict) -> list[str]:
    """Nazwy z treningu, do którego dopisuje „tydzien: N”; [] = nowy dzień albo nowy plan."""
    from .training import ensure_sessions
    if not dane["od_tygodnia"]:
        return []
    try:
        sesje = ensure_sessions(_plan_do_poprawki(dane))
        s = _dzien(sesje, tr["title"]) if tr["title"] else sesje[0] if len(sesje) == 1 else None
    except ValueError:                 # powód odmowy poda popraw_plan
        return []
    return [i.get("exercise") or "" for i in (s or {}).get("items") or []]


def rozstrzygnij(pozycje: list[dict], nazwy: list[str], aliasy_: dict, w_dniu: list[str] = ()) -> list[dict]:
    """Dopisuje do każdej pozycji 'nazwa', 'pewnosc', 'kandydaci', 'zrodlo'. `w_dniu`: ćwiczenia, które już są w tym
    treningu („tydzien: N”) — szukam najpierw wśród nich."""
    for it in pozycje:
        if it.get("nowe"):
            it.update({"nazwa": it["tekst"], "pewnosc": 1.0, "kandydaci": [], "zrodlo": "nowe"})
        elif it.get("wskazana"):
            w = dopasuj_nazwe(it["wskazana"], [*nazwy, *w_dniu])      # też „X (medium)”, gdy w Bazie jest X
            if w["zrodlo"] != "baza":
                it.update({"nazwa": it["wskazana"], "pewnosc": 0.0, "kandydaci": [],
                           "zrodlo": "wskazana-brak"})
            else:
                it.update({"nazwa": w["nazwa"], "pewnosc": 1.0,
                           "kandydaci": [], "zrodlo": "wskazana"})
        elif w_dniu and (jest := _z_dnia(it["tekst"], w_dniu, nazwy)):
            it.update({"nazwa": jest, "pewnosc": 1.0, "kandydaci": [], "zrodlo": "dzien"})
        else:
            it.update(dopasuj_nazwe(it["tekst"], nazwy, aliasy_))
        for i, d in enumerate(it["dawki"]):        # „3x3 rpe 8, 40 sek przerwy”: przerwa ma swoje pole
            m = _PRZERWA.search(d)
            if m and not d.lower().startswith("cluster"):
                it["dawki"][i], it["rest"] = d[:m.start()], it.get("rest") or " ".join(_oczysc(m.group(1) or m.group(2)).split())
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
    """Nowy dzień na swoje miejsce: „Dzień A” podyktowany po „Dzień B” stoi przed nim, bo tak
    ustawiają się zakładki na telefonie (2026-12-29). Własny tytuł idzie na koniec, a że pokazuje
    literę ze swojego miejsca, więc gdy na końcu powtarzałby literę innego dnia („Main lower” po
    samym „Trening B”), w ostatnie miejsce, w którym litery się nie powtarzają (2026-12-24)."""
    from .training import litera_treningu
    klucze = [klucz_dnia(s.get("title"), i) for i, s in enumerate(sesje)]
    k, sama = klucz_dnia(nowa.get("title")), re.compile("[A-Z]").fullmatch
    dalej = [i for i, x in enumerate(klucze) if sama(k) and sama(x) and x > k and (sesje[i].get("title") or "").strip()]

    def powtorzone(ses):
        litery = [litera_treningu(s, i) for i, s in enumerate(ses)]
        return len(litery) - len(set(litery))
    miejsca = [*dalej[:1], *range(len(sesje), -1, -1)]
    uklad = min(([*sesje[:g], nowa, *sesje[g:]] for g in miejsca), key=powtorzone)
    if powtorzone(uklad) > powtorzone(sesje):
        raise ValueError(f"trening „{nowa['title']}” miałby na ekranie literę innego dnia — "
                         f"podyktuj „trening: {klucz_dnia(nowy_tytul(sesje))}”")
    sesje[:] = uklad


def _tylko_pewne(dane: dict, prog: float) -> list[str]:
    """Nazwy z Bazy; ValueError, gdy któreś ćwiczenie nie jest rozstrzygnięte."""
    from . import exlib
    nazwy, al, niepewne = [e["name"] for e in exlib.exercises()], aliasy(), []
    for tr in dane["treningi"]:
        rozstrzygnij(tr["items"], nazwy, al, cwiczenia_dnia(dane, tr))
        niepewne += [it for it in tr["items"] if it["pewnosc"] < prog]
    if niepewne:
        raise ValueError("nierozstrzygnięte nazwy: " + ", ".join(
            f"{it['tekst']!r} (linia {it['linia']})" for it in niepewne))
    return nazwy


def _nowy_numer(dane: dict, *co) -> str:
    """Numer nowego planu albo dnia. Rozpiska z telefonu niesie numer prośby: wysłana drugi raz, bo odpowiedź nie dotarła,
    daje ten sam plan i te same dni, a nie drugie takie same (symulacja 2026-12-31)."""
    from .training import new_id
    prosba = dane["plan"].get("prosba")
    return hashlib.sha1("|".join(map(str, (prosba, *co))).encode()).hexdigest()[:10] if prosba else new_id()


def _nowe_dni(dane: dict) -> list[dict]:
    podane = {klucz_dnia(tr["title"]) for tr in dane["treningi"] if tr["title"]}
    sesje: list = []
    for nr, tr in enumerate(dane["treningi"]):
        _dodaj_dzien(sesje, {
            "id": _nowy_numer(dane, nr, tr["title"]), "title": tr["title"] or nowy_tytul(sesje, podane),
            "items": zbuduj_items(tr["items"]), "done_date": "", "plan_date": ""})
    return sesje


def _dzien(sesje: list[dict], tytul: str) -> dict | None:
    """Trening z planu, którego dotyczy tytuł z dyktanda; None = nowy dzień."""
    from .training import litera_treningu
    dni = [klucz_dnia(s.get("title"), i) for i, s in enumerate(sesje)]
    klucz = klucz_dnia(tytul)
    if klucz in dni:
        return sesje[dni.index(klucz)]
    litery = [litera_treningu(s, i) for i, s in enumerate(sesje)]
    if klucz in litery:
        wlasny = sesje[litery.index(klucz)]["title"]
        raise ValueError(f"trening „{tytul}”: literę {klucz} ma już „{wlasny}” — "
                         f"podyktuj „trening: {wlasny}” albo inną literę")
    return None


def _wyjasnij_intensywnosc(sesje: list[dict], nazwy: set) -> None:
    """Zdanie o easy / medium / high w uwagach ćwiczeń z dyktanda. PDF go nie drukuje, bo ma je w legendzie."""
    for s in sesje:
        for it in s.get("items") or []:
            if it.get("exercise") in nazwy:
                it["note"] = uwagi_ze_zdaniem(it)


def _popraw_cwiczenie(s: dict, it: dict, od: int, ile: int) -> None:
    """Jedna pozycja z dyktanda „tydzien: N” w treningu `s`, który już jest w planie."""
    from .training import _EXEC_FIELDS, item_weeks, normalize_slots, week_params
    items = s["items"]
    gdzie = f"linia {it['linia']}: „{it['nazwa']}”"
    male = lambda t: " ".join((t or "").lower().split())
    kreska = {"sets_n": "", "reps": "-", "intent": "", "rest": ""}

    def zrobiony(x, w):
        return (s.get("done_weeks") or {}).get(str(w)) or any((item_weeks(x).get(str(w)) or {}).get(f) for f in _EXEC_FIELDS)

    def ustaw(x, dawki):
        for w in dawki:
            if zrobiony(x, w):
                raise ValueError(f"{gdzie}: Week {w} ma już wpisy zawodnika, popraw go w edytorze")
        x["weeks"] = {**item_weeks(x), **{str(w): d for w, d in dawki.items()}}

    dawki = {w: _dawka_na_tydzien(d) for w, d in enumerate(it["dawki_norm"], 1) if d}
    stare = None
    if it.get("zamiast"):
        naz = [x.get("exercise") or "" for x in items if male(x.get("exercise")) != male(it["nazwa"])]
        r = dopasuj_nazwe(_z_dnia(it["zamiast"], naz, []) or it["zamiast"], naz, aliasy())
        if r["pewnosc"] < 0.6 or naz.count(r["nazwa"]) != 1:
            raise ValueError(f"{gdzie}: nie wiem, zamiast czego — w treningu są: {', '.join(naz)}")
        stare = next(x for x in items if x.get("exercise") == r["nazwa"])
        if not dawki:                             # sama podmiana: dawki zostają po poprzednim
            dawki = {w: {k: week_params(stare, w).get(k, "") for k in kreska} for w in range(od, ile + 1)
                     if w == od or item_weeks(stare).get(str(w))}
    jest = [x for x in items if male(x.get("exercise")) == male(it["nazwa"])]
    if len(jest) > 1:                             # to samo ćwiczenie dwa razy w dniu: rozstrzyga numer
        jest = [x for x in jest if male(x.get("slot")) == male(it.get("slot"))]
        if len(jest) != 1:
            raise ValueError(f"{gdzie} jest w tym treningu dwa razy — podaj numer, np. „- 2b {it['nazwa']} | …”")
    if jest:
        x = jest[0]
        for w, d in dawki.items():                # przerwy nie podał = zostaje ta, co była
            d["rest"] = it.get("rest") or ("" if d["reps"] == "-" else d["rest"] or week_params(x, w).get("rest", ""))
        ustaw(x, dawki)
        for pole in ("tempo", "note"):
            if it.get(pole):
                x[pole] = it[pole]
    else:
        if not any(d["reps"] != "-" for d in dawki.values()):
            raise ValueError(f"{gdzie}: nie ma go w tym treningu, a nowe ćwiczenie musi mieć dawkę")
        for d in dawki.values():
            d["rest"] = it.get("rest") or d["rest"]
        x = {"section": it["section"], "slot": it.get("slot") or (stare or {}).get("slot", ""), "exercise": it["nazwa"],
             "note": it.get("note", ""), "tempo": it.get("tempo", ""), "weeks": {str(w): d for w, d in dawki.items()}}

        def kolej(y):
            m = re.match(r"\s*(\d+)\s*([a-hA-H]?)", str(y.get("slot") or ""))
            sek = next((i for i, p in enumerate(("Prep", "Plyo", "Main")) if (y.get("section") or "").startswith(p)), 3)
            return sek, *((int(m.group(1)), m.group(2).lower()) if m else (999, ""))
        items.insert(items.index(stare) + 1 if stare else
                     max([i + 1 for i, y in enumerate(items) if kolej(y) <= kolej(x)] or [0]), x)
    if stare:
        ustaw(stare, {od: dict(kreska)})
        for w in [w for w in stare["weeks"] if w.isdigit() and int(w) > od]:
            if zrobiony(stare, w):
                raise ValueError(f"{gdzie}: Week {w} w „{stare['exercise']}” ma już wpisy zawodnika")
            del stare["weeks"][w]
    # zdjęte ze wszystkich tygodni i bez wpisów = nie ma go w planie
    items[:] = [y for y in items if y not in (stare, x) or any(
        any(w.get(f) for f in _EXEC_FIELDS) or w.get("sets_n") or w.get("reps") not in ("-", "", None)
        for w in item_weeks(y).values()) or not item_weeks(y)]
    normalize_slots(items)


def popraw_plan(plan: dict, dane: dict) -> dict:
    """„tydzien: N”: dawki od Week N wchodzą do planu, który już jest; wcześniejsze tygodnie, wpisy zawodnika
    i ćwiczenia, których nie ma w dyktandzie, zostają (2026-12-29: Week 2 po zrobionym Week 1 kończył się odmową).
    Wołać po rozstrzygnięciu nazw; ValueError = nic nie zapisywać."""
    from .training import ensure_sessions
    od, sesje = dane["od_tygodnia"], ensure_sessions(plan)
    ile = max([od, int(plan.get("weeks") or 1), dane["tygodnie"]]
              + [n for t in dane["treningi"] for it in t["items"] for n, d in enumerate(it["dawki"], 1) if d])
    for nr, t in enumerate(dane["treningi"]):
        if not t["title"] and len(sesje) != 1:
            raise ValueError("dopisz nad ćwiczeniami, który to trening, np. „trening: A”")
        s = _dzien(sesje, t["title"]) if t["title"] else sesje[0]
        if s is None:
            _dodaj_dzien(sesje, {"id": _nowy_numer(dane, nr, t["title"]), "title": t["title"], "items": zbuduj_items(t["items"]),
                                 "done_date": "", "plan_date": ""})
            continue
        for it in t["items"]:
            _popraw_cwiczenie(s, it, od, ile)
    plan["sessions"], plan["weeks"] = sesje, ile
    return plan


def _plan_do_poprawki(dane: dict) -> dict:
    p = dane["plan"]
    plan = istniejacy_plan(osoba(p["athlete"]), p["name"])
    if plan is None:
        from .training import get_plans
        ma = ", ".join(f"„{x['name']}”" for x in get_plans(osoba(p["athlete"]))) or "żadnego"
        raise ValueError(f"„tydzien: {dane['od_tygodnia']}” dopisuje do planu, który już jest, a {p['athlete']} "
                         f"nie ma planu „{p['name']}” (ma: {ma})")
    return plan


def plan_do_pdf(dane: dict, prog: float = 0.999) -> dict:
    """Plan z dyktanda na sam PDF, w apce nic nie powstaje (Filip 2026-12-26: „pytaj mnie, czy PDF,
    czy aplikacja, żeby nie robić bezsensownej roboty”)."""
    _tylko_pewne(dane, prog)
    if dane["od_tygodnia"]:
        return popraw_plan(_plan_do_poprawki(dane), dane)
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
    from .training import folder_osoby, upsert_plan
    p = dane["plan"]
    p["athlete"] = osoba(p["athlete"])
    if not (p["athlete"] and p["name"]):
        raise ValueError("nagłówek 'plan:' musi mieć zawodnika i nazwę planu")
    nazwy = _tylko_pewne(dane, prog)
    if dane["od_tygodnia"]:
        plan = popraw_plan(_plan_do_poprawki(dane), dane)
        _wyjasnij_intensywnosc(plan["sessions"], {it["nazwa"] for tr in dane["treningi"] for it in tr["items"]})
        upsert_plan(plan)
        _utrwal_aliasy(dane, nazwy)
        return plan
    import datetime as _dt
    podane = {klucz_dnia(tr["title"]) for tr in dane["treningi"] if tr["title"]}
    plan = istniejacy_plan(p["athlete"], p["name"])
    if plan is not None:
        from .training import ensure_sessions
        ile = max([n for tr in dane["treningi"] for it in tr["items"]
                   for n, d in enumerate(it["dawki"], 1) if d] or [0])
        if ile > int(plan.get("weeks") or 4):
            raise ValueError(f"dyktando ma dawki na {ile} tyg., a plan „{plan['name']}” ma "
                             f"{int(plan.get('weeks') or 4)} — kolejny tydzień dopisuje linia „tydzien: {ile}”")
        sesje = ensure_sessions(plan)
        for nr, tr in enumerate(dane["treningi"]):
            # bez nazwy = kolejny wolny dzień; litera z liczby treningów trafiała
            # w istniejący „Trening B” i podmieniała jego rozpiskę (2026-12-24)
            tytul = tr["title"] or nowy_tytul(sesje, podane)
            sid = _nowy_numer(dane, nr, tr["title"])
            stara = _dzien(sesje, tytul) or next((s for s in sesje if s.get("id") == sid), None)
            if stara is None:
                _dodaj_dzien(sesje, {"id": sid, "title": tytul, "items": zbuduj_items(tr["items"]),
                                     "done_date": "", "plan_date": ""})
            # zakończony trening bez wpisanych serii też jest zrobiony: podmiana zostawiała datę,
            # ocenę i uwagę przy ćwiczeniach, których zawodnik nie robił (2026-12-24)
            elif _ma_wykonanie(stara.get("items")) or any(
                    stara.get(k) for k in ("done_weeks", "ocena_weeks", "uwaga_weeks", "powtorki")):
                raise ValueError(f"trening „{tytul}” ma już wpisy zawodnika — kolejny tydzień "
                                 "dopisuje linia „tydzien: N”, a zrobiony popraw w edytorze")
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
        _wyjasnij_intensywnosc(sesje, {it["nazwa"] for tr in dane["treningi"] for it in tr["items"]})
        upsert_plan(plan)
    else:
        start = date.fromisoformat(p["start"]) if p["start"] else date.today()
        sesje = _nowe_dni(dane)
        _wyjasnij_intensywnosc(sesje, {it["nazwa"] for tr in dane["treningi"] for it in tr["items"]})
        plan = {"id": _nowy_numer(dane, p["name"]), "athlete": p["athlete"], "name": p["name"],      # z nazwą: inna rozpiska nie zastąpi planu z poprzedniej próby
                "group": _folder(p.get("group", "")) or folder_osoby(p["athlete"]),      # „triathlon” to folder „Triathlon”
                "created": _dt.datetime.now().isoformat(timespec="seconds"), "start_date": start.isoformat(),
                "weeks": int(p["weeks"] or 4), "sessions": sesje, "in_base": None}
        upsert_plan(plan)                      # jednym zapisem: plan nie stoi ani chwili pusty
    # profil zawodnika — bez niego plan nie pokazuje się w Podopiecznych ani
    # w profilu, do którego zawodnik odklikuje treningi (2026-09-18:
    # plany z dyktanda były niewidoczne na liście podopiecznych)
    _przypisz_zawodnika(plan["athlete"])
    _utrwal_aliasy(dane, nazwy)
    return plan


def _utrwal_aliasy(dane: dict, nazwy: list[str]) -> None:
    """Potwierdzone dopasowania („=> Nazwa") trafiają do aliasów."""
    for tr in dane["treningi"]:
        for it in tr["items"]:
            # „=> Broad jump (medium)”, a w Bazie sam „Broad jump”: alias prowadzi do wpisu
            wpis = it["nazwa"] if it["nazwa"] in nazwy else intensywnosc(it["nazwa"])[0]
            if it["zrodlo"] == "wskazana" and it["tekst"].lower() != it["nazwa"].lower() \
                    and wpis in {*nazwy, *(intensywnosc(n)[0] for n in nazwy)}:       # ćwiczenie tylko z planu nie ma wpisu
                dodaj_alias(it["tekst"], wpis)


def numery_dwa_razy(items: list[dict], od: int, do: int) -> list[str]:
    """„Week 2: numer 3 mają Leg press i Front squat” — dopisane ćwiczenie dostało zajęty numer. Prep numerów nie pokazuje."""
    from .training import poza_tygodniem
    linie = []
    for w in range(od, do + 1):
        kto: dict = {}
        for x in items:
            if x.get("section") != "Prep" and str(x.get("slot") or "").strip() and not poza_tygodniem(x, w):
                kto.setdefault((x.get("section"), str(x["slot"]).strip().lower()), []).append(x.get("exercise") or "")
        linie += [f"Week {w}: numer {n} mają {' i '.join(k)}" for (_, n), k in kto.items() if len(k) > 1]
    return linie


def superserie_rozne(items: list[dict], od: int, do: int) -> list[str]:
    """„Week 2: 2a 3 serie, 2b 4 serie” — superseria, w której ktoś na telefonie skończy wcześniej."""
    from .training import poza_tygodniem
    from .ui_training import _trk_serie_plan
    grupy: dict = {}
    for it in items:
        m = re.match(r"\s*(\d+)\s*[a-hA-H]", str(it.get("slot") or ""))
        if m:
            grupy.setdefault((it.get("section"), m.group(1)), []).append(it)
    linie = []
    for g in grupy.values():
        for w in range(od, do + 1):
            ile = [(x["slot"], _trk_serie_plan(x, w)[0]) for x in g if not poza_tygodniem(x, w)]
            if len({n for _, n in ile}) > 1:
                linie.append(f"Week {w}: " + ", ".join(f"{s} — {n}" for s, n in ile) + " serii")
    return linie


def bez_filmu(nazwy: list[str]) -> list[str]:
    """Ćwiczenia bez filmu i podobne wpisy z Bazy, które film mają, z planem, w którym były ostatnio
    (Filip 2026-12-28: „powinno do wszystkiego być”, „ostatnio dawałem” — film leżał pod inną nazwą)."""
    from . import exlib
    from .training import ensure_sessions, get_all_plans
    mapa, linie, gdzie = exlib.url_map(), [], {}
    brak = [n for n in dict.fromkeys(nazwy) if not exlib.film(mapa, n)]
    if not brak:
        return []
    for p in sorted(get_all_plans(), key=lambda p: p.get("start_date") or "", reverse=True):
        for s in ensure_sessions(p):
            for it in s.get("items") or []:
                gdzie.setdefault((it.get("exercise") or "").strip().lower(), p.get("name") or "")
    filmy = [e["name"] for e in exlib.exercises() if exlib.film(mapa, e["name"])]
    for n in brak:
        rdzen = intensywnosc(n)[0]
        podobne = sorted(((x, _podobienstwo(rdzen, x)) for x in filmy), key=lambda t: -t[1])[:5]
        linie.append(n + ("" if not podobne or podobne[0][1] < .3 else "   podobne z filmem: " + ", ".join(
            x + (f" (ostatnio {gdzie[x.lower()]})" if gdzie.get(x.lower()) else "") for x, o in podobne if o >= .3)))
    return linie


def _podobne_w_dniu(dane: dict) -> list[str]:
    """„tydzien: N” dopisuje ćwiczenie, a w tym dniu stoi już takie z tymi samymi słowami: „Bench press” obok „Paused bench press”."""
    linie = []
    for tr in dane["treningi"]:
        w_dniu = cwiczenia_dnia(dane, tr)
        ruszone = {it["nazwa"] for it in tr["items"]} | {_z_dnia(it.get("zamiast") or "", w_dniu, []) for it in tr["items"]}
        for it in tr["items"]:
            a = set(_tokeny(it["nazwa"]))
            jest = [n for n in dict.fromkeys(w_dniu) if n not in ruszone and (b := set(_tokeny(n))) and (a <= b or b <= a)]
            if jest and it["nazwa"] not in w_dniu:
                linie.append(f"{tr['title'] or 'trening'}: {it['nazwa']} wejdzie jako nowe, a w tym dniu stoi już {', '.join(jest)}")
    return linie


def raport_zmian(przed: dict, po: dict, dane: dict) -> str:
    """Co się zmieni w planie, który już jest: dawka z poprzedniego tygodnia → od Week N, dzień po dniu."""
    from .training import ensure_sessions, nazwa_dnia, poza_tygodniem, week_params
    od, do = dane["od_tygodnia"], max([dane["od_tygodnia"]] + [n for t in dane["treningi"] for it in t["items"]
                                                             for n, d in enumerate(it["dawki"], 1) if d])
    tyg = [w for w in range(max(od - 1, 1), do + 1)]
    male = lambda t: " ".join((t or "").lower().split())

    def dawka(it, w):
        return "nie ma" if poza_tygodniem(it, w) else _dawka_tekst(week_params(it, w)) or "bez dawki"
    ile = [int(p.get("weeks") or 1) for p in (przed, po)]
    linie = [f"PO ZMIANIE („{po.get('name')}”, " + (f"{ile[0]} → {ile[1]} tyg." if ile[0] != ile[1] else f"{ile[1]} tyg.") + ")"]
    stare = {s["id"]: {(male(i.get("exercise")), male(i.get("slot"))): i for i in s.get("items") or []}
             for s in ensure_sessions(przed)}
    for nr, s in enumerate(ensure_sessions(po)):
        mial, wiersze, ruszone = stare.get(s["id"]), [], False
        for it in s.get("items") or []:
            byl = (mial or {}).get((male(it.get("exercise")), male(it.get("slot")))) or next(
                (i for (n, _), i in (mial or {}).items() if n == male(it.get("exercise"))), None)
            tak = byl is None or any(dawka(byl, w) != dawka(it, w) for w in range(od, do + 1)) \
                or any((byl.get(p) or "") != (it.get(p) or "") for p in ("note", "tempo"))
            ruszone |= tak
            dopisek = "".join(f"   {t}: {it.get(p)}" for p, t in (("tempo", "tempo"), ("note", "uwagi"))
                              if it.get(p) and (byl is None or (byl.get(p) or "") != it[p]))
            wiersze.append(f"  {'*' if tak else ' '} {it.get('slot') or '':>3} {it.get('exercise', ''):<44} "
                           + " | ".join(f"W{w}: {dawka(it, w)}" for w in tyg) + dopisek)
        linie.append(f"\n{nazwa_dnia(s, nr)}" + (" — NOWY DZIEŃ" if mial is None else "" if ruszone else
                                                 f": bez zmian, w Week {od} dawki jak wcześniej"))
        linie += wiersze if ruszone or mial is None else []
    return "\n".join(linie) + "\n\n* = zmienione; reszta zostaje, jak była"


def raport(dane: dict) -> str:
    """Tabela do potwierdzenia: co usłyszałem → co wybrałem → pewność → dawki."""
    from . import exlib
    nazwy = [e["name"] for e in exlib.exercises()]
    al = aliasy()
    linie = []
    p = dane["plan"]
    if dane["od_tygodnia"]:
        linie.append(f"DOPISUJĘ OD WEEK {dane['od_tygodnia']}: {osoba(p['athlete'])} | {p['name']}")
    else:
        linie.append(f"PLAN: {osoba(p['athlete'])} | {p['name']} | start {p['start'] or 'dziś'} | "
                     f"{p['weeks']} tyg." + (f" | folder {p['group']}" if p['group'] else ""))
    for tr in dane["treningi"]:
        rozstrzygnij(tr["items"], nazwy, al, cwiczenia_dnia(dane, tr))
        linie.append(f"\nTRENING {tr['title'] or '?'}")
        sek = None
        for it in tr["items"]:
            if it["section"] != sek:
                sek = it["section"]
                linie.append(f"  [{sek}]")
            znak = {"baza": "=", "dzien": "=", "alias": "≈", "wskazana": "→", "nowe": "+",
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
    linie.append("\nznaki: = w Bazie" + (" albo w tym dniu planu" if dane["od_tygodnia"] else "")
                 + ", ≈ alias albo pewne, → wskazane, + nowe, ? podobne (potwierdź), ✗ brak")
    dawki = dawki_do_sprawdzenia(dane)
    if dawki:
        linie.append("\nsprawdź dawki:\n  " + "\n  ".join(dawki))
    podobne = _podobne_w_dniu(dane)
    if podobne:
        linie.append("\nto samo ćwiczenie?\n  " + "\n  ".join(podobne))
    dni = [(tr["title"] or "?", zbuduj_items(tr["items"])) for tr in dane["treningi"]]
    if dane["od_tygodnia"] and all(it["pewnosc"] >= 0.999 for tr in dane["treningi"] for it in tr["items"]):
        try:
            przed = _plan_do_poprawki(dane)
            po = popraw_plan(json.loads(json.dumps(przed)), dane)
        except ValueError as e:
            return "\n".join([*linie, f"\nNIE ZAPISZĘ: {e}"])
        linie.append("\n" + raport_zmian(przed, po, dane))
        dni = [(s.get("title") or "?", s.get("items") or []) for s in po["sessions"]]
    ile = max([dane["od_tygodnia"] or 1] + [n for tr in dane["treningi"] for it in tr["items"]
                                            for n, d in enumerate(it["dawki"], 1) if d])
    zajete = [f"{t}, {x}" for t, items in dni for x in numery_dwa_razy(items, dane["od_tygodnia"] or 1, ile)]
    if zajete:
        linie.append("\nten sam numer dwa razy:\n  " + "\n  ".join(zajete))
    rozne = [f"{t}, {x}" for t, items in dni for x in superserie_rozne(items, dane["od_tygodnia"] or 1, ile)]
    if rozne:
        linie.append("\nsuperserie z różną liczbą serii:\n  " + "\n  ".join(rozne))
    filmy = bez_filmu([it["nazwa"] for tr in dane["treningi"] for it in tr["items"]])
    if filmy:
        linie.append("\nbez filmu:\n  " + "\n  ".join(filmy))
    return "\n".join(linie)

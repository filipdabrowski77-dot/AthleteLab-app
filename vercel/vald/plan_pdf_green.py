# -*- coding: utf-8 -*-
"""Plan treningowy → PDF (A4 poziomo, jeden dzień = dokładnie jedna strona).

Linki do filmów są klikalne bezpośrednio w PDF-ie — bez kroku „drukuj do PDF".
Dzień, który nie mieści się w pełnym rozmiarze, jest automatycznie skalowany
w dół aż wejdzie na stronę — zamiast przelewać się na następną.

Wywołanie z pliku danych:
    python3 plan_pdf.py _dane.py wyjscie.pdf "Imię Nazwisko" "GPP 1 · 01.08–28.08.2026"

Plik danych definiuje DNI i L. Struktura dnia:
    {'nr','tytul'?,'wstep'?,'legenda'?, 'bloki':[{'t', 'prosty'?, 'w':[
        {'nr','cw','uw','tempo'?,'tyg':[t1,t2,t3,t4],'rest'}]}]}
Blok z 'prosty': True dostaje układ Ćwiczenie | Serie × powtórzenia | Film
(gdy wiersze mają 'dawka': Ćwiczenie | Serie × powtórzenia | Uwagi | Film).
Kolumna TEMPO pojawia się tylko w blokach, w których któryś wiersz ją ma.
"""
import os
import re
import sys
from datetime import date, timedelta

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, PageBreak,
                                PageTemplate, Paragraph, Spacer, Table,
                                TableStyle)

# Wbudowana Helvetica nie ma polskich znaków — bez zarejestrowanego TTF
# ą/ć/ę/ł/ń/ś/ź/ż wychodzą w PDF-ie jako czarne kwadraty. Stąd twardy wymóg.
# Kolejność jest celowa: Arial to wygląd, który Filip zna z Maca, Liberation
# Sans ma identyczne metryki (Linux w chmurze — patrz packages.txt), DejaVu
# jest na każdym Debianie jako ostatnia deska ratunku.
KATALOGI = ['/System/Library/Fonts/Supplemental', '/Library/Fonts',
            os.path.expanduser('~/Library/Fonts'),
            '/usr/share/fonts/truetype/liberation',
            '/usr/share/fonts/truetype/liberation2',
            '/usr/share/fonts/truetype/msttcorefonts',
            '/usr/share/fonts/truetype/dejavu']
RODZINY = [('Arial.ttf', 'Arial Bold.ttf'),
           ('LiberationSans-Regular.ttf', 'LiberationSans-Bold.ttf'),
           ('DejaVuSans.ttf', 'DejaVuSans-Bold.ttf'),
           ('Verdana.ttf', 'Verdana Bold.ttf'),
           ('Tahoma.ttf', 'Tahoma Bold.ttf')]


def znajdz_rodzine(katalogi=None, rodziny=None):
    """Pierwsza para (zwykła, pogrubiona) TTF, która leży na dysku."""
    for zwykla, pogrubiona in (rodziny if rodziny is not None else RODZINY):
        for kat in (katalogi if katalogi is not None else KATALOGI):
            pz, pp = os.path.join(kat, zwykla), os.path.join(kat, pogrubiona)
            if os.path.exists(pz) and os.path.exists(pp):
                return pz, pp
    return None


_para = znajdz_rodzine()
if _para is None:
    # RuntimeError, nie sys.exit: sys.exit rzuca SystemExit (BaseException),
    # którego `except Exception` w apce NIE łapał — w chmurze (brak Ariala)
    # gasiło to cały render Streamlita zamiast pokazać komunikat.
    raise RuntimeError(
        'brak czcionki TTF z polskimi znakami (Arial / Liberation Sans / '
        'DejaVu) — PDF miałby kwadraty zamiast ą/ć/ę')
pdfmetrics.registerFont(TTFont('Plan', _para[0]))
pdfmetrics.registerFont(TTFont('Plan-B', _para[1]))
# bez rodziny <b> w tekście nie robiło nic — nagłówki notatek były zwykłe
pdfmetrics.registerFontFamily('Plan', normal='Plan', bold='Plan-B',
                              italic='Plan', boldItalic='Plan-B')
F, FB = 'Plan', 'Plan-B'

CZERN = colors.HexColor('#1A1A1A')
SZARY = colors.HexColor('#555555')
# Zieleń jak w oryginalnych planach — akcent, nie tło całości.
ZIELEN = colors.HexColor('#7B9A57')
ZIELEN_CIEMNA = colors.HexColor('#5C7540')
ZIELEN_JASNA = colors.HexColor('#A6BE82')
JASNY = colors.HexColor('#EFF4E4')
LINIA = colors.HexColor('#E2E7D8')
PASEK = colors.HexColor('#F8FAF3')


class Style:
    """Komplet stylów przeskalowany współczynnikiem s (1.0 = rozmiar bazowy)."""

    def __init__(self, s=1.0):
        self.s = s

        def ps(nazwa, font, rozmiar, interlinia, kolor, **kw):
            return ParagraphStyle(nazwa, fontName=font, fontSize=rozmiar * s,
                                  leading=interlinia * s, textColor=kolor, **kw)

        self.tekst = ps('t', F, 7.6, 9.4, CZERN)
        self.cw = ps('cw', FB, 7.8, 9.6, CZERN)
        self.uw = ps('uw', F, 6.8, 8.4, SZARY)
        self.hdr = ps('h', FB, 6.3, 8, ZIELEN_CIEMNA, alignment=1)
        self.hdr_l = ParagraphStyle('hl', parent=self.hdr, alignment=0)
        self.srodek = ParagraphStyle('c', parent=self.tekst, alignment=1)
        self.nr = ParagraphStyle('n', parent=self.cw, alignment=1)
        self.rest = ParagraphStyle('r', parent=self.uw, alignment=1)
        self.wstep = ps('w', F, 7.6, 10.4, colors.HexColor('#333333'))
        self.film = ps('f', FB, 7.2, 9, ZIELEN_CIEMNA, alignment=1)
        self.dzien = ps('d', FB, 21, 24, CZERN)
        self.kto = ps('k', FB, 9, 11, CZERN, alignment=2)
        self.okres = ps('o', F, 7.5, 9.5, SZARY, alignment=2)
        self.lege = ps('lg', F, 7.2, 9.2, colors.HexColor('#3F4636'))
        self.blok = ps('b', FB, 7.6, 9.4, colors.white)
        self.tygodnie = []
        self.n_tyg = 4
        self.pad = max(1.5, 4 * s)          # odstęp w komórkach tabeli
        self.rowne = True                   # równa wysokość wierszy w bloku
        self.przerwa = max(3.0, 9 * s)      # odstęp między blokami


class _Superset(Flowable):
    """Pionowy napis SUPERSET z kreską przy parze w Plyo — numerów tam nie
    drukujemy, więc bez niego nie widać, że to para (Filip 2026-10-07)."""

    def __init__(self, s, wys=0.0):
        super().__init__()
        self.s, self.wys = s, wys

    def wrap(self, szer, _wys):
        return szer, self.wys

    def draw(self):
        c = self.canv
        c.setFillColor(ZIELEN_CIEMNA)
        c.setStrokeColor(ZIELEN_CIEMNA)
        c.setLineWidth(1.1)
        c.line(17, 2, 17, self.wys - 2)
        roz = 6 * self.s                       # nie wyżej niż dwa wiersze pary
        roz *= min(1, (self.wys - 5) / pdfmetrics.stringWidth('SUPERSET', FB, roz))
        c.setFont(FB, roz)
        c.rotate(90)
        c.drawCentredString(self.wys / 2, -13, 'SUPERSET')


def _elementy_dnia(d, W, linki, S):
    """Buduje flowables jednego dnia."""
    el = []

    lewa = [Paragraph(d['nr'], S.dzien)]
    prawa = [Paragraph(S.zawodnik, S.kto)] if S.zawodnik else []
    if S.okres_txt:
        prawa.append(Paragraph(S.okres_txt, S.okres))
    nag = Table([[lewa, prawa or '']], colWidths=[W * .62, W * .38])
    nag.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
        ('LINEBELOW', (0, 0), (-1, -1), 1.6, ZIELEN),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5 * S.s),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0)]))
    el += [nag, Spacer(1, 6 * S.s)]

    legenda = d.get('legenda') or []
    if d.get('wstep') or legenda:
        tresc = []
        if d.get('wstep'):
            tresc.append(Paragraph(d['wstep'], S.wstep))
        # Legenda w kolumnach — pionowa lista RPE zjadała trzecią część strony.
        for grupa in legenda:
            # wariant TABELA: siatka z kolorowanym tłem komórek
            # (skala RPE — gradient od czerwieni przy 10 do jasnego przy 1-4)
            spec = grupa.get('tabela')
            if spec:
                wt = spec['wiersze']
                bg = spec.get('bg') or []
                ncol = len(wt[0])
                par = ncol // 2
                szer = float(grupa.get('szer', 1.0))
                frac = spec.get('kolw')
                if frac:
                    colw = [W * szer * f for f in frac]
                    skala = 1.0
                else:
                    colw = [W * .045, W * .275] * par if ncol % 2 == 0 \
                        else [W / ncol] * ncol
                    skala = (W * szer - 18) / sum(colw)
                colw = [c * skala for c in colw]
                dane_t = [[Paragraph(str(c), S.lege) for c in row]
                          for row in wt]
                t = Table(dane_t, colWidths=colw)
                cmds = [('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('TOPPADDING', (0, 0), (-1, -1), 2),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                        ('LEFTPADDING', (0, 0), (-1, -1), 5),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
                        ('GRID', (0, 0), (-1, -1), 0.5, colors.white)]
                for sp in (spec.get('span') or []):
                    cmds.append(('SPAN', tuple(sp[0]), tuple(sp[1])))
                for r, rowbg in enumerate(bg):
                    for c, hx in enumerate(rowbg):
                        if hx:
                            cmds.append(('BACKGROUND', (c, r), (c, r),
                                         colors.HexColor(hx)))
                t.setStyle(TableStyle(cmds))
                lewo = [Paragraph(f'<b>{grupa["tytul"]}</b>', S.lege), t]
                obok = grupa.get('obok') or []
                if obok:
                    # tabelka RPE po lewej, wskazówki tuż obok po prawej;
                    # element może być tekstem, własną mini-tabelką albo
                    # LISTĄ mini-tabelek — wtedy stają w jednym rzędzie
                    # (movement prep i conditioning ramię w ramię)
                    # dokładna szerokość treści prawej komórki (szerokość
                    # kolumny − 8 − lewy padding 14 − prawy 8); „− 0,02·W” było za
                    # mało i tabelka intensywności wystawała 6 pt za ramkę
                    szer_prawej = W * (1 - float(grupa.get('szer', .62))) - 8 - 14 - 8

                    def _mini(linia, szer_dost):
                        mt = linia['tabela']
                        mw = [szer_dost * f
                              for f in mt.get('kolw', [.22, .78])]
                        md = [[Paragraph(str(c), S.lege) for c in row]
                              for row in mt['wiersze']]
                        mtab = Table(md, colWidths=mw)
                        mc = [('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                              ('TOPPADDING', (0, 0), (-1, -1), 2),
                              ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                              ('LEFTPADDING', (0, 0), (-1, -1), 5),
                              ('RIGHTPADDING', (0, 0), (-1, -1), 5),
                              ('GRID', (0, 0), (-1, -1), 0.5, colors.white)]
                        for r2, rb in enumerate(mt.get('bg') or []):
                            for c2, hx2 in enumerate(rb):
                                if hx2:
                                    mc.append(('BACKGROUND', (c2, r2),
                                               (c2, r2),
                                               colors.HexColor(hx2)))
                        mtab.setStyle(TableStyle(mc))
                        czesci = []
                        if linia.get('tytul'):
                            czesci.append(Paragraph(
                                f"<b>{linia['tytul']}</b>", S.lege))
                        czesci.append(mtab)
                        return czesci

                    prawo = []
                    for j, linia in enumerate(obok):
                        if j:
                            prawo.append(Spacer(1, (6 if isinstance(linia, dict) else 3) * S.s))
                        if isinstance(linia, (list, tuple)):
                            # rząd mini-tabelek: szerokości wg 'udzial'
                            ud = [float(x.get('udzial', 1 / len(linia)))
                                  for x in linia]
                            suma = sum(ud) or 1.0
                            kolw = [szer_prawej * (u / suma) - 4 for u in ud]
                            kom = [_mini(x, kolw[i])
                                   for i, x in enumerate(linia)]
                            rzad = Table([kom],
                                         colWidths=[c + 4 for c in kolw])
                            rzad.setStyle(TableStyle([
                                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                ('RIGHTPADDING', (0, 0), (-2, -1), 4),
                                ('RIGHTPADDING', (-1, 0), (-1, -1), 0),
                                ('TOPPADDING', (0, 0), (-1, -1), 0),
                                ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
                            prawo.append(rzad)
                            continue
                        if isinstance(linia, dict):
                            prawo += _mini(linia, szer_prawej)
                            continue
                        prawo.append(Paragraph(linia, S.lege))
                    zew = Table([[lewo, prawo]],
                                colWidths=[W * float(grupa.get('szer', .62)),
                                           W * (1 - float(
                                               grupa.get('szer', .62))) - 8])
                    zew.setStyle(TableStyle([
                        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                        ('LEFTPADDING', (0, 0), (0, -1), 0),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                        ('LEFTPADDING', (1, 0), (1, -1), 14),
                        ('RIGHTPADDING', (1, 0), (1, -1), 8),
                        ('TOPPADDING', (0, 0), (-1, -1), 0),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
                    tresc += [Spacer(1, 3 * S.s), zew]
                else:
                    tresc += [Spacer(1, 3 * S.s)] + lewo
                continue
            poz = grupa.get('pozycje') or []
            if not poz:
                continue
            n = grupa.get('kolumny', 3)
            wierszy = -(-len(poz) // n)
            siatka = [[poz[k * wierszy + i] if k * wierszy + i < len(poz) else ''
                       for k in range(n)] for i in range(wierszy)]
            tab = Table([[Paragraph(c, S.lege) for c in r] for r in siatka],
                        colWidths=[(W - 16) / n] * n)
            tab.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
                ('LEFTPADDING', (0, 0), (0, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 6)]))
            tresc += [Spacer(1, 3 * S.s), Paragraph(f'<b>{grupa["tytul"]}</b>', S.lege), tab]
        ws = Table([[tresc]], colWidths=[W])
        ws.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), JASNY),
            ('LINEBEFORE', (0, 0), (0, -1), 2.6, ZIELEN),
            ('LEFTPADDING', (0, 0), (-1, -1), 8), ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 5 * S.s),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5 * S.s)]))
        el += [ws, Spacer(1, 8 * S.s)]

    def wpisz(tekst, styl, szer):
        """Paragraf zmieszczony w jednej linii — długi tekst dostaje mniejszy
        stopień pisma zamiast zawijać się i podnosić wysokość CAŁEJ siatki."""
        tekst = tekst or ''
        czysty = re.sub(r'<[^>]+>', '', tekst)
        if not czysty:
            return Paragraph(tekst, styl)
        potrzeba = pdfmetrics.stringWidth(czysty, styl.fontName, styl.fontSize)
        dost = szer - 10
        if potrzeba <= dost:
            return Paragraph(tekst, styl)
        wsp = max(0.76, dost / potrzeba)
        maly = ParagraphStyle('x', parent=styl, fontSize=styl.fontSize * wsp,
                              leading=styl.leading * wsp)
        return Paragraph(tekst, maly)

    def przy_plusie(t, szer):
        """„top set 1×4 @ rpe 8 + 2×4 @ rpe 7": druga linia zaczyna się od
        całej serii, a nie od samego „rpe 7"."""
        cz = t.split(' + ')
        if len(cz) < 2 or any(pdfmetrics.stringWidth(
                re.sub(r'&\w+;', 'x', c) + ' +', F, S.srodek.fontSize) > szer - 11 for c in cz):
            return t
        return '\u00a0+ '.join(c.replace(' ', '\u00a0') for c in cz)

    def film(cw, jawny=None):
        url = jawny if jawny is not None else linki.get(cw)
        if not url:
            return Paragraph('<font color="#CCCCCC">-</font>', S.srodek)
        return Paragraph(f'<link href="{url}"><u>FILM</u></link>', S.film)

    zwykle = [x for b in d['bloki'] if not b.get('prosty') for x in b['w']]
    kolumny_dnia = (any(x.get('tempo') for x in zwykle), any(x.get('rest') for x in zwykle))

    def na_jeden_tydzien():
        """Kolumny kartki na jeden tydzień: na miarę treści, nie całej strony
        (Filip 2026-12-27: „żeby nie była taka szeroka, bo jest dużo przestrzeni
        wolnej"). Bloki dnia kończą się w tym samym miejscu, a uwaga, która nie
        mieści się na stronie, łamie się jak dotąd. Zwraca (Main i Plyo, prep)."""
        def naj(wiersze, pole, styl):
            return max([pdfmetrics.stringWidth(
                re.sub(r'<[^>]+>', '', re.sub(r'&\w+;', 'x', x.get(pole) or '')),
                styl.fontName, styl.fontSize) + 11 for x in wiersze] or [0])
        ma_tempo, ma_rest = kolumny_dnia
        proste = [x for b in d['bloki'] if b.get('prosty') for x in b['w']]
        tempo = W * .13 if ma_tempo else 0
        # blok bez tempa (Plyo) ma na uwagi także miejsce kolumny TEMPO
        uwagi = max([W * .075] + [
            naj(b['w'], 'uw', S.uw) - (0 if any(x.get('tempo') for x in b['w']) else tempo)
            for b in d['bloki'] if not b.get('prosty')])
        glowne = [W * .035, min(W * .30, max(W * .175, naj(zwykle, 'cw', S.cw))), uwagi]
        glowne += ([tempo] if ma_tempo else []) + [W * .17]
        glowne += ([W * .075] if ma_rest else []) + [W * .055]
        prep = [min(W * .30, max(W * .21, naj(proste, 'cw', S.cw))),
                min(W * .20, max(W * .125, naj(proste, 'dawka', S.uw))),
                max(W * .075, naj(proste, 'uw', S.uw)), W * .055]
        razem = min(W, max(sum(glowne) if zwykle else 0, sum(prep) if proste else 0))
        for kol in (glowne, prep):
            kol[2] += razem - sum(kol)
        return glowne, prep

    waskie = na_jeden_tydzien() if S.n_tyg == 1 else None

    def zawartosc(b):
        """Wiersze bloku + ich typy ('hdr' / 'tresc' / 'sep') + szerokości kolumn."""
        wiersze = b['w']
        if b.get('prosty'):
            # dawka podana osobno ('dawka') → uwagi we własnej kolumnie
            # (Filip 2026-11-13); dane bez 'dawka' (dawka w 'uw') — 3 kolumny
            z_uwagami = any('dawka' in x for x in wiersze)
            if z_uwagami:
                kol = waskie[1] if waskie else [W * .26, W * .14, W * .38, W * .08]
                dane = [[Paragraph('ĆWICZENIE', S.hdr_l), Paragraph('SERIE × POWTÓRZENIA', S.hdr_l),
                         Paragraph('UWAGI', S.hdr_l), Paragraph('FILM', S.hdr)]]
            else:
                # 70 % szerokości, do lewej — pełna szerokość zostawiała pustkę
                # między dawką a FILM (Filip 2026-10-10)
                kol = [W * .30, W * .32, W * .08]
                dane = [[Paragraph('ĆWICZENIE', S.hdr_l), Paragraph('SERIE × POWTÓRZENIA', S.hdr_l),
                         Paragraph('FILM', S.hdr)]]
            typy = ['hdr']
            # odstęp między grupami także w prepie — Filip prosi o przerwę
            # między blokami rozgrzewki (2026-09-03); numeru tu nie drukujemy
            poprz = None
            for x in wiersze:
                g = re.match(r'\d+', (x.get('grupa') or ''))
                g = g.group() if g else None
                if poprz is not None and g != poprz:
                    dane.append([''] * len(kol))
                    typy.append('sep')
                poprz = g
                dawka = [Paragraph(x.get('dawka', ''), S.uw)] if z_uwagami else []
                dane.append([Paragraph(x['cw'], S.cw)] + dawka +
                            [Paragraph(x.get('uw', ''), S.uw), film(x['cw'], x.get('link'))])
                typy.append('tresc')
            return dane, typy, kol, [], None

        # Obecność kolumn TEMPO/REST liczona dla całego dnia, nie bloku —
        # inaczej tygodnie rozjeżdżają się między blokami na tej samej stronie.
        ma_tempo, ma_rest = kolumny_dnia
        szer_cw, szer_uw = (.15, .205) if ma_tempo else (.20, .18)
        kol = [W * .035, W * szer_cw, W * szer_uw]
        gl = [Paragraph('#', S.hdr), Paragraph('ĆWICZENIE', S.hdr_l), Paragraph('UWAGI', S.hdr_l)]
        i_tempo = None
        # kolumna TEMPO zostaje na całym dniu (wyrównanie), ale blok bez tempa
        # (Plyo) nie pokazuje pustej kolumny — UWAGI zajmują jej miejsce
        # (Filip 2026-09-27: tempo tylko w Main Strength)
        tempo_tu = ma_tempo and any(x.get('tempo') for x in wiersze)
        spans = []
        if ma_tempo:
            kol.append(W * .095)
            gl.append(Paragraph('TEMPO' if tempo_tu else '', S.hdr_l))
            i_tempo = len(kol) - 1
            if not tempo_tu:
                spans.append(((2, 0), (i_tempo, 0)))
        reszta = 1 - sum(kol) / W - (.075 if ma_rest else 0) - .055
        n_t = max(1, int(getattr(S, 'n_tyg', 4)))
        # kolumna tygodnia nie szersza niż przy 4 tygodniach — przy 1–2
        # tygodniach rozciągała się na pół strony (Filip 2026-10-10); nadmiar
        # idzie do UWAGI
        szer_t = reszta / max(n_t, 4)
        nadmiar = reszta - szer_t * n_t
        if ma_tempo and n_t < 4:         # najpierw nazwa i tempo w jednej linii
            kol[1] += W * .05
            kol[i_tempo] += W * .035
            nadmiar -= .085
        kol[2] += W * nadmiar
        for i in range(1, n_t + 1):
            kol.append(W * szer_t)
            # plan jednotygodniowy: bez „WEEK 1" — sama rozpiska
            gl.append(Paragraph('SERIE × POWTÓRZENIA' if n_t == 1
                                else f'WEEK {i + getattr(S, "od_tyg", 1) - 1}', S.hdr))
        if ma_rest:
            kol.append(W * .075)
            gl.append(Paragraph('REST', S.hdr))
        kol.append(W * .055)
        gl.append(Paragraph('FILM', S.hdr))
        if waskie:
            kol, szer_t = waskie[0], .17

        dane, typy = [gl], ['hdr']
        # Odstęp między grupami superserii: 1a/1b | 2a/2b | 3 — żeby było widać,
        # co z czym się łączy. Grupa = wiodąca cyfra numeru.
        # 'grupa' = klucz grupowania NIEZALEŻNY od drukowanego numeru —
        # w Plyo Filip nie chce widocznych 1a/1b (dublują się z Main),
        # ale odstęp między łączonymi ćwiczeniami ma zostać.
        grupy = [re.match(r'\d+', (x.get('grupa') or x.get('nr', '') or ''))
                 for x in wiersze]
        def _klucz(m):
            return m.group() if m else None
        pary = {i for i in range(len(wiersze) - 1)
                if not wiersze[i].get('nr')
                and re.fullmatch(r'\d+a', wiersze[i].get('grupa') or '')
                and wiersze[i + 1].get('grupa') == wiersze[i]['grupa'][:-1] + 'b'
                and (i + 2 == len(wiersze)
                     or wiersze[i + 2].get('grupa') != wiersze[i]['grupa'][:-1] + 'c')}
        for i, x in enumerate(wiersze):
            # przerwa przy KAŻDEJ zmianie grupy, także gdy numerowana para
            # zaczyna się po luźnych wierszach (pogosy → box jump + medball)
            if i and (grupy[i - 1] or grupy[i]) \
                    and _klucz(grupy[i - 1]) != _klucz(grupy[i]):
                dane.append([''] * len(kol))
                typy.append('sep')
            if i in pary:
                spans.append(((0, len(dane)), (0, len(dane) + 1)))
            r = [_Superset(S.s) if i in pary else Paragraph(x.get('nr', ''), S.nr),
                 Paragraph(x['cw'], S.cw),
                 Paragraph(x.get('uw', ''), S.uw)]
            if ma_tempo:
                if tempo_tu:
                    r.append(Paragraph(x.get('tempo', ''), S.uw))
                else:
                    # pusty Paragraph, nie '': sam napis dostaje domyślne 12 pt
                    # interlinii i podnosił każdy wiersz Plyo w planie z tempem
                    r.append(Paragraph('', S.uw))
                    spans.append(((2, len(dane)), (i_tempo, len(dane))))
            _tyg = list(x['tyg'])[:n_t] + [''] * max(0, n_t - len(x['tyg']))
            # dawka w KAŻDYM tygodniu, także identyczna (Filip 2026-10-11:
            # „week to week rozpisujesz te serie i powtórzenia, a nie dajesz jedną”)
            r += [Paragraph(przy_plusie(t, W * szer_t), S.srodek) for t in _tyg]
            if ma_rest:
                # sama liczba w REST to sekundy — dopisujemy jednostkę
                rest = (x.get('rest') or '').strip()
                if rest and re.fullmatch(r'[\d\s\-–]+', rest):
                    rest = f'{rest} sec'
                r.append(Paragraph(rest, S.rest))
            r.append(film(x['cw'], x.get('link')))
            dane.append(r)
            typy.append('tresc')
        return dane, typy, kol, spans, (i_tempo if tempo_tu else None)

    def zloz(dane, typy, kol, wys=None, i_tempo=None, spans=()):
        t = Table(dane, colWidths=kol, hAlign='LEFT', rowHeights=wys)
        sty = [('SPAN', a, b) for a, b in spans]
        sty += [('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
               ('BACKGROUND', (0, 0), (-1, 0), JASNY),
               ('LINEBELOW', (0, 0), (-1, 0), 1.1, ZIELEN_JASNA),
               ('TOPPADDING', (0, 0), (-1, -1), S.pad),
               ('BOTTOMPADDING', (0, 0), (-1, -1), S.pad),
               ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5)]
        for i, r in enumerate(dane):
            if isinstance(r[0], _Superset):
                sty += [(k, (0, i), (0, i), 0) for k in ('LEFTPADDING', 'RIGHTPADDING',
                                                        'TOPPADDING', 'BOTTOMPADDING')]
                r[0].wys = wys[i] + wys[i + 1] if wys else 0.0
        if i_tempo is not None:          # oddech między UWAGI a TEMPO
            sty.append(('LEFTPADDING', (i_tempo, 0), (i_tempo, -1), 14))
        parzysty = 0
        for i, y in enumerate(typy):
            if y == 'sep':
                sty.append(('LINEABOVE', (0, i), (-1, i), 0.8, ZIELEN_JASNA))
                sty.append(('TOPPADDING', (0, i), (-1, i), 0))
                sty.append(('BOTTOMPADDING', (0, i), (-1, i), 0))
            elif y == 'tresc':
                if i < len(typy) - 1 and typy[i + 1] == 'tresc':
                    sty.append(('LINEBELOW', (0, i), (-1, i), 0.4, LINIA))
                if parzysty % 2:
                    sty.append(('BACKGROUND', (0, i), (-1, i), PASEK))
                parzysty += 1
        t.setStyle(TableStyle(sty))
        return t

    # Dwa przebiegi: najpierw pomiar naturalnych wysokości, potem złożenie.
    # Wiersze bloku są równe, dopóki strona się mieści; gdy brakuje miejsca,
    # wyższy zostaje tylko wiersz z dłuższą treścią (S.rowne = False) —
    # jedna trzylinijkowa uwaga zmniejszała druk w całym planie.
    bloki = [zawartosc(b) for b in d['bloki']]
    pomiar = []
    for dane, typy, kol, spans, i_tempo in bloki:
        proba = zloz(dane, typy, kol, i_tempo=i_tempo, spans=spans)
        proba.wrap(W, 10000)
        pomiar.append(list(proba._rowHeights))
    naglowek = max([h for (_, typy, *_), wys in zip(bloki, pomiar)
                    for y, h in zip(typy, wys) if y == 'hdr'] or [0.0])
    wys_blok = []
    for (_, typy, *_), wys in zip(bloki, pomiar):
        rowna = max([h for y, h in zip(typy, wys) if y == 'tresc'] or [0.0])
        wys_blok.append([naglowek if y == 'hdr' else 7.0 * S.s if y == 'sep'
                         else rowna if S.rowne else h
                         for y, h in zip(typy, wys)])

    for b, (dane, typy, kol, spans, i_tempo), wys in zip(d['bloki'], bloki, wys_blok):
        tyt = Table([[Paragraph(b['t'], S.blok)]], colWidths=[sum(kol)], hAlign='LEFT')
        tyt.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), CZERN), ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), S.pad), ('BOTTOMPADDING', (0, 0), (-1, -1), S.pad)]))
        el += [tyt, zloz(dane, typy, kol, wys, i_tempo, spans), Spacer(1, S.przerwa)]

    return el[:-1]  # bez ostatniego odstępu


def _wysokosc(elementy, W, H):
    return sum(e.wrap(W, H)[1] for e in elementy)


def buduj(dni, linki, wyjscie, zawodnik='', okres='', start=None,
          n_tygodni=4, od_tygodnia=1):
    doc = BaseDocTemplate(wyjscie, pagesize=landscape(A4),
                          leftMargin=11 * mm, rightMargin=11 * mm,
                          topMargin=6 * mm, bottomMargin=6 * mm,
                          title=f'{zawodnik} — {okres}'.strip(' —'), author='Filip Dąbrowski')
    doc.addPageTemplates([PageTemplate(id='p', frames=[
        Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id='n',
              leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)])])
    W, H = doc.width, doc.height

    # start bloku → zakresy dat czterech tygodni (Week 1 = start … start+6 dni)
    tygodnie = []
    if start:
        d0 = date(*map(int, start.split('-')))
        for i in range(max(1, int(n_tygodni or 4))):
            a, b = d0 + timedelta(days=7 * i), d0 + timedelta(days=7 * i + 6)
            tygodnie.append(f'{a.day:02d}.{a.month:02d}–{b.day:02d}.{b.month:02d}')

    def styl(s):
        S = Style(s)
        S.zawodnik, S.okres_txt, S.tygodnie = zawodnik, okres, tygodnie
        S.n_tyg = max(1, int(n_tygodni or 4))
        # numeracja kolumn od wybranego tygodnia (np. tylko WEEK 3 i WEEK 4;
        # 0 = plan z WEEK 0, Filip 2026-11-13)
        S.od_tyg = max(0, int(1 if od_tygodnia in (None, "") else od_tygodnia))
        return S

    # Jeden stopień pisma dla całego dokumentu — największy, przy którym KAŻDY
    # dzień mieści się na stronie. Dzień dostaje najluźniejszy układ, który się
    # mieści: równe wiersze → wiersze własnej wysokości → mniejszy odstęp.
    # Czytelny druk jest ważniejszy niż powietrze w tabeli.
    SKALE = [1.0, .98, .96, .94, .92, .90, .88, .86, .84, .82, .80, .78, .76, .74,
             .72, .70, .67, .64, .61, .58, .54]
    UKLADY = [(True, 4), (False, 4), (False, 3)]

    def dzien(d, s):
        for rowne, pad in UKLADY:
            S = styl(s)
            S.rowne, S.pad = rowne, max(1.5, pad * s)
            el = _elementy_dnia(d, W, linki, S)
            if _wysokosc(el, W, H) <= H:
                return el, True
        return el, False

    for uzyta in SKALE:
        warstwy = [dzien(d, uzyta) for d in dni]
        if all(ok for _, ok in warstwy):
            break
    warstwy = [el for el, _ in warstwy]

    flow = []
    for indeks, el in enumerate(warstwy):
        if indeks:
            flow.append(PageBreak())
        flow += el

    doc.build(flow)
    return wyjscie, [(d['nr'], uzyta) for d in dni]


if __name__ == '__main__':
    zakres = {}
    exec(open(sys.argv[1], encoding='utf-8').read(), zakres)
    plik, rap = buduj(zakres['DNI'], zakres['L'], sys.argv[2],
                      sys.argv[3] if len(sys.argv) > 3 else '',
                      sys.argv[4] if len(sys.argv) > 4 else '',
                      sys.argv[5] if len(sys.argv) > 5 else None)
    print('OK →', plik)
    for nazwa, s in rap:
        print(f'   {nazwa}: skala {s:.0%}')

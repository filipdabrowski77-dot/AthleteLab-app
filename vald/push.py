"""Powiadomienia na telefon (Web Push) bez dodatkowej biblioteki: serwer linków ma tylko pandas, a nowa szłaby do wspólnego
wdrożenia ze stroną podopiecznych. Szyfrowanie: RFC 8291 (aes128gcm), podpis serwera: RFC 8292 (VAPID). Treść czyta tylko
telefon; Apple i Google widzą sam fakt wysłania. Testy: przykład z RFC 8291 i porównanie z biblioteką cryptography.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

HOSTY = (".push.apple.com", "fcm.googleapis.com", ".push.services.mozilla.com", ".notify.windows.com")
DNI_14 = 14 * 86400                                           # tyle serwer powiadomień czeka na telefon bez internetu (Apple: najwyżej 30 dni)

# ── krzywa P-256 (FIPS 186-4, D.1.2.3) ───────────────────────────────────────
_P = 2**256 - 2**224 + 2**192 + 2**96 - 1
_B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
_N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
_G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
      0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def _dodaj(a, b):
    if a is None or b is None:
        return a or b
    (x1, y1), (x2, y2) = a, b
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        m = (3 * x1 * x1 - 3) * pow(2 * y1, -1, _P)
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, _P)
    x = (m * m - x1 - x2) % _P
    return x, (m * (x1 - x) - y1) % _P


def _razy(k: int, a):
    w = None
    while k:
        if k & 1:
            w = _dodaj(w, a)
        a, k = _dodaj(a, a), k >> 1
    return w


def _bajty(a) -> bytes:
    return b"\x04" + a[0].to_bytes(32, "big") + a[1].to_bytes(32, "big")


def _punkt(b: bytes):
    x, y = int.from_bytes(b[1:33], "big"), int.from_bytes(b[33:], "big")
    if len(b) != 65 or b[0] != 4 or x >= _P or y >= _P or (y * y - x**3 + 3 * x - _B) % _P:
        raise ValueError("to nie jest klucz P-256")
    return x, y


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def z_b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ── AES-128-GCM (FIPS 197, SP 800-38D) ───────────────────────────────────────
def _skrzynka() -> list:
    s, p, q = [0x63] * 256, 1, 1
    while True:
        p = (p ^ (p << 1) ^ (0x11B if p & 0x80 else 0)) & 0xFF                      # razy 3
        for i in (1, 2, 4):                                                         # przez 3
            q = (q ^ (q << i)) & 0xFF
        q ^= 0x09 if q & 0x80 else 0
        s[p] = 0x63 ^ q ^ ((q << 1 | q >> 7) ^ (q << 2 | q >> 6) ^ (q << 3 | q >> 5) ^ (q << 4 | q >> 4)) & 0xFF
        if p == 1:
            return s


_S = _skrzynka()


def _rundy(klucz: bytes) -> list:
    w, r = [list(klucz[i:i + 4]) for i in range(0, 16, 4)], 1
    for i in range(4, 44):
        t = list(w[-1])
        if i % 4 == 0:
            t = [_S[x] for x in t[1:] + t[:1]]
            t[0] ^= r
            r = (r << 1) ^ (0x11B if r & 0x80 else 0)
        w.append([a ^ b for a, b in zip(w[-4], t)])
    return [sum(w[i:i + 4], []) for i in range(0, 44, 4)]


def _blok(rundy: list, b: bytes) -> bytes:
    s = [x ^ k for x, k in zip(b, rundy[0])]
    for nr in range(1, 11):
        s = [_S[s[(i + 4 * (i % 4)) % 16]] for i in range(16)]
        if nr < 10:
            nowe = []
            for i in range(0, 16, 4):
                k = s[i:i + 4]
                for j in range(4):
                    x = k[j] ^ k[(j + 1) % 4]
                    nowe.append(k[j] ^ k[0] ^ k[1] ^ k[2] ^ k[3] ^ ((x << 1) ^ (0x11B if x & 0x80 else 0)))
            s = nowe
        s = [x ^ k for x, k in zip(s, rundy[nr])]
    return bytes(s)


def _gcm(klucz: bytes, nonce: bytes, tresc: bytes) -> bytes:
    """Szyfrogram i 16 bajtów znacznika; bez danych dodatkowych."""
    rundy = _rundy(klucz)
    h = int.from_bytes(_blok(rundy, bytes(16)), "big")
    licznik = lambda i: _blok(rundy, nonce + i.to_bytes(4, "big"))
    out = b"".join(bytes(a ^ b for a, b in zip(tresc[i:i + 16], licznik(i // 16 + 2))) for i in range(0, len(tresc), 16))
    y = 0
    for i in [*(out[i:i + 16].ljust(16, b"\0") for i in range(0, len(out), 16)), (len(out) * 8).to_bytes(16, "big")]:
        x, z, v = y ^ int.from_bytes(i, "big"), 0, h
        for bit in range(127, -1, -1):
            if x >> bit & 1:
                z ^= v
            v = v >> 1 ^ (0xE1 << 120 if v & 1 else 0)
        y = z
    return out + bytes(a ^ b for a, b in zip(y.to_bytes(16, "big"), licznik(1)))


# ── wiadomość ────────────────────────────────────────────────────────────────
def _hkdf(sol: bytes, wejscie: bytes, info: bytes, ile: int) -> bytes:
    return hmac.new(hmac.new(sol, wejscie, hashlib.sha256).digest(), info + b"\x01", hashlib.sha256).digest()[:ile]


def szyfruj(tresc: bytes, p256dh: str, auth: str, sol: bytes = b"", moj: int = 0) -> bytes:
    """RFC 8291: treść, którą odczyta tylko ten telefon. sol i moj: tylko do sprawdzenia przykładu z RFC."""
    sol, moj, tel = sol or secrets.token_bytes(16), moj or 1 + secrets.randbelow(_N - 1), z_b64(p256dh)
    wspolny = _razy(moj, _punkt(tel))[0].to_bytes(32, "big")
    ja = _bajty(_razy(moj, _G))
    ikm = _hkdf(z_b64(auth), wspolny, b"WebPush: info\0" + tel + ja, 32)
    klucz, nonce = _hkdf(sol, ikm, b"Content-Encoding: aes128gcm\0", 16), _hkdf(sol, ikm, b"Content-Encoding: nonce\0", 12)
    return sol + (4096).to_bytes(4, "big") + bytes([65]) + ja + _gcm(klucz, nonce, tresc + b"\x02")


def klucz_serwera(sekret: str) -> int:
    """Klucz VAPID z sekretu, który serwer i tak ma (skrót hasła konta): nic nowego nie leży w bazie, a po zmianie hasła
    dawne telefony przestają dostawać powiadomienia."""
    return 1 + int.from_bytes(hmac.new(sekret.encode(), b"aph-push", hashlib.sha256).digest(), "big") % (_N - 1)


def publiczny(d: int) -> str:
    return b64(_bajty(_razy(d, _G)))


def podpis(d: int, dokad: str, kto: str, wazny_do: int) -> str:
    """RFC 8292: JWT (ES256), którym serwer przedstawia się serwerowi powiadomień."""
    t = ".".join(b64(json.dumps(x, separators=(",", ":")).encode()) for x in (
        {"typ": "JWT", "alg": "ES256"}, {"aud": dokad, "exp": wazny_do, "sub": kto}))
    e = int.from_bytes(hashlib.sha256(t.encode()).digest(), "big")
    while True:
        k = 1 + secrets.randbelow(_N - 1)
        r = _razy(k, _G)[0] % _N
        s = pow(k, -1, _N) * (e + r * d) % _N
        if r and s:
            return t + "." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def dokad(adres: str) -> str:
    u = urlsplit(adres)
    return f"{u.scheme}://{u.netloc}"


def telefon(d) -> dict | None:
    """Adres i klucze z przeglądarki; None = to nie jest telefon, na który można wysłać."""
    try:
        e, p, a = str(d["endpoint"]), str(d["p256dh"]), str(d["auth"])
        u = urlsplit(e)
        host = u.hostname or ""
        if len(e) > 1000 or u.scheme != "https" or u.port or not any(host == h or h[0] == "." and host.endswith(h) for h in HOSTY):
            return None
        _punkt(z_b64(p))
        return {"e": e, "p": p, "a": a} if len(z_b64(a)) == 16 else None
    except (KeyError, TypeError, ValueError):
        return None


class _BezPrzekierowan(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _otworz(r: urllib.request.Request) -> int:
    with urllib.request.build_opener(_BezPrzekierowan).open(r, timeout=6) as o:
        return o.status


def wyslij(tel: dict, tresc: dict, jwt: str, klucz: str, do: float) -> int:
    """Kod odpowiedzi serwera powiadomień (201 = przyjęte, 404 i 410 = telefon już nie istnieje, 0 = brak połączenia).
    Chwilową awarię ponawia do chwili `do` (time.monotonic)."""
    dane = szyfruj(json.dumps(tresc, ensure_ascii=False, separators=(",", ":")).encode(), tel["p"], tel["a"])
    r = urllib.request.Request(tel["e"], data=dane, method="POST", headers={
        "TTL": str(DNI_14), "Urgency": "high", "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
        "Authorization": f"vapid t={jwt}, k={klucz}"})
    przerwa = 1
    while True:
        try:
            kod = _otworz(r)
        except urllib.error.HTTPError as e:
            kod = e.code
        except (OSError, ValueError):
            kod = 0
        if kod and kod != 429 and kod < 500 or time.monotonic() + przerwa > do:
            return kod
        time.sleep(przerwa)
        przerwa *= 2

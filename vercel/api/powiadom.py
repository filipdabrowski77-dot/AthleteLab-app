"""/api/powiadom: podopieczny skończył trening, trener dostaje powiadomienie na telefon (vercel/trener/trener_api.py)."""
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "trener"))
from trener_api import obsluz_powiadom, przygotuj  # noqa: E402

przygotuj()


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        obsluz_powiadom(self)

    def log_message(self, *a):   # Vercel loguje sam
        pass

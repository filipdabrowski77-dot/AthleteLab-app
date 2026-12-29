"""/api/trener: apka trenera na telefonie (vercel/trener/trener_api.py)."""
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "trener"))
from trener_api import obsluz, przygotuj  # noqa: E402

przygotuj()


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        obsluz(self, "GET")

    def do_POST(self):
        obsluz(self, "POST")

    def log_message(self, *a):   # Vercel loguje sam
        pass

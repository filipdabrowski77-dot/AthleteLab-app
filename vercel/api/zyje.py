"""GET /api/zyje — codzienne zadanie z vercel.json, żeby baza nie zasnęła."""
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aph_api import obsluz_zyje  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        obsluz_zyje(self)

    def log_message(self, *a):   # Vercel loguje sam
        pass

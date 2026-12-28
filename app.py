"""Vercel 진입점 — /mcp, /view, /health."""
from transit.server import http_app

app = http_app()

"""Entrada da Vercel (`@vercel/python` procura `app` ou `handler`)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.main import create_app  # noqa: E402

app = create_app()

"""The Countersign review app: page setup and navigation. Start it with run_app.ps1.

Each screen lives in its own file and only lays out what the core (scripts/countersign_core/) returns.
The app runs on 127.0.0.1 only, with usage statistics off (.streamlit/config.toml and run_app.ps1), and
imports nothing from the AI side (scripts/check_ai_safety.py checks both).
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

st.set_page_config(page_title="Countersign", layout="wide")

import status as status_screen  # noqa: E402  (screens import after the path is set)

pages = [st.Page(status_screen.render, title="Status", url_path="status", default=True)]
st.navigation(pages).run()

"""Streamlit entry point for melolink."""

from pathlib import Path
from tempfile import TemporaryDirectory

import streamlit as st

from analysis import AnalysisCache
from mixing_ui import render_mixing
from playlist import recommendation_controls, render_playlist


st.set_page_config(page_title="MeloLink", page_icon="🎵")
st.title("MeloLink")
library, player, preferences = st.tabs(["업로드 · 곡 순서", "스트리밍", "설정"])

if "work_dir" not in st.session_state:
    st.session_state.work_dir = TemporaryDirectory(prefix="melolink-")
    st.session_state.upload_cache = {}
    st.session_state.mix_settings = None

if "analysis_cache" not in st.session_state:
    st.session_state.analysis_cache = AnalysisCache()

work_dir = Path(st.session_state.work_dir.name)
cache = st.session_state.analysis_cache

with preferences:
    weights = recommendation_controls()
with library:
    catalog, order, can_mix = render_playlist(work_dir, cache, weights)

render_mixing(preferences, player, library, catalog, order, cache, work_dir, can_mix)

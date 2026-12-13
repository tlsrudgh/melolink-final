"""Browser playback and Streamlit audio components."""

import json
from html import escape
from dataclasses import asdict
from pathlib import Path

import streamlit as st
from streamlit import runtime

from audio_io import UploadedSong
from mixing import TransitionPlan


def render_mix_player(wav: bytes) -> None:
    """Control playback volume locally while retaining the original WAV bytes."""
    media = runtime.get_instance().media_file_mgr
    url = media.add(wav, "audio/wav", "mix-preview")
    prefix = st.get_option("server.baseUrlPath").strip("/")
    source = escape(f"/{prefix}{url}" if prefix else url, quote=True)
    st.iframe(f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<style>
body {{ margin: 0; font: 16px system-ui; color-scheme: light dark; }}
audio {{ display: block; width: 100%; }}
label {{ display: inline-flex; align-items: center; gap: 0.5rem; margin-top: 0.5rem; }}
</style>
<audio id="mix" controls preload="metadata" src="{source}"></audio>
<label for="volume">미리듣기 볼륨
  <input id="volume" type="range" min="0" max="100" value="50">
  <output id="level" for="volume">50%</output>
</label>
<script>
const audio = document.getElementById("mix");
const slider = document.getElementById("volume");
const level = document.getElementById("level");
function updateVolume() {{
  audio.volume = Number(slider.value) / 100;
  audio.muted = false;
  level.value = slider.value + "%";
}}
slider.addEventListener("input", updateVolume);
audio.addEventListener("volumechange", () => {{
  slider.value = audio.muted ? 0 : Math.round(audio.volume * 100);
  level.value = slider.value + "%";
}});
updateVolume();
</script></html>""", height=110, alt="믹스 미리듣기")


def render_preview(plan: TransitionPlan, catalog: dict[str, UploadedSong], *,
                   comparison: dict | None = None) -> None:
    media = runtime.get_instance().media_file_mgr
    tracks = {}
    for song_id in plan.order:
        song = catalog[song_id]
        mime = "audio/mpeg" if Path(song["path"]).suffix.lower() == ".mp3" else "audio/wav"
        url = media.add(str(song["path"]), mime, f"web-preview-{song_id}")
        prefix = st.get_option("server.baseUrlPath").strip("/")
        base = f"/{prefix}" if prefix else ""
        cover = song.get("cover")
        art = base + media.add(cover, "image/jpeg", f"cover-{song_id}") if cover else ""
        tracks[song_id] = {"name": song.get("title") or Path(song["name"]).stem,
                           "url": base + url, "cover": art, "duration": song["duration"]}
    payload = json.dumps({"plan": asdict(plan), "tracks": tracks}).replace("<", r"\u003c")
    script = Path(__file__).with_name("web").joinpath("player.js").read_text(encoding="utf-8")
    settings = json.dumps(comparison).replace("<", r"\u003c")
    compare_controls = ""
    if comparison:
        fixed, recommended = comparison["fixed"], comparison["recommended"]
        labels = comparison.get("labels", ["A · 고정", "B · 추천"])
        first = f'{escape(labels[0])} {fixed:g}초' if fixed is not None else 'A · 길이 초과'
        adjusted = (f'<button id="ab-c" type="button">C · 직접 조정 {comparison["adjusted"]:g}초</button>'
                    if "adjusted" in comparison else "")
        compare_controls = f"""<div><button id="ab-a" type="button" {'disabled' if fixed is None else ''}>{first}</button>
<button id="ab-b" type="button">{escape(labels[1])} {recommended:g}초</button>{adjusted}
<button id="ab-stop" type="button" disabled>비교 정지</button></div><small id="ab-status" aria-live="polite">같은 전환 구간부터 비교 재생</small>"""
    st.iframe(f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<style>*{{box-sizing:border-box}}body{{font:16px system-ui;margin:0;color:#fff}}
form{{background:#17332f;border-radius:14px;padding:16px;display:grid;gap:8px}}
strong,small{{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
#progress{{width:100%;margin:0;min-height:24px;accent-color:#87dfbd;cursor:pointer}}button{{font:inherit;padding:5px 14px;border-radius:16px;border:0}}
small,time{{color:#cdf1e6}}time{{font-variant-numeric:tabular-nums}}
form{{text-align:center;padding:20px;gap:10px;background:linear-gradient(145deg,#213c44,#0c2224)}}
#cover{{display:grid;place-items:center;margin:auto;width:min(60vw,210px);aspect-ratio:1;border-radius:14px;
background:linear-gradient(140deg,hsl(var(--h,170) 44% 48%),hsl(var(--h,170) 48% 18%));overflow:hidden;font-size:56px}}
#cover>*{{grid-area:1/1}}#art{{width:100%;height:100%;object-fit:cover}}#title{{font-size:clamp(24px,5vw,34px)}}
.transport{{display:flex;justify-content:center;align-items:center;gap:10px}}button{{cursor:pointer;min-height:38px}}
#play,#pause{{background:#a4e4c7;color:#103a32;min-width:100px;font-weight:700}}#play:disabled,#play:not(:disabled)+#pause{{display:none}}
#queue-list {{height:148px;overflow-y:auto;text-align:left;margin:0;padding:0 0 0 2.4em;background:#18312e}}
#queue-list li {{padding:5px 8px}}
#queue-list li[aria-current="true"] {{background:#a4e4c7;color:#102825;font-weight:bold}}
#queue-list li[aria-current="true"]::before {{content:"▶ ";}}
</style>
<form id="controls"><fieldset id="settings" hidden></fieldset>
<div id="cover"><span id="initial" aria-hidden="true">♪</span><img id="art" alt="앨범 커버" hidden></div>
<strong id="title"></strong><small id="next"></small>
<input id="progress" type="range" min="0" max="1" step="0.0001" value="0" aria-label="현재 곡 재생 위치" title="클릭·드래그로 이동, 휠·방향키로 5초 이동">
<time id="clock">0:00</time><div class="transport"><button id="prev-track" type="button" aria-label="이전 곡">⏮</button><button id="play">▶ 재생</button>
<button type="button" id="pause" disabled>일시정지</button>
<button id="next-track" type="button" aria-label="다음 곡">⏭</button></div>
<div><button type="button" id="stop" disabled>정지</button></div>
<output id="status" aria-live="polite">재생 준비</output>{compare_controls}
<button id="queue-toggle" type="button" aria-expanded="false" aria-controls="queue-list">재생목록 보기</button>
<ol id="queue-list" hidden></ol></form>
<script type="application/json" id="preview-data">{payload}</script><script>const comparison = {settings};
{script}</script></html>""",
              height=770 if comparison else 695, alt="플레이리스트 재생")

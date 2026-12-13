"""Upload audio, edit playback order, and display recommendation scores."""

import hashlib
from pathlib import Path

import streamlit as st

from analysis import DEFAULT_WEIGHTS, normalize_weights, recommend_uploaded_songs
from audio_io import UploadedSong, save_uploaded_audio


def recommendation_controls():
    st.subheader("순서 추천 기준")
    st.caption("노브를 위아래로 끌거나 숫자를 입력하세요. 가중치는 상대적인 비율로 반영됩니다.")
    raw_weights = weight_controls()
    try:
        normalized_weights = normalize_weights(raw_weights)
    except ValueError as error:
        normalized_weights = None
        st.warning(str(error))

    return normalized_weights


def set_song_order(order: list[str]) -> None:
    if order != st.session_state.get("song_order", []):
        st.session_state.song_order = order
        st.session_state.mix_settings = None


def collect_uploads(widget_key):
    for upload in st.session_state[widget_key]:
        st.session_state.library_files[upload.file_id] = upload
    st.session_state.upload_generation += 1


def render_playlist(work_dir, cache, normalized_weights):
    upload_cache = st.session_state.upload_cache
    st.session_state.setdefault("library_files", {})
    st.session_state.setdefault("upload_generation", 0)
    widget_key = f"music_add_{st.session_state.upload_generation}"
    st.html("""<style>
    .st-key-music_add_area [data-testid="stFileUploaderDropzoneInstructions"] {display:none}
    .st-key-music_add_area [data-testid="stFileUploaderDropzone"] {padding:0;background:transparent;border:0;min-height:0}
    .st-key-music_add_area button > * {display:none}
    .st-key-music_add_area button::after {content:"＋";font-size:1.6rem;line-height:1}
    </style>""")
    with st.container(key="music_add_area"):
        pending_uploads = st.file_uploader(
            "음악 추가", type=["mp3", "wav"], accept_multiple_files=True, key=widget_key,
            label_visibility="collapsed", on_change=collect_uploads, args=(widget_key,),
        )
    uploaded_files = [*st.session_state.library_files.values(), *pending_uploads]
    removed = st.session_state.setdefault("removed_uploads", set())
    uploaded_files = [upload for upload in uploaded_files if upload.file_id not in removed]

    songs_by_id: dict[str, UploadedSong] = {}
    for uploaded_file in uploaded_files:
        name = Path(uploaded_file.name).name
        key = (Path(name).suffix.lower(), hashlib.sha256(uploaded_file.getbuffer()).digest())

        if key in upload_cache and not Path(upload_cache[key]["path"]).is_file():
            del upload_cache[key]

        try:
            if key not in upload_cache:
                upload_cache[key] = save_uploaded_audio(uploaded_file, str(work_dir / "uploads"))
            songs_by_id[uploaded_file.file_id] = {**upload_cache[key], "name": name}
        except FileNotFoundError as error:
            if error.filename == "ffprobe":
                st.error("ffprobe를 찾을 수 없습니다. FFmpeg가 설치되어 있고 실행 경로에 있는지 확인하세요.")
                break
            st.error(f"{name} 파일을 검사하는 중 필요한 파일을 찾지 못했습니다.")
        except ValueError:
            st.error(f"{name} 파일을 읽을 수 없습니다. 재생 가능한 MP3 또는 WAV 파일을 올려 주세요.")
        except OSError as error:
            st.error(f"{name} 파일을 저장하거나 검사하지 못했습니다. {error.strerror or error}")

    previous_order = st.session_state.get("song_order", [])
    upload_ids = {uploaded_file.file_id for uploaded_file in uploaded_files}
    order = [file_id for file_id in previous_order if file_id in songs_by_id]
    order.extend(file_id for file_id in songs_by_id if file_id not in previous_order)
    if upload_ids != st.session_state.get("upload_ids", set()):
        st.session_state.mix_settings = None
        st.session_state.pop("recommendation_result", None)
    set_song_order(order)
    st.session_state.upload_ids = upload_ids

    can_mix_uploads = len(songs_by_id) >= 2 and len(songs_by_id) == len(uploaded_files)
    if songs_by_id:
        st.subheader("내 플레이리스트")
        if st.button("자동 추천 순서 적용", disabled=not can_mix_uploads or normalized_weights is None):
            with st.spinner("곡의 시작과 끝을 비교하고 있습니다…"):
                try:
                    tracks = {song_id: cache.get(song_id, songs_by_id[song_id]) for song_id in order}
                    result = recommend_uploaded_songs(tracks, weights=normalized_weights)
                except (ValueError, OSError) as error:
                    st.error(f"곡 순서를 추천하지 못했습니다. {error}")
                else:
                    st.session_state.recommendation_result = result
                    set_song_order(result["after"])
                    st.success("자동 추천 순서를 적용했습니다.")
        order = st.session_state.get("song_order", [])

    songs = [songs_by_id[file_id] for file_id in order]
    rows = [{"id": song_id, "label": f'{song["name"]} ({song["duration"]:.1f}초)'}
            for song_id, song in zip(order, songs)]
    rows.extend({"id": upload.file_id, "invalid": True, "label": f"{upload.name} · 읽기 오류"}
                for upload in uploaded_files if upload.file_id not in songs_by_id)
    if rows:
        action = edit_playlist(rows)
        row_ids = [row["id"] for row in rows]
        if action and action.get("order") == row_ids and action.get("id") in row_ids:
            song_id = action["id"]
            if action["type"] == "remove":
                st.session_state.library_files.pop(song_id, None)
                removed.add(song_id)
                st.rerun()
            target = action.get("target")
            if action["type"] == "move" and song_id in order and target in order and target != song_id:
                updated = order.copy()
                updated.remove(song_id)
                updated.insert(order.index(target), song_id)
                set_song_order(updated)
                st.rerun()

    if can_mix_uploads and (result := st.session_state.get("recommendation_result")):
        render_recommendation(result, songs_by_id, weights=normalized_weights)

    return songs_by_id, order, can_mix_uploads


def edit_playlist(rows):
    """Return a single row action, including its originating playlist order."""
    editor = st.components.v2.component(
        "melolink_playlist_editor", html='<div class="songs"></div>',
        css="""
        .song {display:flex;align-items:center;gap:.45rem;padding:.45rem 0;
               border-bottom:1px solid var(--st-border-color)}
        .song span {flex:1;min-width:0;overflow-wrap:anywhere}
        .handle {cursor:grab}
        button {font:inherit;color:inherit;background:transparent;border:1px solid var(--st-border-color);
                border-radius:6px;padding:.25rem .5rem;cursor:pointer}
        button:disabled {opacity:.35}
        .target {outline:2px solid var(--st-primary-color)}
        """, js=Path(__file__).with_name("web").joinpath("playlist_editor.js").read_text(encoding="utf-8"))
    return editor(data=rows, key="song_editor", on_action_change=lambda: None).action


_LABELS = {"tempo": "템포", "rms": "음량 (RMS)", "mfcc": "음색 (MFCC)", "onset": "리듬 강도"}
_UNITS = {"tempo": " BPM", "rms": " dB", "mfcc": "", "onset": ""}
_DIAL_KEY = "recommendation_weight_dials"
_DIAL = Path(__file__).with_name("web") / "recommendation_weights.js"


def weight_controls() -> dict[str, float]:
    defaults = dict(DEFAULT_WEIGHTS)
    current = st.session_state.get(_DIAL_KEY, {}).get("weights")
    component = st.components.v2.component(
        "melolink_recommendation_weights",
        html='<div class="weight-grid"></div><button class="weight-reset" type="button">기본값 복원</button>',
        css="""
        .weight-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(112px, 1fr));
            gap: 12px; margin: 6px 0 12px; }
        .weight-control { display: grid; justify-items: center; gap: 6px; text-align: center; }
        .weight-knob { width: 64px; height: 64px; border-radius: 50%; cursor: ns-resize;
            touch-action: none; position: relative; background: var(--st-secondary-background-color);
            border: 2px solid var(--st-primary-color); }
        .weight-knob::after { content: ""; position: absolute; inset: 6px 27px 28px;
            background: var(--st-primary-color); border-radius: 3px; transform-origin: 50% 24px;
            transform: rotate(var(--angle)); }
        .weight-knob:focus-visible { outline: 2px solid var(--st-text-color); outline-offset: 3px; }
        .weight-number, .weight-reset { color: var(--st-text-color);
            background: var(--st-secondary-background-color); border: 1px solid currentColor;
            border-radius: 6px; padding: 4px 8px; font: inherit; }
        .weight-number { width: 64px; text-align: center; }
        .weight-reset { cursor: pointer; }
        .weight-percent { font-size: .85em; }
        """,
        js=_DIAL.read_text(encoding="utf-8"),
    )
    result = component(
        key=_DIAL_KEY,
        data={"labels": _LABELS, "defaults": defaults, "weights": current or defaults},
        default={"weights": defaults},
        on_weights_change=lambda: None,
    )
    return result.weights if result.weights is not None else defaults


def render_recommendation(result, songs, *, weights):
    """Show the stored comparison using the weights applied at calculation time."""
    before = result["current_transitions"]
    after = result["transitions"]
    labels = [songs[song_id]["name"] for song_id in result["before"]]
    if weights != result["weights"]:
        st.info("설정이 바뀌었어요. 자동 추천 순서를 다시 적용하면 새 가중치로 계산합니다.")
    with st.expander("평균 전환 점수 비교", expanded=True):
        previous, recommended = st.columns(2)
        for column, title, edges in ((previous, "추천 전", before), (recommended, "추천 후", after)):
            score = sum(edge["score"] for edge in edges) * 100 / len(edges) if edges else None
            column.metric(title, f"{score:.1f}점" if score is not None else "—")

    if not (before or after):
        return
    with st.expander("전환별 점수표", expanded=True):
        groups = {"계산 직전": before, "추천": after}
        options = [(group, index) for group, edges in groups.items() for index in range(len(edges))]

        def transition_label(option):
            group, index = option
            edge = groups[group][index]
            return f'{group} {index + 1} · {labels[edge["from_index"]]} → {labels[edge["to_index"]]}'

        group, index = st.selectbox("점수를 확인할 전환", options, index=len(before) if after else 0,
                                    format_func=transition_label)
        edge = groups[group][index]
        breakdown = []
        for key, label in _LABELS.items():
            difference = edge["differences"][key]
            similarity = edge["components"].get(key)
            breakdown.append({
                "특징": label,
                "측정값 차이": "측정 불가" if difference is None else f"{difference:.2f}{_UNITS[key]}",
                "유사도": "—" if similarity is None else f"{100 * similarity:.1f}점",
                "실제 반영 비율": f'{edge["effective_weights"].get(key, 0):.1%}',
                "총점 기여도": f'{100 * edge["contributions"].get(key, 0):.1f}점',
            })
        breakdown.append({"특징": "합계", "측정값 차이": "—", "유사도": "—",
                          "실제 반영 비율": "—", "총점 기여도": f'{100 * edge["score"]:.1f}점'})
        st.table(breakdown)

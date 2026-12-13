"""Mixer settings, audition controls, and export UI."""

from dataclasses import replace
import numpy as np
import streamlit as st

from mixing import (
    AUTO_EQ_GAINS, NOTES, Settings, analyze_mix_grid, bass_overlap, excerpt,
    mix_transition, plan_transitions, render_playlist_wav, wav,
)
from playback import render_mix_player, render_preview


def grid_label(grid):
    bpm = f"{grid.bpm:.1f} BPM" if grid.bpm else "박 추정 불확실"
    key = "조성 추정 불확실" if grid.key is None else NOTES[grid.key] + (" 단조" if grid.minor else " 장조")
    return f"{bpm} · {key}"


def mixing_controls():
    with st.container(border=True):
        fade = st.toggle("크로스페이드", value=True)
        adaptive = False
        seconds = st.session_state.get("fixed_crossfade_seconds", 5.0)
        if fade:
            adaptive = st.checkbox("전환별 길이 추천", value=st.session_state.get("use_fade_recommendation", False))
            st.session_state.use_fade_recommendation = adaptive
            setting = "max_crossfade_seconds" if adaptive else "fixed_crossfade_seconds"
            label = "추천 길이 상한(초)" if adaptive else "크로스페이드 길이(초)"
            seconds = st.slider(label, 0.1, 30.0, st.session_state.get(setting, 15.0 if adaptive else 5.0), 0.1,
                                key="slider_" + setting)
            st.session_state[setting] = seconds
    beat = st.toggle("비트매칭")
    harmonic = st.toggle("하모닉 믹싱")
    auto_eq = st.checkbox("전환별 저음 EQ 추천", disabled=not fade) and fade
    eq = st.toggle("EQ 믹싱", disabled=not fade or auto_eq) and not auto_eq
    gains = tuple(st.slider(f"{band} 진입 게인(dB)", -24, 6, default, disabled=not eq)
                  for band, default in [("LOW", -18), ("MID", 0), ("HIGH", 0)])
    loop = st.toggle("루프 · 앞 곡 끝 두 박 반복")
    reverb = st.toggle("리버브")
    return Settings(fade=fade, seconds=seconds, beat=beat, harmonic=harmonic,
                    eq=eq and fade, gains=gains, loop=loop,
                    reverb=reverb), adaptive, auto_eq


@st.cache_data(max_entries=256, show_spinner=False)
def cached_bass_overlap(outgoing_path, outgoing_duration, incoming_path, seconds):
    return bass_overlap(outgoing_path, outgoing_duration, incoming_path, seconds)


def choose_transition_eq(songs, plan):
    selected = []
    with st.expander("전환별 저음 EQ", expanded=True):
        st.caption("원본 곡의 겹침 구간을 분석합니다. 저음 EQ를 적용하면 다음 곡의 저음을 −9 dB에서 원래 음량으로 복원합니다.")
        for index, edge in enumerate(plan.transitions):
            outgoing, incoming = songs[index:index+2]
            st.write(f"**{outgoing['name']} → {incoming['name']}**")
            try:
                seconds, fraction, recommended = cached_bass_overlap(
                    str(outgoing["path"]), outgoing["duration"], str(incoming["path"]), edge.seconds
                )
                effect = "저음 EQ 추천" if recommended else "기본 크로스페이드 추천"
                st.caption(f"저음 동시 재생 {seconds:.1f}초 ({fraction:.0%}) · {effect}")
            except (ValueError, OSError) as error:
                recommended = False
                st.caption(f"저음 분석 실패 · {error}")
            choice = st.selectbox("저음 EQ 적용", ["추천 따르기", "켜기", "끄기"],
                                  key=f"low_eq_{edge.outgoing}_{edge.incoming}")
            selected.append(recommended if choice == "추천 따르기" else choice == "켜기")
    return tuple(selected)


def compare_transitions(songs, plan, effects, edge_eq=None):
    with st.expander("전환 구간 비교 듣기"):
        index = st.selectbox("연결 구간", range(len(songs)-1),
            format_func=lambda i: f"{songs[i]['name']} → {songs[i+1]['name']}")
        pair = songs[index:index+2]
        lengths = [s["duration"] for s in pair]
        paths = [str(s["path"]) for s in pair]
        if min(lengths) < 1:
            st.caption("구간 비교에는 1초 이상의 곡이 필요합니다.")
            return
        seconds = plan.transitions[index].seconds
        config = replace(effects, seconds=seconds)
        if edge_eq is not None:
            config = replace(config, eq=edge_eq[index], gains=AUTO_EQ_GAINS)
        with st.expander("비교 구간 선택"):
            span = st.slider("곡당 최대 길이(초)", 4, 60, max(12, int(np.ceil(2 * seconds))))
            starts = [st.number_input(f"{deck} 구간 시작(초)",0.,max(0.,length-1),
                        min(max(0.,length-span),max(0.,length-1)) if i==0 else 0.,step=.1,
                        key=f"dj-start-{deck}-{path}-{span}")
                      for i,(deck,length,path) in enumerate(zip("AB",lengths,paths))]
        baseline = ("EQ 끔" if edge_eq is not None else
                    st.radio("A 기준 전환", ["기본 크로스페이드", "바로 연결"], horizontal=True))
        token = (tuple(paths),tuple(starts),span,baseline,config)
        if st.button("A/B 비교 만들기",type="primary"):
            try:
                with st.spinner("선택한 두 구간을 분석하고 WAV로 렌더링하고 있습니다…"):
                    a,b = [excerpt(path,start,span) for path,start in zip(paths,starts)]
                    ga = analyze_mix_grid(a, track_beats=config.beat or config.loop)
                    gb = analyze_mix_grid(b, track_beats=config.beat)
                    base_config = (replace(config, eq=False) if edge_eq is not None else
                                   Settings(fade=baseline == "기본 크로스페이드", seconds=seconds))
                    base, _ = mix_transition(a, b, ga, gb, base_config)
                    mixed, notes = mix_transition(a,b,ga,gb,config)
                    scale=min(1.,.94/max(.001,float(np.max(abs(base))),float(np.max(abs(mixed)))))
                    st.session_state.dj_result=(token,wav(base,scale),wav(mixed,scale),
                        grid_label(ga),grid_label(gb),notes)
            except (ValueError,OSError) as error:
                st.error(f"전환을 만들 수 없습니다. {error}")
        result=st.session_state.get("dj_result")
        if not result or result[0]!=token:
            return
        _,base,mixed,ga,gb,notes=result
        st.caption(f"구간 분석  A {ga}  /  B {gb}   ·   "+" · ".join(notes))
        cols=st.columns(2)
        selected_label = ("저음 EQ 켬" if config.eq else "EQ 끔") if edge_eq is not None else "선택한 믹싱"
        for col,title,audio in zip(cols,[f"A · {baseline}",f"B · {selected_label}"],[base,mixed]):
            col.markdown(f"**{title}**")
            col.audio(audio,format="audio/wav",start_time=max(0,int(min(span,lengths[0]-starts[0])-seconds-2)))
        st.download_button("B 전환 WAV 저장",mixed,"melolink-transition.wav","audio/wav")


def choose_fade_lengths(plan, songs_by_id):
    comparison = None
    st.subheader("전환 A/B 비교")
    fixed = st.slider("A · 비교할 고정 길이(초)", 0.1, 30.0, 5.0, 0.1)
    transitions = plan.transitions
    def pair_name(i):
        edge = transitions[i]
        return f'{i + 1}. {songs_by_id[edge.outgoing]["name"]} → {songs_by_id[edge.incoming]["name"]}'
    idx = st.selectbox("비교할 전환", range(len(transitions)), format_func=pair_name)
    choices = st.session_state.setdefault("edge_choices", {})
    drafts = st.session_state.setdefault("edge_drafts", {})
    applied = st.session_state.setdefault("edge_adjustments", {})
    selected_edges = []
    for i, edge in enumerate(transitions):
        pair = (edge.outgoing, edge.incoming)
        limit = min(30.0, *(songs_by_id[k]["duration"] / 2 for k in pair))
        valid = fixed <= limit
        if i == idx:
            draft = st.number_input(f"이 전환의 조정 길이(초) · 원래 추천 {edge.seconds:g}초",
                min_value=min(0.1, limit), max_value=limit, step=0.1, format="%.3f",
                value=drafts.get(pair, edge.seconds), key=f"draft_{pair[0]}_{pair[1]}")
            drafts[pair] = draft
            modes = ["추천", "고정", "조정"] if valid else ["추천", "조정"]
            if not valid:
                st.info("고정 길이를 짧은 곡 길이의 절반 이하로 줄이면 A도 들을 수 있어요.")
            previous = choices.get(pair)
            choices[pair] = st.radio("이 전환에 실제 적용", modes,
                index=modes.index(choices[pair]) if choices.get(pair) in modes else 0,
                horizontal=True, key=f"edge_mode_{pair[0]}_{pair[1]}")
            if choices[pair] == "조정":
                if previous != "조정" or pair not in applied:
                    applied[pair] = draft
                elif draft != applied[pair] and st.button("새 조정값 적용", key=f"apply_{pair}"):
                    applied[pair] = draft
            comparison = dict(pair=pair, fixed=fixed if valid else None,
                              recommended=edge.seconds, adjusted=draft)
        lengths = {"추천": edge.seconds}
        if valid:
            lengths["고정"] = fixed
        if pair in applied:
            lengths["조정"] = applied[pair]
        mode = choices.get(pair, "추천")
        if mode not in lengths:
            mode = "추천"
        selected_edges.append(replace(edge, seconds=lengths[mode]))
        st.caption(f'{pair_name(i)} · {mode} {lengths[mode]:.2f}초 적용')
    return replace(plan, transitions=tuple(selected_edges)), comparison



def render_mixing(preferences, player, library, catalog, order, cache, work_dir, can_mix):
    songs = [catalog[song_id] for song_id in order]
    with preferences:
        st.subheader("믹싱")
        effects, adaptive, auto_eq = mixing_controls()
        if auto_eq and not can_mix:
            st.info("재생 가능한 곡을 두 곡 이상 올리면 전환별 저음 EQ를 고를 수 있어요.")

    player.subheader("지금 재생")
    if not songs:
        player.info("업로드 탭에서 음악을 추가하면 여기서 바로 재생할 수 있어요.")
    elif len(songs) == 1:
        song = songs[0]
        player.write(song["name"])
        player.audio(song["path"], format="audio/mpeg" if song["format"] == ".mp3" else "audio/wav")
    if not can_mix:
        library.caption("재생 가능한 곡 두 곡 이상을 추가하면 믹스를 만들 수 있어요.")
        if len(songs) > 1:
            player.warning("오류가 표시된 업로드 파일을 제거하세요.")
        return

    try:
        with preferences:
            plan = plan_transitions(order, catalog, cache, effects.seconds, adaptive=adaptive)
            comparison = None
            if adaptive:
                plan, comparison = choose_fade_lengths(plan, catalog)
            eq_choices = choose_transition_eq(songs, plan) if auto_eq else None
            compare_transitions(songs, plan, effects, eq_choices)
    except (ValueError, OSError) as error:
        preferences.error(f"전환을 준비하지 못했습니다. {error}")
        return

    paths = tuple(song["path"] for song in songs)
    durations = tuple(edge.seconds for edge in plan.transitions)
    settings = (paths, durations, effects, eq_choices)
    advanced = any((not effects.fade, effects.eq, effects.beat, effects.harmonic,
                    effects.loop, effects.reverb, bool(eq_choices and any(eq_choices))))
    output = work_dir / "melolink_mix.wav"
    if not advanced:
        with player:
            render_preview(plan, catalog, comparison=comparison)

    with library:
        build = st.button("이 순서로 믹스 만들기", type="primary")
    needs_render = st.session_state.get("mix_settings") != settings or not output.is_file()
    if build or (advanced and needs_render):
        target = library if build else player
        try:
            with target, st.spinner("곡을 연결하는 중입니다…"):
                render_playlist_wav(paths, effects, output, durations=durations, edge_eq=eq_choices)
            st.session_state.mix_settings = settings
        except (ValueError, OSError) as error:
            target.error(f"믹스를 만들지 못했습니다. {error}")
            return

    if output.is_file() and st.session_state.get("mix_settings") == settings:
        with player if advanced else library:
            data = output.read_bytes()
            render_mix_player(data)
            st.download_button("WAV 다운로드", data, file_name=output.name, mime="audio/wav")

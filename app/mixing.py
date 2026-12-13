"""Plan transition lengths and render the audio effects and playlist WAV."""
import io
import subprocess
import wave
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from math import log10

import numpy as np
from scipy import signal

from analysis import SongAnalysis
from audio_io import SongID

SR = 44100
NOTES = "C C♯ D E♭ E F F♯ G A♭ A B♭ B".split()


@dataclass(frozen=True)
class Transition:
    outgoing: SongID
    incoming: SongID
    seconds: float


@dataclass(frozen=True)
class TransitionPlan:
    order: tuple[SongID, ...]
    transitions: tuple[Transition, ...]


def edge_profile(song: SongAnalysis, *, tail: bool) -> tuple[float, float]:
    """Continuous boundary silence and RMS of audible frames within six seconds."""
    frames = reversed(song.end_segments) if tail else iter(song.start_segments)
    elapsed = silence = power = audible = 0.0
    for frame in frames:
        width = min(frame.end_seconds - frame.start_seconds, 6 - elapsed)
        if width <= 0:
            break
        if frame.rms >= 0.0031623:  # -50 dBFS
            power += frame.rms ** 2 * width
            audible += width
        elif audible == 0:
            silence += width
        elapsed += width
    return silence, (power / audible) ** 0.5 if audible else 0.0


def recommended_seconds(left: SongAnalysis, right: SongAnalysis, maximum: float) -> float:
    if not left.end_segments or not right.start_segments:
        raise ValueError("곡별 추천에 필요한 음량 분석이 없습니다.")
    tail, a = edge_profile(left, tail=True)
    head, b = edge_profile(right, tail=False)
    # Loud boundaries need less audible overlap; leave room for quiet edges.
    db = 20 * log10(max(a, b, 0.00001))
    audible_overlap = 1 + min(1, max(0, (-10 - db) / 30)) * 3
    return min(maximum, left.duration / 2, right.duration / 2,
               round(tail + head + audible_overlap, 1))


def plan_transitions(order, catalog, cache, maximum, *, adaptive=False):
    analyses = {song_id: cache.get(song_id, catalog[song_id], analyze=adaptive)
                for song_id in order}
    transitions = []
    for outgoing, incoming in zip(order, order[1:]):
        left, right = analyses[outgoing], analyses[incoming]
        seconds = min(maximum, left.duration / 2, right.duration / 2)
        if adaptive:
            seconds = recommended_seconds(left, right, seconds)
        transitions.append(Transition(outgoing, incoming, seconds))
    return TransitionPlan(tuple(order), tuple(transitions))


def ffmpeg(args, data=None):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *args],
                       input=data, capture_output=True)
    if p.returncode:
        raise ValueError(p.stderr.decode(errors="replace")[-600:])
    return p.stdout


def excerpt(path, start, duration, *, min_seconds=1):
    raw = ffmpeg(["-ss", str(start), "-i", str(path), "-t", str(duration), "-map", "0:a:0",
                  "-ac", "2", "-ar", str(SR), "-f", "f32le", "pipe:1"])
    x = np.frombuffer(raw, "<f4").reshape(-1, 2)
    if len(x) == 0 or len(x) < min_seconds * SR:
        raise ValueError("각 곡에서 1초 이상의 구간을 선택해 주세요.")
    return x


AUTO_EQ_GAINS = (-9, 0, 0)


def bass_overlap(outgoing_path, outgoing_duration, incoming_path, seconds):
    """Measure simultaneous bass activity in the original crossfade windows."""
    outgoing = excerpt(outgoing_path, max(0, outgoing_duration - seconds), seconds, min_seconds=0)
    incoming = excerpt(incoming_path, 0, seconds, min_seconds=0)
    frame_size = SR // 10
    samples = min(len(outgoing), len(incoming))
    frames = samples // frame_size
    if not frames:
        return 0.0, 0.0, False

    lowpass = signal.butter(2, 180, fs=SR, output="sos")
    active = []
    for side in (outgoing[-frames * frame_size:], incoming[:frames * frame_size]):
        low = signal.sosfilt(lowpass, side, axis=0)
        total_power = np.mean(side.reshape(frames, frame_size, -1) ** 2, axis=(1, 2))
        bass_power = np.mean(low.reshape(frames, frame_size, -1) ** 2, axis=(1, 2))
        active.append((bass_power >= 10 ** (-32 / 10)) & (bass_power >= .25 * total_power))
    overlap = int(np.count_nonzero(active[0] & active[1]))
    fraction = overlap / frames
    return overlap / 10, fraction, overlap >= 3 and fraction >= .25


def wav(x, scale=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setparams((2, 2, SR, 0, "NONE", "PCM"))
        file.writeframes(np.round(np.clip(x * scale, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()


@dataclass(frozen=True)
class Grid:
    bpm: float
    first: float
    key: int | None
    minor: bool
    beats: tuple[float, ...] = ()


def analyze_mix_grid(x, *, track_beats=False):
    # Low-frequency attacks anchor the pulse. Chroma is calculated separately.
    mono = x.mean(axis=1)
    low = signal.sosfilt(signal.butter(3, 160, fs=SR, output="sos"), mono)
    hop = 441
    frames = low[:len(low)//hop*hop].reshape(-1, hop)
    env = np.sqrt(np.mean(frames**2, axis=1))
    onset = np.maximum(0, np.diff(env, prepend=0))
    peaks, _ = signal.find_peaks(onset, prominence=max(0.0005, onset.max()*.12), distance=22)
    bpm, first = 0., 0.
    if len(peaks) >= 4:
        intervals = np.diff(peaks)
        plausible = intervals[(intervals>=30)&(intervals<=100)]
        if len(plausible)>=3:
            period = np.median(plausible)
            if np.mean(abs(plausible-period)<period*.13) >= .55:
                bpm, first = 6000/period, peaks[0]/100
    f, power = signal.welch(mono, SR, nperseg=min(16384,len(mono)))
    idx, _ = signal.find_peaks(power)
    idx = idx[(f[idx]>60)&(f[idx]<2500)]
    chroma = np.zeros(12)
    if len(idx):
        midi = np.rint(69+12*np.log2(f[idx]/440)).astype(int)
        np.add.at(chroma, midi%12, np.sqrt(power[idx]))
    major = [6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88]
    minor = [6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17]
    scores = [np.corrcoef(chroma,np.roll(profile,i))[0,1] for profile in (major,minor)
              for i in range(12)] if chroma.std()>1e-8 else []
    best = int(np.argmax(scores)) if scores else 0
    beats = track_beat_times(mono, bpm) if track_beats and bpm else ()
    if beats:
        period = 60 / bpm
        phase = np.mean(np.exp(2j * np.pi * np.asarray(beats) / period))
        if abs(phase) >= 0.75:
            first = float(np.angle(phase) * period / (2 * np.pi))
        else:
            beats = ()
    return Grid(bpm, first, best%12 if scores and scores[best]>.45 else None, best>=12, beats)


def track_beat_times(mono, bpm):
    import librosa

    _, times = librosa.beat.beat_track(y=mono, sr=SR, hop_length=220, bpm=float(bpm), units="time")
    return tuple(map(float, times)) if len(times) >= 4 else ()


def tempo_filter(speed, semitones):
    ratio = 2**(semitones/12)
    return f"asetrate={round(SR*ratio)},aresample={SR},atempo={speed/ratio:.9f}"


def retune(x, speed, semitones):
    if speed == 1 and semitones == 0:
        return x
    chain = tempo_filter(speed,semitones)
    raw = ffmpeg(["-f","f32le","-ac","2","-ar",str(SR),"-i","pipe:0","-af",chain,
                  "-f","f32le","pipe:1"], x.astype("<f4").tobytes())
    return np.frombuffer(raw,"<f4").reshape(-1,2)


@dataclass(frozen=True)
class Settings:
    fade: bool = True
    seconds: float = 4
    beat: bool = False
    harmonic: bool = False
    eq: bool = False
    gains: tuple = (-12, 0, 0)
    loop: bool = False
    reverb: bool = False


def tuning(ga,gb,c):
    notes = []
    if c.beat and ga.bpm and gb.bpm and .65 <= ga.bpm/gb.bpm <= 1.55:
        speed = ga.bpm/gb.bpm
        notes.append(f"템포 {gb.bpm:.1f} → {ga.bpm:.1f} BPM")
    else:
        speed = 1.
        if c.beat: notes.append("박 검출 또는 템포 범위 조건 미충족 · 템포 유지")
    shift = 0
    if c.harmonic:
        if ga.key is not None and gb.key is not None:
            # Align tonics for like modes, relative major/minor for mixed modes.
            target = ga.key + 3*(int(ga.minor)-int(gb.minor))
            shift = (target-gb.key+6)%12-6
            notes.append(f"B 조옮김 {shift:+d}반음")
        else: notes.append("조성 추정 불확실 · 음높이 유지")
    return speed, shift, notes


def mix_transition(outgoing, incoming, outgoing_grid, incoming_grid, settings, *, tuned=False):
    speed, shift, notes = tuning(outgoing_grid, incoming_grid, settings)
    if not tuned:
        incoming = retune(incoming, speed, shift)

    if settings.loop:
        if outgoing_grid.beats:
            start = round(outgoing_grid.beats[-3] * SR)
            end = round(outgoing_grid.beats[-1] * SR)
        else:
            beat = 60 / outgoing_grid.bpm if outgoing_grid.bpm else 0.5
            end = len(outgoing)
            start = end - min(round(2 * beat * SR), end // 2)
        loop = outgoing[start:end]
        outgoing = np.concatenate((outgoing[:end], loop, loop, outgoing[end:]))
        notes.append(f"A 끝 {len(loop) / SR:.2f}초 × 2회 추가")

    overlap = 0
    if settings.fade:
        overlap = min(round(settings.seconds * SR), len(outgoing) // 2, len(incoming) // 2)
    join = len(outgoing) - overlap
    if settings.beat and outgoing_grid.bpm and incoming_grid.bpm and 0.65 <= outgoing_grid.bpm / incoming_grid.bpm <= 1.55:
        period = 60 / outgoing_grid.bpm
        delta = (join / SR + incoming_grid.first / speed - outgoing_grid.first) % period
        trim = round(delta * SR)
        if 0 < trim < join:
            outgoing = outgoing[:-trim]
            join -= trim

    if overlap:
        fade_in = np.linspace(0, 1, overlap)[:, None]
        intro = incoming[:overlap]
        if settings.eq:
            low_filter = signal.butter(2, 180, fs=SR, output="sos")
            high_filter = signal.butter(2, 3200, fs=SR, btype="high", output="sos")
            low = signal.sosfilt(low_filter, intro, axis=0)
            high = signal.sosfilt(high_filter, intro, axis=0)
            bands = (low, intro - low - high, high)
            adjustment = sum((10 ** (db / 20) - 1) * band for db, band in zip(settings.gains, bands))
            intro = intro + (1 - fade_in) * adjustment
        blended = outgoing[join:] * (1 - fade_in) + intro * fade_in
        mixed = np.concatenate((outgoing[:join], blended, incoming[overlap:]))
    else:
        mixed = np.concatenate((outgoing, incoming))
        if settings.eq:
            notes.append("겹침 0초 · 전환 EQ 생략")

    if settings.reverb:
        add_transition_reverb(mixed, outgoing)
    notes.append(f"겹침 {overlap / SR:.2f}초")
    return mixed, notes


def add_transition_reverb(mixed, outgoing):
    """Mix only the wet signal from the end of the outgoing track."""
    try:
        from pedalboard import Reverb
    except ImportError as error:
        raise ValueError("리버브를 쓰려면 앱의 Python 환경에 pedalboard를 설치해 주세요.") from error

    source = outgoing[-round(0.65 * SR):]
    start = len(outgoing) - len(source)
    tail_samples = min(round(0.8 * SR), len(mixed) - len(outgoing))
    # Feed silence after the source so Pedalboard can render the decay.
    effect_input = np.zeros((source.shape[1], len(source) + tail_samples), dtype=np.float32)
    effect_input[:, :len(source)] = source.T
    ramp = min(round(0.02 * SR), len(source) // 2)
    if ramp:
        effect_input[:, :ramp] *= np.linspace(0, 1, ramp)
        effect_input[:, len(source)-ramp:len(source)] *= np.linspace(1, 0, ramp)

    reverb = Reverb(room_size=0.45, damping=0.55, wet_level=0.32, dry_level=0.0)
    wet = reverb(effect_input, SR)
    # Fade out any remaining tail before returning to the original mix.
    release = min(round(0.06 * SR), wet.shape[1])
    if release:
        wet[:, -release:] *= np.linspace(1, 0, release)
    mixed[start:start + wet.shape[1]] += wet.T


def render_playlist_wav(paths, config, output, *, durations=None, edge_eq=None):
    """Keep full tracks on disk. Only the boundary windows need to fit in RAM."""
    if edge_eq is not None and len(edge_eq) != len(paths) - 1:
        raise ValueError("전환별 EQ 설정 수가 곡 순서와 일치하지 않습니다.")
    notes = []
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        current = root/"current.raw"
        fmt = ["-ac","2","-ar",str(SR),"-f","f32le"]
        ffmpeg(["-i",str(paths[0]),"-map","0:a:0",*fmt,str(current)])
        for index, path in enumerate(paths[1:]):
            edge = replace(config, seconds=durations[index]) if durations is not None else config
            if edge_eq is not None:
                edge = replace(edge, eq=edge_eq[index], gains=AUTO_EQ_GAINS)
            window = max(24 * SR, round(2 * edge.seconds * SR))
            prev = np.memmap(current,mode="r",dtype="<f4").reshape(-1,2)
            left = prev[-window:]
            ga = gb = Grid(0, 0, None, False)
            if edge.beat or edge.loop or edge.harmonic:
                if len(left) < SR:
                    raise ValueError("박이나 조성을 분석하려면 각 곡에 1초 이상의 오디오가 필요합니다.")
                ga = analyze_mix_grid(left, track_beats=edge.beat or edge.loop)
                gb = analyze_mix_grid(excerpt(path, 0, 24), track_beats=edge.beat)
            speed,shift,_ = tuning(ga,gb,edge)
            incoming = root/"incoming.raw"
            filters = ["-af","aresample=44100,"+tempo_filter(speed,shift)] if (speed,shift)!=(1.,0) else []
            ffmpeg(["-y","-i",str(path),"-map","0:a:0",*filters,*fmt,str(incoming)])
            nxt = np.memmap(incoming,mode="r",dtype="<f4").reshape(-1,2)
            right = nxt[:window]
            boundary,info = mix_transition(left,right,ga,gb,edge,tuned=True)
            notes.append(" · ".join(info))
            merged = root/"merged.raw"
            with merged.open("wb") as out:
                prev[:-len(left)].tofile(out)
                boundary.astype("<f4").tofile(out)
                nxt[len(right):].tofile(out)
            del left,right,prev,nxt
            merged.replace(current)
        pending=root/"result.wav"
        ffmpeg(["-f","f32le","-ar",str(SR),"-ac","2","-i",str(current),
                "-af","alimiter=limit=0.95:level=0:latency=1","-c:a","pcm_s16le",str(pending)])
        pending.replace(output)
    return notes

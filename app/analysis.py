"""Track features, session cache, and playlist scoring."""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import exp, fsum, isclose, isfinite, log10
from pathlib import Path
from types import MappingProxyType
from typing import Any

import librosa
import numpy as np

from audio_io import SongID, UploadedSong


SUPPORTED_EXTENSIONS = {".mp3", ".wav"}
DEFAULT_SEGMENT_SECONDS = 10.0
DEFAULT_SAMPLE_RATE = 22_050
DEFAULT_MFCC_COUNT = 13
RMS_HOP_SAMPLES = 512


class AudioAnalysisError(Exception):
    """Base exception for audio analysis failures."""


class UnsupportedAudioFormatError(AudioAnalysisError):
    """Raised when a file extension is not supported."""


class InvalidAudioFileError(AudioAnalysisError):
    """Raised when a path is missing or audio decoding fails."""


def _file_sha256(path: Path) -> str:
    """Return a content-based identifier that is stable across computers."""
    digest = hashlib.sha256()
    with path.open("rb") as audio_file:
        for chunk in iter(lambda: audio_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _finite_float(value: float | np.floating[Any]) -> float:
    """Convert a NumPy scalar to a finite built-in float for strict JSON."""
    converted = float(value)
    return converted if np.isfinite(converted) else 0.0


def _float_list(values: np.ndarray) -> list[float]:
    return [_finite_float(value) for value in np.asarray(values).ravel()]


def _analyze_region(y: np.ndarray, sample_rate: int, n_mfcc: int) -> dict[str, Any]:
    """Analyze one non-empty waveform region and return JSON-safe features."""
    # Centering permits analysis of clips shorter than the normal FFT window.
    rms = librosa.feature.rms(y=y, hop_length=RMS_HOP_SAMPLES, center=True)[0]
    mfcc = librosa.feature.mfcc(y=y, sr=sample_rate, n_mfcc=n_mfcc)
    onset = librosa.onset.onset_strength(y=y, sr=sample_rate)
    tempo = librosa.feature.tempo(onset_envelope=onset, sr=sample_rate)

    return {
        "duration_seconds": _finite_float(len(y) / sample_rate),
        "tempo_bpm": _finite_float(tempo[0]) if tempo.size else 0.0,
        "rms": {
            "hop_samples": RMS_HOP_SAMPLES,
            "mean": _finite_float(np.mean(rms)),
            "std": _finite_float(np.std(rms)),
            "values": _float_list(rms),
        },
        "mfcc": {
            "mean": _float_list(np.mean(mfcc, axis=1)),
            "std": _float_list(np.std(mfcc, axis=1)),
        },
        "rhythm": {
            "onset_strength_mean": _finite_float(np.mean(onset)) if onset.size else 0.0,
            "onset_strength_std": _finite_float(np.std(onset)) if onset.size else 0.0,
            "onset_strength": _float_list(onset),
        },
    }


def analyze_audio(
    file_path: str | Path,
    *,
    segment_seconds: float = DEFAULT_SEGMENT_SECONDS,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    n_mfcc: int = DEFAULT_MFCC_COUNT,
) -> dict[str, Any]:
    """Analyze a WAV/MP3 file, including its start and end regions.

    The returned dictionary contains only built-in JSON-compatible values and
    intentionally excludes machine-specific absolute paths. Optional RMS windows
    use non-overlapping samples at the original decoding rate.
    """
    path = Path(file_path).expanduser()
    if not path.is_file():
        raise InvalidAudioFileError(f"Audio file does not exist: {path}")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise UnsupportedAudioFormatError(
            f"Unsupported audio format '{path.suffix}'. Supported: MP3, WAV"
        )
    if segment_seconds <= 0:
        raise ValueError("segment_seconds must be greater than 0")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be greater than 0")
    if n_mfcc <= 0:
        raise ValueError("n_mfcc must be greater than 0")



    try:
        waveform, native_rate = librosa.load(path, sr=None, mono=True, dtype=np.float32)
        analysis_waveform = librosa.resample(waveform, orig_sr=native_rate, target_sr=sample_rate)
    except Exception as exc:
        raise InvalidAudioFileError(f"Could not decode audio file: {path.name}") from exc

    if waveform.size == 0:
        raise InvalidAudioFileError(f"Audio file is empty: {path.name}")

    segment_samples = min(analysis_waveform.size, max(1, round(segment_seconds * sample_rate)))
    full_features = _analyze_region(analysis_waveform, sample_rate, n_mfcc)
    start_features = _analyze_region(analysis_waveform[:segment_samples], sample_rate, n_mfcc)
    end_features = _analyze_region(analysis_waveform[-segment_samples:], sample_rate, n_mfcc)

    result = {
        "schema_version": "1.0",
        "track_id": _file_sha256(path),
        "file_name": path.name,
        "duration_seconds": _finite_float(len(analysis_waveform) / sample_rate),
        "sample_rate_hz": int(sample_rate),
        "bpm": full_features["tempo_bpm"],
        "segment_seconds_requested": _finite_float(segment_seconds),
        "full": full_features,
        "start": start_features,
        "end": end_features,
    }
    return result


@dataclass(frozen=True)
class SegmentFeatures:
    start_seconds: float
    end_seconds: float
    rms: float


@dataclass(frozen=True)
class SongAnalysis:
    song_id: SongID
    duration: float
    start_segments: tuple[SegmentFeatures, ...] = ()
    end_segments: tuple[SegmentFeatures, ...] = ()
    features: dict[str, Any] | None = None


def _boundary_segments(region: dict[str, Any], sample_rate: int) -> tuple[SegmentFeatures, ...]:
    values = region["rms"]["values"]
    hop = region["rms"].get("hop_samples", 512) / sample_rate
    duration = region["duration_seconds"]
    segments = []
    start = 0.0
    for index, rms in enumerate(values):
        end = duration if index == len(values) - 1 else min(duration, (index + 0.5) * hop)
        if end > start:
            segments.append(SegmentFeatures(start, end, rms))
        start = end
    return tuple(segments)


@dataclass(frozen=True)
class _CachedTrack:
    features: dict[str, Any]
    start: tuple[SegmentFeatures, ...]
    end: tuple[SegmentFeatures, ...]


class AnalysisCache:
    def __init__(self) -> None:
        self._tracks: dict[str, _CachedTrack] = {}

    def get(
        self,
        song_id: SongID,
        song: UploadedSong,
        *,
        analyze: bool = True,
    ) -> SongAnalysis:
        # Uploads with the same contents share an immutable path in this session.
        path = song["path"]
        track = self._tracks.get(path)
        if track is None:
            if not analyze:
                return SongAnalysis(song_id, song["duration"])
            try:
                features = analyze_audio(path)
            except (AudioAnalysisError, OSError) as error:
                raise ValueError(f'{song["name"]} 분석에 실패했습니다. {error}') from error

            sample_rate = features["sample_rate_hz"]
            track = _CachedTrack(
                features,
                _boundary_segments(features["start"], sample_rate),
                _boundary_segments(features["end"], sample_rate),
            )
            self._tracks[path] = track

        return SongAnalysis(
            song_id,
            song["duration"],
            start_segments=track.start,
            end_segments=track.end,
            features=track.features,
        )


DEFAULT_WEIGHTS = MappingProxyType({"tempo": 35, "rms": 25, "mfcc": 25, "onset": 15})
_EXACT_LIMIT = 12


def normalize_weights(weights: Mapping[str, float] | None = None) -> dict[str, float]:
    """Validate settings and express their relative weights as fractions."""
    weights = DEFAULT_WEIGHTS if weights is None else weights
    if not isinstance(weights, Mapping) or weights.keys() != DEFAULT_WEIGHTS.keys():
        raise ValueError("템포·음량·음색·리듬 강도 가중치가 모두 필요합니다.")
    if any(isinstance(value, bool) or not isinstance(value, (int, float))
           or not isfinite(value) or value < 0 for value in weights.values()):
        raise ValueError("가중치는 0 이상의 유한한 숫자여야 합니다.")
    largest = max(weights.values())
    if largest == 0:
        raise ValueError("가중치를 한 가지 이상 0보다 크게 설정하세요.")
    scaled = {key: weights[key] / largest for key in DEFAULT_WEIGHTS}
    total = fsum(scaled.values())
    return {key: value / total for key, value in scaled.items()}


def score_transition(
    previous: dict[str, Any],
    following: dict[str, Any],
    *,
    weights: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Compare the previous track's end with the following track's start."""
    return _score_transition(previous, following, normalize_weights(weights))


def _score_transition(
    previous: dict[str, Any], following: dict[str, Any], weights: Mapping[str, float],
) -> dict[str, Any]:
    end, start = previous["end"], following["start"]
    bpm_a, bpm_b = end["tempo_bpm"], start["tempo_bpm"]
    rms_a, rms_b = end["rms"]["mean"], start["rms"]["mean"]
    onset_a = end["rhythm"]["onset_strength_mean"]
    onset_b = start["rhythm"]["onset_strength_mean"]
    mfcc_a, mfcc_b = np.asarray(end["mfcc"]["mean"]), np.asarray(start["mfcc"]["mean"])
    if mfcc_a.shape != mfcc_b.shape:
        raise ValueError("Analyze all tracks with the same n_mfcc")
    if previous["sample_rate_hz"] != following["sample_rate_hz"]:
        raise ValueError("Analyze all tracks with the same sample_rate")

    # Compare loudness on a dB scale and omit tempo for regions without onsets.
    rms_gap_db = abs(20 * log10(max(rms_a, 1e-6) / max(rms_b, 1e-6)))
    # Leave the energy-dependent first coefficient to RMS when possible.
    first = 1 if mfcc_a.size > 1 else 0
    mfcc_gap = float(np.sqrt(np.mean((mfcc_a[first:] - mfcc_b[first:]) ** 2)))
    components = {
        "rms": exp(-rms_gap_db / 12),
        "mfcc": exp(-mfcc_gap / 30),
        "onset": 1 - abs(onset_a - onset_b) / max(onset_a, onset_b, 1e-9),
    }
    tempo_gap = abs(bpm_a - bpm_b) if min(bpm_a, bpm_b, onset_a, onset_b) > 0 else None
    if tempo_gap is not None:
        components["tempo"] = exp(-tempo_gap / 20)
    active_total = fsum(weights[key] for key in components)
    effective_weights = {key: weights[key] / active_total for key in components} if active_total else {}
    contributions = {key: weight * components[key] for key, weight in effective_weights.items()}
    return {
        "score": fsum(contributions.values()),
        "components": components,
        "effective_weights": effective_weights,
        "contributions": contributions,
        "differences": {"tempo": tempo_gap, "rms": rms_gap_db, "mfcc": mfcc_gap,
                        "onset": abs(onset_a - onset_b)},
    }


def _exact_order(scores: list[list[float]]) -> tuple[int, ...]:
    # For each visited set and final track, keep its best partial path.
    count = len(scores)
    states: list[dict[int, tuple[float, tuple[int, ...]]]] = [
        {} for _ in range(1 << count)
    ]
    for index in range(count):
        states[1 << index][index] = (0.0, (index,))
    for mask, paths in enumerate(states):
        for last, (total, path) in paths.items():
            for index in range(count):
                bit = 1 << index
                if mask & bit:
                    continue
                target = states[mask | bit]
                candidate = total + scores[last][index]
                if index not in target or candidate > target[index][0]:
                    target[index] = (candidate, (*path, index))
    return max(states[-1].values(), key=lambda item: item[0])[1]


def _greedy_order(scores: list[list[float]]) -> tuple[int, ...]:
    def from_start(start: int) -> tuple[int, ...]:
        path = [start]
        remaining = set(range(len(scores))) - {start}
        while remaining:
            next_index = max(remaining, key=lambda index: (scores[path[-1]][index], -index))
            path.append(next_index)
            remaining.remove(next_index)
        return tuple(path)

    return max(
        (from_start(index) for index in range(len(scores))),
        key=lambda path: sum(scores[a][b] for a, b in zip(path, path[1:])),
    )


def recommend_playlist(
    tracks: Sequence[dict[str, Any]], *, weights: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Compare input and recommended orders using the same feature weights."""
    weights = normalize_weights(weights)
    count = len(tracks)
    transitions = {
        (a, b): _score_transition(tracks[a], tracks[b], weights)
        for a in range(count) for b in range(count) if a != b
    }
    scores = [
        [transitions[a, b]["score"] if a != b else 0.0 for b in range(count)]
        for a in range(count)
    ]
    exact = count <= _EXACT_LIMIT
    order = (_exact_order(scores) if exact else _greedy_order(scores)) if count else ()
    current_order = tuple(range(count))

    def path_score(path):
        return fsum(scores[a][b] for a, b in zip(path, path[1:]))

    current_score = path_score(current_order)
    proposed_score = path_score(order)
    if proposed_score < current_score or isclose(proposed_score, current_score, abs_tol=1e-12):
        order = current_order
        proposed_score = current_score

    edges = [
        {"from_index": a, "to_index": b, **transitions[a, b]}
        for a, b in zip(order, order[1:])
    ]
    return {
        "schema_version": "1.0",
        "method": "exact" if exact else "greedy",
        "track_indices": list(order),
        "track_ids": [tracks[index]["track_id"] for index in order],
        "total_score": proposed_score,
        "transitions": edges,
        "current_transitions": [
            {"from_index": a, "to_index": a + 1, **transitions[a, a + 1]}
            for a in range(count - 1)
        ],
        "weights": weights,
    }


def recommend_uploaded_songs(
    songs: Mapping[SongID, SongAnalysis], *, weights: Mapping[str, float] | None = None,
) -> dict:
    """Return recommendation details keyed by the uploaded songs' stable IDs."""
    tracks = []
    for song in songs.values():
        if song.features is None:
            raise ValueError(f"곡 분석 정보를 찾을 수 없습니다. ({song.song_id})")
        tracks.append(song.features)

    ids = list(songs)
    result = recommend_playlist(tracks, weights=weights)
    indices = result["track_indices"]
    if any(type(i) is not int for i in indices) or sorted(indices) != list(range(len(ids))):
        raise ValueError("추천 결과의 곡 번호가 업로드 목록과 일치하지 않습니다.")
    return {**result, "before": ids, "after": [ids[i] for i in indices]}

# melolink

로컬 MP3·WAV 파일의 시작과 끝을 분석해 연결하기 좋은 재생 순서를 추천하고, 인접한 곡의 전환을 비교해서 들을 수 있는 오픈소스프로그래밍 팀 프로젝트입니다.

- 음량(RMS), 음색(MFCC), 템포, 리듬 강도를 바탕으로 순서를 추천하고, 추천 전후 점수와 전환별 점수를 표시합니다.
- 크로스페이드, 비트매칭, 하모닉 믹싱, EQ, 리버브, 루프 효과를 설정할 수 있습니다.
- 전환 구간의 A/B 비교를 듣고 최종 믹스를 WAV로 저장할 수 있습니다.

## 최종 제출본 실행

최종 제출 앱의 진입점은 [app/app.py](app/app.py)입니다. Python 3.14와 FFmpeg를 준비하고, 저장소 루트에서 아래 명령을 실행합니다. Windows에서는 FFmpeg 설치 후 `ffmpeg`와 `ffprobe`가 PATH에서 실행되도록 설정합니다.

### macOS

Homebrew를 사용하는 경우 `brew install ffmpeg`로 FFmpeg를 설치합니다.

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -r app/requirements.txt
.venv/bin/python -m streamlit run app/app.py
```

### Windows PowerShell

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app/requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app/app.py
```

터미널에 표시된 로컬 주소를 브라우저에서 열고 **업로드 · 곡 순서** 탭에서 음원 두 곡 이상을 추가합니다. **설정 → 믹싱 → 전환 구간 비교 듣기**에서 A/B 비교를 만들 수 있습니다.

## 소스 구조

| 파일 | 역할 |
|---|---|
| `app/app.py` | Streamlit 진입점과 탭 |
| `app/analysis.py`, `app/playlist.py` | 음원 특징 추출, 순서 추천, 목록과 점수 UI |
| `app/mixing.py`, `app/mixing_ui.py` | 전환 계획, 믹싱 처리, 설정과 A/B 비교 |
| `app/audio_io.py`, `app/playback.py`, `app/web/` | 음원 입력, 브라우저 플레이어 연동, 재생과 편집 UI |

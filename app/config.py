"""앱 설정. 환경 변수로 일부 값을 덮어쓸 수 있다."""
from __future__ import annotations

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("YTI_DATA_DIR", ROOT_DIR / "data"))
STATIC_DIR = ROOT_DIR / "static"

HOST = "127.0.0.1"  # 로컬 전용. 절대 0.0.0.0으로 바꾸지 말 것.
PORT = int(os.environ.get("YTI_PORT", "8765"))

DB_PATH = DATA_DIR / "yt_insight.db"
LOG_PATH = DATA_DIR / "app.log"

# YouTube로 나가는 요청 사이 최소 간격(초)
MIN_REQUEST_INTERVAL_SEC = float(os.environ.get("YTI_MIN_INTERVAL", "2.0"))

# 트랙 자동 선택 시 언어 우선순위. 목록에 없으면 영상 원어(첫 트랙)를 쓴다.
LANGUAGE_PRIORITY: list[str] = ["ko", "en"]

# 추출기 순서. 이름은 각 Extractor.name과 일치해야 한다.
EXTRACTOR_ORDER: list[str] = ["transcript_api", "ytdlp"]

# 테스트·진단용: 여기에 적힌 추출기는 강제로 실패시킨다 (예: "transcript_api")
FORCE_FAIL_EXTRACTORS: set[str] = {
    name.strip()
    for name in os.environ.get("YTI_FORCE_FAIL", "").split(",")
    if name.strip()
}

# 후처리
REMOVE_SOUND_TAGS = True
PARAGRAPH_MAX_CHARS = 400
PARAGRAPH_GAP_SEC = 2.0

HISTORY_LIMIT = 50

# 음성 인식 (v2): 자막 없는 영상에서 mlx-whisper로 받아 적기
WHISPER_MODEL = os.environ.get("YTI_WHISPER_MODEL", "mlx-community/whisper-large-v3-turbo")
WHISPER_MAX_DURATION_SEC = int(float(os.environ.get("YTI_WHISPER_MAX_MIN", "180")) * 60)
# 완료·실패한 음성 인식 작업을 메모리에 보관하는 개수
JOB_HISTORY_LIMIT = 20

# 재생목록 (v2): 집 IP 보호를 위해 한 번에 가져올 편수와 속도를 제한한다
PLAYLIST_MAX_ITEMS = 200   # 목록에 보여 줄 최대 편수
PLAYLIST_BATCH_MAX = 30    # 한 번에 가져올 최대 편수
PLAYLIST_GAP_SEC = float(os.environ.get("YTI_PLAYLIST_GAP", "5.0"))  # 영상 사이 최소 간격

# 노트 만들기 (v3): Claude API
NOTES_MODEL = os.environ.get("YTI_NOTES_MODEL", "claude-opus-5-5")
NOTES_EFFORT = os.environ.get("YTI_NOTES_EFFORT", "medium")  # low | medium | high
NOTES_MAX_TOKENS = 32000
# 비용 표시용 단가 (USD / 100만 토큰). 모델을 바꾸면 함께 바꾼다.
NOTES_PRICE_PER_MTOK = {"input": 4.0, "output": 20.0}

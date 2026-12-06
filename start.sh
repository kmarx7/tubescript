#!/usr/bin/env bash
# yt-insight 실행: venv 준비 → 서버 실행 → 브라우저 열기
set -euo pipefail
cd "$(dirname "$0")"

HOST="127.0.0.1"
PORT="${YTI_PORT:-8765}"
URL="http://${HOST}:${PORT}"

# Python 3.11 이상 찾기
PY=""
for cand in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$cand"; break
  fi
done
if [ -z "$PY" ]; then
  echo "❌ Python 3.11 이상이 필요합니다. 'brew install python@3.12'로 설치하세요." >&2
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "▶ 가상환경을 만들고 의존성을 설치합니다 (처음 한 번)…"
  "$PY" -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet -r requirements.txt
fi

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "⚠️  포트 $PORT 가 이미 사용 중입니다."
  echo "   이미 yt-insight가 실행 중이라면 브라우저에서 $URL 을 여세요."
  echo "   다른 포트로 실행: YTI_PORT=8766 ./start.sh"
  echo "   사용 중인 프로세스 확인: lsof -nP -iTCP:$PORT -sTCP:LISTEN"
  exit 1
fi

if ! command -v deno >/dev/null 2>&1 && ! command -v node >/dev/null 2>&1; then
  echo "ℹ️  JS 런타임(deno 또는 node)이 없습니다. yt-dlp(2순위 추출기)가 일부 영상에서 실패할 수 있습니다."
  echo "   설치: brew install deno"
fi

# 서버가 뜨면 브라우저 열기
(
  for _ in $(seq 1 50); do
    if curl -fs "$URL/api/health" >/dev/null 2>&1; then open "$URL"; exit 0; fi
    sleep 0.2
  done
) &

echo "▶ $URL 에서 실행합니다. 종료하려면 Ctrl+C"
exec .venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT"

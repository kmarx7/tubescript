#!/usr/bin/env bash
# 백그라운드에서 실행 중인 yt-insight 서버를 끈다 (바탕화면 아이콘으로 켠 경우).
PORT="${YTI_PORT:-8765}"
PIDS="$(lsof -nP -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"
if [ -z "$PIDS" ]; then
  echo "실행 중인 서버가 없습니다 (포트 $PORT)."
  exit 0
fi
kill $PIDS && echo "✅ 서버를 껐습니다 (포트 $PORT)."

#!/usr/bin/env bash
# 추출 라이브러리 업데이트. YouTube 구조가 바뀌어 추출이 실패할 때 먼저 실행하세요.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "❌ .venv가 없습니다. 먼저 ./start.sh 를 한 번 실행하세요." >&2
  exit 1
fi

echo "▶ 추출 라이브러리를 업데이트합니다…"
.venv/bin/pip install --quiet -U youtube-transcript-api yt-dlp yt-dlp-ejs
.venv/bin/pip freeze > requirements.lock
.venv/bin/pip list 2>/dev/null | grep -iE '^(youtube-transcript-api|yt-dlp|yt-dlp-ejs) '

PORT="${YTI_PORT:-8765}"
echo
echo "▶ /api/health 결과"
if curl -fs "http://127.0.0.1:${PORT}/api/health" 2>/dev/null | .venv/bin/python -m json.tool; then
  echo
  echo "※ 실행 중인 서버는 이전 버전을 쓰고 있습니다. 새 버전을 쓰려면 서버를 재시작하세요."
else
  echo "(서버가 실행 중이 아니어서 앱 없이 확인합니다)"
  .venv/bin/python - <<'PY'
import json
from fastapi.testclient import TestClient
from app.main import app
print(json.dumps(TestClient(app).get("/api/health").json(), ensure_ascii=False, indent=2))
PY
fi

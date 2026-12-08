#!/usr/bin/env bash
# 바탕화면 아이콘이 부르는 실행기: 서버가 떠 있으면 브라우저만 열고, 아니면 백그라운드로 켠 뒤 연다.
# 실패하면 사용자에게 보여 줄 한국어 메시지를 stderr로 내고 1로 끝난다.
cd "$(dirname "$0")/.." || exit 1
PROJECT="$(pwd)"
# Finder에서 실행하면 PATH에 Homebrew가 없다 (python, ffmpeg, deno를 찾도록 추가)
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PORT="${YTI_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"

# 화면이 끝까지 오는지 본다. 오래 켜 둔 서버는 macOS 문서 폴더 접근 권한을 잃을 수 있는데,
# 그때도 /api/health는 200이라 health만 보면 빈 화면을 열게 된다.
page_ok() { curl -fs -m 10 "$URL/" 2>/dev/null | grep -q '</html>'; }

if page_ok; then
  open "$URL"; exit 0
fi

# 떠 있지만 화면을 못 주는 서버면 끄고 새로 켠다 (이 프로젝트의 서버만)
SERVER="$PROJECT/.venv/bin/uvicorn"
if pgrep -f "$SERVER" >/dev/null; then
  pkill -f "$SERVER"
  for _ in $(seq 1 20); do pgrep -f "$SERVER" >/dev/null || break; sleep 0.5; done
  pkill -9 -f "$SERVER"
  sleep 0.5
fi

mkdir -p data
LOG="$PROJECT/data/server.log"
# start.sh가 서버를 띄우고 준비되면 브라우저를 연다. 출력은 모두 로그로 (호출한 앱이 기다리지 않게)
nohup ./start.sh </dev/null >"$LOG" 2>&1 &

# 처음 실행(의존성 설치)은 몇 분 걸릴 수 있다: 최대 5분 기다린다
for _ in $(seq 1 300); do
  page_ok && exit 0
  # 이 프로젝트의 서버·설치 과정만 본다 (다른 프로젝트의 uvicorn과 헷갈리지 않게)
  if ! pgrep -f "$PROJECT/.venv/bin/(uvicorn|pip)" >/dev/null && ! pgrep -f "$PROJECT/start.sh|\./start.sh" >/dev/null; then
    break
  fi
  sleep 1
done
echo "서버를 시작하지 못했습니다. 로그: $LOG" >&2
tail -n 4 "$LOG" >&2 2>/dev/null
exit 1

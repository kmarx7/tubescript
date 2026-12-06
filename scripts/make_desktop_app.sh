#!/usr/bin/env bash
# 바탕화면에 yt-insight.app을 만든다. 더블클릭하면 서버를 켜고 브라우저로 연다.
# 프로젝트 폴더를 옮겼다면 이 스크립트를 다시 실행하세요.
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT="$(pwd)"
DEST="${1:-$HOME/Desktop}"
APP="$DEST/yt-insight.app"

[ -f assets/icon-1024.png ] || { echo "❌ assets/icon-1024.png 이 없습니다." >&2; exit 1; }

echo "▶ $APP 를 만듭니다…"
rm -rf "$APP"
WORK="$(mktemp -d)"
ICNS="$WORK/AppIcon.icns"

# 아이콘: 1024 PNG → 크기별 PNG → .icns (macOS 기본 도구만 사용)
ICONSET="$WORK/AppIcon.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  sips -z $size $size assets/icon-1024.png --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z $double $double assets/icon-1024.png --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$ICNS"

# AppleScript 앱으로 만든다: macOS가 처음 한 번 '문서 폴더 접근' 허용을 물어본다.
# (셸 스크립트만 든 앱은 허용 창 없이 문서 폴더 접근이 막힌다)
SCRIPT="$(mktemp -d)/launcher.applescript"
cat > "$SCRIPT" <<APPLESCRIPT
try
  do shell script quoted form of "$PROJECT/scripts/launch.sh"
on error errMsg
  display dialog errMsg with title "yt-insight" buttons {"확인"} default button 1 with icon caution
end try
APPLESCRIPT
osacompile -o "$APP" "$SCRIPT"
rm -rf "$(dirname "$SCRIPT")"
cp "$ICNS" "$APP/Contents/Resources/applet.icns"
# 최근 macOS는 Assets.car의 기본 스크립트 아이콘을 먼저 쓴다: 지우고 .icns만 쓰게 한다
rm -f "$APP/Contents/Resources/Assets.car"
plutil -remove CFBundleIconName "$APP/Contents/Info.plist" 2>/dev/null || true
plutil -replace CFBundleIdentifier -string "local.yt-insight.launcher" "$APP/Contents/Info.plist"
plutil -replace CFBundleName -string "yt-insight" "$APP/Contents/Info.plist"
# 아이콘을 바꿨으니 다시 서명 (로컬 ad-hoc 서명)
codesign --force --deep -s - "$APP" >/dev/null 2>&1 || true

# Finder가 새 아이콘을 바로 보이게
touch "$APP"
rm -rf "$WORK"
echo "✅ 완료: 바탕화면의 yt-insight 아이콘을 더블클릭하세요."

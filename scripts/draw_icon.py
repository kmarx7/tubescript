"""yt-insight 로고를 그린다 → assets/icon-1024.png, static/favicon.png

실행: ~/.claude/venvs/pptx/bin/python scripts/draw_icon.py  (Pillow가 있는 아무 파이썬)
결과 PNG는 저장소에 들어 있으므로 평소에는 다시 그릴 필요가 없다.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
S = 4  # 4배로 그린 뒤 줄여 가장자리를 매끄럽게 한다
N = 1024 * S

# 앱 강조색 oklch(0.56 0.17 35)과 같은 주홍색, 글자색은 따뜻한 흰색
ACCENT = (190, 66, 38, 255)
INK = (255, 248, 243, 255)


def box(x0, y0, x1, y1):
    return [x0 * S, y0 * S, x1 * S, y1 * S]


def draw() -> Image.Image:
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))

    # macOS 아이콘 격자: 1024 안에 824 본체, 아래로 옅은 그림자
    shadow = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(box(100, 118, 924, 942), radius=185 * S, fill=(0, 0, 0, 70))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18 * S)))

    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box(100, 100, 924, 924), radius=185 * S, fill=ACCENT)

    # 재생 버튼 (둥근 삼각형): 같은 색 선을 두껍게 둘러 모서리를 둥글게 만든다
    tri = [(282 * S, 318 * S), (282 * S, 506 * S), (444 * S, 412 * S)]
    d.polygon(tri, fill=INK)
    d.line(tri + [tri[0]], fill=INK, width=34 * S, joint="curve")
    for x, y in tri:
        r = 17 * S
        d.ellipse([x - r, y - r, x + r, y + r], fill=INK)

    # 스크립트 줄: 재생 버튼 옆 한 줄 + 아래 두 줄 (영상 → 글)
    h = 58
    for x0, x1, y in ((512, 760, 412), (264, 760, 584), (264, 620, 712)):
        d.rounded_rectangle(box(x0, y - h / 2, x1, y + h / 2), radius=h / 2 * S, fill=INK)

    return img.resize((1024, 1024), Image.LANCZOS)


def main() -> None:
    icon = draw()
    (ROOT / "assets").mkdir(exist_ok=True)
    icon.save(ROOT / "assets" / "icon-1024.png")
    # 브라우저 탭 아이콘: 그림자 없이 본체만 잘라 작게
    icon.crop((92, 92, 932, 932)).resize((128, 128), Image.LANCZOS).save(ROOT / "static" / "favicon.png")
    print("saved assets/icon-1024.png, static/favicon.png")


if __name__ == "__main__":
    main()

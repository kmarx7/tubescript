"""실제 영상 테스트(pytest -m live) 대상. 2026-12-06에 직접 찾아 트랙 구성을 확인했다.

영상이 삭제되거나 자막 구성이 바뀌면 테스트가 실패할 수 있다. 그때는 같은 유형의 영상으로 교체한다.
"""

# 재생목록: TED-Ed 공개 목록 (2026-12-08 확인, 32편)
LIVE_PLAYLIST = "PLQy6F-yzGBQ8"

LIVE_VIDEOS = {
    # 1. 수동 한국어 자막: TED-Ed, 수동 자막 19개 (ko 수동 포함)
    "manual_ko": {
        "id": "de56W-F93nw",
        "title": "The Akune brothers: Siblings on opposite sides of war (TED-Ed)",
    },
    # 2. 자동 생성 영어 자막만: 단편 영화, 트랙은 en 자동 1개뿐
    "auto_en_only": {
        "id": "xVNMedsWhl8",
        "title": "Two Minutes | Award Winning Short Film",
    },
    # 3. 여러 언어 자막: TED-Ed, 수동 자막 43개
    "multi_language": {
        "id": "z-IR48Mb3W0",
        "title": "What is depression? - Helen M. Farrell (TED-Ed)",
    },
    # 4. Shorts: TED 채널 Shorts 탭에서 가져옴, en 자동 자막
    "shorts": {
        "id": "sbJVgKcfxmc",
        "url": "https://www.youtube.com/shorts/sbJVgKcfxmc",
        "title": "Coffee tastes better with a little gratitude (TED Shorts)",
    },
    # 5. 자막 없음: 빗소리 10시간, TranscriptsDisabled
    "no_captions": {
        "id": "8plwv25NYRo",
        "title": "10 Hours of Rain Sound Relaxation",
    },
}

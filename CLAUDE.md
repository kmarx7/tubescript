# yt-insight — YouTube 스크립트 추출기 (로컬 웹앱)

> 이 파일은 Claude Code가 이 프로젝트에서 작업할 때 따르는 기준 문서입니다.
> 구현 중 판단이 필요하면 이 문서의 **원칙 → 범위 → 완료 기준** 순서로 우선합니다.

---

## 1. 목표

YouTube URL을 입력하면 해당 영상의 스크립트(자막)를 추출해 보여주고, 복사·다운로드할 수 있는 **로컬 전용 웹앱**을 만든다.
추출 결과는 이후 단계(v3)에서 Claude API로 요약·분석할 수 있도록 **구조화된 JSON으로도 저장**한다.

## 2. 핵심 원칙 (반드시 지킬 것)

1. **로컬 전용.** `127.0.0.1`에만 바인딩한다. 클라우드 배포를 전제로 한 코드(서버리스 함수, 외부 프록시 등)를 넣지 않는다.
   - 이유: YouTube는 클라우드·데이터센터 IP의 자막 요청을 차단한다. 집 IP에서 돌리는 것이 이 앱의 전제다.
2. **깨지는 것을 전제로 설계.** 비공식 경로를 쓰므로 언젠가 실패한다. 추출기는 인터페이스로 분리하고, 실패하면 다음 추출기로 자동으로 넘어간다.
3. **실제 동작 확인 전에는 "완료"가 아니다.** 코드를 다 썼다고 끝내지 말고, 8장의 실제 영상 테스트를 통과해야 완료다.
4. **집 IP 보호.** 같은 영상은 캐시에서 응답하고, 연속 요청 사이에는 지연을 둔다. 대량 수집 기능은 v1에 넣지 않는다.
5. **단순하게.** 프론트엔드 빌드 도구(npm, 번들러) 없이 FastAPI가 정적 HTML/JS/CSS를 직접 서빙한다.

## 3. 기술 스택

- Python 3.11+ / FastAPI / Uvicorn
- `youtube-transcript-api` (1순위 추출기)
- `yt-dlp` (2순위 추출기)
- SQLite (표준 라이브러리 `sqlite3`) — 캐시와 이력
- 프론트엔드: 순수 HTML + 바닐라 JS + CSS (단일 페이지)
- 테스트: pytest
- 의존성은 `requirements.txt`에 **최소 버전을 명시**한다. 실제 설치된 버전은 `requirements.lock`으로 기록한다.

### ⚠️ 라이브러리 함정

- `youtube-transcript-api`는 **v1.2.0부터 인터페이스가 바뀌었다.**
  - ❌ `YouTubeTranscriptApi.get_transcript(video_id)` — 옛 방식, AttributeError 발생
  - ✅ `ytt = YouTubeTranscriptApi(); ytt.list(video_id)` / `ytt.fetch(video_id, languages=[...])`
  - 구현 전에 설치된 버전의 실제 API를 `help()` 또는 소스로 확인할 것. 웹 예제를 그대로 믿지 말 것.
- `yt-dlp`로 자막을 받을 때 PO Token이 필요할 수 있다. 필요하면 `bgutil-ytdlp-pot-provider` 플러그인을 쓴다. JS 런타임(deno 또는 node)이 없다는 경고가 나오면 README에 설치 안내를 추가한다.
  - yt-dlp 경로가 환경 문제로 동작하지 않으면 **그 사실을 README와 앱 상태 화면에 명시**하고, 1순위 추출기만으로 v1을 완성한다. 억지로 우회하지 않는다.

## 4. 디렉터리 구조

```
yt-insight/
├── CLAUDE.md
├── README.md                 # 설치·실행·업데이트 방법 (한국어)
├── requirements.txt
├── start.sh                  # venv 생성/활성화 → 서버 실행 → 브라우저 열기
├── update.sh                 # 추출 라이브러리 업데이트 (pip install -U ...)
├── app/
│   ├── main.py               # FastAPI 앱, 라우터, 정적 파일 서빙
│   ├── config.py             # 포트, DB 경로, 지연 시간, 언어 우선순위
│   ├── url_parser.py         # URL → video_id
│   ├── models.py             # Transcript, Segment 등 데이터 클래스
│   ├── extractors/
│   │   ├── base.py           # Extractor 인터페이스, 공통 예외
│   │   ├── transcript_api.py # 1순위
│   │   ├── ytdlp.py          # 2순위
│   │   └── chain.py          # 순서대로 시도, 실패 사유 누적
│   ├── postprocess.py        # 자동 자막 문장 병합, 정리
│   ├── formatters.py         # txt / md / srt / json 변환
│   ├── cache.py              # SQLite 캐시
│   └── errors.py             # 내부 예외 → 사용자용 한국어 메시지
├── static/
│   ├── index.html
│   ├── app.js
│   └── style.css
├── data/                     # SQLite DB, 내보낸 JSON (git 제외)
└── tests/
    ├── test_url_parser.py
    ├── test_postprocess.py
    ├── test_formatters.py
    ├── test_cache.py
    └── test_live.py          # 실제 YouTube 호출 (마커로 분리)
```

## 5. 기능 명세 (v1)

### 5.1 URL 파싱 (`url_parser.py`)

아래 형식을 모두 `video_id`(11자)로 변환한다. 형식이 맞지 않으면 명확한 오류를 낸다.

| 입력 예시 형태 | 비고 |
| --- | --- |
| `https://www.youtube.com/watch?v=ID` | 기본 |
| `https://youtube.com/watch?v=ID&t=120s&list=...` | 다른 파라미터 무시 |
| `https://youtu.be/ID?si=...` | 공유 링크 |
| `https://www.youtube.com/shorts/ID` | Shorts |
| `https://www.youtube.com/live/ID` | 라이브 다시보기 |
| `https://m.youtube.com/watch?v=ID` | 모바일 |
| `https://www.youtube.com/embed/ID` | 임베드 |
| `ID` (11자만 입력) | 그대로 허용 |
| 앞뒤 공백, `http://`, 스킴 생략 | 정규화 |

재생목록 단독 URL(`playlist?list=`)은 v1에서 지원하지 않는다는 안내를 반환한다.

### 5.2 추출기 체인 (`extractors/`)

```python
class Extractor(Protocol):
    name: str
    def list_tracks(self, video_id: str) -> list[TrackInfo]: ...
    def fetch(self, video_id: str, track: TrackInfo) -> Transcript: ...
```

- `chain.py`는 1순위 → 2순위 순서로 시도하고, 각 단계의 실패 사유를 모아 둔다.
- **재시도하지 않을 오류**(자막 꺼짐, 영상 없음, 비공개)는 다음 추출기로 넘기지 않고 즉시 반환한다. 어느 추출기를 써도 결과가 같기 때문이다.
- **넘길 오류**(차단, 429, 파싱 실패, 알 수 없는 예외)만 다음 추출기로 넘긴다.
- 결과에 어떤 추출기가 성공했는지(`extractor` 필드)를 기록한다.

### 5.3 자막 트랙 선택 규칙

1. 사용자가 언어를 직접 고르면 그 언어를 쓴다.
2. 고르지 않으면 우선순위: **수동 자막 > 자동 생성 자막**, 그리고 언어는 `ko` → `en` → 영상 원어 순서. 이 순서는 `config.py`에서 바꿀 수 있게 한다.
3. UI에는 사용 가능한 트랙 목록(언어, 수동/자동 여부)을 보여 주고, 다른 트랙으로 바꿔 다시 불러올 수 있게 한다.
4. 자동 번역 자막은 v1에서 제외한다.

### 5.4 후처리 (`postprocess.py`)

- 자동 생성 자막의 잘게 끊긴 조각을 **문장 단위로 병합**한다 (문장부호, 간격, 최대 길이 기준).
- `[음악]`, `[Music]`, `[박수]` 같은 효과음 태그는 옵션으로 제거한다 (기본값: 제거).
- HTML 엔티티와 불필요한 줄바꿈, 중복 공백을 정리한다.
- 원본 세그먼트와 병합된 문단을 **둘 다 보존**한다 (원본은 SRT 출력용).

### 5.5 출력 형식 (`formatters.py`)

| 형식 | 내용 |
| --- | --- |
| TXT | 병합된 본문만 |
| Markdown | 제목·채널·URL 헤더 + `[mm:ss]` 타임스탬프가 붙은 문단 |
| SRT | 원본 세그먼트 기준 |
| JSON | 아래 스키마 (v3 요약 기능의 입력) |

```json
{
  "video_id": "string",
  "url": "string",
  "title": "string",
  "channel": "string",
  "duration_sec": 0,
  "language": "ko",
  "is_generated": true,
  "extractor": "transcript_api",
  "fetched_at": "ISO-8601",
  "segments": [{"start": 0.0, "duration": 0.0, "text": "..."}],
  "paragraphs": [{"start": 0.0, "end": 0.0, "text": "..."}],
  "full_text": "..."
}
```

- 메타데이터(제목, 채널, 길이)는 가능한 추출기에서 가져오고, 없으면 YouTube oEmbed(`https://www.youtube.com/oembed?url=...&format=json`)로 제목과 채널만 보충한다. 실패해도 자막 추출 자체는 성공으로 처리한다.

### 5.6 캐시 (`cache.py`)

- 테이블: `transcripts(video_id, language, is_generated, payload_json, fetched_at, PRIMARY KEY(video_id, language, is_generated))`
- 같은 키를 요청하면 캐시에서 응답하고, UI에 "캐시됨 · 가져온 시각"을 표시한다.
- UI의 "새로 가져오기" 버튼으로 캐시를 무시하고 다시 요청할 수 있다.
- `history` 화면: 최근 추출 목록(제목, 언어, 시각)을 보여 주고 클릭하면 다시 연다.

### 5.7 요청 보호

- YouTube로 나가는 요청 사이에 최소 간격을 둔다 (기본 2초, `config.py`).
- 동시 요청은 하나만 처리한다 (전역 lock 또는 큐).

### 5.8 오류 메시지 (`errors.py`)

사용자에게는 원인과 할 수 있는 조치를 한국어로 보여 준다. 상세 내용(예외 클래스, 추출기별 실패 사유)은 접을 수 있는 "자세히" 영역에 둔다.

| 상황 | 사용자 메시지 방향 |
| --- | --- |
| URL 형식 오류 | 지원하는 URL 형식 안내 |
| 자막 꺼짐 / 자막 없음 | "이 영상은 자막을 제공하지 않습니다" (v2 음성 인식 예고) |
| 요청한 언어 없음 | 사용 가능한 언어 목록 제시 |
| 영상 없음 / 비공개 / 삭제 | 영상 상태 안내 |
| 연령 제한 / 회원 전용 | v1에서는 지원하지 않음 안내 |
| 차단 / 429 | "YouTube가 요청을 일시적으로 막았습니다. 잠시 후 다시 시도하거나 `update.sh`로 라이브러리를 업데이트하세요" |
| 알 수 없음 | 로그 위치 안내 |

### 5.9 API 엔드포인트

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/` | 웹 UI |
| POST | `/api/tracks` | `{url}` → video_id, 메타데이터, 사용 가능한 트랙 목록 |
| POST | `/api/transcript` | `{url, language?, is_generated?, force_refresh?}` → JSON 스키마 |
| GET | `/api/export/{video_id}?format=txt\|md\|srt\|json&language=` | 파일 다운로드 |
| GET | `/api/history` | 최근 추출 목록 |
| GET | `/api/health` | 추출기별 사용 가능 여부, 라이브러리 버전 |

### 5.10 UI (`static/`)

- 한 화면 구성: URL 입력창 + "가져오기" 버튼 → 영상 정보 카드(제목, 채널, 길이, 썸네일) → 트랙 선택 → 본문.
- 본문 보기 토글: **문단 보기 / 타임스탬프 보기**. 타임스탬프를 클릭하면 해당 시점의 YouTube 링크(`&t=`)를 새 탭으로 연다.
- 버튼: 전체 복사, TXT·MD·SRT·JSON 다운로드, 새로 가져오기.
- 본문 내 검색(하이라이트).
- 로딩 상태, 오류 상태를 명확히 표시한다.
- 한국어 UI, 다크 모드 대응(`prefers-color-scheme`), 깔끔하고 읽기 쉬운 본문 타이포그래피.
- 붙여넣기 시 자동으로 가져오기를 시작하는 옵션.

### 5.11 실행 스크립트

- `start.sh`: `.venv`가 없으면 만들고 의존성을 설치한 뒤, `uvicorn app.main:app --host 127.0.0.1 --port 8765`로 실행하고 macOS `open`으로 브라우저를 연다. 포트가 사용 중이면 안내한다.
- `update.sh`: `pip install -U youtube-transcript-api yt-dlp` 실행 후 `/api/health` 결과를 출력한다.
- README에 Mac 기준 설치·실행·업데이트·문제 해결 방법을 한국어로 적는다.

## 6. v1 범위 밖 (넣지 말 것)

- 재생목록·채널 일괄 추출 → v2
- 자막 없는 영상의 음성 인식(로컬 Whisper, Apple Silicon은 `mlx-whisper`) → v2
- Claude API 요약·분석 → v3 (단, JSON 스키마는 v1부터 이를 고려해 둔다)
- 로그인, 쿠키를 사용한 회원 전용·연령 제한 영상 접근
- 클라우드 배포, 다중 사용자

## 7. 코딩 규칙

- 타입 힌트를 사용하고, 함수는 한 가지 일만 하게 작게 나눈다.
- 추출 라이브러리 호출은 반드시 `extractors/` 안에만 둔다. 다른 모듈은 라이브러리를 직접 import하지 않는다 (라이브러리가 바뀌어도 수정 범위를 한정하기 위해).
- 로그는 `data/app.log`에 남긴다 (요청 URL, 추출기, 성공/실패, 소요 시간).
- 주석과 사용자용 문자열은 한국어, 식별자는 영어.

## 8. 완료 기준 (Definition of Done)

### 8.1 단위 테스트 (네트워크 없이)

- `url_parser`: 5.1 표의 모든 형식과 잘못된 입력 케이스
- `postprocess`: 자동 자막 조각 병합, 효과음 태그 제거
- `formatters`: 같은 입력으로 4개 형식이 모두 올바르게 생성되는지 (SRT 시간 형식 포함)
- `cache`: 저장 → 조회 → force_refresh

### 8.2 실제 영상 테스트 (`pytest -m live`)

아래 5가지 유형의 공개 영상을 **직접 찾아서** `tests/live_videos.py`에 ID와 유형을 기록하고, 전부 기대한 결과가 나와야 한다.

| # | 유형 | 기대 결과 |
| --- | --- | --- |
| 1 | 수동 한국어 자막이 있는 영상 | 수동 `ko` 트랙 자동 선택, 본문 정상 |
| 2 | 자동 생성 영어 자막만 있는 영상 | `en` 자동 트랙 선택, 문장 병합 동작 |
| 3 | 여러 언어 자막이 있는 영상 | 트랙 목록에 모두 표시, 언어 전환 동작 |
| 4 | Shorts 영상 (`/shorts/` URL) | 정상 추출 |
| 5 | 자막이 없는 영상 | 즉시 "자막 없음" 메시지, 2순위 추출기로 넘어가지 않음 |

- 두 번째 요청은 캐시에서 응답하는지 확인한다.
- 1순위 추출기를 일부러 실패시켰을 때(모킹 또는 설정 플래그) 2순위로 넘어가는지 확인한다.

### 8.3 수동 확인

- `./start.sh` 한 번으로 브라우저에 앱이 뜬다.
- 실제로 URL을 붙여넣고 → 복사 → MD 다운로드까지 막힘없이 된다.
- 작업이 끝나면 테스트 결과, 확인한 영상 목록, 알려진 한계를 요약해서 보고한다.

## 9. 작업 순서 권장

1. 환경 구성 및 설치된 `youtube-transcript-api` 버전의 실제 API 확인
2. `url_parser` + 테스트
3. `transcript_api` 추출기 → 실제 영상 1개로 바로 동작 확인 (가장 큰 불확실성을 먼저 해소)
4. `postprocess` / `formatters` / `cache` + 테스트
5. FastAPI 엔드포인트
6. UI
7. `yt-dlp` 추출기와 체인
8. 실행 스크립트, README
9. 8장 완료 기준 전체 실행 및 보고

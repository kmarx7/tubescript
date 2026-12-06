import json

import pytest

from app.formatters import clock, filename, render, srt_time
from app.models import Paragraph, Segment, Transcript


@pytest.fixture
def transcript() -> Transcript:
    return Transcript(
        video_id="abcdefghijk",
        url="https://www.youtube.com/watch?v=abcdefghijk",
        title="테스트 영상",
        channel="테스트 채널",
        duration_sec=3725,
        language="ko",
        is_generated=False,
        extractor="transcript_api",
        fetched_at="2026-01-01T00:00:00+00:00",
        segments=[
            Segment(0.0, 1.5, "안녕하세요."),
            Segment(1.5, 2.25, "반갑습니다."),
            Segment(3661.123, 2.0, "한 시간 뒤."),
        ],
        paragraphs=[
            Paragraph(0.0, 3.75, "안녕하세요. 반갑습니다."),
            Paragraph(3661.123, 3663.123, "한 시간 뒤."),
        ],
        full_text="안녕하세요. 반갑습니다.\n\n한 시간 뒤.",
    )


def test_txt(transcript: Transcript) -> None:
    assert render(transcript, "txt") == "안녕하세요. 반갑습니다.\n\n한 시간 뒤.\n"


def test_md(transcript: Transcript) -> None:
    md = render(transcript, "md")
    assert md.startswith("# 테스트 영상\n")
    assert "- 채널: 테스트 채널" in md
    assert "- URL: https://www.youtube.com/watch?v=abcdefghijk" in md
    assert "**[00:00]** 안녕하세요. 반갑습니다." in md
    assert "**[1:01:01]** 한 시간 뒤." in md


def test_srt(transcript: Transcript) -> None:
    srt = render(transcript, "srt")
    blocks = srt.strip().split("\n\n")
    assert len(blocks) == 3
    assert blocks[0] == "1\n00:00:00,000 --> 00:00:01,500\n안녕하세요."
    assert blocks[1] == "2\n00:00:01,500 --> 00:00:03,750\n반갑습니다."
    assert blocks[2] == "3\n01:01:01,123 --> 01:01:03,123\n한 시간 뒤."


def test_json_roundtrip(transcript: Transcript) -> None:
    data = json.loads(render(transcript, "json"))
    assert data == transcript.to_dict()
    assert data["segments"][0] == {"start": 0.0, "duration": 1.5, "text": "안녕하세요."}
    assert data["paragraphs"][1]["end"] == 3663.123
    assert Transcript.from_dict(data) == transcript


def test_srt_time_and_clock() -> None:
    assert srt_time(0) == "00:00:00,000"
    assert srt_time(59.9995) == "00:01:00,000"
    assert srt_time(3600 * 10 + 61.5) == "10:01:01,500"
    assert clock(65) == "01:05"
    assert clock(3600) == "1:00:00"


def test_filename(transcript: Transcript) -> None:
    assert filename(transcript, "md") == "abcdefghijk_ko_manual.md"


def test_unknown_format(transcript: Transcript) -> None:
    with pytest.raises(ValueError):
        render(transcript, "docx")

from app.models import RawTranscript, Segment, TrackInfo, VideoMeta
from app.postprocess import (
    build_transcript,
    clean_text,
    merge_paragraphs,
    remove_sound_tags,
)


def seg(start: float, text: str, dur: float = 1.0) -> Segment:
    return Segment(start, dur, text)


def test_clean_text_entities_newlines_spaces() -> None:
    assert clean_text("Tom &amp; Jerry&#39;s\n  show   &gt; all ") == "Tom & Jerry's show > all"


def test_remove_sound_tags_various() -> None:
    assert remove_sound_tags("[음악] 안녕하세요 [박수]") == "안녕하세요"
    assert remove_sound_tags("[Music] hello [Applause] world") == "hello world"
    assert remove_sound_tags("[♪♪♪]") == ""
    assert remove_sound_tags("(웃음) 그렇죠") == "그렇죠"


def test_auto_caption_fragments_merge_into_sentences() -> None:
    # 자동 자막처럼 잘게 끊긴 조각, 문장부호 없음
    words = "so today we are going to talk about how this thing works and why it matters".split()
    segments = [seg(i * 0.5, " ".join(words[i * 3 : i * 3 + 3]), 0.5) for i in range(len(words) // 3)]
    paragraphs = merge_paragraphs(segments, remove_tags=True, max_chars=400, gap_sec=2.0)
    assert len(paragraphs) == 1
    assert paragraphs[0].text.startswith("so today we are")
    assert paragraphs[0].start == 0.0
    assert paragraphs[0].end == segments[-1].start + segments[-1].duration


def test_merge_breaks_on_long_gap() -> None:
    segments = [seg(0, "first part."), seg(1, "still first."), seg(10, "after a long pause.")]
    paragraphs = merge_paragraphs(segments, remove_tags=True, max_chars=400, gap_sec=2.0)
    assert [p.text for p in paragraphs] == ["first part. still first.", "after a long pause."]


def test_merge_respects_max_chars_at_sentence_end() -> None:
    sentence = "This is a fairly normal sentence of moderate size."
    segments = [seg(i, sentence) for i in range(20)]
    paragraphs = merge_paragraphs(segments, remove_tags=True, max_chars=200, gap_sec=2.0)
    assert len(paragraphs) > 1
    assert all(len(p.text) <= 200 + len(sentence) for p in paragraphs)
    assert all(p.text.endswith(".") for p in paragraphs)


def test_merge_force_breaks_without_punctuation() -> None:
    segments = [seg(i, "word " * 20) for i in range(20)]
    paragraphs = merge_paragraphs(segments, remove_tags=True, max_chars=200, gap_sec=2.0)
    assert len(paragraphs) > 1
    assert all(len(p.text) <= 400 for p in paragraphs)


def test_tag_only_segments_dropped_from_paragraphs_but_kept_in_segments() -> None:
    raw = RawTranscript(
        "dQw4w9WgXcQ",
        TrackInfo("ko", "Korean", True),
        [seg(0, "[음악]"), seg(1, "안녕하세요 여러분"), seg(2, "[박수]")],
        "transcript_api",
    )
    t = build_transcript(raw, VideoMeta("제목", "채널", 60), fetched_at="2026-01-01T00:00:00+00:00")
    assert len(t.segments) == 3  # 원본 보존 (SRT용)
    assert t.full_text == "안녕하세요 여러분"
    assert "[음악]" not in t.full_text


def test_tags_kept_when_option_off() -> None:
    paragraphs = merge_paragraphs([seg(0, "[음악] 안녕")], remove_tags=False, max_chars=400, gap_sec=2.0)
    assert paragraphs[0].text == "[음악] 안녕"


def test_build_transcript_schema_fields() -> None:
    raw = RawTranscript(
        "dQw4w9WgXcQ", TrackInfo("en", "English", False), [seg(0, "Hi &amp; bye")], "ytdlp"
    )
    t = build_transcript(raw, VideoMeta("T", "C", 10), fetched_at="2026-01-01T00:00:00+00:00")
    d = t.to_dict()
    assert set(d) == {
        "video_id", "url", "title", "channel", "duration_sec", "language", "is_generated",
        "extractor", "fetched_at", "segments", "paragraphs", "full_text",
    }
    assert d["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert d["segments"][0]["text"] == "Hi & bye"
    assert d["extractor"] == "ytdlp"
    assert d["is_generated"] is False

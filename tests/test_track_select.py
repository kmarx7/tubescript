import pytest

from app.errors import LanguageNotAvailableError, NoTranscriptError
from app.models import TrackInfo
from app.track_select import select_track

P = ["ko", "en"]
ko_m = TrackInfo("ko", "Korean", False)
ko_a = TrackInfo("ko", "Korean (auto-generated)", True)
en_m = TrackInfo("en", "English", False)
en_us_m = TrackInfo("en-US", "English (United States)", False)
en_a = TrackInfo("en", "English (auto-generated)", True)
ja_m = TrackInfo("ja", "Japanese", False)
fr_a = TrackInfo("fr", "French (auto-generated)", True)


def test_manual_ko_preferred() -> None:
    assert select_track([en_a, en_m, ko_m], P) == ko_m


def test_manual_beats_auto_even_lower_language() -> None:
    assert select_track([ko_a, en_m], P) == en_m


def test_auto_en_only() -> None:
    assert select_track([en_a], P) == en_a


def test_regional_variant_matches() -> None:
    assert select_track([ja_m, en_us_m], P) == en_us_m


def test_original_language_fallback() -> None:
    # 우선순위 언어(ko, en, 원어=fr) 안에서 수동 > 자동. 무관한 언어(ja)의 수동 번역보다 원어 자동이 우선.
    assert select_track([fr_a, ja_m], P) == fr_a
    assert select_track([fr_a], P) == fr_a
    # 우선순위 언어가 하나도 없으면 첫 트랙
    assert select_track([ja_m], P) == ja_m


def test_user_choice() -> None:
    assert select_track([ko_m, en_m, en_a], P, language="en") == en_m
    assert select_track([ko_m, en_m, en_a], P, language="en", is_generated=True) == en_a


def test_user_choice_missing_lists_available() -> None:
    with pytest.raises(LanguageNotAvailableError) as exc:
        select_track([ko_m, en_a], P, language="de")
    assert exc.value.extra["available_languages"] == ["en", "ko"]


def test_empty() -> None:
    with pytest.raises(NoTranscriptError):
        select_track([], P)

import pytest

from app.errors import InvalidUrlError, IsPlaylistError, PlaylistUnavailableError
from app.url_parser import parse_playlist_id, parse_video_id

VID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "raw",
    [
        f"https://www.youtube.com/watch?v={VID}",
        f"https://youtube.com/watch?v={VID}&t=120s&list=PLabc123",
        f"https://youtube.com/watch?list=PLabc123&v={VID}",
        f"https://youtu.be/{VID}?si=abcDEF123",
        f"https://youtu.be/{VID}",
        f"https://www.youtube.com/shorts/{VID}",
        f"https://www.youtube.com/shorts/{VID}?feature=share",
        f"https://www.youtube.com/live/{VID}",
        f"https://www.youtube.com/live/{VID}?si=x",
        f"https://m.youtube.com/watch?v={VID}",
        f"https://www.youtube.com/embed/{VID}",
        f"https://www.youtube.com/embed/{VID}?start=10",
        VID,
        f"   {VID}  ",
        f"  https://www.youtube.com/watch?v={VID}\n",
        f"http://www.youtube.com/watch?v={VID}",
        f"www.youtube.com/watch?v={VID}",
        f"youtube.com/watch?v={VID}",
        f"youtu.be/{VID}",
        f"m.youtube.com/watch?v={VID}",
        f"HTTPS://WWW.YOUTUBE.COM/watch?v={VID}",
    ],
)
def test_valid_inputs(raw: str) -> None:
    assert parse_video_id(raw) == VID


def test_id_with_dash_and_underscore() -> None:
    assert parse_video_id("https://youtu.be/a-b_c-d_e-f") == "a-b_c-d_e-f"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "hello world",
        "https://vimeo.com/123456",
        "https://www.youtube.com/watch",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch?v=waytoolongvideoid",
        "https://youtu.be/",
        "https://www.youtube.com/@channelname",
        "https://www.youtube.com/",
        "https://notyoutube.com/watch?v=dQw4w9WgXcQ",
        "dQw4w9WgXc!",
    ],
)
def test_invalid_inputs(raw: str) -> None:
    with pytest.raises(InvalidUrlError) as exc:
        parse_video_id(raw)
    assert "지원 형식" in exc.value.message


def test_playlist_only_url() -> None:
    with pytest.raises(IsPlaylistError) as exc:
        parse_video_id("https://www.youtube.com/playlist?list=PLabc123")
    assert "재생목록" in exc.value.message


@pytest.mark.parametrize("raw", [
    "https://www.youtube.com/playlist?list=PLQy6F-yzGBQ8",
    " youtube.com/playlist?list=PLQy6F-yzGBQ8&si=x ",
    "https://m.youtube.com/watch?v=dQw4w9WgXcQ&list=PLQy6F-yzGBQ8&index=3",
    "https://youtu.be/dQw4w9WgXcQ?list=PLQy6F-yzGBQ8",
])
def test_playlist_id(raw: str) -> None:
    assert parse_playlist_id(raw) == "PLQy6F-yzGBQ8"


@pytest.mark.parametrize("raw", [
    "", "dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://evil.com/playlist?list=PLQy6F-yzGBQ8", "https://www.youtube.com/playlist?list=../../x/y/z",
])
def test_not_a_playlist(raw: str) -> None:
    with pytest.raises(InvalidUrlError):
        parse_playlist_id(raw)


@pytest.mark.parametrize("list_id", ["WL", "LL", "RDdQw4w9WgXcQ"])
def test_personal_and_mix_lists_explained(list_id: str) -> None:
    with pytest.raises(PlaylistUnavailableError):
        parse_playlist_id(f"https://www.youtube.com/playlist?list={list_id}")

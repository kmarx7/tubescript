"""config.EXTRACTOR_ORDER에 따라 추출기 체인을 만든다."""
from __future__ import annotations

from app import config
from app.extractors.base import Extractor
from app.extractors.chain import ExtractorChain
from app.extractors.transcript_api import TranscriptApiExtractor


def _all_extractors() -> dict[str, Extractor]:
    found: dict[str, Extractor] = {"transcript_api": TranscriptApiExtractor()}
    try:
        from app.extractors.ytdlp import YtDlpExtractor

        found["ytdlp"] = YtDlpExtractor()
    except ImportError:
        pass
    return found


def build_chain() -> ExtractorChain:
    available = _all_extractors()
    ordered = [available[name] for name in config.EXTRACTOR_ORDER if name in available]
    return ExtractorChain(ordered, force_fail=config.FORCE_FAIL_EXTRACTORS)

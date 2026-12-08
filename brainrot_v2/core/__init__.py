"""Core modules for Brainrot V2 1-Click TikTok Video Automation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .llm_director import LLMDirector
    from .thread_scraper import ThreadScraper
    from .tts_generator import TTSGenerator
    from .video_mixer import VideoMixer

__all__ = [
    "ThreadScraper",
    "LLMDirector",
    "TTSGenerator",
    "VideoMixer",
]


def __getattr__(name: str) -> Any:
    if name == "ThreadScraper":
        from .thread_scraper import ThreadScraper

        return ThreadScraper
    if name == "LLMDirector":
        from .llm_director import LLMDirector

        return LLMDirector
    if name == "TTSGenerator":
        from .tts_generator import TTSGenerator

        return TTSGenerator
    if name == "VideoMixer":
        from .video_mixer import VideoMixer

        return VideoMixer
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

"""Typed metadata from the analytics subprocess, separate from external display text."""

import json
import re

from terminal_text import one_line, plain_text

CHART_NAMES = frozenset(
    {
        "top_videos.png",
        "video_comparison.png",
        "daily_analytics.png",
        "channel_comparison.png",
        "traffic_comparison.png",
        "traffic_sources.png",
        "retention.png",
        "livestream.png",
    }
)
AUDIENCE_SECTIONS = (
    "subscribed",
    "countries",
    "devices",
    "demographics",
    "sharing",
    "playlists",
)
TRAFFIC_DETAIL_SOURCES = ("YT_SEARCH", "RELATED_VIDEO", "EXT_URL", "HASHTAGS")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
MAX_RESULT_BYTES = 1024 * 1024
MAX_RESULT_TEXT_CHARS = 100_000
MAX_EXPLICIT_RANGE_DAYS = 3650


class AnalyticsResult(str):
    def __new__(cls, text, metadata):
        value = super().__new__(cls, plain_text(text))
        value.metadata = metadata
        return value


def video(value) -> dict:
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("id"), str)
        or not VIDEO_ID.fullmatch(value["id"])
    ):
        raise ValueError("Некорректный ID видео в ответе аналитики.")
    return {"id": value["id"], "title": one_line(value.get("title", ""), 200)}


def decode_result(output: str) -> AnalyticsResult:
    if not isinstance(output, str) or len(output.encode("utf-8")) > MAX_RESULT_BYTES:
        raise ValueError("Ответ аналитики превышает лимит размера.")
    try:
        result = json.loads(output)
    except RecursionError:
        raise ValueError(
            "Слишком глубокая вложенность JSON в ответе аналитики."
        ) from None
    if (
        not isinstance(result, dict)
        or type(result.get("schema")) is not int
        or result["schema"] != 1
        or not isinstance(result.get("text"), str)
    ):
        raise ValueError("Некорректный формат ответа аналитики.")
    if len(result["text"]) > MAX_RESULT_TEXT_CHARS:
        raise ValueError("Текст отчёта превышает лимит размера.")
    charts = result.get("charts", [])
    videos = result.get("videos", [])
    if (
        not isinstance(charts, list)
        or not all(isinstance(item, str) and item in CHART_NAMES for item in charts)
        or not isinstance(videos, list)
        or len(videos) > 8
    ):
        raise ValueError("Некорректные метаданные аналитики.")
    metadata = {
        "charts": charts,
        "videos": [video(item) for item in videos],
        "selection": None,
    }
    selection = result.get("selection")
    if selection is not None:
        if (
            not isinstance(selection, dict)
            or selection.get("field") not in {"video_id", "second_video"}
            or not isinstance(selection.get("choices"), list)
            or len(selection["choices"]) > 8
        ):
            raise ValueError("Некорректные варианты выбора видео.")
        resolved = selection.get("resolved_video")
        if resolved is not None and (
            not isinstance(resolved, str) or not VIDEO_ID.fullmatch(resolved)
        ):
            raise ValueError("Некорректное первое видео.")
        metadata["selection"] = {
            "field": selection["field"],
            "resolved_video": resolved,
            "choices": [video(item) for item in selection["choices"]],
        }
    return AnalyticsResult(result["text"], metadata)

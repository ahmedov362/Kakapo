"""Typed metadata from the analytics subprocess, separate from external display text."""

import json
import re

from terminal_text import one_line, plain_text

CHART_NAMES = frozenset({"top_videos.png", "video_comparison.png", "daily_analytics.png",
                         "traffic_comparison.png", "traffic_sources.png"})
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


class AnalyticsResult(str):
    def __new__(cls, text, metadata):
        value = super().__new__(cls, plain_text(text))
        value.metadata = metadata
        return value


def video(value) -> dict:
    if not isinstance(value, dict) or not isinstance(value.get("id"), str) or not VIDEO_ID.fullmatch(value["id"]):
        raise ValueError("Некорректный ID видео в ответе аналитики.")
    return {"id": value["id"], "title": one_line(value.get("title", ""), 200)}


def decode_result(output: str) -> AnalyticsResult:
    result = json.loads(output)
    if not isinstance(result, dict) or result.get("schema") != 1 or not isinstance(result.get("text"), str):
        raise ValueError("Некорректный формат ответа аналитики.")
    charts = result.get("charts", [])
    videos = result.get("videos", [])
    if (not isinstance(charts, list) or not all(isinstance(item, str) and item in CHART_NAMES for item in charts)
            or not isinstance(videos, list) or len(videos) > 8):
        raise ValueError("Некорректные метаданные аналитики.")
    metadata = {"charts": charts, "videos": [video(item) for item in videos], "selection": None}
    selection = result.get("selection")
    if selection is not None:
        if (not isinstance(selection, dict) or selection.get("field") not in {"video_id", "second_video"}
                or not isinstance(selection.get("choices"), list) or len(selection["choices"]) > 8):
            raise ValueError("Некорректные варианты выбора видео.")
        resolved = selection.get("resolved_video")
        if resolved is not None and (not isinstance(resolved, str) or not VIDEO_ID.fullmatch(resolved)):
            raise ValueError("Некорректное первое видео.")
        metadata["selection"] = {"field": selection["field"], "resolved_video": resolved,
                                 "choices": [video(item) for item in selection["choices"]]}
    return AnalyticsResult(result["text"], metadata)

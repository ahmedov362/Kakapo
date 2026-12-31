"""Контекст выбора видео, отдельный для каждого чата."""

import json
import re

from analytics_protocol import VIDEO_ID, AnalyticsResult
from storage import PROJECT_ROOT, atomic_write_json, read_text
from terminal_text import one_line


def video_request(question):
    match = re.fullmatch(
        r"(?:проанализируй|найди|покажи аналитику|разбери)\s+(?:видео|ролик)\s+(?:про\s+|о\s+)?(.+)",
        question.strip(),
        flags=re.IGNORECASE,
    )
    if match:
        return {"report": "daily", "video_id": match[1].strip(), "all_time": True}
    return None


class VideoContext:
    def __init__(self, path, *, root=PROJECT_ROOT):
        self.path = path
        self.root = root
        self.pending = None
        self.recent = []
        try:
            data = json.loads(read_text(path, root=self.root, private=True))
            self.recent = [
                {"id": v["id"]}
                for v in data.get("recent", [])
                if isinstance(v, dict)
                and isinstance(v.get("id"), str)
                and VIDEO_ID.fullmatch(v["id"])
            ][:2]
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def choose(self, answer):
        if not self.pending or not answer.isascii() or not answer.isdigit():
            return None
        choices = self.pending["choices"]
        if len(answer) > 3 or not 1 <= int(answer) <= len(choices):
            raise ValueError(f"Выбери номер от 1 до {len(choices)}.")
        chosen = choices[int(answer) - 1]
        args = dict(self.pending["args"])
        args[self.pending["field"]] = chosen["id"]
        self.pending = None
        self.remember(chosen)
        return args

    def remember(self, video):
        if not isinstance(video.get("id"), str) or not VIDEO_ID.fullmatch(video["id"]):
            raise ValueError("Некорректный ID видео.")
        self.recent = [
            {"id": video["id"]},
            *[v for v in self.recent if v["id"] != video["id"]],
        ][:2]
        atomic_write_json(self.path, {"recent": self.recent}, root=self.root)

    def receive(self, args, result):
        self.pending = None
        if not isinstance(result, AnalyticsResult):
            return None
        selection = result.metadata["selection"]
        if selection:
            choices = selection["choices"]
            resumed = dict(args)
            if selection["field"] == "second_video" and selection.get("resolved_video"):
                resumed["video_id"] = selection["resolved_video"]
            self.pending = (
                {"args": resumed, "choices": choices, "field": selection["field"]}
                if choices
                else None
            )
            lines = [
                f"{index}. {one_line(item['title'], 200)} — https://youtu.be/{item['id']}"
                for index, item in enumerate(choices, 1)
            ]
            return (
                "Выбери видео:\n" + "\n".join(lines) + "\nОтветь номером видео."
                if choices
                else None
            )
        for item in result.metadata["videos"]:
            self.remember(item)
        return None

    def hint(self):
        return json.dumps([v["id"] for v in self.recent]) if self.recent else ""

    def context_message(self):
        if not self.recent:
            return None
        return {
            "role": "user",
            "content": "Ранее выбранные ID видео (данные приложения): " + self.hint(),
        }

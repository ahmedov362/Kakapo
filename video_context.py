"""Контекст выбора видео, отдельный для каждого чата."""
import re

from storage import PROJECT_ROOT, atomic_write_json, read_text

VIDEO = re.compile(r"https://youtu\.be/([\w-]{11})")



def video_request(question):
    match = re.fullmatch(
        r"(?:проанализируй|найди|покажи аналитику|разбери)\s+(?:видео|ролик)\s+(?:про\s+|о\s+)?(.+)",
        question.strip(), flags=re.IGNORECASE,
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
            import json
            data = json.loads(read_text(path, root=self.root, private=True))
            self.recent = [v for v in data.get("recent", []) if
                           isinstance(v, dict) and re.fullmatch(r"[\w-]{11}", v.get("id", ""))][:2]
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
        self.recent = [video, *[v for v in self.recent if v["id"] != video["id"]]][:2]
        atomic_write_json(self.path, {"recent": self.recent}, root=self.root)

    def receive(self, args, result):
        marker = "\nKAKAPO_VIDEO_SELECTION\n"
        _, found, options = ("\n" + result).partition(marker)
        if found:
            choices = []
            for line in options.splitlines():
                match = VIDEO.search(line)
                if match and re.match(r"\d+\. ", line):
                    choices.append({"id": match[1], "title": line.split(". ", 1)[1].split(" — https:")[0]})
            resumed = dict(args)
            resolved = re.search(r"KAKAPO_RESOLVED_VIDEO=([\w-]{11})", result)
            second = "KAKAPO_SELECTION_FIELD=second_video" in result
            if second and resolved:
                resumed["video_id"] = resolved[1]
            self.pending = {"args": resumed, "choices": choices,
                            "field": "second_video" if second else "video_id"} if choices else None
            return options.strip() + ("\nОтветь номером видео." if choices else "")
        self.pending = None
        for line in result.splitlines():
            if line.startswith(("Подтверждённое видео:", "Видео:")):
                match = VIDEO.search(line)
                if match:
                    self.remember({"id": match[1], "title": line.split(": ", 1)[1].split(" — https:")[0]})
        return None

    def hint(self):
        if not self.recent:
            return ""
        return "\n[ВЫБРАННЫЕ ВИДЕО]\n" + "\n".join(
            f"{'Последний' if i == 0 else 'Предыдущий'}: {v['title']} https://youtu.be/{v['id']}"
            for i, v in enumerate(self.recent)
        ) + "\nДля продолжения анализа используй эти ID без повторного поиска. Даты и метрики запрашивай инструментом."

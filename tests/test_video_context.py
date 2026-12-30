import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from analytics_protocol import decode_result
from video_context import VideoContext, video_request


def options(second=False):
    return decode_result(
        json.dumps(
            {
                "schema": 1,
                "text": "Выбери видео",
                "charts": [],
                "videos": [],
                "selection": {
                    "field": "second_video" if second else "video_id",
                    "resolved_video": "ccccccccccc" if second else None,
                    "choices": [
                        {"id": "aaaaaaaaaaa", "title": "Первый"},
                        {"id": "bbbbbbbbbbb", "title": "Второй"},
                    ],
                },
            }
        )
    )


class VideoContextTests(unittest.TestCase):
    def test_analysis_starts_with_real_tool_lookup(self):
        self.assertEqual(
            video_request("Проанализируй видео про Linux"),
            {"report": "daily", "video_id": "Linux", "all_time": True},
        )
        self.assertIsNone(video_request("привет"))

    def test_choice_resumes_original_call_without_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = VideoContext(Path(tmp) / "chat.json", root=Path(tmp))
            args = {"days": 7, "video_id": "описание", "all_time": False}
            context.receive(args, options())
            tool = Mock(return_value="готово")
            tool(**context.choose("2"))
            tool.assert_called_once_with(days=7, video_id="bbbbbbbbbbb", all_time=False)
            self.assertIsNone(context.pending)
            loaded = VideoContext(context.path, root=Path(tmp))
            self.assertEqual(loaded.recent[0]["id"], "bbbbbbbbbbb")

    def test_bad_number_keeps_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = VideoContext(Path(tmp) / "chat.json", root=Path(tmp))
            context.receive({}, options())
            for value in ("0", "3", "9" * 100):
                with self.assertRaises(ValueError):
                    context.choose(value)
                self.assertIsNotNone(context.pending)

    def test_second_video_keeps_resolved_first_and_period(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = VideoContext(Path(tmp) / "chat.json", root=Path(tmp))
            result = options(second=True)
            context.receive(
                {
                    "report": "video-compare",
                    "days": 7,
                    "video_id": "first",
                    "second_video": "second",
                },
                result,
            )
            args = context.choose("1")
            self.assertEqual(args["video_id"], "ccccccccccc")
            self.assertEqual(args["second_video"], "aaaaaaaaaaa")
            self.assertEqual(args["days"], 7)

    def test_context_isolated_and_remembers_two_videos(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = VideoContext(Path(tmp) / "1.json", root=Path(tmp))
            second = VideoContext(Path(tmp) / "2.json", root=Path(tmp))
            for video in ("aaaaaaaaaaa", "bbbbbbbbbbb"):
                first.receive(
                    {},
                    decode_result(
                        json.dumps(
                            {
                                "schema": 1,
                                "text": "готово",
                                "videos": [{"id": video, "title": "Название"}],
                                "charts": [],
                            }
                        )
                    ),
                )
            self.assertIn("bbbbbbbbbbb", first.hint())
            self.assertIn("aaaaaaaaaaa", first.hint())
            self.assertEqual(second.hint(), "")

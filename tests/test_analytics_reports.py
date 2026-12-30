import csv
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import yt_analytics


def api_result(columns, rows):
    return {"columnHeaders": [{"name": name} for name in columns], "rows": rows}


class AnalyticsReportsTests(unittest.TestCase):
    def run_sample(self, args, query, video=None, *, mode="full"):
        service = Mock()
        service.reports.return_value.query.side_effect = lambda **kwargs: Mock(
            execute=Mock(return_value=query(**kwargs)),
        )
        if video:
            service.videos.return_value.list.return_value.execute.return_value = {
                "items": [video]
            }
        credentials = Mock(valid=True)
        credentials.has_scopes.return_value = True
        output = io.StringIO()
        with (
            patch.dict(os.environ, {"KAKAPO_INSTALL_MODE": mode}),
            patch.object(yt_analytics, "BASE_DIR", self.root),
            patch.object(yt_analytics, "HERE", self.root / "out"),
            patch.object(yt_analytics.storage, "read_text", return_value="{}"),
            patch(
                "google.oauth2.credentials.Credentials.from_authorized_user_info",
                return_value=credentials,
            ),
            patch("googleapiclient.discovery.build", return_value=service),
            redirect_stdout(output),
        ):
            metadata = {"charts": [], "videos": []}
            yt_analytics.run_report(metadata, [*args, "--no-browser"])
        return output.getvalue(), metadata

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def read_csv(self, name):
        with (self.root / "out" / name).open(newline="", encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def test_compare_keeps_missing_rows_distinct_from_zero_and_calculates_net(self):
        def query(**params):
            current = params["startDate"] == "2026-01-08"
            metrics = params["metrics"].split(",")
            dimension = params.get("dimensions")
            if dimension == "creatorContentType":
                rows = (
                    [["SHORTS", 12, 8, 4], ["LIVE_STREAM", 5, 4, 8]]
                    if current
                    else [["SHORTS", 0, 0, 0]]
                )
                return api_result([dimension, *metrics], rows)
            if dimension == "insightTrafficSourceType":
                return api_result(
                    [dimension, *metrics],
                    [["YT_SEARCH", 12, 4]] if current else [["EXT_URL", 2, 1]],
                )
            return api_result(
                metrics, [[12, 8, 4, 5, 2]] if current else [[0, 0, 0, 2, 3]]
            )

        args = [
            "--section",
            "traffic",
            "--compare",
            "--from-date=2026-01-08",
            "--to-date=2026-01-14",
        ]
        output, full_metadata = self.run_sample(args, query)
        self.assertIn("channel_comparison.png", full_metadata["charts"])
        self.assertIn("traffic_sources.png", full_metadata["charts"])
        self.assertNotIn("traffic_comparison.png", full_metadata["charts"])
        self.assertIn("Просмотры: было 0, стало 12 (+12)", output)
        self.assertIn("Чистый прирост подписчиков: было -1, стало 3 (+4)", output)
        self.assertIn("было нет данных, стало 5", output)
        self.assertNotRegex(output, r"Просмотры: было 0, стало 12[^\n]*%")
        formats = {
            row["creatorContentType"]: row
            for row in self.read_csv("format_comparison.csv")
        }
        self.assertEqual(float(formats["SHORTS"]["views_change"]), 12)
        self.assertEqual(formats["LIVE_STREAM"]["views_previous"], "")
        self.assertEqual(formats["LIVE_STREAM"]["views_change"], "")
        (totals,) = self.read_csv("channel_comparison.csv")
        self.assertEqual(totals["netSubscribers_change"], "4")
        sources = {
            row["insightTrafficSourceType"]: row
            for row in self.read_csv("traffic_comparison.csv")
        }
        self.assertEqual(sources["EXT_URL"]["views_current"], "")
        paths = sorted((self.root / "out").glob("*.csv"))
        full_tables = {path.name: path.read_bytes() for path in paths}
        for chart in full_metadata["charts"]:
            (self.root / "out" / chart).unlink()
        lite_output, metadata = self.run_sample(args, query, mode="lite")
        self.assertEqual(metadata["charts"], [])
        self.assertEqual(list((self.root / "out").glob("*.png")), [])
        self.assertEqual({path.name: path.read_bytes() for path in paths}, full_tables)
        self.assertIn("Чистый прирост подписчиков: было -1, стало 3 (+4)", lite_output)
        self.assertIn("было нет данных, стало 5", lite_output)

    def test_livestream_sorts_available_minutes_without_inventing_missing_ones(self):
        video_id = "abcdefghijk"

        def query(**params):
            self.assertEqual(params["filters"], f"video=={video_id}")
            self.assertEqual(params["dimensions"], "livestreamPosition")
            return api_result(
                ["livestreamPosition", *params["metrics"].split(",")],
                [[4, 3, 9], [1, 2, 4]],
            )

        output, metadata = self.run_sample(
            ["--section", "livestream", "--video", video_id, "--all-time"],
            query,
            video={
                "snippet": {
                    "title": "Test stream",
                    "publishedAt": "2026-01-01T00:00:00Z",
                }
            },
        )
        self.assertEqual(metadata["charts"], ["livestream.png"])
        self.assertEqual(
            [row["livestreamPosition"] for row in self.read_csv("livestream.csv")],
            ["1", "4"],
        )
        self.assertIn("полученных данных: 9", output)
        self.assertEqual(
            (self.root / "out/livestream.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n"
        )

    def test_lite_formats_export_csv_without_chart_libraries(self):
        def query(**params):
            metrics = params["metrics"].split(",")
            if params.get("dimensions") == "creatorContentType":
                return api_result(
                    ["creatorContentType", *metrics], [["SHORTS", 12, 8, 4, 10, 50]]
                )
            return api_result(metrics, [[5, 2, 4, 0, 1, 1, 1]])

        args = ["--section", "formats"]
        full_output, _ = self.run_sample(args, query)
        expected = self.read_csv("content_formats.csv")
        output, metadata = self.run_sample(args, query, mode="lite")

        self.assertEqual(metadata["charts"], [])
        self.assertEqual(output, full_output)
        self.assertEqual(self.read_csv("content_formats.csv"), expected)
        self.assertIn("Shorts: просмотры 12", output)
        self.assertIn("Прирост: +3", output)
        (row,) = self.read_csv("content_formats.csv")
        self.assertEqual(row["engagedViews"], "8")

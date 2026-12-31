#!/usr/bin/env python3
"""YouTube-отчёт: канал + топ видео + источники трафика за N дней.

Требует:
- client_secret.json в папке out/ проекта (OAuth-клиент, тип Desktop)
- зависимости из pyproject.toml (google-api-python-client, pandas, matplotlib)
- scope youtube.readonly (при первом запуске откроется браузер для подтверждения)
- включённый VPN до googleapis.com

--anonymize или KAKAPO_ANONYMIZE=1 скрывает названия видео в выводе.
ID, ссылки и сведения канала сохраняются.
Аргумент: N — число дней (по умолчанию 28). Для всей истории используй --all-time.
"""

import argparse
import csv
import io
import json
import os
import re
import stat
import sys
import unicodedata
import webbrowser
from contextlib import redirect_stdout
from datetime import date, timedelta
from html import unescape
from importlib.util import find_spec
from pathlib import Path
from statistics import fmean
from urllib.parse import parse_qs, urlsplit

import storage
from analytics_protocol import (
    AUDIENCE_SECTIONS,
    MAX_EXPLICIT_RANGE_DAYS,
    TRAFFIC_DETAIL_SOURCES,
)
from oauth_config import (
    OAUTH_BROWSER_NOTICE,
    YOUTUBE_SETUP_URL,
    canonical_google_client_config,
)
from path_display import display_path
from sessions_update import atomic_write_json
from terminal_text import one_line
from terminal_text import safe_print as print

BASE_DIR = Path(__file__).resolve().parent
HERE = BASE_DIR / "out"
PARTIAL_DATA_NOTE = "YouTube может скрывать часть данных, поэтому суммы строк могут не совпадать с итогом канала."


def content_format_label(value: str) -> str:
    labels = {"shorts": "Shorts", "videoondemand": "Обычные видео"}
    return labels.get(value.replace("_", "").casefold(), value)


def run_report(metadata, argv):
    full = os.environ.get("KAKAPO_INSTALL_MODE") != "lite" and all(
        find_spec(name) is not None for name in ("pandas", "matplotlib")
    )
    if full:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import pandas as pd
        from matplotlib.font_manager import FontProperties, findfont, get_font
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
    from googleapiclient.discovery import build
    from oauthlib.oauth2 import InvalidClientError

    try:
        storage.ensure_directory(HERE, root=BASE_DIR)
    except OSError:
        raise SystemExit("Небезопасный каталог out/: симлинки запрещены.") from None
    CLIENT = HERE / "client_secret.json"
    TOKEN = HERE / "token.json"
    SCOPES = [
        "https://www.googleapis.com/auth/yt-analytics.readonly",
        "https://www.googleapis.com/auth/youtube.readonly",
    ]

    parser = argparse.ArgumentParser(description="Отчёт YouTube Analytics")

    def parse_days(value):
        try:
            return int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("укажи число дней целым числом") from exc

    parser.add_argument("days", nargs="?", type=parse_days, default=28, metavar="DAYS")
    parser.add_argument(
        "--section",
        choices=(
            "overview",
            "channel",
            "top",
            "traffic",
            "daily",
            "video-compare",
            "formats",
            "retention",
            "traffic-detail",
            "livestream",
            *AUDIENCE_SECTIONS,
        ),
        default="overview",
    )
    parser.add_argument("--from-date", type=date.fromisoformat)
    parser.add_argument("--to-date", type=date.fromisoformat)
    parser.add_argument(
        "--all-time", action="store_true", help="Вся история канала с даты создания"
    )
    parser.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--video")
    parser.add_argument("--traffic-source", choices=TRAFFIC_DETAIL_SOURCES)
    parser.add_argument("--video-b", help="Второе видео для сравнения по первым дням")
    parser.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--compare", action="store_true", help="Сравнить с предыдущим периодом"
    )
    parser.add_argument(
        "--show-chart", action="store_true", help="Показать свежий график в терминале"
    )
    parser.add_argument(
        "--anonymize",
        action="store_true",
        default=os.environ.get("KAKAPO_ANONYMIZE") == "1",
        help="Заменять названия видео на Видео 1, Видео 2 и далее",
    )
    args = parser.parse_args(argv)
    video_labels = {}

    def video_title(video_id, title):
        if not args.anonymize:
            return one_line(title, 200)
        if video_id not in video_labels:
            video_labels[video_id] = f"Видео {len(video_labels) + 1}"
        return video_labels[video_id]

    end_date = date.today() - timedelta(days=1)
    if args.compare and args.section not in {"overview", "traffic"}:
        parser.error("--compare используется с отчётом overview или traffic.")
    if args.all_time and (args.compare or args.section == "video-compare"):
        parser.error("Для сравнения укажи число дней.")
    if args.section == "video-compare" and (args.from_date or args.to_date):
        parser.error("Сравнение роликов использует число дней после публикации.")
    if args.days > end_date.toordinal() // (2 if args.compare else 1):
        parser.error("Период выходит за допустимые календарные даты.")
    if args.days < 1:
        parser.error("Число дней должно быть не меньше 1.")
    start_date = end_date - timedelta(days=args.days - 1)
    if args.from_date or args.to_date:
        if args.all_time or not (
            args.from_date
            and args.to_date
            and args.from_date <= args.to_date
            and args.to_date <= end_date
        ):
            parser.error(
                "Укажи корректные даты YYYY-MM-DD по вчера включительно; --all-time с датами не используется."
            )
        if (args.to_date - args.from_date).days + 1 > MAX_EXPLICIT_RANGE_DAYS:
            parser.error(
                f"Явный диапазон ограничен {MAX_EXPLICIT_RANGE_DAYS} днями; для всей истории используй --all-time."
            )
        start_date, end_date = args.from_date, args.to_date
    if args.compare and (end_date - start_date).days + 1 >= start_date.toordinal():
        parser.error("Предыдущий период выходит за допустимые календарные даты.")
    if args.video_b and args.section != "video-compare":
        parser.error("--video-b используется с --section video-compare.")
    if args.section == "video-compare" and not (args.video and args.video_b):
        parser.error("Для video-compare укажи --video и --video-b.")
    if (args.section == "traffic-detail") != bool(args.traffic_source):
        parser.error("--traffic-source требуется только для отчёта traffic-detail.")
    if args.section in {"retention", "livestream"} and not args.video:
        parser.error("Для этого отчёта укажи --video.")
    if args.video and args.section not in {
        "daily",
        "video-compare",
        "retention",
        "traffic-detail",
        "livestream",
    }:
        parser.error("В этом отчёте нельзя указать --video.")
    period_days = (end_date - start_date).days + 1
    start, end = start_date.isoformat(), end_date.isoformat()

    creds = None
    try:
        raw_token = storage.read_text(TOKEN, root=BASE_DIR, private=True)
    except FileNotFoundError:
        raw_token = None
    except UnicodeError:
        parser.exit(
            2,
            "Файл OAuth-токена повреждён. Переименуй out/token.json и запусти /report.\n",
        )
    except OSError:
        parser.exit(
            2,
            "Небезопасный файл OAuth-токена: проверь владельца и отсутствие ссылок.\n",
        )
    if raw_token is not None:
        try:
            token_data = json.loads(raw_token)
            if not isinstance(token_data, dict):
                raise ValueError("ожидался объект JSON")
            creds = Credentials.from_authorized_user_info(token_data, SCOPES)
        except (ValueError, KeyError, TypeError, RecursionError) as exc:
            parser.exit(
                2,
                f"Файл OAuth-токена повреждён. Переименуй {TOKEN} и снова запусти /report для входа. ({type(exc).__name__})\n",
            )
    if creds and not creds.has_scopes(SCOPES):
        print("Токену не хватает прав (добавлен youtube.readonly) — откроется браузер.")
        creds = None
    if creds and not creds.valid and creds.refresh_token:
        try:
            creds.refresh(Request())
            atomic_write_json(TOKEN, json.loads(creds.to_json()))
        except RefreshError:
            creds = None
    if not creds or not creds.valid:
        if args.no_browser:
            parser.exit(
                2,
                f"Настрой OAuth (out/client_secret.json) и выполни /report вручную: {YOUTUBE_SETUP_URL}\n",
            )
        try:
            info = CLIENT.lstat()
        except FileNotFoundError:
            parser.exit(
                2,
                f"Не найден out/client_secret.json. Инструкция: {YOUTUBE_SETUP_URL}\n",
            )
        except OSError:
            parser.exit(
                2,
                f"Не могу проверить out/client_secret.json. Проверь доступ к каталогу out/. Инструкция: {YOUTUBE_SETUP_URL}\n",
            )
        if stat.S_ISREG(info.st_mode) and info.st_uid != os.getuid():
            parser.exit(
                2,
                "Не могу прочитать out/client_secret.json: файл принадлежит другому пользователю.\n"
                'Из папки Kakapo: sudo chown "$(id -u):$(id -g)" out/client_secret.json\n'
                f"Затем: chmod 600 out/client_secret.json\nИнструкция: {YOUTUBE_SETUP_URL}\n",
            )
        try:
            raw_client = storage.read_text(CLIENT, root=BASE_DIR, private=True)
        except UnicodeError:
            parser.exit(
                2,
                f"Некорректный out/client_secret.json: нужен JSON в UTF-8. Инструкция: {YOUTUBE_SETUP_URL}\n",
            )
        except FileNotFoundError:
            parser.exit(
                2,
                f"Не найден out/client_secret.json. Инструкция: {YOUTUBE_SETUP_URL}\n",
            )
        except OSError:
            parser.exit(
                2,
                f"Не могу прочитать out/client_secret.json. Проверь права и убедись, что это обычный файл без ссылок. Инструкция: {YOUTUBE_SETUP_URL}\n",
            )
        try:
            client_data = canonical_google_client_config(json.loads(raw_client))
        except (ValueError, RecursionError):
            parser.exit(
                2,
                f"Некорректный out/client_secret.json: нужен JSON OAuth-клиента Desktop. Инструкция: {YOUTUBE_SETUP_URL}\n",
            )

        class BrowserFallbackFlow(InstalledAppFlow):
            def authorization_url(self, **kwargs):
                url, state = super().authorization_url(**kwargs)
                print(f"{OAUTH_BROWSER_NOTICE}{url}", file=sys.stderr, flush=True)
                try:
                    opened = webbrowser.open(url, new=1, autoraise=True)
                except (webbrowser.Error, OSError):
                    opened = False
                if not opened:
                    print(
                        f"{OAUTH_BROWSER_NOTICE}Браузер не открылся. Открой ссылку выше вручную.",
                        file=sys.stderr,
                        flush=True,
                    )
                return url, state

        try:
            flow = BrowserFallbackFlow.from_client_config(client_data, SCOPES)
            creds = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                open_browser=False,
                authorization_prompt_message=None,
                timeout_seconds=150,
            )
        except InvalidClientError:
            parser.exit(
                2,
                f"Google отклонил OAuth-клиент (invalid_client). Проверь out/client_secret.json. Инструкция: {YOUTUBE_SETUP_URL}\n",
            )
        except webbrowser.Error:
            parser.exit(
                2,
                "Не удалось запустить браузер. Запусти /report снова и открой новую ссылку из терминала вручную.\n",
            )
        except WSGITimeoutError:
            parser.exit(
                2,
                "Google не вернул подтверждение вовремя. Запусти /report снова и открой новую ссылку.\n",
            )
        atomic_write_json(TOKEN, json.loads(creds.to_json()))

    def save_table(rows, path):
        with storage.private_writer(path, root=BASE_DIR) as handle:
            writer = csv.DictWriter(
                handle, fieldnames=list(rows[0]), lineterminator="\n"
            )
            writer.writeheader()
            writer.writerows(rows)

    def print_table(rows, columns, *, missing=""):
        values = [
            [missing if row.get(column) is None else row[column] for column in columns]
            for row in rows
        ]
        if full:
            print(
                pd.DataFrame(values, columns=columns, dtype=object).to_string(
                    index=False
                )
            )
        else:
            output = io.StringIO()
            writer = csv.writer(output, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(values)
            print(output.getvalue().rstrip("\n"))

    def finish_chart(path):
        try:
            plt.tight_layout()
            with storage.private_writer(path, root=BASE_DIR, binary=True) as handle:
                plt.savefig(handle, format="png")
        finally:
            plt.close()
        metadata["charts"].append(path.name)
        print(f"График: {display_path(path, project_root=BASE_DIR)}")
        if args.show_chart:
            from tools import show_any_image

            print(show_any_image(path))

    def records(response, fallback=()):
        columns = [
            column["name"] for column in response.get("columnHeaders", [])
        ] or fallback
        return [
            dict(zip(columns, row, strict=True)) for row in response.get("rows", [])
        ]

    def dated(rows, **fields):
        return [{"startDate": start, "endDate": end, **fields, **row} for row in rows]

    def chart_labels(items):
        font_path = findfont(FontProperties(family="DejaVu Sans"))
        supported = get_font(font_path).get_charmap()
        labels = []
        for title, fallback in items:
            label = "".join(
                char for char in one_line(title, 200) if ord(char) in supported
            )
            labels.append(one_line(label, 42) or fallback)
        return labels, FontProperties(fname=font_path)

    yt = build("youtube", "v3", credentials=creds)
    analytics = build("youtubeAnalytics", "v2", credentials=creds)

    if args.all_time and not args.video:
        channel = (
            yt.channels()
            .list(part="snippet", mine=True)
            .execute(num_retries=2)
            .get("items", [])
        )
        if not channel:
            parser.exit(2, "Не удалось определить дату создания канала.\n")
        created = channel[0].get("snippet", {}).get("publishedAt", "")[:10]
        try:
            start_date = date.fromisoformat(created)
        except ValueError:
            parser.exit(2, "YouTube не вернул корректную дату создания канала.\n")
        start, end = start_date.isoformat(), end_date.isoformat()
        period_days = (end_date - start_date).days + 1
        print(f"Период: {start} .. {end} (вся история канала)")
    elif not args.all_time:
        print(f"Период: {start} .. {end}")

    if args.section in AUDIENCE_SECTIONS:
        viewing = "views,estimatedMinutesWatched"
        specs = {
            "subscribed": (
                "ПОДПИСАННЫЕ И НЕПОДПИСАННЫЕ ЗРИТЕЛИ",
                "subscribedStatus",
                viewing,
                {},
            ),
            "countries": ("СТРАНЫ ЗРИТЕЛЕЙ", "country", viewing, {"sort": "-views"}),
            "devices": ("УСТРОЙСТВА И ОС", "deviceType,operatingSystem", viewing, {}),
            "demographics": (
                "ВОЗРАСТ И ПОЛ",
                "ageGroup,gender",
                "viewerPercentage",
                {},
            ),
            "sharing": ("СЕРВИСЫ РЕПОСТОВ", "sharingService", "shares", {}),
            "playlists": (
                "ТОП ПЛЕЙЛИСТОВ",
                "playlist",
                "playlistViews,playlistStarts,playlistSaves,averageTimeInPlaylist,viewsPerPlaylistStart",
                {"sort": "-playlistViews", "maxResults": 25},
            ),
        }
        title, dimensions, metrics, options = specs[args.section]
        print(f"\n=== {title} ===")
        if args.section in {"countries", "devices", "demographics"}:
            print(PARTIAL_DATA_NOTE)
        if args.section == "demographics":
            print(
                "viewerPercentage — доля среди зрителей, для которых YouTube вернул демографию. Это не доля всех зрителей."
            )
        elif args.section == "subscribed":
            print(
                "Статус подписки определяется в момент просмотра. Просмотры не равны числу уникальных зрителей."
            )
        response = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start,
                endDate=end,
                dimensions=dimensions,
                metrics=metrics,
                **options,
            )
            .execute(num_retries=2)
        )
        rows = response.get("rows", [])
        if not rows:
            print("YouTube не вернул данные за выбранный период.")
            return
        table = records(response)
        path = HERE / f"{args.section}.csv"
        save_table(dated(table), path)
        print_table(table[:25], list(table[0]))
        if len(table) > 25:
            print(
                f"Показаны первые 25 строк из {len(table)}. Все полученные строки в CSV."
            )
        print(f"CSV: {display_path(path, project_root=BASE_DIR)}")
        return

    if args.section == "formats":
        print("\n=== ПРОСМОТРЫ ПО ФОРМАТАМ ===")
        playback = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start,
                endDate=end,
                dimensions="creatorContentType",
                metrics="views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage",
            )
            .execute(num_retries=2)
        )
        formats = records(playback)
        if not formats:
            print("YouTube не вернул данные по форматам за этот период.")
        else:
            for row in formats:
                print(
                    f"{content_format_label(row['creatorContentType'])}: просмотры {row['views']}, "
                    f"engagedViews {row['engagedViews']}, минуты {row['estimatedMinutesWatched']}, "
                    f"средний просмотр {row['averageViewDuration']} с ({row['averageViewPercentage']}%)"
                )
            csv_path = HERE / "content_formats.csv"
            save_table(dated(formats), csv_path)
            print(
                f"Разбивка сохранена: {display_path(csv_path, project_root=BASE_DIR)}"
            )
        print(
            "engagedViews и views считаются по-разному. Данные по форматам доступны с 2019 года."
        )

        print("\n=== ВОВЛЕЧЕНИЕ И ПОДПИСКИ ПО КАНАЛУ ===")
        activity = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start,
                endDate=end,
                metrics="subscribersGained,subscribersLost,likes,dislikes,comments,shares,videosAddedToPlaylists",
            )
            .execute(num_retries=2)
        )
        activity_rows = activity.get("rows", [])
        if activity_rows:
            values = dict(
                zip(
                    (column["name"] for column in activity["columnHeaders"]),
                    activity_rows[0],
                    strict=True,
                )
            )
            gained, lost = values["subscribersGained"], values["subscribersLost"]
            print(
                f"Подписались: {gained} | Отписались: {lost} | Прирост: {gained - lost:+}"
            )
            print(
                f"Лайки: {values['likes']} | Дизлайки: {values['dislikes']} | "
                f"Комментарии: {values['comments']} | Репосты: {values['shares']} | "
                f"Добавления в плейлисты: {values['videosAddedToPlaylists']}"
            )
        else:
            print("YouTube не вернул данные об активности за этот период.")
        return

    if args.section in {"overview", "channel"}:
        # ============ 1. КАНАЛ ============
        ch = (
            yt.channels()
            .list(part="snippet,statistics", mine=True)
            .execute(num_retries=2)
        )
        items = ch.get("items", [])
        if items:
            it = items[0]
            sn, st = it["snippet"], it["statistics"]
            print("\n=== КАНАЛ ===")
            print(
                f"Название: {'Канал' if args.anonymize else one_line(sn.get('title', ''), 200)}"
            )
            desc = (
                "скрыто"
                if args.anonymize
                else one_line(sn.get("description") or "", 400)
            )
            print(f"Описание: {desc[:400] or '(пусто)'}")
            print(f"Создан: {(sn.get('publishedAt') or '')[:10]}")
            print(f"Канал: https://www.youtube.com/channel/{it.get('id')}")
            subs = st.get("subscriberCount")
            print(
                f"Текущие счётчики за всю историю. Подписчики: {subs if subs else 'скрыты'} | Просмотры: {st.get('viewCount', '?')} | Видео: {st.get('videoCount', '?')}"
            )
        else:
            print(
                "\nКанал не найден для этого аккаунта. Проверь Test users в OAuth consent screen."
            )

    if args.section in {"overview", "top"}:
        # ============ 2. ТОП ВИДЕО ЗА ПЕРИОД ============
        print("\n=== ТОП ВИДЕО ===")
        resp = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start,
                endDate=end,
                metrics="views,estimatedMinutesWatched,averageViewDuration",
                dimensions="video",
                sort="-views",
                maxResults=10,
            )
            .execute(num_retries=2)
        )
        videos = records(resp)
        if videos:
            ids = ",".join(str(row["video"]) for row in videos)
            det = (
                yt.videos()
                .list(part="snippet,statistics", id=ids)
                .execute(num_retries=2)
            )
            det_map = {d["id"]: d for d in det.get("items", [])}
            for r in videos:
                vid = str(r["video"])
                d = det_map.get(vid, {})
                title = video_title(vid, d.get("snippet", {}).get("title", vid))
                total_views = d.get("statistics", {}).get("viewCount", "?")
                print(f"- {title}")
                print(
                    f"    за период: {int(r['views'])} пр. | {int(r['estimatedMinutesWatched'])} мин | среднее {int(r['averageViewDuration'])}с | всего: {total_views} | https://youtu.be/{vid}"
                )
            save_table(videos, HERE / "top_videos.csv")
            print(
                f"Топ сохранён: {display_path(HERE / 'top_videos.csv', project_root=BASE_DIR)}"
            )
            if full:
                video_ids = [str(row["video"]) for row in videos]
                titles, font = chart_labels(
                    (
                        video_title(
                            video_id,
                            det_map.get(video_id, {})
                            .get("snippet", {})
                            .get("title", video_id),
                        ),
                        video_id,
                    )
                    for video_id in video_ids
                )
                plt.figure(figsize=(9, max(4, len(videos) * 0.45)))
                positions = range(len(titles))
                plt.barh(positions, [row["views"] for row in reversed(videos)])
                plt.yticks(
                    positions, titles[::-1], fontproperties=font, parse_math=False
                )
                plt.xlabel("Просмотры")
                plt.title(f"Топ видео: {start} .. {end}")
                finish_chart(HERE / "top_videos.png")
        else:
            print("Просмотров за период нет (или данные ещё не выгрузились, до 72ч).")

    def resolve_video(reference: str) -> str | None:
        reference = reference.strip()
        id_pattern = r"[A-Za-z0-9_-]{11}"
        if re.fullmatch(id_pattern, reference):
            return reference

        link = reference if "://" in reference else "https://" + reference
        try:
            url = urlsplit(link)
        except ValueError:
            url = urlsplit("")
        host = url.hostname
        parts = url.path.strip("/").split("/")
        if host in {
            "youtube.com",
            "www.youtube.com",
            "music.youtube.com",
            "m.youtube.com",
            "youtu.be",
        }:
            video_id = ""
            if host == "youtu.be" and len(parts) == 1:
                video_id = parts[0]
            elif parts == ["watch"]:
                video_id = parse_qs(url.query).get("v", [""])[0]
            elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
                video_id = parts[1]
            if re.fullmatch(id_pattern, video_id):
                return video_id
            print("Ссылка YouTube не содержит корректного ID видео.")
            return None
        if "://" in reference:
            print("Нужна ссылка на видео YouTube, ID или название ролика.")
            return None

        def normalize_title(value: str) -> str:
            value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
            return " ".join(re.findall(r"[\w]+", value, flags=re.UNICODE))

        query = normalize_title(reference)
        response = (
            yt.search()
            .list(
                part="snippet",
                forMine=True,
                type="video",
                q=reference,
                maxResults=25,
            )
            .execute(num_retries=2)
        )
        candidates = []
        for item in response.get("items", []):
            video_id = item.get("id", {}).get("videoId")
            title = one_line(unescape(item.get("snippet", {}).get("title", "")), 200)
            if not video_id or not re.fullmatch(id_pattern, video_id) or not title:
                continue
            normalized_title = normalize_title(title)
            candidates.append((normalized_title, video_id, title))

        exact = [
            candidate for candidate in candidates if query and candidate[0] == query
        ]
        if len(exact) == 1:
            _, video_id, title = exact[0]
            title = video_title(video_id, title)
            metadata["videos"].append({"id": video_id, "title": title})
            print(f"Видео: {title} — https://youtu.be/{video_id}")
            return video_id
        if candidates:
            print(
                "Не выбрал ролик: точного совпадения названия нет или оно неоднозначно. Выбери ссылку:"
            )
            metadata["selection"] = {
                "field": metadata["selection_field"],
                "resolved_video": metadata.get("resolved_video"),
                "choices": [
                    {"id": item[1], "title": video_title(item[1], item[2])}
                    for item in (exact or candidates)[:8]
                ],
            }
            for index, (_, video_id, title) in enumerate((exact or candidates)[:8], 1):
                print(
                    f"{index}. {video_title(video_id, title)} — https://youtu.be/{video_id}"
                )
        else:
            print(
                "На подключённом канале ничего не найдено. Уточни название или пришли ссылку."
            )
        return None

    if args.section in {"retention", "traffic-detail", "livestream"}:
        video_id = resolve_video(args.video) if args.video else None
        if args.video and not video_id:
            return
        filters = [f"video=={video_id}"] if video_id else []
        if video_id:
            details = (
                yt.videos()
                .list(part="snippet", id=video_id)
                .execute(num_retries=2)
                .get("items", [])
            )
            if not details:
                print("YouTube не вернул данные этого видео.")
                return
            snippet = details[0]["snippet"]
            title = video_title(video_id, snippet.get("title", video_id))
            metadata["videos"].append({"id": video_id, "title": title})
            print(f"Видео: {title} — https://youtu.be/{video_id}")
            if args.all_time:
                start = date.fromisoformat(snippet["publishedAt"][:10]).isoformat()
                print(f"Период для видео: {start} .. {end}")
                if start > end:
                    print("После публикации ещё нет полных дней.")
                    return

        if args.section == "livestream":
            response = (
                analytics.reports()
                .query(
                    ids="channel==MINE",
                    startDate=start,
                    endDate=end,
                    dimensions="livestreamPosition",
                    metrics="averageConcurrentViewers,peakConcurrentViewers",
                    filters=f"video=={video_id}",
                )
                .execute(num_retries=2)
            )
            rows = response.get("rows", [])
            if not rows:
                print(
                    "YouTube не вернул данных об одновременных зрителях этого стрима."
                )
                return
            table = sorted(records(response), key=lambda row: row["livestreamPosition"])
            path = HERE / "livestream.csv"
            save_table(dated(table, video=video_id), path)
            positions = [row["livestreamPosition"] for row in table]
            averages = [row["averageConcurrentViewers"] for row in table]
            peaks = [row["peakConcurrentViewers"] for row in table]
            print(
                f"Пиковое число одновременных зрителей в полученных данных: {max(peaks)}"
            )
            print(f"Среднее по доступным позициям: {fmean(averages):.1f}")
            print(f"CSV: {display_path(path, project_root=BASE_DIR)}")
            if full:
                plt.figure(figsize=(9, 4))
                plt.plot(positions, averages, label="Среднее за позицию")
                plt.plot(positions, peaks, label="Пик за позицию")
                plt.xlabel("Позиция в эфире, мин")
                plt.ylabel("Одновременные зрители")
                plt.legend()
                finish_chart(HERE / "livestream.png")
            else:
                print_table(table[:25], list(table[0]))
            return

        retention = args.section == "retention"
        if retention:
            dimension = "elapsedVideoTimeRatio"
            metrics = "audienceWatchRatio,relativeRetentionPerformance,startedWatching,stoppedWatching"
            options = {}
            print("\n=== УДЕРЖАНИЕ АУДИТОРИИ ===")
        else:
            dimension = "insightTrafficSourceDetail"
            metrics = "views,estimatedMinutesWatched"
            options = {"sort": "-views", "maxResults": 25}
            filters.append(f"insightTrafficSourceType=={args.traffic_source}")
            print(f"\n=== ДЕТАЛИ ТРАФИКА: {args.traffic_source} ===")
            print(PARTIAL_DATA_NOTE)
        response = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start,
                endDate=end,
                dimensions=dimension,
                metrics=metrics,
                filters=";".join(filters),
                **options,
            )
            .execute(num_retries=2)
        )
        rows = response.get("rows", [])
        if not rows:
            print("YouTube не вернул данные за выбранный период.")
            return
        table = records(response)
        fields = [dimension, *metrics.split(",")]
        if retention:
            table.sort(key=lambda row: row[dimension])
            csv_path = HERE / "retention.csv"
            save_table(dated(table, video=video_id), csv_path)
            if full:
                plt.figure(figsize=(9, 4))
                plt.plot(
                    [row[dimension] * 100 for row in table],
                    [row["audienceWatchRatio"] * 100 for row in table],
                )
                plt.xlabel("Позиция в видео, %")
                plt.ylabel("Удержание, %")
                plt.title(f"Удержание: {start} .. {end}")
                finish_chart(HERE / "retention.png")
            sample = table[:: max(1, len(table) // 10)]
            if sample[-1] is not table[-1]:
                sample.append(table[-1])
            print(
                "Избранные точки, все точки и счётчики начала/остановки просмотра — в CSV:"
            )
            print_table(sample, fields)
        else:
            for row in table:
                row[dimension] = one_line(row[dimension], 300)
            print_table(table, fields)
            for row in table:
                if row[dimension].startswith(("=", "+", "-", "@")):
                    row[dimension] = "'" + row[dimension]
            csv_path = HERE / "traffic_detail.csv"
            save_table(dated(table, trafficSourceType=args.traffic_source), csv_path)
        print(f"CSV: {display_path(csv_path, project_root=BASE_DIR)}")
        return

    if args.section == "video-compare":
        video_a = resolve_video(args.video)
        if video_a is None:
            sys.exit(0)
        metadata["resolved_video"] = video_a
        metadata["selection_field"] = "second_video"
        video_b = resolve_video(args.video_b)
        if not video_a or not video_b:
            sys.exit(0)
        if video_a == video_b:
            parser.error("Для сравнения нужны два разных видео.")
        details = (
            yt.videos()
            .list(part="snippet", id=f"{video_a},{video_b}")
            .execute(num_retries=2)
        )
        published = {
            item["id"]: date.fromisoformat(item["snippet"]["publishedAt"][:10])
            for item in details.get("items", [])
        }
        if video_a not in published or video_b not in published:
            parser.exit(2, "Не удалось получить дату публикации обоих видео.\n")
        latest_day = date.today() - timedelta(days=1)
        first_days = {video_a: published[video_a], video_b: published[video_b]}
        final_days = {
            video_id: first_day + timedelta(days=args.days - 1)
            for video_id, first_day in first_days.items()
        }
        if any(final_day > latest_day for final_day in final_days.values()):
            parser.exit(2, "Оба видео ещё не набрали указанный период полных дней.\n")
        compare_days = []
        for video_id in (video_a, video_b):
            first_day, final_day = first_days[video_id], final_days[video_id]
            print(f"{video_id}: {first_day} .. {final_day}")
            response = (
                analytics.reports()
                .query(
                    ids="channel==MINE",
                    startDate=first_day.isoformat(),
                    endDate=final_day.isoformat(),
                    metrics="views,estimatedMinutesWatched",
                    dimensions="day",
                    filters=f"video=={video_id}",
                    sort="day",
                )
                .execute(num_retries=2)
            )
            rows = response.get("rows", [])
            by_day = {row[0]: (int(row[1]), int(row[2])) for row in rows}
            compare_days.append(by_day)
        table = []
        for offset in range(args.days):
            a_views, a_minutes = compare_days[0].get(
                (first_days[video_a] + timedelta(days=offset)).isoformat(), (0, 0)
            )
            b_views, b_minutes = compare_days[1].get(
                (first_days[video_b] + timedelta(days=offset)).isoformat(), (0, 0)
            )
            table.append(
                {
                    "day_after_publish": offset + 1,
                    "video_a_views": a_views,
                    "video_b_views": b_views,
                    "video_a_minutes": a_minutes,
                    "video_b_minutes": b_minutes,
                }
            )
        names = {
            item["id"]: video_title(item["id"], item["snippet"]["title"])
            for item in details.get("items", [])
        }
        csv_path = HERE / "video_comparison.csv"
        save_table(table, csv_path)
        for video_id, column in ((video_a, "video_a"), (video_b, "video_b")):
            views = sum(row[f"{column}_views"] for row in table)
            minutes = sum(row[f"{column}_minutes"] for row in table)
            print(f"{names[video_id]} — {views} просмотров, {minutes} минут просмотра")
        print(f"Сравнение CSV: {display_path(csv_path, project_root=BASE_DIR)}")
        if full:
            chart = (
                pd.DataFrame(table)
                .set_index("day_after_publish")[["video_a_views", "video_b_views"]]
                .plot(
                    figsize=(9, 5),
                    xlabel="День после публикации",
                    ylabel="Просмотры",
                    title="Одинаковое число первых дней после публикации",
                )
            )
            labels, font = chart_labels(
                (names[video_id], video_id) for video_id in (video_a, video_b)
            )
            legend = chart.legend(labels, prop=font)
            for label in legend.get_texts():
                label.set_parse_math(False)
            finish_chart(HERE / "video_comparison.png")
        sys.exit(0)

    if args.section == "daily":
        video_id = resolve_video(args.video) if args.video else None
        if args.video and video_id is None:
            sys.exit(0)
        if video_id:
            details = (
                yt.videos()
                .list(part="snippet", id=video_id)
                .execute(num_retries=2)
                .get("items", [])
            )
            if not details:
                print("YouTube не вернул данные этого видео.")
                sys.exit(0)
            snippet = details[0]["snippet"]
            title = video_title(video_id, snippet["title"])
            published = one_line(snippet["publishedAt"], 40)
            print(f"Опубликовано (YouTube): {published}")
            if args.all_time:
                start = published[:10]
                print(f"Период для видео: {start} .. {end}")
                if start > end:
                    print("После публикации ещё нет полных дней.")
                    sys.exit(0)
            metadata["videos"].append({"id": video_id, "title": title})
            print(f"Подтверждённое видео: {title} — https://youtu.be/{video_id}")
        filters = {"filters": f"video=={video_id}"} if video_id else {}
        if video_id:
            totals = (
                analytics.reports()
                .query(
                    ids="channel==MINE",
                    startDate=start,
                    endDate=end,
                    metrics="views,estimatedMinutesWatched",
                    **filters,
                )
                .execute(num_retries=2)
                .get("rows", [])
            )
            if totals:
                views, minutes = totals[0]
                print(
                    f"Итого за {start} .. {end}: {views} просмотров, {minutes} минут просмотра."
                )
            else:
                print("API не вернул итог за период.")
        response = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start,
                endDate=end,
                metrics="views,estimatedMinutesWatched",
                dimensions="day",
                sort="day",
                **filters,
            )
            .execute(num_retries=2)
        )
        if args.check:
            print("YouTube Analytics доступен.")
            return
        print("Дата,просмотры,минуты просмотра")
        rows = response.get("rows", [])
        for day, views, minutes in rows:
            print(f"{day},{views},{minutes}")
        if not rows:
            print("API не вернул данные за период.")
        else:
            table = records(response, ("day", "views", "estimatedMinutesWatched"))
            path = HERE / "daily_analytics.csv"
            save_table(table, path)
            print(f"Таблица: {display_path(path, project_root=BASE_DIR)}")
            if full:
                pd.DataFrame(table).set_index("day")["views"].plot(
                    figsize=(9, 5),
                    xlabel="Дата",
                    ylabel="Просмотры",
                    title=f"Просмотры по дням: {start} .. {end}",
                )
                finish_chart(HERE / "daily_analytics.png")

    if args.section not in {"overview", "traffic"}:
        sys.exit(0)

    # ============ 3. ИСТОЧНИКИ ТРАФИКА ============
    print("\n=== ИСТОЧНИКИ ТРАФИКА ===")

    def traffic_sources(first_day, last_day):
        response = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=first_day,
                endDate=last_day,
                metrics="views,estimatedMinutesWatched",
                dimensions="insightTrafficSourceType",
                sort="-views",
            )
            .execute(num_retries=2)
        )
        return records(
            response, ("insightTrafficSourceType", "views", "estimatedMinutesWatched")
        )

    current_traffic = traffic_sources(start, end)
    if current_traffic:
        save_table(current_traffic, HERE / "traffic_sources.csv")
        print_table(current_traffic, list(current_traffic[0]))
    else:
        print("Нет данных по источникам за период.")

    chart = None
    if args.compare:
        previous_end = start_date - timedelta(days=1)
        previous_start = previous_end - timedelta(days=period_days - 1)
        print(f"\n=== СРАВНЕНИЕ С {previous_start} .. {previous_end} ===")
        previous_start_iso, previous_end_iso = (
            previous_start.isoformat(),
            previous_end.isoformat(),
        )

        def compare_rows(current, previous, key, metrics):
            current_by_key = {row[key]: row for row in current}
            previous_by_key = {row[key]: row for row in previous}
            paired = []
            for value in sorted(current_by_key.keys() | previous_by_key.keys()):
                row = {key: value}
                for metric in metrics:
                    after = current_by_key.get(value, {}).get(metric)
                    before = previous_by_key.get(value, {}).get(metric)
                    row[f"{metric}_current"] = after
                    row[f"{metric}_previous"] = before
                    row[f"{metric}_change"] = (
                        None if before is None or after is None else after - before
                    )
                paired.append(row)
            return paired

        def save_comparison(rows, filename):
            path = HERE / filename
            save_table(
                [
                    dict(
                        row,
                        currentStart=start,
                        currentEnd=end,
                        previousStart=previous_start_iso,
                        previousEnd=previous_end_iso,
                    )
                    for row in rows
                ],
                path,
            )
            print(f"CSV: {display_path(path, project_root=BASE_DIR)}")

        def report_rows(first_day, last_day, metrics, dimension=None):
            options = {"dimensions": dimension} if dimension else {}
            response = (
                analytics.reports()
                .query(
                    ids="channel==MINE",
                    startDate=first_day,
                    endDate=last_day,
                    metrics=",".join(metrics),
                    **options,
                )
                .execute(num_retries=2)
            )
            expected = (dimension, *metrics) if dimension else metrics
            return records(response, expected)

        def display_delta(label, before, after):
            if before is None or after is None:
                old = "нет данных" if before is None else f"{before:g}"
                new = "нет данных" if after is None else f"{after:g}"
                return f"{label}: было {old}, стало {new}"
            percent = f", {(after - before) / before:+.1%}" if before > 0 else ""
            return f"{label}: было {before:g}, стало {after:g} ({after - before:+g}{percent})"

        format_metrics = ("views", "engagedViews", "estimatedMinutesWatched")
        total_metrics = (*format_metrics, "subscribersGained", "subscribersLost")
        periods = ((start, end), (previous_start_iso, previous_end_iso))
        current_totals, previous_totals = (
            report_rows(*period, total_metrics) for period in periods
        )
        for totals in (current_totals, previous_totals):
            for row in totals:
                gained, lost = row.get("subscribersGained"), row.get("subscribersLost")
                row["netSubscribers"] = (
                    None if gained is None or lost is None else gained - lost
                )
                row["scope"] = "channel"

        print("\n=== ИЗМЕНЕНИЯ ПО КАНАЛУ ===")
        labels = {
            "views": "Просмотры",
            "engagedViews": "Engaged views",
            "estimatedMinutesWatched": "Минуты просмотра",
            "subscribersGained": "Подписались",
            "subscribersLost": "Отписались",
            "netSubscribers": "Чистый прирост подписчиков",
        }
        totals = compare_rows(current_totals, previous_totals, "scope", labels)
        if not totals:
            print("API не вернул итоги ни за один период.")
        else:
            row = totals[0]
            for metric, label in labels.items():
                print(
                    display_delta(
                        label, row[f"{metric}_previous"], row[f"{metric}_current"]
                    )
                )
            save_comparison(totals, "channel_comparison.csv")
            chart_metrics = [
                metric
                for metric in ("views", "estimatedMinutesWatched", "netSubscribers")
                if row[f"{metric}_previous"] is not None
                and row[f"{metric}_current"] is not None
            ]
            if full and chart_metrics:
                figure, axes = plt.subplots(
                    1,
                    len(chart_metrics),
                    squeeze=False,
                    figsize=(3.6 * len(chart_metrics), 3.2),
                )
                figure.suptitle(
                    f"Раньше: {previous_start_iso} — {previous_end_iso}\n"
                    f"Сейчас: {start} — {end}"
                )
                for axis, metric in zip(axes.flat, chart_metrics, strict=True):
                    before = row[f"{metric}_previous"]
                    after = row[f"{metric}_current"]
                    delta = after - before
                    bars = axis.bar(
                        ["Раньше", "Сейчас"],
                        [before, after],
                        color=["#64748b", "#2563eb"],
                    )
                    axis.bar_label(bars, fmt="%g", padding=3)
                    axis.set_title(f"{labels[metric]} · {delta:+g}")
                    axis.margins(y=0.2)
                finish_chart(HERE / "channel_comparison.png")
            elif full:
                print(
                    "График итогов канала не построен: нет сопоставимых метрик за оба периода."
                )

        print("\n=== ИЗМЕНЕНИЯ ПО ФОРМАТАМ ===")
        format_key = "creatorContentType"
        current_formats, previous_formats = (
            report_rows(*period, format_metrics, format_key) for period in periods
        )
        formats = compare_rows(
            current_formats, previous_formats, format_key, format_metrics
        )
        if not formats:
            print("API не вернул разбивку по форматам ни за один период.")
        else:
            for row in formats:
                print(content_format_label(row[format_key]))
                for metric in format_metrics:
                    print(
                        "  "
                        + display_delta(
                            labels[metric],
                            row[f"{metric}_previous"],
                            row[f"{metric}_current"],
                        )
                    )
            save_comparison(formats, "format_comparison.csv")
            changes = [row for row in formats if row["views_change"] is not None]
            if changes:
                biggest = max(changes, key=lambda row: abs(row["views_change"]))
                if biggest["views_change"]:
                    print(
                        f"Наибольшее изменение среди форматов с данными за оба периода: "
                        f"{content_format_label(biggest[format_key])} ({biggest['views_change']:+g} просмотров)."
                    )

        print("\n=== СРАВНЕНИЕ ИСТОЧНИКОВ ТРАФИКА ===")
        previous = traffic_sources(previous_start_iso, previous_end_iso)
        source = "insightTrafficSourceType"
        comparison = compare_rows(
            current_traffic, previous, source, ("views", "estimatedMinutesWatched")
        )
        if not comparison:
            print("API не вернул источники трафика ни за один период.")
        else:
            comparison.sort(
                key=lambda row: (
                    row["views_current"] is None,
                    -(row["views_current"] or 0),
                )
            )
            save_comparison(comparison, "traffic_comparison.csv")
            columns = {
                source: "Источник",
                "views_current": "Сейчас",
                "views_previous": "Раньше",
                "views_change": "Разница",
                "estimatedMinutesWatched_change": "Разница, мин",
            }
            print_table(
                [
                    {label: row[key] for key, label in columns.items()}
                    for row in comparison
                ],
                list(columns.values()),
                missing="нет данных",
            )
            comparable = [
                row
                for row in comparison
                if row["views_current"] is not None
                and row["views_previous"] is not None
            ]
            if comparable:
                rising = max(comparable, key=lambda row: row["views_change"])
                falling = min(comparable, key=lambda row: row["views_change"])
                if rising["views_change"] > 0:
                    print(
                        f"Наибольший рост среди сопоставимых источников: "
                        f"{rising[source]} ({rising['views_change']:+g} просмотров)."
                    )
                if falling["views_change"] < 0:
                    print(
                        f"Наибольшее снижение среди сопоставимых источников: "
                        f"{falling[source]} ({falling['views_change']:+g} просмотров)."
                    )
            if full and comparable:
                axis = (
                    pd.DataFrame(comparable)
                    .set_index(source)[["views_previous", "views_current"]]
                    .iloc[::-1]
                    .plot.barh(
                        figsize=(9, max(4, 0.48 * len(comparable) + 2)),
                        xlabel="Просмотры",
                        ylabel="",
                        title="Просмотры по источникам",
                        color=["#64748b", "#2563eb"],
                    )
                )
                axis.legend(["Раньше", "Сейчас"])
                for bars in axis.containers:
                    axis.bar_label(bars, fmt="%g", padding=3)
                axis.margins(x=0.12)
                chart = HERE / "traffic_comparison.png"

    if args.compare and chart is None:
        if not full:
            print("График сравнения не построен: режим Lite выводит таблицы и CSV.")
        else:
            print(
                "График сравнения источников не построен: YouTube не вернул просмотры "
                "ни для одного общего источника за оба периода."
            )
            if current_traffic:
                print("Ниже график источников только за текущий период.")

    if full and chart is None and current_traffic:
        labels = [
            row["insightTrafficSourceType"].replace("_", " ")
            for row in reversed(current_traffic)
        ]
        plt.figure(figsize=(9, 5))
        plt.barh(labels, [row["views"] for row in reversed(current_traffic)])
        plt.xlabel("Просмотры")
        plt.title(f"Источники трафика {start}..{end}")
        chart = HERE / "traffic_sources.png"

    if chart is not None:
        finish_chart(chart)


def main():
    machine = "--json" in sys.argv[1:]
    argv = [arg for arg in sys.argv[1:] if arg != "--json"]
    metadata = {
        "schema": 1,
        "charts": [],
        "videos": [],
        "selection": None,
        "selection_field": "video_id",
    }
    if not machine:
        return run_report(metadata, argv)
    with io.StringIO() as output:
        with redirect_stdout(output):
            try:
                run_report(metadata, argv)
            except SystemExit as exc:
                if exc.code:
                    raise
        metadata["text"] = output.getvalue()
    print(json.dumps(metadata, ensure_ascii=False))


if __name__ == "__main__":
    from googleapiclient.errors import HttpError

    try:
        main()
    except HttpError as exc:
        reason = exc.error_details
        code = (
            reason[0].get("reason", "")
            if isinstance(reason, list) and reason and isinstance(reason[0], dict)
            else ""
        )
        sys.exit(f"YouTube API HTTP {exc.resp.status} {code}")

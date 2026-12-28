#!/usr/bin/env python3
"""YouTube-отчёт: канал + топ видео + источники трафика за N дней.

Требует:
- client_secret.json в папке out/ проекта (OAuth-клиент, тип Desktop)
- зависимости из pyproject.toml (google-api-python-client, pandas, matplotlib)
- scope youtube.readonly (при первом запуске откроется браузер для подтверждения)
- включённый VPN до googleapis.com

Аргумент: N — число дней (по умолчанию 28). Для всей истории используй --all-time.
"""
import argparse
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
from pathlib import Path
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
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import pandas as pd
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
    from googleapiclient.discovery import build
    from matplotlib.font_manager import FontProperties, findfont, get_font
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
    parser.add_argument("--section", choices=("overview", "channel", "top", "traffic", "daily", "video-compare", "formats", "retention", "traffic-detail", "livestream", *AUDIENCE_SECTIONS), default="overview")
    parser.add_argument("--from-date", type=date.fromisoformat)
    parser.add_argument("--to-date", type=date.fromisoformat)
    parser.add_argument("--all-time", action="store_true", help="Вся история канала с даты создания")
    parser.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--video")
    parser.add_argument("--traffic-source", choices=TRAFFIC_DETAIL_SOURCES)
    parser.add_argument("--video-b", help="Второе видео для сравнения по первым дням")
    parser.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--compare", action="store_true", help="Сравнить с предыдущим периодом")
    parser.add_argument("--show-chart", action="store_true", help="Показать свежий график в терминале")
    args = parser.parse_args(argv)

    end_date = date.today() - timedelta(days=1)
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
        if args.all_time or not (args.from_date and args.to_date and args.from_date <= args.to_date
                                 and args.to_date <= end_date):
            parser.error("Укажи корректные даты YYYY-MM-DD по вчера включительно; --all-time с датами не используется.")
        if (args.to_date - args.from_date).days + 1 > MAX_EXPLICIT_RANGE_DAYS:
            parser.error(f"Явный диапазон ограничен {MAX_EXPLICIT_RANGE_DAYS} днями; для всей истории используй --all-time.")
        start_date, end_date = args.from_date, args.to_date
    if args.video_b and args.section != "video-compare":
        parser.error("--video-b используется с --section video-compare.")
    if args.section == "video-compare" and not (args.video and args.video_b):
        parser.error("Для video-compare укажи --video и --video-b.")
    if (args.section == "traffic-detail") != bool(args.traffic_source):
        parser.error("--traffic-source требуется только для отчёта traffic-detail.")
    if args.section in {"retention", "livestream"} and not args.video:
        parser.error("Для этого отчёта укажи --video.")
    if args.video and args.section not in {"daily", "video-compare", "retention", "traffic-detail", "livestream"}:
        parser.error("В этом отчёте нельзя указать --video.")
    period_days = (end_date - start_date).days + 1
    start, end = start_date.isoformat(), end_date.isoformat()

    creds = None
    try:
        raw_token = storage.read_text(TOKEN, root=BASE_DIR, private=True)
    except FileNotFoundError:
        raw_token = None
    except OSError:
        parser.exit(2, "Небезопасный файл OAuth-токена: проверь владельца и отсутствие ссылок.\n")
    if raw_token is not None:
        try:
            token_data = json.loads(raw_token)
            if not isinstance(token_data, dict):
                raise ValueError("ожидался объект JSON")
            creds = Credentials.from_authorized_user_info(token_data, SCOPES)
        except (ValueError, KeyError, TypeError) as exc:
            parser.exit(2, f"Файл OAuth-токена повреждён. Переименуй {TOKEN} и снова запусти /report для входа. ({type(exc).__name__})\n")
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
            parser.exit(2, f"Настрой OAuth (out/client_secret.json) и выполни /report вручную: {YOUTUBE_SETUP_URL}\n")
        try:
            info = CLIENT.lstat()
        except FileNotFoundError:
            parser.exit(2, f"Не найден out/client_secret.json. Инструкция: {YOUTUBE_SETUP_URL}\n")
        except OSError:
            parser.exit(2, f"Не могу проверить out/client_secret.json. Проверь доступ к каталогу out/. Инструкция: {YOUTUBE_SETUP_URL}\n")
        if stat.S_ISREG(info.st_mode) and info.st_uid != os.getuid():
            parser.exit(
                2, "Не могу прочитать out/client_secret.json: файл принадлежит другому пользователю.\n"
                'Из папки Kakapo: sudo chown "$(id -u):$(id -g)" out/client_secret.json\n'
                f"Затем: chmod 600 out/client_secret.json\nИнструкция: {YOUTUBE_SETUP_URL}\n",
            )
        try:
            raw_client = storage.read_text(CLIENT, root=BASE_DIR, private=True)
        except FileNotFoundError:
            parser.exit(2, f"Не найден out/client_secret.json. Инструкция: {YOUTUBE_SETUP_URL}\n")
        except OSError:
            parser.exit(2, f"Не могу прочитать out/client_secret.json. Проверь права и убедись, что это обычный файл без ссылок. Инструкция: {YOUTUBE_SETUP_URL}\n")
        try:
            client_data = canonical_google_client_config(json.loads(raw_client))
        except ValueError:
            parser.exit(2, f"Некорректный out/client_secret.json: нужен JSON OAuth-клиента Desktop. Инструкция: {YOUTUBE_SETUP_URL}\n")

        class BrowserFallbackFlow(InstalledAppFlow):
            def authorization_url(self, **kwargs):
                url, state = super().authorization_url(**kwargs)
                print(f"{OAUTH_BROWSER_NOTICE}{url}", file=sys.stderr, flush=True)
                try:
                    opened = webbrowser.open(url, new=1, autoraise=True)
                except (webbrowser.Error, OSError):
                    opened = False
                if not opened:
                    print(f"{OAUTH_BROWSER_NOTICE}Браузер не открылся. Открой ссылку выше вручную.",
                          file=sys.stderr, flush=True)
                return url, state

        try:
            flow = BrowserFallbackFlow.from_client_config(client_data, SCOPES)
            creds = flow.run_local_server(
                host="127.0.0.1", port=0, open_browser=False, authorization_prompt_message=None,
                timeout_seconds=150,
            )
        except InvalidClientError:
            parser.exit(2, f"Google отклонил OAuth-клиент (invalid_client). Проверь out/client_secret.json. Инструкция: {YOUTUBE_SETUP_URL}\n")
        except webbrowser.Error:
            parser.exit(2, "Не удалось запустить браузер. Запусти /report снова и открой новую ссылку из терминала вручную.\n")
        except WSGITimeoutError:
            parser.exit(2, "Google не вернул подтверждение вовремя. Запусти /report снова и открой новую ссылку.\n")
        atomic_write_json(TOKEN, json.loads(creds.to_json()))

    def save_table(frame, path):
        with storage.private_writer(path, root=BASE_DIR) as handle:
            frame.to_csv(handle, index=False)

    def save_chart(path):
        with storage.private_writer(path, root=BASE_DIR, binary=True) as handle:
            plt.savefig(handle, format="png")
        metadata["charts"].append(path.name)

    yt = build("youtube", "v3", credentials=creds)
    analytics = build("youtubeAnalytics", "v2", credentials=creds)

    if args.all_time and not args.video:
        channel = yt.channels().list(part="snippet", mine=True).execute(num_retries=2).get("items", [])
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
            "subscribed": ("ПОДПИСАННЫЕ И НЕПОДПИСАННЫЕ ЗРИТЕЛИ", "subscribedStatus", viewing, {}),
            "countries": ("СТРАНЫ ЗРИТЕЛЕЙ", "country", viewing, {"sort": "-views"}),
            "devices": ("УСТРОЙСТВА И ОС", "deviceType,operatingSystem", viewing, {}),
            "demographics": ("ВОЗРАСТ И ПОЛ", "ageGroup,gender", "viewerPercentage", {}),
            "sharing": ("СЕРВИСЫ РЕПОСТОВ", "sharingService", "shares", {}),
            "playlists": (
                "ТОП ПЛЕЙЛИСТОВ", "playlist",
                "playlistViews,playlistStarts,playlistSaves,averageTimeInPlaylist,viewsPerPlaylistStart",
                {"sort": "-playlistViews", "maxResults": 25},
            ),
        }
        title, dimensions, metrics, options = specs[args.section]
        print(f"\n=== {title} ===")
        if args.section in {"countries", "devices", "demographics"}:
            print(PARTIAL_DATA_NOTE)
        if args.section == "demographics":
            print("viewerPercentage — доля среди зрителей, для которых YouTube вернул демографию. Это не доля всех зрителей.")
        elif args.section == "subscribed":
            print("Статус подписки определяется в момент просмотра. Просмотры не равны числу уникальных зрителей.")
        response = analytics.reports().query(
            ids="channel==MINE", startDate=start, endDate=end, dimensions=dimensions, metrics=metrics, **options,
        ).execute(num_retries=2)
        rows = response.get("rows", [])
        if not rows:
            print("YouTube не вернул данные за выбранный период.")
            return
        frame = pd.DataFrame(rows, columns=[item["name"] for item in response["columnHeaders"]])
        frame.insert(0, "startDate", start)
        frame.insert(1, "endDate", end)
        path = HERE / f"{args.section}.csv"
        save_table(frame, path)
        print(frame.drop(columns=["startDate", "endDate"]).head(25).to_string(index=False))
        if len(frame) > 25:
            print(f"Показаны первые 25 строк из {len(frame)}. Все полученные строки в CSV.")
        print(f"CSV: {path}")
        return

    if args.section == "formats":
        print("\n=== ПРОСМОТРЫ ПО ФОРМАТАМ ===")
        playback = analytics.reports().query(
            ids="channel==MINE", startDate=start, endDate=end,
            dimensions="creatorContentType",
            metrics="views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage",
        ).execute(num_retries=2)
        columns = [column["name"] for column in playback.get("columnHeaders", [])]
        formats = pd.DataFrame(playback.get("rows", []), columns=columns)
        if formats.empty:
            print("YouTube не вернул данные по форматам за этот период.")
        else:
            formats.insert(0, "startDate", start)
            formats.insert(1, "endDate", end)
            for row in formats.to_dict("records"):
                print(
                    f"{content_format_label(row['creatorContentType'])}: просмотры {row['views']}, "
                    f"engagedViews {row['engagedViews']}, минуты {row['estimatedMinutesWatched']}, "
                    f"средний просмотр {row['averageViewDuration']} с ({row['averageViewPercentage']}%)"
                )
            csv_path = HERE / "content_formats.csv"
            save_table(formats, csv_path)
            print(f"Разбивка сохранена: {csv_path}")
        print("engagedViews и views считаются по-разному. Данные по форматам доступны с 2019 года.")

        print("\n=== ВОВЛЕЧЕНИЕ И ПОДПИСКИ ПО КАНАЛУ ===")
        activity = analytics.reports().query(
            ids="channel==MINE", startDate=start, endDate=end,
            metrics="subscribersGained,subscribersLost,likes,dislikes,comments,shares,videosAddedToPlaylists",
        ).execute(num_retries=2)
        activity_rows = activity.get("rows", [])
        if activity_rows:
            values = dict(zip((column["name"] for column in activity["columnHeaders"]), activity_rows[0], strict=True))
            gained, lost = values["subscribersGained"], values["subscribersLost"]
            print(f"Подписались: {gained} | Отписались: {lost} | Прирост: {gained - lost:+}")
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
        ch = yt.channels().list(part="snippet,statistics", mine=True).execute(num_retries=2)
        items = ch.get("items", [])
        if items:
            it = items[0]
            sn, st = it["snippet"], it["statistics"]
            print("\n=== КАНАЛ ===")
            print(f"Название: {one_line(sn.get('title', ''), 200)}")
            desc = one_line(sn.get("description") or "", 400)
            print(f"Описание: {desc[:400] or '(пусто)'}")
            print(f"Создан: {(sn.get('publishedAt') or '')[:10]}")
            print(f"Канал: https://www.youtube.com/channel/{it.get('id')}")
            subs = st.get("subscriberCount")
            print(f"Текущие счётчики за всю историю. Подписчики: {subs if subs else 'скрыты'} | Просмотры: {st.get('viewCount', '?')} | Видео: {st.get('videoCount', '?')}")
        else:
            print("\nКанал не найден для этого аккаунта. Проверь Test users в OAuth consent screen.")

    if args.section in {"overview", "top"}:
        # ============ 2. ТОП ВИДЕО ЗА ПЕРИОД ============
        print("\n=== ТОП ВИДЕО ===")
        resp = analytics.reports().query(
            ids="channel==MINE", startDate=start, endDate=end,
            metrics="views,estimatedMinutesWatched,averageViewDuration",
            dimensions="video", sort="-views", maxResults=10).execute(num_retries=2)
        rows = resp.get("rows", [])
        vh = [c["name"] for c in resp.get("columnHeaders", [])]
        if rows:
            dfv = pd.DataFrame(rows, columns=vh)
            ids = ",".join(dfv["video"].astype(str))
            det = yt.videos().list(part="snippet,statistics", id=ids).execute(num_retries=2)
            det_map = {d["id"]: d for d in det.get("items", [])}
            for _, r in dfv.iterrows():
                vid = str(r["video"])
                d = det_map.get(vid, {})
                title = one_line(d.get("snippet", {}).get("title", vid), 200)
                total_views = d.get("statistics", {}).get("viewCount", "?")
                print(f"- {title}")
                print(f"    за период: {int(r['views'])} пр. | {int(r['estimatedMinutesWatched'])} мин | среднее {int(r['averageViewDuration'])}с | всего: {total_views} | https://youtu.be/{vid}")
            save_table(dfv, HERE / "top_videos.csv")
            print(f"Топ сохранён: {HERE / 'top_videos.csv'}")
            font_path = findfont(FontProperties(family="DejaVu Sans"))
            supported = get_font(font_path).get_charmap()
            titles = []
            for video_id in dfv["video"].astype(str):
                title = one_line(det_map.get(video_id, {}).get("snippet", {}).get("title", video_id), 200)
                label = "".join(char for char in title if ord(char) in supported)
                titles.append(one_line(label, 42) or video_id)
            plt.figure(figsize=(9, max(4, len(dfv) * 0.45)))
            positions = range(len(titles))
            plt.barh(positions, dfv["views"][::-1])
            plt.yticks(positions, titles[::-1], fontproperties=FontProperties(fname=font_path), parse_math=False)
            plt.xlabel("Просмотры")
            plt.title(f"Топ видео: {start} .. {end}")
            top_chart = HERE / "top_videos.png"
            plt.tight_layout()
            save_chart(top_chart)
            plt.close()
            print(f"График: {top_chart}")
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
        if host in {"youtube.com", "www.youtube.com", "music.youtube.com", "m.youtube.com", "youtu.be"}:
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
        response = yt.search().list(
            part="snippet", forMine=True, type="video", q=reference, maxResults=25,
        ).execute(num_retries=2)
        candidates = []
        for item in response.get("items", []):
            video_id = item.get("id", {}).get("videoId")
            title = one_line(unescape(item.get("snippet", {}).get("title", "")), 200)
            if not video_id or not re.fullmatch(id_pattern, video_id) or not title:
                continue
            normalized_title = normalize_title(title)
            candidates.append((normalized_title, video_id, title))

        exact = [candidate for candidate in candidates if query and candidate[0] == query]
        if len(exact) == 1:
            _, video_id, title = exact[0]
            metadata["videos"].append({"id": video_id, "title": title})
            print(f"Видео: {title} — https://youtu.be/{video_id}")
            return video_id
        if candidates:
            print("Не выбрал ролик: точного совпадения названия нет или оно неоднозначно. Выбери ссылку:")
            metadata["selection"] = {"field": metadata["selection_field"],
                                     "resolved_video": metadata.get("resolved_video"),
                                     "choices": [{"id": item[1], "title": item[2]} for item in (exact or candidates)[:8]]}
            for index, (_, video_id, title) in enumerate((exact or candidates)[:8], 1):
                print(f"{index}. {title} — https://youtu.be/{video_id}")
        else:
            print("На подключённом канале ничего не найдено. Уточни название или пришли ссылку.")
        return None


    if args.section in {"retention", "traffic-detail", "livestream"}:
        video_id = resolve_video(args.video) if args.video else None
        if args.video and not video_id:
            return
        filters = [f"video=={video_id}"] if video_id else []
        if video_id:
            details = yt.videos().list(part="snippet", id=video_id).execute(num_retries=2).get("items", [])
            if not details:
                print("YouTube не вернул данные этого видео.")
                return
            snippet = details[0]["snippet"]
            title = one_line(snippet.get("title", video_id), 200)
            metadata["videos"].append({"id": video_id, "title": title})
            print(f"Видео: {title} — https://youtu.be/{video_id}")
            if args.all_time:
                start = date.fromisoformat(snippet["publishedAt"][:10]).isoformat()
                print(f"Период для видео: {start} .. {end}")
                if start > end:
                    print("После публикации ещё нет полных дней.")
                    return

        if args.section == "livestream":
            response = analytics.reports().query(
                ids="channel==MINE", startDate=start, endDate=end, dimensions="livestreamPosition",
                metrics="averageConcurrentViewers,peakConcurrentViewers", filters=f"video=={video_id}",
            ).execute(num_retries=2)
            rows = response.get("rows", [])
            if not rows:
                print("YouTube не вернул данных об одновременных зрителях этого стрима.")
                return
            frame = pd.DataFrame(rows, columns=[item["name"] for item in response["columnHeaders"]])
            frame = frame.sort_values("livestreamPosition")
            frame.insert(0, "startDate", start)
            frame.insert(1, "endDate", end)
            frame.insert(2, "video", video_id)
            save_table(frame, HERE / "livestream.csv")
            columns = ["averageConcurrentViewers", "peakConcurrentViewers"]
            plt.figure(figsize=(9, 4))
            plt.plot(frame["livestreamPosition"], frame[columns[0]], label="Среднее за позицию")
            plt.plot(frame["livestreamPosition"], frame[columns[1]], label="Пик за позицию")
            plt.xlabel("Позиция в эфире, мин")
            plt.ylabel("Одновременные зрители")
            plt.legend()
            plt.tight_layout()
            chart = HERE / "livestream.png"
            save_chart(chart)
            plt.close()
            print(f"Пиковое число одновременных зрителей в полученных данных: {frame[columns[1]].max()}")
            print(f"CSV: {HERE / 'livestream.csv'}")
            print(f"График: {chart}")
            if args.show_chart:
                from tools import show_any_image
                print(show_any_image(chart))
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
        response = analytics.reports().query(
            ids="channel==MINE", startDate=start, endDate=end, dimensions=dimension,
            metrics=metrics, filters=";".join(filters), **options,
        ).execute(num_retries=2)
        rows = response.get("rows", [])
        if not rows:
            print("YouTube не вернул данные за выбранный период.")
            return
        frame = pd.DataFrame(rows, columns=[item["name"] for item in response["columnHeaders"]])
        frame.insert(0, "startDate", start)
        frame.insert(1, "endDate", end)
        if retention:
            frame = frame.sort_values(dimension)
            frame.insert(2, "video", video_id)
            progress = frame[dimension] * 100
            plt.figure(figsize=(9, 4))
            plt.plot(progress, frame["audienceWatchRatio"] * 100)
            plt.xlabel("Позиция в видео, %")
            plt.ylabel("Удержание, %")
            plt.title(f"Удержание: {start} .. {end}")
            plt.tight_layout()
            chart = HERE / "retention.png"
            save_chart(chart)
            plt.close()
            print(f"График: {chart}")
            if args.show_chart:
                from tools import show_any_image
                print(show_any_image(chart))
            indices = list(range(0, len(frame), max(1, len(frame) // 10)))
            if indices[-1] != len(frame) - 1:
                indices.append(len(frame) - 1)
            print("Избранные точки, все точки и счётчики начала/остановки просмотра — в CSV:")
            print(frame.iloc[indices][[dimension, *metrics.split(",")]].to_string(index=False))
            csv_path = HERE / "retention.csv"
        else:
            frame[dimension] = frame[dimension].map(lambda value: one_line(value, 300))
            print(frame[[dimension, *metrics.split(",")]].to_string(index=False))
            frame[dimension] = frame[dimension].map(
                lambda value: "'" + value if value.startswith(("=", "+", "-", "@")) else value,
            )
            frame.insert(2, "trafficSourceType", args.traffic_source)
            csv_path = HERE / "traffic_detail.csv"
        save_table(frame, csv_path)
        print(f"CSV: {csv_path}")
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
        details = yt.videos().list(part="snippet", id=f"{video_a},{video_b}").execute(num_retries=2)
        published = {item["id"]: date.fromisoformat(item["snippet"]["publishedAt"][:10])
                     for item in details.get("items", [])}
        if video_a not in published or video_b not in published:
            parser.exit(2, "Не удалось получить дату публикации обоих видео.\n")
        latest_day = date.today() - timedelta(days=1)
        first_days = {video_a: published[video_a], video_b: published[video_b]}
        final_days = {video_id: first_day + timedelta(days=args.days - 1)
                      for video_id, first_day in first_days.items()}
        if any(final_day > latest_day for final_day in final_days.values()):
            parser.exit(2, "Оба видео ещё не набрали указанный период полных дней.\n")
        compare_days = []
        for video_id in (video_a, video_b):
            first_day, final_day = first_days[video_id], final_days[video_id]
            print(f"{video_id}: {first_day} .. {final_day}")
            response = analytics.reports().query(
                ids="channel==MINE", startDate=first_day.isoformat(), endDate=final_day.isoformat(),
                metrics="views,estimatedMinutesWatched", dimensions="day",
                filters=f"video=={video_id}", sort="day",
            ).execute(num_retries=2)
            rows = response.get("rows", [])
            by_day = {row[0]: (int(row[1]), int(row[2])) for row in rows}
            compare_days.append(by_day)
        frame = pd.DataFrame({
            "day_after_publish": range(1, args.days + 1),
            "video_a_views": [compare_days[0].get(
                (first_days[video_a] + timedelta(days=offset)).isoformat(), (0, 0),
            )[0] for offset in range(args.days)],
            "video_b_views": [compare_days[1].get(
                (first_days[video_b] + timedelta(days=offset)).isoformat(), (0, 0),
            )[0] for offset in range(args.days)],
            "video_a_minutes": [compare_days[0].get(
                (first_days[video_a] + timedelta(days=offset)).isoformat(), (0, 0),
            )[1] for offset in range(args.days)],
            "video_b_minutes": [compare_days[1].get(
                (first_days[video_b] + timedelta(days=offset)).isoformat(), (0, 0),
            )[1] for offset in range(args.days)],
        })
        names = {item["id"]: one_line(item["snippet"]["title"], 200) for item in details.get("items", [])}
        save_table(frame, HERE / "video_comparison.csv")
        for video_id, column in ((video_a, "video_a"), (video_b, "video_b")):
            views = int(frame[f"{column}_views"].sum())
            minutes = int(frame[f"{column}_minutes"].sum())
            print(f"{names[video_id]} — {views} просмотров, {minutes} минут просмотра")
        chart = frame.set_index("day_after_publish")[["video_a_views", "video_b_views"]].plot(
            figsize=(9, 5), xlabel="День после публикации", ylabel="Просмотры",
            title="Одинаковое число первых дней после публикации",
        )
        chart.legend([names[video_a], names[video_b]])
        plt.tight_layout()
        save_chart(HERE / "video_comparison.png")
        plt.close()
        print(f"Сравнение CSV: {HERE / 'video_comparison.csv'}")
        print(f"График: {HERE / 'video_comparison.png'}")
        if args.show_chart:
            from tools import show_any_image
            print(show_any_image(HERE / "video_comparison.png"))
        sys.exit(0)

    if args.section == "daily":
        video_id = resolve_video(args.video) if args.video else None
        if args.video and video_id is None:
            sys.exit(0)
        if video_id:
            details = yt.videos().list(part="snippet", id=video_id).execute(num_retries=2).get("items", [])
            if not details:
                print("YouTube не вернул данные этого видео.")
                sys.exit(0)
            snippet = details[0]["snippet"]
            title = one_line(snippet["title"], 200)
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
            totals = analytics.reports().query(
                ids="channel==MINE", startDate=start, endDate=end,
                metrics="views,estimatedMinutesWatched", **filters,
            ).execute(num_retries=2).get("rows", [])
            if totals:
                views, minutes = totals[0]
                print(f"Итого за {start} .. {end}: {views} просмотров, {minutes} минут просмотра.")
            else:
                print("API не вернул итог за период.")
        response = analytics.reports().query(
            ids="channel==MINE", startDate=start, endDate=end,
            metrics="views,estimatedMinutesWatched", dimensions="day", sort="day", **filters,
        ).execute(num_retries=2)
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
            daily = pd.DataFrame(rows, columns=["day", "views", "estimatedMinutesWatched"])
            save_table(daily, HERE / "daily_analytics.csv")
            daily.set_index("day")["views"].plot(
                figsize=(9, 5), xlabel="Дата", ylabel="Просмотры", title=f"Просмотры по дням: {start} .. {end}",
            )
            plt.tight_layout()
            daily_path = HERE / "daily_analytics.png"
            save_chart(daily_path)
            plt.close()
            print(f"Таблица: {HERE / 'daily_analytics.csv'}")
            print(f"График: {daily_path}")
            if args.show_chart:
                from tools import show_any_image
                print(show_any_image(daily_path))

    if args.section not in {"overview", "traffic"}:
        sys.exit(0)

    # ============ 3. ИСТОЧНИКИ ТРАФИКА ============
    print("\n=== ИСТОЧНИКИ ТРАФИКА ===")
    def traffic_sources(first_day, last_day):
        response = analytics.reports().query(
            ids="channel==MINE", startDate=first_day, endDate=last_day,
            metrics="views,estimatedMinutesWatched",
            dimensions="insightTrafficSourceType", sort="-views",
        ).execute(num_retries=2)
        return pd.DataFrame(response.get("rows", []), columns=[
            "insightTrafficSourceType", "views", "estimatedMinutesWatched",
        ])


    df = traffic_sources(start, end)
    if not df.empty:
        save_table(df, HERE / "traffic_sources.csv")
        print(df.to_string(index=False))
    else:
        print("Нет данных по источникам за период.")

    chart = None
    if args.compare:
        previous_end = start_date - timedelta(days=1)
        previous_start = previous_end - timedelta(days=period_days - 1)
        print(f"\n=== СРАВНЕНИЕ С {previous_start} .. {previous_end} ===")
        previous_start_iso, previous_end_iso = previous_start.isoformat(), previous_end.isoformat()

        def compare_rows(current, previous, key, metrics):
            paired = current.merge(previous, on=key, how="outer", suffixes=("_current", "_previous"))
            for metric in metrics:
                paired[f"{metric}_change"] = paired[f"{metric}_current"] - paired[f"{metric}_previous"]
            return paired

        def save_comparison(frame, filename):
            csv = frame.assign(
                currentStart=start, currentEnd=end,
                previousStart=previous_start_iso, previousEnd=previous_end_iso,
            )
            path = HERE / filename
            save_table(csv, path)
            print(f"CSV: {path}")

        def report_rows(first_day, last_day, metrics, dimension=None):
            options = {"dimensions": dimension} if dimension else {}
            response = analytics.reports().query(
                ids="channel==MINE", startDate=first_day, endDate=last_day,
                metrics=",".join(metrics), **options,
            ).execute(num_retries=2)
            columns = [column["name"] for column in response.get("columnHeaders", [])]
            expected = ([dimension] if dimension else []) + list(metrics)
            return pd.DataFrame(response.get("rows", []), columns=columns or expected).reindex(columns=expected)

        def display_delta(label, before, after):
            if pd.isna(before) or pd.isna(after):
                old = "нет данных" if pd.isna(before) else f"{before:g}"
                new = "нет данных" if pd.isna(after) else f"{after:g}"
                return f"{label}: было {old}, стало {new}"
            percent = f", {(after - before) / before:+.1%}" if before > 0 else ""
            return f"{label}: было {before:g}, стало {after:g} ({after - before:+g}{percent})"

        format_metrics = ("views", "engagedViews", "estimatedMinutesWatched")
        total_metrics = (*format_metrics, "subscribersGained", "subscribersLost")
        periods = ((start, end), (previous_start_iso, previous_end_iso))
        current_totals, previous_totals = (report_rows(*period, total_metrics) for period in periods)
        for totals in (current_totals, previous_totals):
            totals["netSubscribers"] = totals["subscribersGained"] - totals["subscribersLost"]
            totals["scope"] = "channel"

        print("\n=== ИЗМЕНЕНИЯ ПО КАНАЛУ ===")
        labels = {
            "views": "Просмотры", "engagedViews": "Engaged views",
            "estimatedMinutesWatched": "Минуты просмотра", "subscribersGained": "Подписались",
            "subscribersLost": "Отписались", "netSubscribers": "Чистый прирост подписчиков",
        }
        if current_totals.empty and previous_totals.empty:
            print("API не вернул итоги ни за один период.")
        else:
            totals = compare_rows(current_totals, previous_totals, "scope", labels)
            row = totals.iloc[0]
            for metric, label in labels.items():
                print(display_delta(label, row[f"{metric}_previous"], row[f"{metric}_current"]))
            save_comparison(totals, "channel_comparison.csv")

        print("\n=== ИЗМЕНЕНИЯ ПО ФОРМАТАМ ===")
        format_key = "creatorContentType"
        current_formats, previous_formats = (report_rows(*period, format_metrics, format_key) for period in periods)
        if current_formats.empty and previous_formats.empty:
            print("API не вернул разбивку по форматам ни за один период.")
        else:
            formats = compare_rows(current_formats, previous_formats, format_key, format_metrics)
            for row in formats.to_dict("records"):
                print(content_format_label(row[format_key]))
                for metric in format_metrics:
                    print("  " + display_delta(labels[metric], row[f"{metric}_previous"], row[f"{metric}_current"]))
            save_comparison(formats, "format_comparison.csv")
            changes = formats.dropna(subset=["views_change"])
            if not changes.empty:
                biggest = changes.loc[changes["views_change"].abs().idxmax()]
                if biggest["views_change"]:
                    print(
                        f"Наибольшее изменение среди форматов с данными за оба периода: "
                        f"{content_format_label(biggest[format_key])} ({biggest['views_change']:+g} просмотров)."
                    )

        print("\n=== СРАВНЕНИЕ ИСТОЧНИКОВ ТРАФИКА ===")
        previous = traffic_sources(previous_start_iso, previous_end_iso)
        if df.empty and previous.empty:
            print("API не вернул источники трафика ни за один период.")
        else:
            source = "insightTrafficSourceType"
            comparison = compare_rows(df, previous, source, ("views", "estimatedMinutesWatched"))
            comparison = comparison.sort_values("views_current", ascending=False)
            save_comparison(comparison, "traffic_comparison.csv")
            display = comparison.rename(columns={
                source: "Источник", "views_current": "Сейчас", "views_previous": "Раньше",
                "views_change": "Разница", "estimatedMinutesWatched_change": "Разница, мин",
            })
            print(display[["Источник", "Сейчас", "Раньше", "Разница", "Разница, мин"]].to_string(
                index=False, na_rep="нет данных",
            ))
            comparable = comparison.dropna(subset=["views_current", "views_previous"])
            if not comparable.empty:
                comparable.set_index(source)[["views_current", "views_previous"]].iloc[::-1].plot.barh(
                    figsize=(9, 5), xlabel="Просмотры", ylabel="", title="Источники с данными за оба периода",
                )
                plt.legend(["Текущий период", "Предыдущий период"])
                chart = HERE / "traffic_comparison.png"

    if chart is None and not df.empty:
        label_translated = df["insightTrafficSourceType"].str.replace("_", " ")
        plt.figure(figsize=(9, 5))
        plt.barh(label_translated[::-1], df["views"][::-1])
        plt.xlabel("Просмотры")
        plt.title(f"Источники трафика {start}..{end}")
        chart = HERE / "traffic_sources.png"

    if chart is not None:
        plt.tight_layout()
        save_chart(chart)
        plt.close()
        print(f"График: {chart}")
        if args.show_chart:
            from tools import show_any_image

            print(show_any_image(chart))


def main():
    machine = "--json" in sys.argv[1:]
    argv = [arg for arg in sys.argv[1:] if arg != "--json"]
    metadata = {"schema": 1, "charts": [], "videos": [], "selection": None, "selection_field": "video_id"}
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
        code = reason[0].get("reason", "") if isinstance(reason, list) and reason and isinstance(reason[0], dict) else ""
        sys.exit(f"YouTube API HTTP {exc.resp.status} {code}")

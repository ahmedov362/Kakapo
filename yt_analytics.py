#!/usr/bin/env python3
"""YouTube-отчёт: канал + топ видео + источники трафика за N дней.

Требует:
- client_secret.json в папке out/ проекта (OAuth-клиент, тип Desktop)
- зависимости из pyproject.toml (google-api-python-client, pandas, matplotlib)
- scope youtube.readonly (при первом запуске откроется браузер для подтверждения)
- включённый VPN до googleapis.com

Аргумент: N — число дней (1-90, по умолчанию 28).
"""
import argparse
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

BASE_DIR = Path(__file__).resolve().parent
HERE = BASE_DIR / "out"
HERE.mkdir(parents=True, exist_ok=True)
CLIENT = HERE / "client_secret.json"
TOKEN = HERE / "token.json"
SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]

parser = argparse.ArgumentParser(description="Отчёт YouTube Analytics")
parser.add_argument("days", nargs="?", type=int, default=28, choices=range(1, 91), metavar="DAYS")
parser.add_argument("--section", choices=("overview", "channel", "top", "traffic", "daily"), default="overview")
parser.add_argument("--from-date", type=date.fromisoformat)
parser.add_argument("--to-date", type=date.fromisoformat)
parser.add_argument("--video")
parser.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)
parser.add_argument("--compare", action="store_true", help="Сравнить с предыдущим периодом")
parser.add_argument("--show-chart", action="store_true", help="Показать свежий график в терминале")
args = parser.parse_args()

end_date = date.today() - timedelta(days=1)
start_date = end_date - timedelta(days=args.days - 1)
if args.from_date or args.to_date:
    if not (args.from_date and args.to_date and 0 <= (args.to_date - args.from_date).days < 90
            and args.to_date <= end_date):
        parser.error("Укажи обе даты YYYY-MM-DD, до 90 полных дней по вчера включительно.")
    start_date, end_date = args.from_date, args.to_date
if args.video and args.section != "daily":
    parser.error("Параметр --video используется с --section daily.")
period_days = (end_date - start_date).days + 1
start, end = start_date.isoformat(), end_date.isoformat()
print(f"Период: {start} .. {end}")

creds = None
if TOKEN.exists():
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
if creds and not creds.has_scopes(SCOPES):
    print("Токену не хватает прав (добавлен youtube.readonly) — откроется браузер.")
    creds = None
if creds and not creds.valid and creds.refresh_token:
    try:
        creds.refresh(Request())
        TOKEN.write_text(creds.to_json())
    except RefreshError:
        creds = None
if not creds or not creds.valid:
    if args.no_browser or not CLIENT.is_file():
        parser.exit(2, "Настрой OAuth (out/client_secret.json) и выполни /report вручную, чтобы подтвердить доступ.\n")
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT), SCOPES)
    creds = flow.run_local_server(port=0)
    TOKEN.write_text(creds.to_json())

yt = build("youtube", "v3", credentials=creds)
analytics = build("youtubeAnalytics", "v2", credentials=creds)

if args.section in {"overview", "channel"}:
    # ============ 1. КАНАЛ ============
    ch = yt.channels().list(part="snippet,statistics", mine=True).execute()
    items = ch.get("items", [])
    if items:
        it = items[0]
        sn, st = it["snippet"], it["statistics"]
        print("\n=== КАНАЛ ===")
        print(f"Название: {sn.get('title')}")
        desc = (sn.get("description") or "").strip()
        print(f"Описание: {desc[:400] or '(пусто)'}")
        print(f"Создан: {(sn.get('publishedAt') or '')[:10]}")
        print(f"Канал: https://www.youtube.com/channel/{it.get('id')}")
        subs = st.get("subscriberCount")
        print(f"Подписчики: {subs if subs else 'скрыты'} | Просмотры: {st.get('viewCount', '?')} | Видео: {st.get('videoCount', '?')}")
    else:
        print("\nКанал не найден для этого аккаунта. Проверь Test users в OAuth consent screen.")

if args.section in {"overview", "top"}:
    # ============ 2. ТОП ВИДЕО ЗА ПЕРИОД ============
    print("\n=== ТОП ВИДЕО ===")
    resp = analytics.reports().query(
        ids="channel==MINE", startDate=start, endDate=end,
        metrics="views,estimatedMinutesWatched,averageViewDuration",
        dimensions="video", sort="-views", maxResults=10).execute()
    rows = resp.get("rows", [])
    vh = [c["name"] for c in resp.get("columnHeaders", [])]
    if rows:
        dfv = pd.DataFrame(rows, columns=vh)
        ids = ",".join(dfv["video"].astype(str))
        det = yt.videos().list(part="snippet,statistics", id=ids).execute()
        det_map = {d["id"]: d for d in det.get("items", [])}
        for _, r in dfv.iterrows():
            vid = str(r["video"])
            d = det_map.get(vid, {})
            title = d.get("snippet", {}).get("title", vid)
            total_views = d.get("statistics", {}).get("viewCount", "?")
            print(f"- {title[:70]}")
            print(f"    за период: {int(r['views'])} пр. | {int(r['estimatedMinutesWatched'])} мин | среднее {int(r['averageViewDuration'])}с | всего: {total_views} | https://youtu.be/{vid}")
        dfv.to_csv(HERE / "top_videos.csv", index=False)
        print(f"Топ сохранён: {HERE / 'top_videos.csv'}")
    else:
        print("Просмотров за период нет (или данные ещё не выгрузились, до 72ч).")

def resolve_video(reference: str) -> str | None:
    reference = reference.strip()
    id_pattern = r"[A-Za-z0-9_-]{11}"
    if re.fullmatch(id_pattern, reference):
        return reference

    link = reference if "://" in reference else "https://" + reference
    url = urlsplit(link)
    host = url.hostname
    parts = url.path.strip("/").split("/")
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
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

    response = yt.search().list(
        part="snippet", forMine=True, type="video", q=reference, maxResults=5,
    ).execute()
    videos = {
        item["id"]["videoId"]: item["snippet"]["title"]
        for item in response.get("items", []) if item["id"].get("videoId")
    }
    if len(videos) == 1 and not response.get("nextPageToken"):
        video_id, title = next(iter(videos.items()))
        print(f"Видео: {title} — https://youtu.be/{video_id}")
        return video_id
    if videos:
        print("Найдено несколько видео. Уточни, какой ролик нужен:")
        for video_id, title in videos.items():
            print(f"- {title} — https://youtu.be/{video_id}")
    else:
        print("На подключённом канале ничего не найдено. Уточни название или пришли ссылку.")
    return None


if args.section == "daily":
    video_id = resolve_video(args.video) if args.video else None
    if args.video and video_id is None:
        sys.exit(0)
    filters = {"filters": f"video=={video_id}"} if video_id else {}
    response = analytics.reports().query(
        ids="channel==MINE", startDate=start, endDate=end,
        metrics="views,estimatedMinutesWatched", dimensions="day", sort="day", **filters,
    ).execute()
    print("Дата,просмотры,минуты просмотра")
    rows = response.get("rows", [])
    for day, views, minutes in rows:
        print(f"{day},{views},{minutes}")
    if not rows:
        print("API не вернул данные за период.")

if args.section not in {"overview", "traffic"}:
    sys.exit(0)

# ============ 3. ИСТОЧНИКИ ТРАФИКА ============
print("\n=== ИСТОЧНИКИ ТРАФИКА ===")
def traffic_sources(first_day, last_day):
    response = analytics.reports().query(
        ids="channel==MINE", startDate=first_day, endDate=last_day,
        metrics="views,estimatedMinutesWatched",
        dimensions="insightTrafficSourceType", sort="-views",
    ).execute()
    return pd.DataFrame(response.get("rows", []), columns=[
        "insightTrafficSourceType", "views", "estimatedMinutesWatched",
    ])


df = traffic_sources(start, end)
if not df.empty:
    df.to_csv(HERE / "traffic_sources.csv", index=False)
    print(df.to_string(index=False))
else:
    print("Нет данных по источникам за период.")

chart = None
if args.compare:
    previous_end = start_date - timedelta(days=1)
    previous_start = previous_end - timedelta(days=period_days - 1)
    print(f"\n=== СРАВНЕНИЕ С {previous_start} .. {previous_end} ===")
    previous = traffic_sources(previous_start.isoformat(), previous_end.isoformat())
    if df.empty or previous.empty:
        print("Сравнение недоступно: за один из периодов API не вернул данные.")
    else:
        source = "insightTrafficSourceType"
        comparison = df.merge(previous, on=source, how="outer", suffixes=("_current", "_previous"))
        for metric in ("views", "estimatedMinutesWatched"):
            current_column, previous_column = f"{metric}_current", f"{metric}_previous"
            comparison[[current_column, previous_column]] = (
                comparison[[current_column, previous_column]].fillna(0).astype(int)
            )
            comparison[f"{metric}_change"] = comparison[current_column] - comparison[previous_column]
        comparison = comparison.sort_values("views_current", ascending=False)
        comparison.to_csv(HERE / "traffic_comparison.csv", index=False)
        print(comparison.rename(columns={
            source: "Источник", "views_current": "Сейчас", "views_previous": "Раньше",
            "views_change": "Разница", "estimatedMinutesWatched_change": "Разница, мин",
        })[["Источник", "Сейчас", "Раньше", "Разница", "Разница, мин"]].to_string(index=False))
        current_views, previous_views = (int(comparison[f"views_{period}"].sum())
                                         for period in ("current", "previous"))
        print(f"Всего просмотров по источникам: {current_views} против {previous_views} ({current_views - previous_views:+d})")
        print(f"Сравнение: {HERE / 'traffic_comparison.csv'}")
        comparison.set_index(source)[["views_current", "views_previous"]].iloc[::-1].plot.barh(
            figsize=(9, 5), xlabel="Views", ylabel="", title="Traffic sources by period",
        )
        plt.legend(["Current period", "Previous period"])
        chart = HERE / "traffic_comparison.png"

if chart is None and not df.empty:
    label_translated = df["insightTrafficSourceType"].str.replace("_", " ")
    plt.figure(figsize=(9, 5))
    plt.barh(label_translated[::-1], df["views"][::-1])
    plt.xlabel("Views")
    plt.title(f"Traffic sources {start}..{end}")
    chart = HERE / "traffic_sources.png"

if chart is not None:
    plt.tight_layout()
    plt.savefig(chart)
    plt.close()
    print(f"График: {chart}")
    if args.show_chart:
        from tools import show_any_image

        print(show_any_image(chart))

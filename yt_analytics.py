#!/usr/bin/env python3
"""YouTube-отчёт: канал + топ видео + источники трафика за N дней.

Требует:
  - ~/yt-agent/client_secret.json  (OAuth-клиент, тип Desktop)
  - ~/yt-agent/.venv/bin/python   (google-api-python-client, pandas, matplotlib)
  - scope youtube.readonly добавлен — при первом запуске после обновления
    откроется браузер для подтверждения (приложение в Test mode, 
    предупреждение «unverified app» — это нормально для своего)
  - включённый VPN до googleapis.com

Аргумент: N — число дней (1-90, по умолчанию 28).
"""
import json, os, sys
from datetime import date, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

HERE = os.path.expanduser("~/yt-agent")
CLIENT = os.path.join(HERE, "client_secret.json")
TOKEN = os.path.join(HERE, "token.json")
SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]

DAYS = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 28
DAYS = max(1, min(90, DAYS))
start = (date.today() - timedelta(days=DAYS)).isoformat()
end = date.today().isoformat()
print(f"Период: {start} .. {end}")

creds = None
if os.path.exists(TOKEN):
    creds = Credentials.from_authorized_user_file(TOKEN, SCOPES)
if creds and not creds.has_scopes(SCOPES):
    print("Токену не хватает прав (добавлен youtube.readonly) — откроется браузер.")
    creds = None
if not creds or not creds.valid:
    flow = InstalledAppFlow.from_client_secrets_file(CLIENT, SCOPES)
    creds = flow.run_local_server(port=0)
    with open(TOKEN, "w") as fh:
        fh.write(creds.to_json())

yt = build("youtube", "v3", credentials=creds)
analytics = build("youtubeAnalytics", "v2", credentials=creds)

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
    dfv.to_csv(os.path.join(HERE, "top_videos.csv"), index=False)
    print("Топ сохранён: ~/yt-agent/top_videos.csv")
else:
    print("Просмотров за период нет (или данные ещё не выгрузились, до 72ч).")

# ============ 3. ИСТОЧНИКИ ТРАФИКА ============
print("\n=== ИСТОЧНИКИ ТРАФИКА ===")
resp = analytics.reports().query(
    ids="channel==MINE", startDate=start, endDate=end,
    metrics="views,estimatedMinutesWatched",
    dimensions="insightTrafficSourceType", sort="-views").execute()
rows = resp.get("rows", [])
cols = [c["name"] for c in resp.get("columnHeaders", [])]
if rows:
    df = pd.DataFrame(rows, columns=cols)
    df.to_csv(os.path.join(HERE, "traffic_sources.csv"), index=False)
    print(df.to_string(index=False))
    label_translated = df["insightTrafficSourceType"].str.replace("_", " ")
    plt.figure(figsize=(9, 5))
    plt.barh(label_translated[::-1], df["views"][::-1])
    plt.xlabel("Views"); plt.title(f"Traffic sources {start}..{end}")
    plt.tight_layout(); plt.savefig(os.path.join(HERE, "traffic_sources.png"))
    print("График: ~/yt-agent/traffic_sources.png")
else:
    print("Нет данных по источникам за период.")


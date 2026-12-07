# -*- coding: utf-8 -*-
"""
yt_api.py — tìm video YouTube bằng YouTube Data API v3 (hợp lệ, không bị chặn "nghi bot" như yt-dlp).

Cần YOUTUBE_API_KEY trong .env (Google Cloud → APIs & Services → bật "YouTube Data API v3" → Credentials → API key).
Hạn mức miễn phí 10.000 đơn vị/ngày: search.list = 100 đơn vị/lần, videos.list = 1 đơn vị/lần (50 video).
"""
import calendar
import os
import re
import unicodedata

import requests
from dotenv import load_dotenv

load_dotenv()
API = "https://www.googleapis.com/youtube/v3"


def _key():
    k = os.getenv("YOUTUBE_API_KEY")
    if not k:
        raise SystemExit("Thiếu YOUTUBE_API_KEY trong .env")
    return k


def _hdr():
    """Key gửi qua header (không nằm trong URL → không lộ trong log/thông báo lỗi)."""
    return {"X-goog-api-key": _key()}


def _iso_dur(s):
    """PT1H2M3S → giây."""
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    h, mi, se = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + se


def has_key():
    return bool(os.getenv("YOUTUBE_API_KEY"))


def norm(s):
    t = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


GOOD = ["tien do", "thi cong", "cap nhat", "toan canh", "flycam", "xay dung", "cong truong", "hien trang", "moi nhat"]
BAD = ["mua ngay", "ban can", "ban nha", "ban dat", "ban biet thu", "ban shophouse", "gia ban", "bang gia", "gia chi tu", "gia tu ", "gia re", "gia goc", "gia chi", "cam ket thue", "chiet khau", "can ho mau", "nha mau", "quy can", "lai suat",
       "dau tu sinh loi", "chinh sach", "booking", "can goc", "thue 30", "mo ban", "ra hang"]


def score(title, dur):
    """-1 = loại (quá ngắn/dài hoặc video rao bán); còn lại: càng cao càng giống video tiến độ công trường."""
    t = norm(title)
    if not dur or dur < 120 or dur > 2400:
        return -1
    if any(b in t for b in BAD):
        return -1
    s = sum(2 for g in GOOD if g in t)
    if "flycam" in t or "toan canh" in t:
        s += 2
    return s


def pick_progress_videos(rows, n=2):
    """Lọc video tiến độ thật, giữ thứ tự liên quan của YouTube khi điểm bằng nhau."""
    pool = [r for r in rows if score(r["title"], r["dur"]) >= 0]
    pool.sort(key=lambda r: -score(r["title"], r["dur"]))
    return pool[:n]


def search_recent(query, days=45, max_results=25):
    """Video đăng trong `days` ngày gần nhất khớp query."""
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    return _search(query, (now - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   now.strftime("%Y-%m-%dT%H:%M:%SZ"), max_results)


def search_month(query, month, max_results=25):
    """Video đăng trong tháng 'YYYY-MM' khớp query, kèm thời lượng. Tốn ~101 đơn vị hạn mức."""
    y, m = map(int, month.split("-"))
    last = calendar.monthrange(y, m)[1]
    return _search(query, f"{y:04d}-{m:02d}-01T00:00:00Z", f"{y:04d}-{m:02d}-{last:02d}T23:59:59Z", max_results)


def search_range(query, after, before, pages=2):
    """Video khớp query đăng trong [after, before] ('YYYY-MM-DD'), tối đa 50×pages video.
    Một lần tìm cho cả khoảng thời gian (thay vì mỗi tháng một lần) → tiết kiệm hạn mức: 100 đơn vị/trang."""
    out, token = [], None
    for _ in range(pages):
        rows, token = _search(query, after + "T00:00:00Z", before + "T23:59:59Z", 50, page_token=token, with_token=True)
        out += rows
        if not token:
            break
    return out


def _search(query, after, before, max_results, page_token=None, with_token=False):
    params = {
        "part": "snippet", "type": "video", "q": query, "maxResults": max_results,
        "order": "relevance", "regionCode": "VN", "relevanceLanguage": "vi",
        "publishedAfter": after, "publishedBefore": before,
    }
    if page_token:
        params["pageToken"] = page_token
    r = requests.get(f"{API}/search", params=params, headers=_hdr(), timeout=30)
    r.raise_for_status()
    nxt = r.json().get("nextPageToken")
    items = r.json().get("items", [])
    ids = [it["id"]["videoId"] for it in items if it.get("id", {}).get("videoId")]
    if not ids:
        return ([], nxt) if with_token else []
    d = requests.get(f"{API}/videos", params={
        "part": "contentDetails,snippet,statistics", "id": ",".join(ids)}, headers=_hdr(), timeout=30)
    d.raise_for_status()
    out = []
    for v in d.json().get("items", []):
        sn = v["snippet"]
        out.append({
            "id": v["id"], "title": sn.get("title", ""), "channel": sn.get("channelTitle", ""),
            "date": sn.get("publishedAt", "")[:10].replace("-", ""),
            "dur": _iso_dur(v["contentDetails"].get("duration")),
            "views": int(v.get("statistics", {}).get("viewCount", 0) or 0),
            "thumb": (sn.get("thumbnails", {}).get("high") or sn.get("thumbnails", {}).get("medium") or {}).get("url", ""),
        })
    order = {vid: i for i, vid in enumerate(ids)}               # giữ thứ tự liên quan của search
    out = sorted(out, key=lambda x: order.get(x["id"], 99))
    return (out, nxt) if with_token else out

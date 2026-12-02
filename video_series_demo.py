# -*- coding: utf-8 -*-
"""
video_series_demo.py — DEMO chuỗi thời gian tiến độ từ video YouTube theo từng tháng.

Mỗi tháng: tìm video YouTube đăng trong tháng đó → lọc video tiến độ thật (tiêu đề + thời lượng, bỏ video rao bán)
→ lấy 2 video tốt nhất → Gemini xem video (KHÔNG tìm web, chỉ nhìn video của tháng đó) + kết quả tháng trước
→ điểm tháng (% hoàn thiện ước tính, giai đoạn, nhịp độ, thay đổi, đoạn video đáng xem).

Mặc định (có YOUTUBE_API_KEY): tìm bằng YouTube Data API, Gemini xem thẳng link YouTube — không cần yt-dlp,
không bị YouTube chặn "nghi bot".

  python video_series_demo.py --pid 1297 --name "Vinhomes Green Paradise Cần Giờ" \
      --query "tiến độ Vinhomes Cần Giờ" --from 2026-06 --to 2026-11

Cách cũ (cào bằng yt-dlp + tự cắt khung hình): --source ytdlp --mode frames
Kết quả: video_series/<pid>.json
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

load_dotenv()
BASE = Path(__file__).resolve().parent
OUT_DIR = BASE / "video_series"
MODEL = "gemini-3.8-flash"


def norm(s):
    t = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


GOOD = ["tien do", "thi cong", "cap nhat", "toan canh", "flycam", "xay dung", "cong truong", "hien trang", "moi nhat"]
BAD = ["mua ngay", "ban ", "gia ", "cam ket thue", "chiet khau", "can ho mau", "nha mau", "quy can", "lai suat",
       "dau tu sinh loi", "chinh sach", "booking", "can goc", "thue 30", "mo ban", "ra hang"]


def score(title, dur):
    """-1 = loại (quá ngắn/dài hoặc video rao bán); còn lại: càng cao càng giống video tiến độ."""
    t = norm(title)
    if not dur or dur < 180 or dur > 2400:
        return -1
    if any(b in t for b in BAD):
        return -1
    s = sum(2 for g in GOOD if g in t)
    if "flycam" in t or "toan canh" in t:
        s += 2
    return s


def search_ytdlp(query, limit, cache):
    """(Cách cũ) cào trang tìm kiếm YouTube sắp theo ngày đăng. Dễ bị chặn nếu gọi dồn dập."""
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    import yt_dlp
    url = "https://www.youtube.com/results?search_query=" + quote_plus(query) + "&sp=CAI%253D"
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
                           "playlistend": limit}) as y:
        flat = (y.extract_info(url, download=False) or {}).get("entries") or []
    cands = [e for e in flat if e and score(e.get("title"), e.get("duration")) >= 0]
    print(f"  tìm thấy {len(flat)} video, {len(cands)} ứng viên → lấy ngày đăng", flush=True)

    def detail(e):
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as y:
                d = y.extract_info("https://www.youtube.com/watch?v=" + e["id"], download=False, process=False)
            return {"id": e["id"], "title": d.get("title") or e.get("title"), "date": d.get("upload_date"),
                    "dur": d.get("duration") or e.get("duration"), "channel": d.get("channel")}
        except Exception:
            return None

    with ThreadPoolExecutor(2) as ex:          # ít luồng: nhiều luồng dễ bị YouTube chặn (nghi bot)
        rows = [r for r in ex.map(detail, cands) if r and r["date"]]
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return rows


class Moment(BaseModel):
    video: int                     # số thứ tự video (1, 2...) theo danh sách trong prompt
    second: int                    # giây trong video
    what: str                      # thấy gì ở đoạn đó


class MonthPoint(BaseModel):
    completion_pct: int            # % hoàn thiện ƯỚC TÍNH toàn dự án nhìn thấy được (0-100)
    stage: str                     # giai đoạn chủ đạo: san lấp / hạ tầng / kết cấu thô / hoàn thiện / vận hành
    momentum: Literal["tăng tốc", "đều", "chậm lại", "không rõ"]   # so với tháng trước
    headline: str                  # 1 câu: điều thấy rõ nhất trong tháng
    visible_changes: list[str]     # thay đổi nhìn thấy so với tháng trước
    zones: list[str]               # "Phân khu/hạng mục: tình trạng"
    key_moments: list[Moment]      # 3-6 đoạn video đáng xem nhất
    confidence: Literal["cao", "trung bình", "thấp"]


def _prompt(name, month, videos, prev, what):
    titles = "\n".join(f"{i}. {v['date']} · {v['title']} ({v.get('channel') or ''})" for i, v in enumerate(videos, 1))
    return f"""Bạn là chuyên viên giám sát tiến độ xây dựng. Dự án: "{name}". Tháng {month}.
Đính kèm là {what} từ các video YouTube ĐĂNG TRONG THÁNG {month}, theo thứ tự:
{titles}

Chỉ dựa vào những gì NHÌN THẤY (tiêu đề và lời bình chỉ để biết vị trí, không tin lời quảng cáo).
Kết quả tháng trước: {prev or "chưa có (đây là tháng đầu chuỗi)"}

Ước tính % hoàn thiện toàn dự án nhìn thấy được, nhất quán với tháng trước (chỉ giảm nếu hình cho thấy rõ là
tháng trước đánh giá quá cao). Liệt kê thay đổi so với tháng trước nếu thấy được. key_moments: 3-6 đoạn đáng xem
nhất (số thứ tự video, giây, thấy gì)."""


def _gen(client, parts, low_res=False):
    cfg = dict(response_mime_type="application/json", response_schema=MonthPoint, temperature=0.2)
    if low_res:
        cfg["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_LOW
    r = client.models.generate_content(model=MODEL, contents=types.Content(parts=parts),
                                       config=types.GenerateContentConfig(**cfg))
    out = json.loads(r.text)
    u = r.usage_metadata
    out["_tokens"] = getattr(u, "total_token_count", None)
    return out


def assess_month_url(client, name, month, videos, prev, fps=0.2):
    """Gemini tự xem video YouTube qua link (không tải gì về máy). fps thấp + độ phân giải thấp cho rẻ."""
    parts = [types.Part.from_text(text=_prompt(name, month, videos, prev, "video"))]
    for v in videos:
        parts.append(types.Part(file_data=types.FileData(file_uri="https://www.youtube.com/watch?v=" + v["id"]),
                                video_metadata=types.VideoMetadata(fps=fps)))
    return _gen(client, parts, low_res=True)


def assess_month_frames(client, name, month, videos, frames, prev):
    """(Cách cũ) khung hình tự cắt bằng yt-dlp + ffmpeg."""
    parts = [types.Part.from_text(text=_prompt(name, month, videos, prev, "các khung hình cắt"))]
    for f in frames:
        parts.append(types.Part.from_bytes(data=f.read_bytes(), mime_type="image/jpeg"))
    return _gen(client, parts)


def months_between(a, b):
    y, m = map(int, a.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def save(out_file, args, name, points):
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps({"pid": args.pid, "name": name, "query": args.query, "points": points},
                                   ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--name", default="")
    ap.add_argument("--query", required=True)
    ap.add_argument("--from", dest="frm", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--per-month", type=int, default=2)
    ap.add_argument("--source", choices=["api", "ytdlp"], default="api" if os.getenv("YOUTUBE_API_KEY") else "ytdlp",
                    help="api = YouTube Data API (cần YOUTUBE_API_KEY); ytdlp = cào trang tìm kiếm (dễ bị chặn)")
    ap.add_argument("--mode", choices=["url", "frames"], default="url",
                    help="url = Gemini xem thẳng link YouTube; frames = tự cắt khung hình bằng yt-dlp + ffmpeg")
    ap.add_argument("--limit", type=int, default=400, help="(ytdlp) số video tìm tối đa")
    args = ap.parse_args()
    print(f"Nguồn tìm video: {args.source} · Gemini đọc: {args.mode}", flush=True)

    name = args.name or args.query.replace("tiến độ ", "")
    out_file = OUT_DIR / f"{args.pid}.json"
    done = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {"points": []}
    have = {p["month"]: p for p in done.get("points", []) if p.get("a")}

    rows = search_ytdlp(args.query, args.limit, OUT_DIR / f"{args.pid}_search.json") if args.source == "ytdlp" else None
    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    points, prev = [], None
    for month in months_between(args.frm, args.to):
        if month in have:
            a = have[month]["a"]
            points.append(have[month])
            prev = f"{a['completion_pct']}% · {a['stage']} · {a['headline']}"
            continue
        if args.source == "api":
            import requests
            import yt_api
            try:
                found = yt_api.search_month(args.query, month)
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 403:
                    save(out_file, args, name, points + [p for m2, p in have.items() if m2 > month])
                    print("   ! HẾT HẠN MỨC YouTube Data API hôm nay — dừng, mai chạy lại sẽ làm tiếp", flush=True)
                    sys.exit(3)
                raise
            pool = [r for r in found if score(r["title"], r["dur"]) >= 0]
            pool.sort(key=lambda r: -score(r["title"], r["dur"]))   # sort ổn định: điểm bằng nhau giữ thứ tự liên quan
        else:
            ym = month.replace("-", "")
            pool = sorted([r for r in rows if r["date"].startswith(ym)],
                          key=lambda r: (-score(r["title"], r["dur"]), r["date"]))
        pick = pool[: args.per_month]
        print(f"\n{month}: {len(pool)} video ứng viên, chọn {len(pick)}", flush=True)
        for v in pick:
            print(f"   · {v['date']} {v['title'][:80]} ({v['dur'] // 60} phút)", flush=True)
        if not pick:
            continue
        web = []
        try:
            if args.mode == "url":
                a = assess_month_url(client, name, month, pick, prev)
            else:
                import tracker as T
                frames = []
                for v in pick:
                    frames += T.extract_frames_from_stream("https://www.youtube.com/watch?v=" + v["id"],
                                                           BASE / "images" / "series" / str(args.pid) / month, v["id"], 6)
                if not frames:
                    print("   ! không cắt được khung hình (YouTube có thể đang chặn) — bỏ qua tháng này", flush=True)
                    continue
                a = assess_month_frames(client, name, month, pick, frames, prev)
                web = T.export_frames_for_web([str(f.relative_to(BASE)) for f in frames], f"series/{args.pid}", month)
        except Exception as e:
            print(f"   ! LỖI Gemini: {type(e).__name__}: {str(e)[:300]}", flush=True)
            continue
        prev = f"{a['completion_pct']}% · {a['stage']} · {a['headline']}"
        points.append({"month": month, "videos": pick, "frames": web, "a": a})
        print(f"   → {a['completion_pct']}% · {a['stage']} · {a['momentum']} · {a['headline'][:120]}"
              f" · {a.get('_tokens')} token", flush=True)
        save(out_file, args, name, points)
    save(out_file, args, name, points)
    print(f"\nĐã ghi {out_file}")


if __name__ == "__main__":
    main()

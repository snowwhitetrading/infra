# -*- coding: utf-8 -*-
"""
video_series_demo.py — DEMO chuỗi thời gian tiến độ từ video YouTube theo từng tháng.

Mỗi tháng: tìm video YouTube đăng trong tháng đó (yt-dlp, sắp theo ngày đăng) → lọc video tiến độ thật
(tiêu đề + thời lượng, bỏ video rao bán) → lấy 2 video tốt nhất → cắt 6 khung hình/video → Gemini đọc
khung hình (KHÔNG tìm web, chỉ nhìn ảnh của tháng đó) + tóm tắt tháng trước → điểm tháng.

  python video_series_demo.py --pid 1297 --query "tiến độ Vinhomes Cần Giờ" --from 2026-06 --to 2026-11

Kết quả: video_series/<pid>.json (+ khung hình ở images/series/<pid>/<tháng>/).
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

import tracker as T

load_dotenv()
BASE = Path(__file__).resolve().parent
OUT_DIR = BASE / "video_series"


def norm(s):
    t = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


GOOD = ["tien do", "thi cong", "cap nhat", "toan canh", "flycam", "xay dung", "cong truong", "hien trang", "moi nhat"]
BAD = ["mua ngay", "ban ", "gia ", "cam ket thue", "chiet khau", "can ho mau", "nha mau", "quy can", "lai suat",
       "dau tu sinh loi", "chinh sach", "booking", "can goc", "thue 30", "mo ban", "ra hang"]


def score(title, dur):
    t = norm(title)
    if not dur or dur < 180 or dur > 2400:
        return -1
    if any(b in t for b in BAD):
        return -1
    s = sum(2 for g in GOOD if g in t)
    if "flycam" in t or "toan canh" in t:
        s += 2
    return s


def search(query, limit, cache):
    """Tìm video sắp theo ngày đăng. Bước 1 lấy danh sách phẳng (nhanh), bước 2 chỉ lấy ngày đăng cho video ứng viên."""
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


class MonthPoint(BaseModel):
    completion_pct: int            # % hoàn thiện ƯỚC TÍNH toàn dự án nhìn thấy được qua ảnh (0-100)
    stage: str                     # giai đoạn chủ đạo: san lấp / hạ tầng / kết cấu thô / hoàn thiện / vận hành
    momentum: str                  # tăng tốc | đều | chậm lại | không rõ (so với tháng trước)
    headline: str                  # 1 câu: điều thấy rõ nhất trong tháng
    visible_changes: list[str]     # thay đổi nhìn thấy so với tháng trước
    zones: list[str]               # "Phân khu/hạng mục: tình trạng"
    confidence: str                # cao | trung bình | thấp (độ tin của nhận định theo chất lượng khung hình)


def assess_month(client, name, month, videos, frames, prev):
    titles = "\n".join(f"- {v['date']} · {v['title']} ({v.get('channel') or ''})" for v in videos)
    prompt = f"""Bạn là chuyên viên giám sát tiến độ xây dựng. Dự án: "{name}". Tháng {month}.
Ảnh đính kèm là các khung hình cắt từ video YouTube ĐĂNG TRONG THÁNG {month}:
{titles}

Chỉ dựa vào những gì NHÌN THẤY trong ảnh (tiêu đề video chỉ để biết vị trí, không tin lời quảng cáo).
Kết quả tháng trước: {prev or "chưa có (đây là tháng đầu chuỗi)"}

Ước tính % hoàn thiện toàn dự án nhìn thấy được, nhất quán với tháng trước (chỉ giảm nếu ảnh cho thấy rõ là
tháng trước đánh giá quá cao). Liệt kê thay đổi so với tháng trước nếu thấy được."""
    parts = [types.Part.from_text(text=prompt)]
    for f in frames:
        parts.append(types.Part.from_bytes(data=f.read_bytes(), mime_type="image/jpeg"))
    r = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=types.Content(parts=parts),
        config=types.GenerateContentConfig(response_mime_type="application/json",
                                           response_schema=MonthPoint, temperature=0.2),
    )
    return json.loads(r.text)


def months_between(a, b):
    y, m = map(int, a.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--name", default="")
    ap.add_argument("--query", required=True)
    ap.add_argument("--from", dest="frm", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--per-month", type=int, default=2)
    ap.add_argument("--limit", type=int, default=400, help="số video tìm tối đa (sắp theo ngày đăng)")
    args = ap.parse_args()

    name = args.name or args.query.replace("tiến độ ", "")
    out_file = OUT_DIR / f"{args.pid}.json"
    done = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {"points": []}
    have = {p["month"]: p for p in done.get("points", [])}

    rows = search(args.query, args.limit, OUT_DIR / f"{args.pid}_search.json")
    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    points, prev = [], None
    for month in months_between(args.frm, args.to):
        if month in have:
            points.append(have[month]); prev = have[month]["a"]["headline"]
            continue
        ym = month.replace("-", "")
        pool = sorted([r for r in rows if r["date"].startswith(ym)],
                      key=lambda r: (-score(r["title"], r["dur"]), r["date"]))
        pick = pool[: args.per_month]
        print(f"\n{month}: {len(pool)} video ứng viên, chọn {len(pick)}", flush=True)
        frames = []
        for v in pick:
            print(f"   · {v['date']} {v['title'][:80]}", flush=True)
            frames += T.extract_frames_from_stream("https://www.youtube.com/watch?v=" + v["id"],
                                                   BASE / "images" / "series" / str(args.pid) / month, v["id"], 6)
        if not frames:
            print("   ! không cắt được khung hình (YouTube có thể đang chặn) — bỏ qua tháng này, chạy lại sau", flush=True)
            continue
        a = assess_month(client, name, month, pick, frames, prev)
        prev = f"{a['completion_pct']}% · {a['stage']} · {a['headline']}"
        web = T.export_frames_for_web([str(f.relative_to(BASE)) for f in frames], f"series/{args.pid}", month)
        points.append({"month": month, "videos": pick, "frames": web, "a": a})
        print(f"   → {a['completion_pct']}% · {a['stage']} · {a['momentum']} · {a['headline'][:120]}", flush=True)
        out_file.write_text(json.dumps({"pid": args.pid, "name": name, "query": args.query, "points": points},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
    out_file.write_text(json.dumps({"pid": args.pid, "name": name, "query": args.query, "points": points},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nĐã ghi {out_file}")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""
export_re_satellite.py — Ảnh Sentinel-2 THEO THÁNG cho các dự án bất động sản ĐANG TRIỂN KHAI trên map.cafeland.vn
(mọi loại hình, kể cả khu/cụm công nghiệp) — phục vụ phần ảnh vệ tinh bất động sản ở tab Hình ảnh của trang chung.

Danh sách khung ảnh = build_re_site.sat_sites() (một nguồn duy nhất cho cả trang lẫn bộ xuất ảnh): khoảng 2.300
khung. Mỗi khung giữ --keep tháng gần nhất (mặc định 13: đủ so cùng kỳ năm trước); tháng cũ hơn bị dọn khi chạy
--prune nên dung lượng không phình. Ảnh JPEG ở đúng độ phân giải gốc 10 m/px (khung 0,8 km → 160 px, 1,5 km → 300 px)
để ~29.000 ảnh vẫn vừa sức chứa của trang. Mỗi tháng lấy scene ít mây nhất phủ đủ khung; mây ≥ --max-cloud thì
đánh dấu CLOUDY. Ghi:
  satellite_export/re/<site_key>_<tháng>.jpg     +     satellite_export/re_manifest.csv
INCREMENTAL: (khung, tháng) đã có thì bỏ qua; dừng giữa chừng không mất phần đã làm. Khu đô thị đối ứng (trong
registry hạ tầng) do export_satellite.py lo, không nằm ở đây.

  python export_re_satellite.py                 # bù các tháng còn thiếu trong 13 tháng gần nhất
  python export_re_satellite.py --prune         # + dọn ảnh của dự án đã rời danh sách và tháng quá cũ
  python export_re_satellite.py --limit 20      # chạy thử
"""
import argparse
import csv
import datetime as dt
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import rasterio
from PIL import Image
from pymongo import MongoClient
from pystac_client import Client

import build_re_site as B
import export_satellite as X
from lib_db import mongo_uri

OUT = os.path.join(X.OUT_DIR, "re")
MANIFEST = os.path.join(X.OUT_DIR, "re_manifest.csv")
FIELDS = ["site_key", "name", "lat", "lon", "radius_km", "slot", "month", "capture_date", "aoi_cloud_pct", "status", "file"]
_tl = threading.local()


def shift(month, k):
    y, m = int(month[:4]), int(month[5:7])
    i = y * 12 + (m - 1) + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def stac():
    if not getattr(_tl, "c", None):
        _tl.c = Client.open(X.STAC)
    return _tl.c


def fetch(s, month, a):
    """Ảnh của một khung trong một tháng → dòng manifest (đã ghi ảnh) hoặc None nếu tháng đó không có scene."""
    bbox = X.aoi_bbox(s["lat"], s["lon"], s["radius_km"])
    px = a.px or max(120, min(300, int(round(s["radius_km"] * 200))))     # độ phân giải gốc 10 m/px
    with rasterio.Env(**X.GDAL_ENV):
        item = cloud = None
        for attempt in range(2):
            try:
                item, cloud = X.pick_scene(stac(), bbox, month, a.candidates)
                break
            except Exception:
                _tl.c = None; time.sleep(2 + 3 * attempt)
        if not item:
            return None
        rel = f"re/{s['key']}_{month}.jpg"
        Image.fromarray(X.render_rgb(item, bbox, px)).save(os.path.join(X.OUT_DIR, rel), "JPEG", quality=a.quality, optimize=True)
    return {"site_key": s["key"], "name": s["name"], "lat": s["lat"], "lon": s["lon"], "radius_km": s["radius_km"], "slot": "m",
            "month": month, "capture_date": item.datetime.date().isoformat(), "aoi_cloud_pct": round(cloud, 1),
            "status": "OK" if cloud < a.max_cloud else "CLOUDY", "file": rel}


def work(s, missing, a):
    out = []
    for month in missing:
        r = fetch(s, month, a)
        if r:
            out.append(r)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", default=f"{dt.date.today().replace(day=1) - dt.timedelta(days=1):%Y-%m}", help="tháng mốc của ảnh mới nhất")
    ap.add_argument("--keep", type=int, default=13, help="số tháng gần nhất giữ cho mỗi khung")
    ap.add_argument("--px", type=int, default=0, help="0 = theo độ phân giải gốc của khung")
    ap.add_argument("--quality", type=int, default=78)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--budget-min", type=float, default=0, help="hết ngần này phút thì dừng nhận việc mới")
    ap.add_argument("--prune", action="store_true", help="xoá ảnh + dòng manifest của dự án không còn trong danh sách")
    ap.add_argument("--candidates", type=int, default=2)
    ap.add_argument("--max-cloud", type=float, default=30.0)
    a = ap.parse_args()
    S = B.sat_sites(MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000))
    print(f"{len(S)} khung ảnh (dự án đang triển khai trên Cafeland), tháng mốc {a.now}", flush=True)
    rows = list(csv.DictReader(open(MANIFEST, encoding="utf-8"))) if os.path.exists(MANIFEST) else []
    rows = [r for r in rows if r.get("slot")]               # dòng định dạng cũ (chuỗi 12 tháng PNG) không dùng nữa
    months = [shift(a.now, -k) for k in range(a.keep - 1, -1, -1)]
    os.makedirs(OUT, exist_ok=True)
    lock = threading.Lock()

    def save():
        rows.sort(key=lambda r: (r["site_key"], r["slot"]))
        with open(MANIFEST + ".tmp", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader(); w.writerows(rows)
        os.replace(MANIFEST + ".tmp", MANIFEST)

    if a.prune:
        keep = {s["key"] for s in S}
        n0 = len(rows)
        rows[:] = [r for r in rows if r["site_key"] in keep and r["month"] >= months[0]]
        files = {os.path.basename(r["file"]) for r in rows}
        gone = 0
        for f in os.listdir(OUT):
            p = os.path.join(OUT, f)
            if os.path.isdir(p):
                shutil.rmtree(p); gone += 1                 # thư mục chuỗi ảnh PNG kiểu cũ
            elif f not in files:
                os.remove(p); gone += 1
        save()
        print(f"Đã dọn {n0 - len(rows)} dòng manifest, {gone} tệp/thư mục thừa.", flush=True)

    have = {}
    for r in rows:
        have.setdefault(r["site_key"], set()).add(r["month"])
    jobs = [(s, [m for m in months if m not in have.get(s["key"], ())]) for s in S]
    jobs = [j for j in jobs if j[1]]
    jobs.sort(key=lambda j: -len(j[1]))                     # khung thiếu nhiều tháng nhất làm trước
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"{len(jobs)} khung còn thiếu, tổng {sum(len(j[1]) for j in jobs)} ảnh ({months[0]}→{months[-1]})", flush=True)
    t0, added, done = time.time(), 0, 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        it = iter(jobs)
        pend = set()

        def feed():
            while len(pend) < a.workers * 2 and not (a.budget_min and time.time() - t0 > a.budget_min * 60):
                j = next(it, None)
                if j is None:
                    return
                pend.add(ex.submit(work, j[0], j[1], a))
        feed()
        while pend:
            f = next(as_completed(pend)); pend.discard(f); done += 1
            try:
                res = f.result()
            except Exception as e:
                print(f"  ! {str(e)[:100]}", flush=True); res = []
            with lock:
                rows.extend(res); added += len(res)
                if done % 25 == 0:
                    save()
                    print(f"  {done}/{len(jobs)} khung · +{added} ảnh · {(time.time() - t0) / 60:.0f} phút", flush=True)
            feed()
    save()
    print(f"Thêm/thay {added} ảnh trong {(time.time() - t0) / 60:.0f} phút.")


if __name__ == "__main__":
    main()

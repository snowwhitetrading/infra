# -*- coding: utf-8 -*-
"""
export_re_satellite.py — Ảnh Sentinel-2 cho các dự án bất động sản ĐANG TRIỂN KHAI trên map.cafeland.vn
(mọi loại hình, kể cả khu/cụm công nghiệp) — phục vụ tab Vệ tinh của trang Bất động sản (/bds/).

Danh sách khung ảnh = build_re_site.sat_sites() (một nguồn duy nhất cho cả trang lẫn bộ xuất ảnh): khoảng 2.600
khung. Để vừa sức chứa của trang, mỗi dự án chỉ giữ HAI ảnh JPEG:
  • "base" — ảnh mốc cách đây khoảng một năm (lấy một lần, giữ nguyên);
  • "last" — ảnh mới nhất dùng được; lượt chạy sau có ảnh mới hơn thì thay ảnh cũ (dung lượng không phình).
Mỗi ảnh thử lần lượt vài tháng quanh mốc, nhận tháng đầu tiên có mây che < --max-cloud; không tháng nào đạt thì
giữ tháng ít mây nhất (đánh dấu CLOUDY). Ghi:
  satellite_export/re/<site_key>_<slot>_<tháng>.jpg     +     satellite_export/re_manifest.csv
INCREMENTAL: khung đã đủ ảnh thì bỏ qua; dừng giữa chừng không mất phần đã làm. Khu đô thị đối ứng (trong
registry hạ tầng) do export_satellite.py lo, không nằm ở đây.

  python export_re_satellite.py                 # bù ảnh còn thiếu + làm mới ảnh "last"
  python export_re_satellite.py --prune         # dọn ảnh của dự án đã rời danh sách (đã bàn giao...) và định dạng cũ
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


def fetch(s, slot, tries, a):
    """Thử lần lượt các tháng trong `tries`; trả dòng manifest (đã ghi ảnh) hoặc None."""
    bbox = X.aoi_bbox(s["lat"], s["lon"], s["radius_km"])
    best = None
    with rasterio.Env(**X.GDAL_ENV):
        for month in tries:
            item = cloud = None
            for attempt in range(2):
                try:
                    item, cloud = X.pick_scene(stac(), bbox, month, a.candidates)
                    break
                except Exception:
                    _tl.c = None; time.sleep(2 + 3 * attempt)
            if not item:
                continue
            if best is None or cloud < best[1]:
                best = (item, cloud, month)
            if cloud < a.max_cloud:
                break
        if not best:
            return None
        item, cloud, month = best
        rel = f"re/{s['key']}_{slot}_{month}.jpg"
        Image.fromarray(X.render_rgb(item, bbox, a.px)).save(os.path.join(X.OUT_DIR, rel), "JPEG", quality=a.quality, optimize=True)
    return {"site_key": s["key"], "name": s["name"], "lat": s["lat"], "lon": s["lon"], "radius_km": s["radius_km"], "slot": slot,
            "month": month, "capture_date": item.datetime.date().isoformat(), "aoi_cloud_pct": round(cloud, 1),
            "status": "OK" if cloud < a.max_cloud else "CLOUDY", "file": rel}


def work(s, cur, a, now):
    """Việc cần làm cho một khung → danh sách (dòng mới, dòng cũ bị thay)."""
    out = []
    if "base" not in cur:
        r = fetch(s, "base", [shift(now, -12), shift(now, -11), shift(now, -13), shift(now, -10)], a)
        if r:
            out.append((r, None))
    old = cur.get("last")
    tries = [m for m in (now, shift(now, -1), shift(now, -2)) if not old or m > old["month"] or (old["status"] != "OK" and m >= old["month"])]
    if old and old["status"] == "OK":
        tries = tries[:2]                                   # đã có ảnh tốt → chỉ ngó hai tháng mới nhất
    if tries:
        r = fetch(s, "last", tries, a)
        if r and (not old or r["status"] == "OK" or r["aoi_cloud_pct"] < float(old["aoi_cloud_pct"])):
            out.append((r, old))
        elif r and r["file"] != (old or {}).get("file"):
            os.remove(os.path.join(X.OUT_DIR, r["file"]))   # ảnh mới còn tệ hơn ảnh đang có → bỏ
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", default=f"{dt.date.today():%Y-%m}", help="tháng mốc của ảnh mới nhất")
    ap.add_argument("--px", type=int, default=320)
    ap.add_argument("--quality", type=int, default=82)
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
        rows[:] = [r for r in rows if r["site_key"] in keep]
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

    by = {}
    for r in rows:
        by.setdefault(r["site_key"], {})[r["slot"]] = r
    S.sort(key=lambda s: by.get(s["key"], {}).get("last", {}).get("month", ""))   # khung thiếu ảnh / ảnh cũ nhất làm trước
    todo = S[:a.limit] if a.limit else S
    t0, added, done = time.time(), 0, 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        it = iter(todo)
        pend = set()

        def feed():
            while len(pend) < a.workers * 2 and not (a.budget_min and time.time() - t0 > a.budget_min * 60):
                s = next(it, None)
                if s is None:
                    return
                pend.add(ex.submit(work, s, dict(by.get(s["key"], {})), a, a.now))
        feed()
        while pend:
            f = next(as_completed(pend)); pend.discard(f); done += 1
            try:
                res = f.result()
            except Exception as e:
                print(f"  ! {str(e)[:100]}", flush=True); res = []
            with lock:
                for new, old in res:
                    if old:
                        rows[:] = [r for r in rows if r is not old and not (r["site_key"] == old["site_key"] and r["slot"] == old["slot"])]
                        if old["file"] != new["file"]:
                            try:
                                os.remove(os.path.join(X.OUT_DIR, old["file"]))
                            except OSError:
                                pass
                    rows.append(new); added += 1
                if done % 25 == 0:
                    save()
                    print(f"  {done}/{len(todo)} khung · +{added} ảnh · {(time.time() - t0) / 60:.0f} phút", flush=True)
            feed()
    save()
    print(f"Thêm/thay {added} ảnh trong {(time.time() - t0) / 60:.0f} phút.")


if __name__ == "__main__":
    main()

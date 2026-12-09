# -*- coding: utf-8 -*-
"""
export_line_satellite.py — Ảnh Sentinel-2 theo THÁNG tại các điểm CÁCH ĐỀU dọc tuyến cho dự án dạng tuyến đang
thi công (cao tốc, quốc lộ, vành đai, đường sắt, metro). Danh sách điểm = line_sites.tracked_lines() + sample():
một điểm mỗi --step km (mặc định 5), khung vuông 2,5 km ở độ phân giải gốc 10 m/px, lưu JPEG.

Mỗi điểm giữ --keep tháng gần nhất (mặc định 13); tháng cũ hơn và điểm không còn thuộc tuyến bị dọn khi --prune.
Ghi:  satellite_export/line/<tid>/<km>_<tháng>.jpg   +   satellite_export/line_manifest.csv
INCREMENTAL: (điểm, tháng) đã có thì bỏ qua.

  python export_line_satellite.py                 # bù tháng còn thiếu
  python export_line_satellite.py --prune         # + dọn điểm/tháng thừa
  python export_line_satellite.py --tids 23 55    # chỉ vài tuyến
"""
import argparse
import csv
import datetime as dt
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import rasterio
from PIL import Image
from pymongo import MongoClient
from pystac_client import Client

import export_satellite as X
import line_sites as LS
from lib_db import mongo_uri

OUT = os.path.join(X.OUT_DIR, "line")
MANIFEST = os.path.join(X.OUT_DIR, "line_manifest.csv")
FIELDS = ["tid", "key", "km", "lat", "lon", "radius_km", "month", "capture_date", "aoi_cloud_pct", "status", "file"]
_tl = threading.local()


def shift(month, k):
    i = int(month[:4]) * 12 + int(month[5:7]) - 1 + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def stac():
    if not getattr(_tl, "c", None):
        _tl.c = Client.open(X.STAC)
    return _tl.c


def sites(client, step, tids=None):
    out = []
    for tid, v in sorted(LS.tracked_lines(client).items()):
        if tids and tid not in tids:
            continue
        total = sum(LS._len(x) for x in v["segs"])
        # tuyến ngắn (< 4 bước) mà lấy cách 5 km thì chỉ được 1–2 ảnh → chia dày hơn để có ít nhất ~4 điểm,
        # nhưng không dày hơn 1,5 km (khung ảnh rộng 2,5 km, dày hơn nữa chỉ là ảnh chồng nhau)
        st = step if total >= 4 * step else max(1.5, total / 4.0)
        pts, _ = LS.sample(v["segs"], st)
        for lat, lon, km in pts:
            out.append({"tid": tid, "key": f"{tid}_{int(round(km * 10)):05d}", "km": km, "lat": lat, "lon": lon})
    return out


def fetch(s, month, a):
    bbox = X.aoi_bbox(s["lat"], s["lon"], a.radius_km)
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
        rel = f"line/{s['tid']}/{s['key'].split('_')[1]}_{month}.jpg"
        os.makedirs(os.path.join(X.OUT_DIR, "line", str(s["tid"])), exist_ok=True)
        Image.fromarray(X.render_rgb(item, bbox, a.px)).save(os.path.join(X.OUT_DIR, rel), "JPEG", quality=a.quality, optimize=True)
    return {"tid": s["tid"], "key": s["key"], "km": s["km"], "lat": s["lat"], "lon": s["lon"], "radius_km": a.radius_km, "month": month,
            "capture_date": item.datetime.date().isoformat(), "aoi_cloud_pct": round(cloud, 1),
            "status": "OK" if cloud < a.max_cloud else "CLOUDY", "file": rel}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=float, default=5.0, help="khoảng cách giữa hai điểm chụp dọc tuyến (km)")
    ap.add_argument("--radius-km", type=float, default=1.25)
    ap.add_argument("--px", type=int, default=250)
    ap.add_argument("--quality", type=int, default=80)
    ap.add_argument("--now", default=f"{dt.date.today().replace(day=1) - dt.timedelta(days=1):%Y-%m}")
    ap.add_argument("--keep", type=int, default=13)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--candidates", type=int, default=2)
    ap.add_argument("--max-cloud", type=float, default=30.0)
    ap.add_argument("--budget-min", type=float, default=0)
    ap.add_argument("--tids", type=int, nargs="*")
    ap.add_argument("--prune", action="store_true")
    a = ap.parse_args()
    S = sites(MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000), a.step, set(a.tids) if a.tids else None)
    months = [shift(a.now, -k) for k in range(a.keep - 1, -1, -1)]
    print(f"{len(S)} điểm chụp trên {len({s['tid'] for s in S})} tuyến (cách {a.step} km), {months[0]}→{months[-1]}", flush=True)
    rows = list(csv.DictReader(open(MANIFEST, encoding="utf-8"))) if os.path.exists(MANIFEST) else []

    def save():
        rows.sort(key=lambda r: (int(r["tid"]), r["key"], r["month"]))
        with open(MANIFEST + ".tmp", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader(); w.writerows(rows)
        os.replace(MANIFEST + ".tmp", MANIFEST)

    if a.prune and not a.tids:
        keep = {s["key"] for s in S}; n0 = len(rows)
        rows[:] = [r for r in rows if r["key"] in keep and r["month"] >= months[0]]
        files = {r["file"] for r in rows}; gone = 0
        for root, _, fs in os.walk(OUT):
            for f in fs:
                rel = os.path.relpath(os.path.join(root, f), X.OUT_DIR).replace("\\", "/")
                if rel not in files:
                    os.remove(os.path.join(root, f)); gone += 1
        save(); print(f"Đã dọn {n0 - len(rows)} dòng, {gone} tệp.", flush=True)

    have = {}
    for r in rows:
        have.setdefault(r["key"], set()).add(r["month"])
    jobs = [(s, [m for m in months if m not in have.get(s["key"], ())]) for s in S]
    jobs = [j for j in jobs if j[1]]
    print(f"{len(jobs)} điểm còn thiếu, tổng {sum(len(j[1]) for j in jobs)} ảnh", flush=True)
    t0, added, done = time.time(), 0, 0

    def work(s, miss):
        return [r for r in (fetch(s, m, a) for m in miss) if r]
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        it, pend = iter(jobs), set()

        def feed():
            while len(pend) < a.workers * 2 and not (a.budget_min and time.time() - t0 > a.budget_min * 60):
                j = next(it, None)
                if j is None:
                    return
                pend.add(ex.submit(work, j[0], j[1]))
        feed()
        while pend:
            f = next(as_completed(pend)); pend.discard(f); done += 1
            try:
                res = f.result()
            except Exception as e:
                print(f"  ! {str(e)[:100]}", flush=True); res = []
            rows.extend(res); added += len(res)
            if done % 25 == 0:
                save(); print(f"  {done}/{len(jobs)} điểm · +{added} ảnh · {(time.time() - t0) / 60:.0f} phút", flush=True)
            feed()
    save()
    print(f"Thêm {added} ảnh trong {(time.time() - t0) / 60:.0f} phút.")


if __name__ == "__main__":
    main()

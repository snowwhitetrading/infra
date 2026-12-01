# -*- coding: utf-8 -*-
"""
fix_black_frames.py — Tìm và xuất lại các ảnh vệ tinh bị ĐEN MỘT PHẦN (scene Sentinel-2 không phủ hết khung vì
khu đất nằm ở mép ô lưới / mép dải quét). Dùng pick_scene mới (gộp các mảnh cùng ngày, ưu tiên ngày phủ đủ).

Quét cả hai manifest (satellite_export/manifest.csv của trang hạ tầng, re_manifest.csv của trang Bất động sản);
ảnh có > --min-black phần diện tích đen thì xuất lại ĐÚNG khung cũ (cùng tâm, bán kính, cỡ ảnh). Xuất lại mà vẫn
đen > --drop (tháng đó không ngày nào phủ đủ) thì bỏ ảnh + dòng manifest: thiếu một tháng còn hơn ảnh đen.

  python fix_black_frames.py --dry-run      # chỉ đếm
  python fix_black_frames.py
"""
import argparse
import csv
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import rasterio
from PIL import Image
from pymongo import MongoClient
from pystac_client import Client

import export_satellite as X
from lib_db import mongo_uri

_tl = threading.local()


def stac():
    if not getattr(_tl, "c", None):
        _tl.c = Client.open(X.STAC)
    return _tl.c


def black_frac(path):
    try:
        a = np.asarray(Image.open(path).convert("L").resize((64, 64)))
        return float((a < 6).mean())
    except Exception:
        return -1.0


def gray(img):
    return np.asarray(Image.fromarray(img).convert("L").resize((48, 48)), dtype="float32")


def guess_radius(sk, rows):
    """Site hạ tầng không ghi bán kính trong manifest → dựng lại một ảnh tốt sẵn có ở 1,0 và 1,5 km, lấy bán kính khớp hơn."""
    good = [r for r in rows if r["site_key"] == sk and r["_b"] == 0 and r["status"] == "OK"]
    if not good:
        return 1.5
    r = good[-1]
    ref = np.asarray(Image.open(os.path.join(X.OUT_DIR, r["file"])).convert("L").resize((48, 48)), dtype="float32")
    best = (1.5, -2)
    for rad in (1.0, 1.5, 2.0):
        bbox = X.aoi_bbox(float(r["lat"]), float(r["lon"]), rad)
        try:
            d = r["capture_date"]
            items = list(stac().search(collections=["sentinel-2-l2a"], bbox=bbox, datetime=f"{d}T00:00:00Z/{d}T23:59:59Z", max_items=6).items())
            if not items:
                continue
            items[0].mates = items[1:]
            g = gray(X.render_rgb(items[0], bbox, 96))
            c = float(np.corrcoef(ref.ravel(), g.ravel())[0, 1])
        except Exception:
            continue
        if c > best[1]:
            best = (rad, c)
    return best[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-black", type=float, default=0.05)
    ap.add_argument("--drop", type=float, default=0.25)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    reg = {d["id"]: d for d in MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]["Infra_Projects_Registry"]
           .find({"id": {"$ne": None}}, {"_id": 0, "id": 1, "sat_radius_km": 1})}
    for mf in ("manifest.csv", "re_manifest.csv"):
        path = os.path.join(X.OUT_DIR, mf)
        with open(path, encoding="utf-8") as f:
            rd = csv.DictReader(f); fields = rd.fieldnames; rows = list(rd)
        with ThreadPoolExecutor(16) as ex:
            fr = list(ex.map(lambda r: black_frac(os.path.join(X.OUT_DIR, r["file"])), rows))
        for r, b in zip(rows, fr):
            r["_b"] = b if b > a.min_black else 0
        bad = [r for r in rows if r["_b"]]
        print(f"{mf}: {len(rows)} ảnh, {len(bad)} ảnh có mảng đen, {len({r['site_key'] for r in bad})} khung", flush=True)
        if a.dry_run or not bad:
            continue
        legacy = X.legacy_sites(rows) if mf == "manifest.csv" else {}
        rad_of = {}
        if mf == "manifest.csv":
            for sk in {r["site_key"] for r in bad} - set(legacy):
                with rasterio.Env(**X.GDAL_ENV):
                    rad_of[sk] = float((reg.get(sk) or {}).get("sat_radius_km") or 0) or guess_radius(sk, rows)
            print("  bán kính khung:", dict(sorted(rad_of.items())), flush=True)

        def redo(r):
            sk, month = r["site_key"], r["month"]
            old = os.path.join(X.OUT_DIR, r["file"])
            with Image.open(old) as im:
                w, h = im.size
            if sk in legacy:
                bbox = legacy[sk]["bbox"]
            else:
                bbox = X.aoi_bbox(float(r["lat"]), float(r["lon"]), float(r.get("radius_km") or rad_of.get(sk) or 1.5))
            with rasterio.Env(**X.GDAL_ENV):
                try:
                    item, cloud = X.pick_scene(stac(), bbox, month, 3)
                    if not item:
                        return r, None
                    img = X.render_rgb(item, bbox, (h, w))
                except Exception as e:
                    _tl.c = None
                    return r, f"lỗi {str(e)[:60]}"
            nb = float((np.asarray(Image.fromarray(img).convert("L").resize((64, 64))) < 6).mean())
            if nb > a.drop:
                return r, None
            date = item.datetime.date().isoformat()
            status = "OK" if cloud < 30 else "CLOUDY"
            if mf == "manifest.csv":
                rel = f"{os.path.dirname(r['file'])}/{month}_{date}_cloud{int(round(cloud))}pct_{status}.jpg"
            else:
                rel = r["file"]
            new = os.path.join(X.OUT_DIR, rel)
            if rel.endswith(".jpg"):
                Image.fromarray(img).save(new, "JPEG", quality=78, optimize=True)
            else:
                Image.fromarray(img).save(new)
            if os.path.abspath(new) != os.path.abspath(old):
                os.remove(old)
            return r, {"capture_date": date, "aoi_cloud_pct": round(cloud, 1), "status": status, "file": rel}

        fixed = dropped = err = 0
        with ThreadPoolExecutor(a.workers) as ex:
            for n, (r, res) in enumerate(ex.map(redo, bad), 1):
                if isinstance(res, dict):
                    r.update(res); fixed += 1
                elif res is None:                               # tháng đó không có ngày nào phủ đủ khung → bỏ
                    try:
                        os.remove(os.path.join(X.OUT_DIR, r["file"]))
                    except OSError:
                        pass
                    r["_drop"] = 1; dropped += 1
                else:
                    err += 1; print("  !", r["site_key"], r["month"], res, flush=True)
                if n % 50 == 0:
                    print(f"  {n}/{len(bad)}", flush=True)
        rows = [r for r in rows if not r.get("_drop")]
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
        print(f"  → xuất lại {fixed} ảnh, bỏ {dropped} ảnh (không ngày nào phủ đủ), lỗi {err}", flush=True)


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""
line_sheets.py — Dựng "tờ ảnh" cho từng tuyến để đọc tiến độ bằng mắt (người hoặc Claude): mỗi tuyến hai tờ,
các ô xếp theo km từ đầu tuyến —  <tid>_last.jpg  (ảnh quang gần nhất của từng điểm)  và  <tid>_first.jpg
(ảnh quang sớm nhất trong chuỗi, để so thay đổi). Mỗi ô ghi km và ngày chụp. Kèm  index.json  liệt kê tuyến,
điểm và ngày ảnh. Thư mục ra: line_work/ (không đưa vào kho mã).

  python line_sheets.py
"""
import csv
import json
import os

from PIL import Image, ImageDraw
from pymongo import MongoClient

from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
SAT = os.path.join(HERE, "satellite_export")
OUT = os.path.join(HERE, "line_work")
TILE, COLS = 250, 8


def main():
    os.makedirs(OUT, exist_ok=True)
    rows = list(csv.DictReader(open(os.path.join(SAT, "line_manifest.csv"), encoding="utf-8")))
    names = {d["id"]: d for d in MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]["Infra_Project_Tracker"].find(
        {"_key": "project"}, {"_id": 0, "id": 1, "name": 1, "status": 1, "loc": 1})}
    by = {}
    for r in rows:
        by.setdefault(int(r["tid"]), {}).setdefault(r["key"], []).append(r)
    index = []
    for tid, pts in sorted(by.items()):
        P = sorted(pts.values(), key=lambda v: float(v[0]["km"]))
        info = {"tid": tid, "name": names.get(tid, {}).get("name", ""), "status": names.get(tid, {}).get("status", ""),
                "loc": names.get(tid, {}).get("loc", ""), "points": []}
        for which in ("last", "first"):
            n = len(P); cols = min(COLS, n); rws = -(-n // cols)
            S = Image.new("RGB", (cols * TILE, rws * TILE), (20, 20, 20))
            d = ImageDraw.Draw(S)
            for i, v in enumerate(P):
                ok = sorted((r for r in v if r["status"] == "OK"), key=lambda r: r["month"]) or sorted(v, key=lambda r: float(r["aoi_cloud_pct"]))
                r = ok[-1] if which == "last" else ok[0]
                try:
                    im = Image.open(os.path.join(SAT, r["file"])).convert("RGB").resize((TILE, TILE))
                except OSError:
                    continue
                x, y = (i % cols) * TILE, (i // cols) * TILE
                S.paste(im, (x, y))
                lab = f"#{i + 1} km {r['km']} · {r['capture_date']}" + ("" if r["status"] == "OK" else " (may)")
                d.rectangle([x, y, x + TILE - 1, y + 15], fill=(0, 0, 0)); d.text((x + 3, y + 2), lab, fill=(255, 255, 0))
                d.rectangle([x, y, x + TILE - 1, y + TILE - 1], outline=(255, 255, 255))
                if which == "last":
                    info["points"].append({"i": i + 1, "km": float(r["km"]), "key": r["key"], "last": r["capture_date"], "last_ok": r["status"] == "OK"})
                else:
                    info["points"][i]["first"] = r["capture_date"]
            S.save(os.path.join(OUT, f"{tid}_{which}.jpg"), quality=85)
        index.append(info)
    json.dump(index, open(os.path.join(OUT, "index.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{len(index)} tuyến, {sum(len(x['points']) for x in index)} điểm → {OUT}")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""
fetch_osm_metro.py — Hình tuyến METRO HÀ NỘI từ OpenStreetMap, bù cho lớp quy hoạch giao thông của
map.cafeland.vn (không có Hà Nội). Ghi chung collection dc_commodity.Cafeland_Metro (route_key = OSM_HN<số>)
để step5_build_site vẽ cùng một lớp với mạng metro TP.HCM.

Lấy: way railway=subway (đang khai thác) + railway=construction/construction=subway (OSM dùng thẻ này cho cả
tuyến đã khởi công lẫn tuyến mới có hướng tuyến quy hoạch) + thành viên các quan hệ route=subway. Mỗi way gán
vào một tuyến theo `ref` của quan hệ (T2A → 2A) hoặc số tuyến trong tên ("Đường sắt đô thị số 5 ..."); way không
gán được (nhánh depot, đường thử tàu) bỏ qua. Tuyến đã có hình trong Cafeland_Lines (SKIP) không ghi để khỏi trùng.
Guland cũng có lớp "Metro" cho Hà Nội nhưng chỉ là ảnh nền (raster) — không trích được hình tuyến.

  python fetch_osm_metro.py --dry-run
  python fetch_osm_metro.py
"""
import argparse
import datetime as dt
import re

import httpx
from pymongo import MongoClient, UpdateOne

from fetch_cafeland_metro import _dist_m, _mid, _thin
from lib_db import mongo_uri

OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.private.coffee/api/interpreter"]
UA = {"User-Agent": "infra-tracker-map/1.0"}
BBOX = "20.55,105.25,21.45,106.35"                       # Hà Nội + phần kéo sang Bắc Ninh, Hưng Yên
SRC = "OpenStreetMap (© người đóng góp OSM)"
# số tuyến → (tid dự án đang theo dõi, tên hiển thị)
LINES = {"1": (1196, "Metro Hà Nội số 1 (Nội Bài - Yên Viên - ga Hà Nội - Ngọc Hồi)"),
         "8": (1197, "Metro Hà Nội số 8 (Hòa Lạc - sân bay Gia Bình - Hưng Yên)"),
         "10": (1198, "Metro Hà Nội số 10 (Võ Chí Công - Cổ Loa)"),
         "14": (1199, "Metro Hà Nội số 14 (cầu Thăng Long - Hồng Hà - Ocean Park)")}
SKIP = {"2", "2A", "3", "5"}                             # đã có hình trong Cafeland_Lines
RX_NO = re.compile(r"đô thị\s*(?:s[ốô]\s*)?(\d+[A-Za-z]?)", re.I)


def overpass(q):
    """Các máy chủ Overpass có lúc trả bản dữ liệu cũ/thiếu → hỏi tới khi có 2 câu trả lời, giữ bản nhiều phần tử hơn."""
    best, ok = [], 0
    for ep in OVERPASS:
        try:
            r = httpx.post(ep, data={"data": q}, timeout=120, headers=UA)
            if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
                els = r.json().get("elements", [])
                ok += 1
                if len(els) > len(best):
                    best = els
                if ok >= 2:
                    break
        except Exception:
            continue
    return best


def fetch():
    q = f'''[out:json][timeout:150];
(
  relation["route"="subway"]({BBOX});
  way["railway"="subway"]({BBOX});
  way["railway"="construction"]["construction"="subway"]({BBOX});
);
out geom;'''
    els = overpass(q)
    ways, ref_of = {}, {}
    for e in els:
        if e["type"] == "relation":
            ref = re.sub(r"^T", "", (e.get("tags", {}).get("ref") or "").upper())
            for m in e.get("members", []):
                if m.get("type") == "way" and m.get("role", "") in ("", "forward", "backward") and m.get("geometry"):
                    ref_of.setdefault(m["ref"], ref)
                    ways.setdefault(m["ref"], {"geom": m["geometry"], "tags": {}})
    for e in els:
        if e["type"] == "way" and e.get("geometry"):
            ways[e["id"]] = {"geom": e["geometry"], "tags": e.get("tags", {})}
    docs = {}
    for wid, w in ways.items():
        t = w["tags"]
        if t.get("service") or re.search(r"depot|chạy thử", t.get("name", ""), re.I):
            continue
        m = RX_NO.search(t.get("name", ""))
        no = (ref_of.get(wid) or (m.group(1) if m else "")).upper()
        if not no or no in SKIP or no not in LINES:
            continue
        seg = _thin([[round(p["lat"], 5), round(p["lon"], 5)] for p in w["geom"]])
        if len(seg) < 2:
            continue
        d = docs.setdefault(no, {"route_key": f"OSM_HN{no}", "segments": [], "prov": "Hà Nội", "open": 0, "plan": 0})
        d["segments"].append(seg)
        d["open" if t.get("railway") == "subway" else "plan"] += 1
    out = []
    for no, d in docs.items():
        tid, title = LINES[no]
        km = sum(_dist_m(a, b) for s in d["segments"] for a, b in zip(s, s[1:])) / 1000
        status = "Đang khai thác" if d["open"] and not d["plan"] else "Quy hoạch / đang triển khai (theo OpenStreetMap)"
        out.append({"route_key": d["route_key"], "segments": d["segments"], "prov": d["prov"], "title": title,
                    "status": status, "km": None, "osm_km": round(km, 1),      # km cộng cả hai chiều ray → không đưa lên trang
                    "tid": tid, "src": SRC})
    return sorted(out, key=lambda x: x["route_key"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    docs = fetch()
    for d in docs:
        print(f"  {d['route_key']:<9} tid={d['tid']:<5} {d['osm_km']:>6} km ray trên OSM · {len(d['segments'])} đoạn · {d['title']}")
    print(f"{len(docs)} tuyến metro Hà Nội từ OpenStreetMap.")
    if a.dry_run or not docs:
        return
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    db = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]
    db["Cafeland_Metro"].bulk_write(
        [UpdateOne({"route_key": d["route_key"]}, {"$set": {**d, "fetched_at": now}}, upsert=True) for d in docs])
    geo = []
    for d in docs:
        lat, lng = _mid(d["segments"])
        geo.append(UpdateOne({"tid": d["tid"]}, {"$set": {"tid": d["tid"], "lat": lat, "lng": lng, "prov": d["prov"], "at": now,
                                                          "src": "điểm giữa tuyến (OpenStreetMap)"}}, upsert=True))
    db["Infra_Tracker_Geo"].bulk_write(geo)
    print(f"Đã ghi {len(docs)} tuyến vào Cafeland_Metro; dời {len(geo)} ghim về điểm giữa tuyến.")


if __name__ == "__main__":
    main()

"""
media_onboard.py — DỰ ÁN MỚI TỰ CÓ VỊ TRÍ để vào chu trình ẢNH VỆ TINH hằng tháng (user 09/12: vệ tinh, thước phim 1 tháng/lần).
Trước đây vệ tinh chỉ xuất cho dự án có registry lat/lon (seed tay) → dự án mới như VinMetal không bao giờ có ảnh.

Với mỗi dự án đang theo dõi (có hồ sơ, active) mà registry CHƯA có lat/lon:
  toạ độ = Infra_Tracker_Geo (geocode_tracker.py / Nominatim) → không có thì Claude tra web (WebSearch) vị trí CÔNG TRƯỜNG,
  chỉ nhận khi Claude chắc (conf cao/vừa) và nằm trong Việt Nam; ghi Infra_Tracker_Geo (ghim bản đồ) + registry lat/lon
  (khung vệ tinh; khu đô thị/công nghiệp 2 km, còn lại 1,5 km).
Chạy đầu job satellite.yml (ngày 1 hằng tháng) → export_satellite.py xuất ảnh luôn cho dự án mới → sat_assess_monthly nhận xét.
Thước phim: video_monthly (tracker.py --chaebol --state) tự gồm dự án tập đoàn mới.

  python media_onboard.py [--max 60] [--dry]
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys

from pymongo import MongoClient

from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
SHELL = os.name == "nt"
PY = sys.executable

GEO_PROMPT = """Tìm TOẠ ĐỘ (vĩ độ, kinh độ WGS84) của CÔNG TRƯỜNG / khu đất dự án Việt Nam sau, dùng WebSearch (quyết định quy hoạch,
lô đất, khu công nghiệp, địa chỉ, bản đồ). Với khu lớn lấy điểm giữa khu đất; với tuyến đường lấy điểm giữa tuyến.
DỰ ÁN: {name}
ĐỊA PHƯƠNG: {loc}
GỢI Ý (geocode tự động theo tên, HAY SAI — chỉ để tham khảo): {hint}
Trả về DUY NHẤT JSON {{"lat": số, "lon": số, "conf": "cao"|"vừa"|"thấp", "src": "căn cứ ngắn (nguồn/lô đất/địa chỉ)"}}.
Không tìm được vị trí đủ tin cậy thì conf="thấp"."""


def claude(prompt, tools=None, timeout=900):
    # prompt nhiều dòng đi qua STDIN (shell=True trên Windows làm hỏng tham số nhiều dòng / có ngoặc kép)
    cmd = ["claude", "-p", "Làm đúng theo HƯỚNG DẪN trong stdin.", "--output-format", "text"] + (["--allowedTools", tools] if tools else [])
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", shell=SHELL, timeout=timeout)
        return r.stdout or ""
    except Exception as e:
        print("  ! claude:", e)
        return ""


def _json(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=60, help="tối đa số dự án mỗi lượt")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--tids", help="chỉ các tid này (CSV); không lọc dạng tuyến")
    a = ap.parse_args()
    db = MongoClient(mongo_uri())["dc_commodity"]
    reg, trk, geo = db["Infra_Projects_Registry"], db["Infra_Project_Tracker"], db["Infra_Tracker_Geo"]
    prof = {d["id"]: d for d in trk.find({"_key": "project"}, {"id": 1, "name": 1, "loc": 1, "location": 1, "status": 1})}
    LINEAR = {"Đường bộ", "Đường sắt/Metro", "Kênh/Rạch"}    # dạng tuyến: ảnh dọc tuyến (export_line_satellite), 1 điểm vô nghĩa
    todo = [r for r in reg.find({"active": True, "tid": {"$in": list(prof)}, "lat": None}).sort("tid", -1)
            if (prof[r["tid"]].get("status") or "") != "đã hủy" and (r.get("category") or "") not in LINEAR][:a.max]
    if a.tids:
        want = {int(x) for x in a.tids.split(",")}
        todo = [r for r in reg.find({"tid": {"$in": list(want)}, "lat": None}) if r["tid"] in prof]
    print(f"Dự án chưa có khung vệ tinh: {len(todo)}", flush=True)
    ready = []
    for r in todo:
        t, name = r["tid"], prof[r["tid"]].get("name") or r.get("name")
        g = geo.find_one({"tid": t, "lat": {"$ne": None}})
        hint = f"{g['lat']:.4f},{g['lng']:.4f} ({g.get('display') or ''})" if g else "không có"
        if True:                     # geocode theo tên hay lệch (vd đường ven biển Hồ Tràm → trung tâm TP.HCM): luôn để Claude xác minh
            loc = prof[t].get("loc") or prof[t].get("location") or r.get("location") or ""
            v = _json(claude(GEO_PROMPT.format(name=name, loc=loc, hint=hint[:200]), tools="WebSearch"))
            try:
                lat, lon = float(v.get("lat")), float(v.get("lon"))
            except Exception:
                lat = lon = None
            if lat is None or v.get("conf") not in ("cao", "vừa") or not (8 <= lat <= 23.5 and 102 <= lon <= 110):
                print(f"  ? {t} {name}: chưa tìm được vị trí đủ tin cậy ({v.get('conf')}) — cần ghim tay")
                continue
            how = "claude: " + (v.get("src") or "")[:200]
            if not a.dry:
                geo.update_one({"tid": t}, {"$set": {"tid": t, "name": name, "lat": lat, "lng": lon, "q": "claude-websearch",
                                                     "display": (v.get("src") or "")[:200], "kind": "claude",
                                                     "at": dt.datetime.now(dt.timezone.utc)}}, upsert=True)
        cat = r.get("category") or ""
        rad = 2.0 if cat in ("Khu đô thị", "Công nghiệp") else 1.5
        print(f"  + {t} {name}: {lat:.4f},{lon:.4f} · khung {rad} km · {how[:80]}")
        if not a.dry:
            reg.update_one({"tid": t}, {"$set": {"lat": lat, "lon": lon, "sat_radius_km": rad, "geo_note": how[:240]}})
        ready.append(r)
    print(f"Có khung vệ tinh mới: {len(ready)} dự án — ảnh + nhận xét do job vệ tinh ngày 1 hằng tháng làm")

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

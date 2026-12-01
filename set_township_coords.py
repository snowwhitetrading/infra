# -*- coding: utf-8 -*-
"""
set_township_coords.py — Ghi toạ độ tâm + bán kính khung ảnh vệ tinh cho các khu đô thị đối ứng chưa có ảnh
(registry: lat, lon, sat_radius_km, sat_px; Infra_Tracker_Geo: ghim bản đồ). Toạ độ lấy từ polygon công trường
trên OpenStreetMap đúng tên dự án hoặc mô tả ranh trong báo chí, đã đối chiếu với trang dự án Cafeland (12/2026).
Chỉ ghi dự án có độ tin cậy từ trung bình trở lên; Cam Lâm (dải dài 18 km, chưa biết công trường đầu tiên) và
Tam Hưng – Bình Minh (mới biết tới mức xã) CHƯA ghi — thà chưa có ảnh còn hơn ảnh sai chỗ.

  python set_township_coords.py --dry-run
  python set_township_coords.py
Sau đó:  python export_satellite.py --projects <id...> --from 2025-12
"""
import argparse
import datetime as dt

from pymongo import MongoClient

from lib_db import mongo_uri

# tid: (lat, lon, bán kính km, độ tin cậy, căn cứ)
COORDS = {
    1298: (16.0413, 108.2272, 1.0, "cao", "polygon công trường OSM 'Da Nang Downtown' (phường Hòa Cường, giữa cầu Trần Thị Lý và cầu Tiên Sơn)"),
    1308: (21.2173, 106.0591, 2.0, "cao", "multipolygon OSM 'Dự án Vinhomes King Park' (bán đảo Hòa Long, giáp sông Cầu)"),
    1313: (12.2100, 109.1725, 1.5, "trung bình", "Charmora City = 'Khu đô thị hỗn hợp Nha Trang' (phường Nam Nha Trang, ven sông Quán Trường/sông Tắc); giữa polygon OSM và điểm Cafeland"),
    1310: (21.1546, 107.5291, 1.5, "trung bình", "polygon công trường OSM ghi chú 'Casino' tại xã Vạn Yên, Vân Đồn"),
    1302: (20.9912, 105.8829, 2.0, "trung bình", "tâm phường Vĩnh Hưng (phạm vi nghiên cứu 447 ha trùng địa giới phường); chưa rõ vùng 206 ha tái thiết"),
    1311: (17.5120, 106.5970, 3.5, "cao", "khung phủ hai khu phía bắc (ven biển Nhật Lệ và trung tâm Đồng Hới) theo polygon OSM đúng tên; khu Tây sông Lệ Kỳ cách 10 km, ngoài khung"),
    1315: (17.4358, 106.4687, 2.0, "cao", "khu vực chân núi và ga trung gian theo polygon OSM (10/2026); khu đỉnh núi U Bò cách 7 km, ngoài khung"),
    1309: (16.0220, 108.0450, 3.0, "trung bình", "khung chân núi: ga Suối Mơ, sân golf Bà Nà Hills (OSM); chưa có ranh khu đô thị thấp tầng"),
    1300: (11.9850, 109.1950, 4.0, "trung bình", "Khu 3 (Cam Phúc Bắc, Cam Phúc Nam, Cam Nghĩa) nơi tổ chức khởi công 19/12/2025; Khu 1 và 2 quanh vịnh nằm ngoài khung"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    db = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    ids = []
    for tid, (lat, lon, rad, conf, why) in COORDS.items():
        r = db["Infra_Projects_Registry"].find_one({"tid": tid}, {"_id": 0, "id": 1, "name": 1, "lat": 1, "lon": 1})
        if not r:
            print(f"  ! tid {tid}: không có trong registry"); continue
        print(f"  {tid} {r['id']:<10} {r.get('name', '')[:46]:<46} {lat:.4f},{lon:.4f} r={rad} km ({conf})" + ("  [đã có toạ độ, bỏ qua]" if r.get("lat") else ""))
        if r.get("lat"):
            continue
        ids.append(r["id"])
        if a.dry_run:
            continue
        db["Infra_Projects_Registry"].update_one({"tid": tid}, {"$set": {
            "lat": lat, "lon": lon, "sat_radius_km": rad, "sat_px": 480, "coord_src": why, "coord_conf": conf, "coord_at": now}})
        db["Infra_Tracker_Geo"].update_one({"tid": tid}, {"$set": {
            "tid": tid, "lat": lat, "lng": lon, "at": now, "src": "tâm dự án (" + why + ")"}}, upsert=True)
    print(("(dry) " if a.dry_run else "") + f"{len(ids)} dự án. Xuất ảnh:  python export_satellite.py --projects {' '.join(ids)} --from 2025-12")


if __name__ == "__main__":
    main()

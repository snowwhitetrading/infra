# -*- coding: utf-8 -*-
"""
move_nui_ong_quan_frame.py — Dời khung ảnh vệ tinh của Khu đô thị Núi Ông Quán (tid 4) về ĐÚNG vị trí dự án.
Khung cũ (site cũ nui_ong_quan, tâm 10,046; 104,000) nằm hẳn phía bắc khu đất; toạ độ registry (10,2; 104,0) lệch
~19 km nên thư mục nui_ong chụp nhầm chỗ. Tâm đúng lấy từ 24 mốc ranh VN-2000 trong báo cáo ĐTM và bản vẽ QH-01:
10,0319°B; 104,0084°Đ. Giữ cỡ khung cũ 220x222 px (10 m/px). Chạy một lần (12/2026):
  1. sửa lat/lon mọi dòng manifest của site nui_ong_quan, xuất lại toàn bộ tháng đúng khung mới;
  2. bỏ các dòng + ảnh của site nui_ong (chụp nhầm chỗ);
  3. sửa lat/lon registry tid 4.

  python move_nui_ong_quan_frame.py
"""
import argparse
import os
import shutil

from pymongo import MongoClient
from pystac_client import Client

import export_satellite as X
from lib_db import mongo_uri

LAT, LON = 10.0319, 104.0084


def main():
    rows = X.load_manifest()
    mine = [r for r in rows if r["site_key"] == "nui_ong_quan"]
    months = sorted({r["month"] for r in mine})
    for r in mine:
        r["lat"], r["lon"] = LAT, LON
    n0 = len(rows)
    rows = [r for r in rows if r["site_key"] != "nui_ong"]
    print(f"nui_ong_quan: {len(mine)} dòng, {months[0]}→{months[-1]} · bỏ {n0 - len(rows)} dòng site nui_ong (chụp nhầm chỗ)")
    X.save_manifest(rows)
    wrong = os.path.join(X.OUT_DIR, "nui_ong")
    if os.path.isdir(wrong):
        shutil.rmtree(wrong)
    X.LEGACY_SITES = ("nui_ong_quan",)
    a = argparse.Namespace(date_from=months[0], date_to=months[-1], force=True, candidates=3, max_cloud=30.0, dry_run=False)
    rows, added = X.export_legacy(a, Client.open(X.STAC), rows)
    X.save_manifest(rows)
    reg = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]["Infra_Projects_Registry"]
    reg.update_one({"tid": 4}, {"$set": {"lat": LAT, "lon": LON, "sat_coord_src": "24 mốc ranh VN-2000 trong báo cáo ĐTM và bản vẽ QH-01 (12/2026)"}})
    print(f"Xuất lại {added} ảnh đúng khung mới; đã sửa toạ độ registry tid 4.")


if __name__ == "__main__":
    main()

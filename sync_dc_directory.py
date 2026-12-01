# -*- coding: utf-8 -*-
"""
sync_dc_directory.py — Đối chiếu một lần (1/12/2026) hồ sơ dự án năng lượng với bảng tổng hợp nghiên cứu nội bộ:
  1. trạng thái: 5 dự án đã khởi công / thi công lại mà hồ sơ còn ghi "chuẩn bị đầu tư";
  2. tổng mức đầu tư: chỉ điền SỐ ĐÃ CÔNG BỐ (báo chí, quyết định), dự án nào bên kia chỉ có số ước theo suất đầu tư
     hay chia tỉ lệ thì KHÔNG điền. Không ghi đè số đã có.
Mốc sự kiện ghi trong statusSrc / tmdtSrc để truy lại.

  python sync_dc_directory.py --dry-run
  python sync_dc_directory.py
"""
import argparse

from pymongo import MongoClient

from lib_db import mongo_uri

STATUS = {   # tid: căn cứ chuyển sang "thi công"
    1239: "Quyết định đầu tư cuối cùng 28/3/2024; gói EPCI#1 thượng nguồn đạt hơn 64% cuối 5/2026, rải ống trong năm 2026",
    1208: "Khởi công 20/10/2026; hợp đồng EPC ký 9/2/2026",
    1222: "Khởi công giai đoạn 2 ngày 22/2/2025; gói thiết bị cơ điện ký 26/10/2026",
    1212: "Ký hợp đồng mua bán điện và khởi công chính thức 26/3/2026",
    1218: "Thi công lại từ 2025 theo các gói thầu tách sau khi tổng thầu Power Machines rút",
}
SRC = "số công bố trên báo chí, đối chiếu 12/2026"
TMDT = {     # tid: (tỷ đồng, ghi chú nguồn)
    1239: (315600, "toàn chuỗi khoảng 12 tỷ USD, quy đổi 26.300 đ/USD; " + SRC),
    1208: (52490, "nhà máy 40.123 tỷ + kho cảng LNG khoảng 12.000 tỷ; " + SRC),
    1267: (265972, "toàn tuyến 103 km; " + SRC),
    1206: (59372, "gồm cả cảng LNG chuyên dùng; " + SRC),
    1270: (26500, "số trong đề xuất của Sovico 3/2026, chưa được duyệt"),
    1238: (26736, "giai đoạn 1; " + SRC),
    1212: (18911, SRC),
    1203: (70747, "2,69 tỷ USD, quy đổi 26.300 đ/USD; " + SRC),
    1218: (51130, "tổng mức đầu tư điều chỉnh 17/1/2025"),
    1200: (57860, "2,2 tỷ USD, quy đổi 26.300 đ/USD, gồm cả kho cảng LNG; " + SRC),
    1271: (13000, "số trong đề xuất của Sovico 3/2026, chưa được duyệt"),
    1211: (57385, "gồm cả cảng và kho LNG; " + SRC),
    1209: (41826, "tổng mức đầu tư sơ bộ; " + SRC),
    1224: (22865, SRC),
    1210: (59202, "số đề xuất điều chỉnh (giấy chứng nhận đầu tư 12/2024 ghi 53.668 tỷ), gồm cả kho cảng LNG"),
    1268: (23935, "số trong đề xuất của Sovico 3/2026, chưa được duyệt"),
    1221: (3965, SRC),
    1223: (29500, "số trong đề xuất của EVNGENCO1 (hơn 29.500 tỷ), chưa có chủ trương đầu tư"),
    1207: (51430, SRC),
    1272: (21200, "số trong đề xuất của Sovico 3/2026, chưa được duyệt"),
    1225: (3400, "số báo cáo tiền khả thi 2024"),
    1204: (57524, "giá trị nêu trong hồ sơ mời thầu chọn nhà đầu tư, gồm cả cảng và kho LNG"),
    1217: (93600, "khoảng 4 tỷ USD, gồm cả kho cảng LNG ngoài khơi; " + SRC),
    1214: (39867, "tổng mức đầu tư sơ bộ; " + SRC),
}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); a = ap.parse_args()
    trk = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]["Infra_Project_Tracker"]
    ns = nt = 0
    for tid in sorted(set(STATUS) | set(TMDT)):
        d = trk.find_one({"_key": "project", "id": tid}, {"name": 1, "status": 1, "tmdt": 1})
        if not d:
            print("  ! không thấy", tid); continue
        s = {}
        if tid in STATUS and d.get("status") == "chuẩn bị đầu tư":
            s.update(status="thi công", statusSrc=STATUS[tid]); ns += 1
        if tid in TMDT and not d.get("tmdt"):
            s.update(tmdt=TMDT[tid][0], tmdtSrc=TMDT[tid][1]); nt += 1
        print(f"  {tid} {d['name'][:44]:<44} {s.get('status', ''):<9} {s.get('tmdt', '')}")
        if s and not a.dry_run:
            trk.update_one({"_id": d["_id"]}, {"$set": s})
    print(("(dry) " if a.dry_run else "") + f"Đổi trạng thái {ns} dự án · điền tổng mức đầu tư {nt} dự án.")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""
add_thu_thiem_projects.py — Bổ sung các dự án khu vực Thủ Thiêm (TP.HCM) vào danh mục theo dõi (12/2026).
Ghi 3 nơi: Infra_Projects_Registry (tên + bí danh để gắn tin), Infra_Project_Tracker (hồ sơ tối thiểu, ghim hiển thị)
và Infra_Tracker_Geo (ghim bản đồ). Số liệu lấy từ báo chí 2026, nguồn ghi trong `note`/`tmdtSrc`; chỗ các nguồn
lệch nhau thì ghi cả hai trong note, KHÔNG tự chọn. Hạn hoàn thành không ghi ở đây — để bước trích hạn từ tin làm.
Đã có sẵn (không thêm lại): cầu Thủ Thiêm 4, Quảng trường + Trung tâm hành chính, metro 2A, ĐS Thủ Thiêm – Long Thành,
metro số 7, Rạch Chiếc. Chưa thêm (chưa phải dự án xây dựng / đã dừng): các phiên đấu giá đất, 3.790 căn tái định cư,
Cung Thiếu nhi (dừng 4/2026), Nhà hát giao hưởng (đã nhập vào cụm trung tâm hành chính).

  python add_thu_thiem_projects.py --dry-run
  python add_thu_thiem_projects.py
"""
import argparse
import datetime as dt

from pymongo import MongoClient

from lib_db import mongo_uri

LOC = "Thủ Thiêm, TP. Hồ Chí Minh"
P = [
    dict(id="cau_di_bo_song_sai_gon", name="Cầu đi bộ qua sông Sài Gòn (bến Bạch Đằng - Thủ Thiêm)", group="Cầu/Hầm",
         aliases=["cầu đi bộ qua sông Sài Gòn", "cầu đi bộ sông Sài Gòn", "cầu đi bộ lá dừa nước", "cầu đi bộ Nutifood"],
         status="thi công", owner="Nutifood", tmdt=1000, tmdtSrc="VTC News, Tiền Phong 2026 (gần 1.000 tỷ, Nutifood tài trợ)",
         lat=10.7733, lng=106.7082, geo="giữa cầu, ước từ hai bờ (OpenStreetMap)",
         note="Cầu vòm thép do Nutifood tài trợ toàn bộ rồi tặng thành phố. Hợp long nhịp chính 187 m ngày 21/10/2026. Hạn đã lùi hai lần "
              "(30/4/2026, rồi 2/9/2026); nhà thầu cam kết xong dịp Tết Đinh Mùi 2027. Ngày khởi công các báo ghi lệch: 29/3/2025 hoặc 30/4/2025."),
    dict(id="vifc_hcmc_thu_thiem", name="Trung tâm Tài chính quốc tế TP.HCM tại Thủ Thiêm (cụm tháp 99 tầng)", group="Toà nhà",
         aliases=["Cụm dự án biểu tượng VIFC-HCMC", "VIFC-HCMC", "tháp 99 tầng Thủ Thiêm", "tháp tài chính 99 tầng", "Trung tâm tài chính quốc tế Thủ Thiêm"],
         status="chuẩn bị đầu tư", owner="", tmdt=None, tmdtSrc="",
         lat=10.776, lng=106.716, geo="ước lượng theo lô 1.K1.8.HH cạnh The Metropole, độ tin cậy thấp",
         note="Chưa chọn nhà đầu tư; hai đề xuất: REE – HFIC – VinaCapital khoảng 1,15 tỷ USD và Sovico – HDBank khoảng 1,84 tỷ USD. "
              "24/8/2026 duyệt phương án kiến trúc (cao tối đa 497 m); 21/10/2026 Sở Tài chính trình chủ trương dự án chiến lược. "
              "Gồm cả hạ tầng khu lõi trung tâm tài chính (khoảng 16.000 tỷ) và trụ sở cơ quan điều hành (khoảng 2.000 tỷ). Chưa có ngày khởi công."),
    dict(id="lotte_eco_smart_city", name="Lotte Eco Smart City Thủ Thiêm", group="Toà nhà",
         aliases=["Lotte Eco Smart City", "Eco Smart City Thủ Thiêm", "Thủ Thiêm Eco Smart City"],
         status="thi công", owner="Lotte", tmdt=60000, tmdtSrc="Nhân Dân, Tiền Phong 10/2026 (khoảng 60.000 tỷ; số năm 2022 là khoảng 20.000 tỷ)",
         lat=10.7705, lng=106.7150, geo="ước lượng theo khu chức năng 2A cạnh hồ trung tâm",
         note="Khu phức hợp 7,45–7,54 ha của Lotte Properties HCMC, hợp tác với Phát Đạt từ 26/6/2026. Động thổ lần đầu 2/9/2022 rồi đình trệ vì tiền "
              "sử dụng đất; nộp xong 17.569 tỷ ngày 31/7/2026; lễ khởi công 23/10/2026. Báo 2026 không nêu hạn hoàn thành."),
    dict(id="bon_tuyen_duong_chinh_thu_thiem", name="Bốn tuyến đường chính Khu đô thị mới Thủ Thiêm (BT)", group="Đường bộ",
         aliases=["4 tuyến đường chính Thủ Thiêm", "bốn tuyến đường chính Thủ Thiêm", "4 tuyến đường chính trong Khu đô thị mới Thủ Thiêm",
                  "đại lộ Vòng cung Thủ Thiêm"],
         status="thi công", owner="", tmdt=8256, tmdtSrc="VTC News 16/6/2026 (8.256 tỷ cho khoảng 12 km; Báo Lâm Đồng ghi hơn 12.000 tỷ)",
         lat=10.7821, lng=106.7198, geo="đại lộ Trần Bạch Đằng (OpenStreetMap)",
         note="Gồm Trần Bạch Đằng 3,4 km, Tố Hữu 3 km, Nguyễn Thiện Thành 3 km, Bùi Thiện Ngộ 2,5 km và 10 cầu cạn, hợp đồng BT. Khởi công 4/2013, "
              "dừng nhiều năm, thi công lại năm 2026 sau khi có đủ mặt bằng; SGGP 23/4/2026 ghi dự kiến hoàn thành trong năm 2026. "
              "Nhà đầu tư BT theo các nguồn cũ là Đại Quang Minh, báo 2026 không nêu lại — cần đối chiếu."),
    dict(id="ha_tang_kdc_bac_thu_thiem", name="Hạ tầng kỹ thuật Khu dân cư phía Bắc Thủ Thiêm (BT)", group="Đường bộ",
         aliases=["hạ tầng kỹ thuật khu dân cư phía Bắc Thủ Thiêm", "khu dân cư phía Bắc Thủ Thiêm", "hạ tầng kỹ thuật Khu dân cư phía Bắc"],
         status="thi công", owner="CII", tmdt=2641, tmdtSrc="Người Quan Sát 20/9/2026 (hợp đồng BT khoảng 2.641 tỷ)",
         lat=10.782, lng=106.722, geo="đoạn Lương Định Của đang thi công (OpenStreetMap)",
         note="Hợp đồng BT của CII tại khu chức năng 3 và 4; quỹ đất thanh toán 9 lô, gần 96.132 m². Nhận mặt bằng cuối 3/2026; "
              "Người Quan Sát ghi dự kiến xong thi công quý II/2027, SGGP 4/2026 ghi trong năm 2026."),
    dict(id="ga_thu_thiem", name="Ga Thủ Thiêm (ga cuối đường sắt tốc độ cao Bắc - Nam)", group="Đường sắt/Metro",
         aliases=["ga Thủ Thiêm", "nhà ga Thủ Thiêm", "siêu ga Thủ Thiêm"],
         status="chuẩn bị đầu tư", owner="Nhà nước", tmdt=None, tmdtSrc="",
         lat=10.787, lng=106.740, geo="ước lượng giữa Mai Chí Thọ và Lương Định Của",
         note="Ga đầu mối 17,2 ha, nối đường sắt tốc độ cao, metro Bến Thành – Thủ Thiêm, tuyến Thủ Thiêm – Long Thành; depot Long Trường hơn 60 ha. "
              "Đoạn qua TP.HCM khoảng 17 km, chi phí bồi thường dự kiến hơn 2.100 tỷ. Chưa có tổng vốn riêng cho ga; quy hoạch TOD 246,5 ha quanh ga mới là đề xuất."),
    dict(id="empire_city_thu_thiem", name="Empire City Thủ Thiêm (tháp 88 tầng)", group="Toà nhà",
         aliases=["Empire City Thủ Thiêm", "Empire City", "tháp 88 tầng Thủ Thiêm", "Empire 88 Tower"],
         status="chuẩn bị đầu tư", owner="Empire City LLC", tmdt=None, tmdtSrc="",
         lat=10.7671, lng=106.7131, geo="OpenStreetMap (Empire City – Cove Residences)",
         note="Khu phức hợp ở khu chức năng 2B; tháp 88 tầng chưa thi công, vướng pháp lý và nợ thuế 5.285,6 tỷ tính đến 31/5/2026. "
              "6/8/2026 Keppel ký bán toàn bộ 40% vốn (khoảng 270 triệu USD), dự kiến hoàn tất quý IV/2026. Chưa có tổng vốn cập nhật năm 2026."),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    db = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]
    reg, trk, geo = db["Infra_Projects_Registry"], db["Infra_Project_Tracker"], db["Infra_Tracker_Geo"]
    tid = max([d.get("tid", 0) or 0 for d in reg.find({}, {"tid": 1})] + [0])
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    made = []
    for p in P:
        old = reg.find_one({"id": p["id"]}, {"tid": 1})
        if old:
            print(f"  đã có: {p['name']} (tid {old.get('tid')}) — bỏ qua"); continue
        tid += 1
        print(f"  + tid {tid}: {p['name']}  [{p['status']}]  vốn {p['tmdt'] or '—'}")
        made.append(tid)
        if a.dry_run:
            continue
        reg.insert_one({"id": p["id"], "tid": tid, "name": p["name"], "aliases": [p["name"]] + p["aliases"], "active": True,
                        "group": p["group"], "origin": "manual", "location": "TP. Hồ Chí Minh", "area": "Thủ Thiêm", "added_at": now})
        doc = {"_key": "project", "id": tid, "name": p["name"], "loc": LOC, "status": p["status"], "status_unverified": True,
               "owner": p["owner"], "sched": "", "phases": [], "items": [], "marks": [], "origin_ai": False, "pinned": True,
               "note": p["note"] + " Hồ sơ tối thiểu tạo 1/12/2026."}
        if p["tmdt"]:
            doc.update(tmdt=p["tmdt"], tmdtSrc=p["tmdtSrc"])
        trk.insert_one(doc)
        geo.update_one({"tid": tid}, {"$set": {"tid": tid, "lat": p["lat"], "lng": p["lng"], "prov": "Hồ Chí Minh", "at": now,
                                               "src": p["geo"]}}, upsert=True)
    print(("(dry) " if a.dry_run else "") + f"{len(made)} dự án: tid {made}")
    if made and not a.dry_run:
        print("Tiếp:  python retag_news.py --tids " + " ".join(map(str, made)) + "   rồi   python step3_newsflow.py")


if __name__ == "__main__":
    main()

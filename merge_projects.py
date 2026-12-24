"""
merge_projects.py — Gộp dự án CON (hạng mục đã nằm trong một dự án lớn hơn, hoặc trùng lặp) vào dự án MẸ để
không bị đếm/theo dõi hai lần (vd đài không lưu, BT2 tái định cư → Sân bay Gia Bình).

CHỈ gộp hạng mục NẰM TRONG cụm dự án (đài không lưu trong sân bay, đoạn của cùng một tuyến). Công trình riêng chỉ LIÊN KẾT với
dự án lớn (đường nối sân bay, cầu gần cảng) KHÔNG gộp — user 24/12/2026; tin được phân bằng lib_projects.split_linked.

Mỗi cặp con → mẹ:
  · registry con: active=False, merged_into=<mẹ>   (ẩn khỏi trang, khỏi gắn tin, khỏi chấm)
  · registry mẹ: nhận thêm bí danh của con           (tin mới nhắc tới con sẽ gắn vào mẹ)
  · tin đã gắn con (Infra_Newsflow + dc_news.project_news_raw) → gắn lại sang mẹ
Đảo ngược được: đặt lại active=True cho con (tin đã gắn lại thì giữ ở mẹ).

  python merge_projects.py          # chạy thử, chỉ in
  python merge_projects.py --apply  # ghi DB
"""
import argparse
import sys

from pymongo import MongoClient

from lib_db import mongo_uri

MERGE = {
    8: 7,               # đường Gia Bình – Hà Nội: đoạn Bắc Ninh + đoạn Hà Nội = MỘT dự án, tách khỏi sân bay
    # Sân bay Gia Bình (11) đã gồm GPMB, tái định cư, khu bay, đài không lưu, các hạng mục BT trong cụm
    12: 11, 13: 11, 14: 11, 15: 11,
    250: 40,            # "Sân bay Tân Sơn Nhất" trùng "Tân Sơn Nhất (nhà ga T3)"
    192: 258, 1178: 258,  # Phù Cát ×3
    240: 1263,          # Trung tâm hành chính Thủ Thiêm nằm trong Quảng trường trung tâm & TTHC TP.HCM
    236: 1280,          # Sân vận động Trống Đồng = hạng mục của Khu đô thị thể thao Olympic
    1324: 20,           # Ga Thủ Thiêm = ga cuối đường sắt tốc độ cao Bắc – Nam
    # đợt 2 (user duyệt cả 10 cặp, 2026-12-07)
    1232: 1200, 1233: 1203, 1234: 1204, 1235: 1210, 1236: 1211, 1237: 1217,   # kho LNG → nhà máy điện LNG cùng tên
    31: 1266,           # Thủ Thiêm – Long Thành nằm trong đường sắt đô thị nối hai sân bay
    222: 1282,          # khu vực cảng Nhà Rồng – Khánh Hội → công viên văn hoá Bến Nhà Rồng – Khánh Hội
    1264: 1272,         # đường ven sông Sài Gòn (+ metro Củ Chi) → đường ven sông Sài Gòn (Sovico BT)
    1182: 161,          # Mộc Châu – Sơn La – Điện Biên (đoạn Sơn La) → Sơn La – Điện Biên – Tây Trang
    114: 113,           # Lê Duẩn – Giải Phóng – Ngọc Hồi & QL1A → trục không gian QL1A
    1270: 55, 1271: 92, # đoạn Sovico đề xuất BT → vành đai 3 / vành đai 2 TP.HCM
    1281: 93,           # nút giao với QL50 → cao tốc Bến Lức – Long Thành
    179: 82,            # đường dẫn & cầu vượt biển ra cảng → cảng Trần Đề (cầu Đại Ngãi là dự án riêng)
    16: 11, 17: 11, 18: 11,   # dự án đối ứng BT1–BT3 → sân bay Gia Bình
}


def merge_one(c, child, parent, apply=True):
    """Gộp 1 cặp con → mẹ (registry + gắn lại tin). Dùng chung cho onboard_projects.py."""
    reg = c["dc_commodity"]["Infra_Projects_Registry"]
    cols = [c["dc_commodity"]["Infra_Newsflow"], c["dc_news"]["project_news_raw"]]
    ch, pa = reg.find_one({"tid": child}), reg.find_one({"tid": parent})
    if not ch or not pa:
        return False
    new_alias = [x for x in ch.get("aliases") or [] if x not in (pa.get("aliases") or [])]
    if apply:
        reg.update_one({"_id": ch["_id"]}, {"$set": {"active": False, "merged_into": parent}})
        if new_alias:
            reg.update_one({"_id": pa["_id"]}, {"$addToSet": {"aliases": {"$each": new_alias}}})
        for col in cols:
            col.update_many({"projects": child}, {"$addToSet": {"projects": parent}})
            col.update_many({"projects": child}, {"$pull": {"projects": child}})
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    c = MongoClient(mongo_uri())
    reg = c["dc_commodity"]["Infra_Projects_Registry"]
    cols = [c["dc_commodity"]["Infra_Newsflow"], c["dc_news"]["project_news_raw"]]
    R = {d["tid"]: d for d in reg.find({"tid": {"$in": list(MERGE) + list(MERGE.values())}})}
    for child, parent in MERGE.items():
        ch, pa = R.get(child), R.get(parent)
        if not ch or not pa:
            print(f"! thiếu registry {child} hoặc {parent}")
            continue
        n = [col.count_documents({"projects": child}) for col in cols]
        new_alias = [x for x in ch.get("aliases") or [] if x not in (pa.get("aliases") or [])]
        print(f"{child} {ch.get('name','')[:45]:45} → {parent} {pa.get('name','')[:30]:30} · tin {n} · +{len(new_alias)} bí danh")
        if not a.apply:
            continue
        reg.update_one({"_id": ch["_id"]}, {"$set": {"active": False, "merged_into": parent}})
        if new_alias:
            reg.update_one({"_id": pa["_id"]}, {"$addToSet": {"aliases": {"$each": new_alias}}})
            pa.setdefault("aliases", []).extend(new_alias)
        for col in cols:
            col.update_many({"projects": child}, {"$addToSet": {"projects": parent}})
            col.update_many({"projects": child}, {"$pull": {"projects": child}})
    print("ĐÃ GHI" if a.apply else "(chạy thử — thêm --apply để ghi)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

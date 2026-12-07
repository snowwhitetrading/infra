"""
merge_projects.py — Gộp dự án CON (hạng mục đã nằm trong một dự án lớn hơn, hoặc trùng lặp) vào dự án MẸ để
không bị đếm/theo dõi hai lần (vd BT1 đường kết nối, BT2 tái định cư → Sân bay Gia Bình).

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
    # Sân bay Gia Bình (11) đã gồm GPMB, tái định cư, khu bay, đường kết nối
    7: 11, 8: 11, 12: 11, 13: 11, 14: 11, 15: 11,
    250: 40,            # "Sân bay Tân Sơn Nhất" trùng "Tân Sơn Nhất (nhà ga T3)"
    1259: 40,           # đường Trần Quốc Hoàn – Cộng Hòa = hạng mục "Hạ tầng kết nối" của nhà ga T3
    192: 258, 1178: 258,  # Phù Cát ×3
    240: 1263,          # Trung tâm hành chính Thủ Thiêm nằm trong Quảng trường trung tâm & TTHC TP.HCM
    236: 1280,          # Sân vận động Trống Đồng = hạng mục của Khu đô thị thể thao Olympic
    1324: 20,           # Ga Thủ Thiêm = ga cuối đường sắt tốc độ cao Bắc – Nam
}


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

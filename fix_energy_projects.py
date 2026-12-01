# -*- coding: utf-8 -*-
"""
fix_energy_projects.py — Cho các dự án NĂNG LƯỢNG (registry group = "Năng lượng") hiện đầy đủ trên trang:
  1. bổ sung bí danh theo cách báo chí viết (registry chỉ có tên viết tắt kiểu "NMNĐ LNG Quảng Ninh" nên tin
     "nhà máy điện LNG Quảng Ninh", "nhiệt điện Long Phú 1"... không gắn được);
  2. ghim (pinned) trong Infra_Project_Tracker để hiện ở tab Tiến độ dù ít tin;
  3. xoá cờ gnews_hist để lượt quét Google News kế tiếp quét lại lịch sử theo bí danh mới.
Bí danh chỉ dùng TÊN RIÊNG + địa danh (không dùng cụm chung kiểu "điện khí LNG"), theo ghi nhớ về bí danh nhiễu.
Sau khi chạy:  python retag_news.py   (tự nhận dự án đổi bí danh)  →  python step3_newsflow.py

  python fix_energy_projects.py --dry-run
  python fix_energy_projects.py
"""
import argparse
import re

from pymongo import MongoClient

from lib_db import mongo_uri

ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4"}


def _num_variants(s):
    """'Quảng Trạch II' → {'Quảng Trạch II', 'Quảng Trạch 2'}; 'Long Phú 1' → {'Long Phú 1', 'Long Phú I'}."""
    out = {s}
    m = re.search(r"\s(I{1,3}|IV)$", s)
    if m:
        out.add(s[:m.start()] + " " + ROMAN[m.group(1)])
    m = re.search(r"\s([1-4])$", s)
    if m:
        out.add(s[:m.start()] + " " + {v: k for k, v in ROMAN.items()}[m.group(1)])
    return out


def aliases_for(name):
    """Sinh bí danh báo chí từ tên chuẩn. Trả [] nếu tên không theo mẫu nào (để nguyên bí danh cũ)."""
    n = re.sub(r"\s*\(.*$", "", name).strip()
    base = re.sub(r"\s+giai đoạn\s+\S+$", "", n).strip()
    stage = re.search(r"giai đoạn\s+(\S+)$", n)
    first_stage = (not stage) or stage.group(1) in ("1", "I")
    out = set()
    m = re.match(r"NMNĐ LNG (.+)$", base)
    if m:
        for x in _num_variants(m.group(1)):
            pre = ["nhà máy điện LNG", "nhà máy nhiệt điện LNG", "nhiệt điện LNG", "điện khí LNG", "nhà máy điện khí LNG", "điện LNG", "nhà máy LNG"]
            cand = {f"{p} {x}" for p in pre}
            if stage:                                          # hai giai đoạn: tên có giai đoạn cho cả hai, tên trơn chỉ cho giai đoạn 1
                st = stage.group(1)
                out |= {f"{c} giai đoạn {s}" for c in cand for s in {st, ROMAN.get(st, st), {v: k for k, v in ROMAN.items()}.get(st, st)}}
                if first_stage:
                    out |= cand
            else:
                out |= cand
        return sorted(out)
    m = re.match(r"NMNĐ (.+)$", base)
    if m:
        for x in _num_variants(m.group(1)):
            out |= {f"nhiệt điện {x}", f"nhà máy nhiệt điện {x}", f"nhà máy điện {x}", f"nhà máy điện LNG {x}", f"điện khí LNG {x}"}
        return sorted(out)
    m = re.match(r"NMĐ Hạt nhân (.+)$", base)
    if m:
        for x in _num_variants(m.group(1)):
            out |= {f"điện hạt nhân {x}", f"nhà máy điện hạt nhân {x}"}
        if m.group(1).endswith(" 1"):                         # tin chung "điện hạt nhân Ninh Thuận" gắn vào nhà máy số 1
            out |= {"điện hạt nhân " + m.group(1)[:-2], "nhà máy điện hạt nhân " + m.group(1)[:-2]}
        return sorted(out)
    m = re.match(r"NMTĐ tích năng (.+)$", base)
    if m:
        x = m.group(1)
        return sorted({f"thủy điện tích năng {x}", f"thuỷ điện tích năng {x}", f"tích năng {x}", f"nhà máy thủy điện tích năng {x}"})
    m = re.match(r"NMTĐ (.+) mở rộng$", base)
    if m:
        x = m.group(1)
        return sorted({f"thủy điện {x} mở rộng", f"thuỷ điện {x} mở rộng", f"nhà máy thủy điện {x} mở rộng", f"mở rộng thủy điện {x}",
                       f"mở rộng nhà máy thủy điện {x}", f"mở rộng thuỷ điện {x}"})
    m = re.match(r"Kho LNG NMĐ (.+)$", base)
    if m:
        x = m.group(1)
        return sorted({f"kho LNG {x}", f"kho cảng LNG {x}", f"kho chứa LNG {x}", f"cảng LNG {x}"})
    return []


# dự án không theo mẫu: bí danh soạn tay (tên riêng / địa danh đặc trưng)
MANUAL = {
    1230: ["điện gió ngoài khơi Nam Trung Bộ"],
    1231: ["xuất khẩu điện gió ngoài khơi sang Singapore", "xuất khẩu điện sang Singapore", "xuất khẩu điện gió sang Singapore"],
    1238: ["kho LNG Vũng Áng", "kho cảng LNG Vũng Áng", "kho LNG Bắc Trung Bộ", "kho cảng LNG Bắc Trung Bộ"],
    1239: ["chuỗi khí điện Lô B", "chuỗi khí - điện Lô B", "Lô B - Ô Môn", "Lô B – Ô Môn", "khí Lô B", "nhiệt điện Ô Môn III", "nhiệt điện Ô Môn IV",
           "nhiệt điện Ô Môn 3", "nhiệt điện Ô Môn 4", "Ô Môn II", "Ô Môn III", "Ô Môn IV"],
    1240: ["Cá Voi Xanh", "mỏ khí Cá Voi Xanh", "chuỗi khí điện Cá Voi Xanh"],
    1241: ["LNG Sơn Mỹ", "điện khí Sơn Mỹ", "kho cảng LNG Sơn Mỹ", "nhiệt điện Sơn Mỹ", "điện khí LNG Sơn Mỹ", "nhà máy điện Sơn Mỹ"],   # không dùng "Sơn Mỹ I" trơn: trùng tên khu công nghiệp Sơn Mỹ 1
    1242: ["nâng cấp mở rộng nhà máy lọc dầu Dung Quất", "nâng cấp, mở rộng lọc dầu Dung Quất", "mở rộng nhà máy lọc dầu Dung Quất",
           "nâng cấp mở rộng lọc dầu Dung Quất", "NCMR nhà máy lọc dầu Dung Quất", "NCMR Dung Quất"],
    1243: ["nhà máy sản xuất cáp ngầm cao thế", "cáp ngầm cao thế HVDC"],
    1246: ["500kV LNG Nghi Sơn - Hưng Yên", "500kV Nghi Sơn - Hưng Yên", "500 kV Nghi Sơn - Hưng Yên"],
    1247: ["500kV Bác Ái - Ninh Sơn", "500 kV Bác Ái - Ninh Sơn", "500kV tích năng Bác Ái"],
    1248: ["đấu nối nhà máy điện hạt nhân Ninh Thuận", "lưới điện đấu nối điện hạt nhân Ninh Thuận", "giải tỏa công suất điện hạt nhân Ninh Thuận"],
    1251: ["500kV Điện Biên - Lai Châu", "500 kV Điện Biên - Lai Châu", "500kV Lai Châu - Yên Bái"],
    1252: ["500kV Sơn La - Sơn Tây", "500kV Sơn La 1 - Sơn Tây", "500kV Sơn Tây - Đan Phượng", "500 kV Sơn La - Sơn Tây"],
    1253: ["220kV Móng Cái", "220 kV Móng Cái", "nhập khẩu điện từ Trung Quốc qua Móng Cái", "mua điện Trung Quốc qua Móng Cái"],
    1254: ["500kV Lao Bảo", "500 kV Lao Bảo", "Lao Bảo - Quảng Trị 2", "500kV Monsoon - Thạnh Mỹ"],
    1255: ["500kV Nho Quan - Phủ Lý - Thường Tín", "500kV Nho Quan - Phủ Lý", "500 kV Nho Quan - Phủ Lý"],
    1257: ["500kV Bình Dương 1", "500 kV Bình Dương 1"],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    db = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)["dc_commodity"]
    reg, trk = db["Infra_Projects_Registry"], db["Infra_Project_Tracker"]
    n_al = n_pin = 0
    for d in reg.find({"group": "Năng lượng", "active": True}).sort("tid", 1):
        new = aliases_for(d["name"]) + MANUAL.get(d["tid"], [])
        old = list(d.get("aliases") or [])
        low = {x.lower() for x in old}
        add = [x for x in dict.fromkeys(new) if x.lower() not in low]
        t = trk.find_one({"_key": "project", "id": d["tid"]}, {"status": 1, "pinned": 1})
        pin = bool(t) and t.get("status") != "đã hủy" and not t.get("pinned")
        print(f"  {d['tid']} {d['name'][:44]:<44} +{len(add):>2} bí danh" + (f" (vd: {add[0]})" if add else "") + ("  · ghim" if pin else ""))
        if a.dry_run:
            n_al += bool(add); n_pin += pin; continue
        if add:
            reg.update_one({"_id": d["_id"]}, {"$set": {"aliases": old + add}, "$unset": {"gnews_hist": ""}}); n_al += 1
        if pin:
            trk.update_one({"_key": "project", "id": d["tid"]}, {"$set": {"pinned": True}}); n_pin += 1
    print(("(dry) " if a.dry_run else "") + f"Bổ sung bí danh cho {n_al} dự án · ghim {n_pin} dự án.")


if __name__ == "__main__":
    main()

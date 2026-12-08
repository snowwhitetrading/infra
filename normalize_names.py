# -*- coding: utf-8 -*-
"""
normalize_names.py — CHUẨN HOÁ TÊN + LOẠI HÌNH mọi dự án theo một bộ quy tắc (re_names.NAMING_RULES).

Claude (claude -p, gói Pro/Max) đọc tên hiện tại, bí danh, địa điểm, vài tiêu đề tin của từng dự án → trả tên hiển thị
chuẩn + loại hình đúng. Tên qua re_names.lint_name(); sai thì hỏi lại kèm lỗi, vẫn sai thì giữ tên cũ.
Ghi Infra_Projects_Registry.display_name / .category (step5 ưu tiên hai trường này). Tên gốc + bí danh giữ nguyên để gắn tin.

  python normalize_names.py --dry            # in các tên sẽ đổi
  python normalize_names.py                  # mọi dự án đang theo dõi
  python normalize_names.py --only 181,203   # vài dự án
  python normalize_names.py --missing        # chỉ dự án chưa có display_name (dùng cho chạy định kỳ)
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from pymongo import MongoClient

from lib_db import mongo_uri
import re_names as RN

PROMPT = """Bạn chuẩn hoá TÊN HIỂN THỊ và LOẠI HÌNH cho danh mục dự án hạ tầng / bất động sản Việt Nam trên một trang theo dõi tiến độ.

""" + RN.NAMING_RULES + """

LOẠI HÌNH: chọn đúng MỘT trong """ + json.dumps(RN.CATS, ensure_ascii=False) + """ theo bản chất công trình
(luồng hàng hải → Cảng; khu đô thị/nghỉ dưỡng → Khu đô thị; nhà máy nước, chống ngập, công viên ven sông → Kênh/Rạch;
quảng trường, sân vận động, trung tâm hành chính/hội nghị, toà tháp → Toà nhà; lưới điện, nhà máy điện, lọc dầu → Năng lượng).

VÍ DỤ TÊN ĐẠT: "Sân bay Phú Quốc (mở rộng)", "Cao tốc TP.HCM – Trung Lương – Mỹ Thuận (mở rộng)", "Metro số 2 Hà Nội (Nam Thăng Long – Trần Hưng Đạo)",
"Vinhomes Saigon Park (Hóc Môn, TP.HCM)", "Cầu Tứ Liên (Hà Nội)", "Nhiệt điện LNG Hải Phòng (giai đoạn 1)", "Quốc lộ 60 (nâng cấp, mở rộng, Vĩnh Long)".

Đầu vào (stdin, sau HƯỚNG DẪN): JSON {tid: {ten, loai_hien_tai, dia_diem, bi_danh, tin}}. Giữ nguyên tên nếu đã đạt quy tắc.
Không đổi phạm vi dự án (không thêm/bớt đoạn, giai đoạn). Không bịa địa phương: chỉ thêm khi dia_diem/bi_danh/tin cho biết.
Trả về DUY NHẤT JSON {"<tid>": {"name": "...", "cat": "..."}} cho MỌI tid."""


def _ask(payload, extra=""):
    for _ in range(2):
        r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                           input="HƯỚNG DẪN:\n" + PROMPT + extra + "\n\nDỮ LIỆU:\n" + json.dumps(payload, ensure_ascii=False),
                           capture_output=True, text=True, encoding="utf-8", shell=(os.name == "nt"))
        m = re.search(r"\{.*\}", r.stdout or "", re.S)
        try:
            return json.loads(m.group(0))
        except Exception:
            continue
    return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--missing", action="store_true")
    ap.add_argument("--batch", type=int, default=30)
    ap.add_argument("--par", type=int, default=4)
    a = ap.parse_args()
    import step5_build_site as s5
    client = MongoClient(mongo_uri())
    db = client["dc_commodity"]
    reg = db["Infra_Projects_Registry"]
    projects, _g, tid2cat = s5.build_projects(client)            # tên hiển thị + loại hình HIỆN TẠI như trên trang
    R = {d["tid"]: d for d in reg.find({"active": True}, {"_id": 0, "tid": 1, "aliases": 1, "display_name": 1, "location": 1})}
    only = {int(x) for x in a.only.split(",") if x.strip()}
    todo = [p for p in projects if (not only or p["id"] in only) and (not a.missing or not R.get(p["id"], {}).get("display_name"))]
    print(f"Chuẩn hoá tên: {len(todo)} dự án", flush=True)
    nf = db["Infra_Newsflow"]

    def item(p):
        return {"ten": p["name"], "loai_hien_tai": tid2cat.get(p["id"]) or p.get("g"),
                "dia_diem": p.get("loc") or R.get(p["id"], {}).get("location") or "",
                "bi_danh": [x for x in (R.get(p["id"], {}).get("aliases") or []) if isinstance(x, str)][:6],
                "tin": [n.get("title", "")[:140] for n in nf.find({"projects": p["id"]}, {"title": 1}).sort("date", -1).limit(3)]}

    batches = [{str(p["id"]): item(p) for p in todo[i:i + a.batch]} for i in range(0, len(todo), a.batch)]
    with ThreadPoolExecutor(a.par) as ex:
        res = {}
        for r in ex.map(_ask, batches):
            res.update(r or {})
    # tên chưa đạt lint → hỏi lại một lần kèm lỗi
    bad = {t: v for t, v in res.items() if isinstance(v, dict) and RN.lint_name(v.get("name", ""))}
    if bad:
        print(f"  hỏi lại {len(bad)} tên chưa đạt quy tắc", flush=True)
        cur = {str(p["id"]): p for p in todo}
        fix = _ask({t: {**item(cur[t]), "ten_de_xuat_loi": v.get("name"), "loi": RN.lint_name(v.get("name", ""))} for t, v in bad.items() if t in cur},
                   "\n\nLẦN NÀY: mỗi mục có ten_de_xuat_loi và loi — sửa cho hết lỗi.")
        for t, v in (fix or {}).items():
            if isinstance(v, dict) and v.get("name") and not RN.lint_name(v["name"]):
                res[t] = v
    old = {str(p["id"]): (p["name"], tid2cat.get(p["id"]) or p.get("g")) for p in todo}
    nchg = ncat = nskip = 0
    for t, v in res.items():
        if t not in old or not isinstance(v, dict) or not v.get("name"):
            continue
        name = re.sub(r"\s+", " ", str(v["name"])).strip()
        cat = v.get("cat") if v.get("cat") in RN.CATS else old[t][1]
        if RN.lint_name(name):
            print(f"  ! giữ tên cũ {t}: '{name}' {RN.lint_name(name)}")
            nskip += 1
            continue
        if name != old[t][0]:
            nchg += 1
            print(f"  {t:5} {old[t][0][:60]:60} → {name}")
        if cat != old[t][1]:
            ncat += 1
            print(f"  {t:5} loại: {old[t][1]} → {cat}")
        if not a.dry:
            reg.update_one({"tid": int(t)}, {"$set": {"display_name": name, "category": cat, "name_at": dt.date.today().isoformat()}})
    print(f"Xong: đổi tên {nchg} · đổi loại {ncat} · giữ tên cũ (lint) {nskip}" + (" (chạy thử)" if a.dry else ""))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

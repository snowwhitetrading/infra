"""
onboard_re.py — ĐƯA DỰ ÁN BẤT ĐỘNG SẢN ĐANG XÂY (chỉ có giá/tin rao) VÀO DANH MỤC THEO DÕI TIẾN ĐỘ.

Nguồn: dc_commodity.Infra_RE_Status (re_status.py, Claude phán stage = building) − dự án đã có trong registry/tracker.
Claude (claude -p) với mỗi dự án: tên chuẩn theo re_names.NAMING_RULES, loại hình, BÍ DANH đủ riêng để gắn tin (không địa danh
trơn kiểu "Cổ Loa", "Thủ Thiêm"), tập đoàn, và báo TRÙNG nếu đã là (một phần của) dự án đang theo dõi.
Ghi Infra_Projects_Registry (origin="re_onboard", active) → các bước sau giống dự án radar mới:
  retag_news.py --tids · step1b_gnews.py --tids --auto · step3_newsflow · onboard_projects.py --only (hồ sơ) · normalize_names ·
  status_labels · geocode_tracker · chấm nhịp độ (run_onboard.sh làm hằng ngày).
In danh sách tid mới (re_onboard_new.json).

  python onboard_re.py --dry
  python onboard_re.py
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import unicodedata

from pymongo import MongoClient

import re_names as RN
from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))

PROMPT = """Bạn là chuyên viên bất động sản Việt Nam. Đầu vào (stdin) là JSON:
"moi": {key: {name (tên trên trang rao bán), dev (chủ đầu tư), city, label (tình trạng)}} — dự án BĐS đang xây cần đưa vào theo dõi tiến độ;
"dang_theo_doi": {tid: tên} — danh mục đang theo dõi.

Với MỖI key, trả:
{"dup_of": tid nếu dự án này CHÍNH LÀ hoặc là phân khu/giai đoạn của một dự án trong dang_theo_doi (vd "Cổ Loa" của Vinhomes =
   "Vinhomes Global Gate" nếu đã có), không thì null,
 "part_of": key của một dự án KHÁC trong "moi" nếu dự án này là toà/phân khu nằm TRONG khu đô thị đó (vd "Topaz Residence -
   Celadon City" nằm trong "Celadon City"; toà Imperia Signature trong Vinhomes Global Gate), không thì null — nếu khu đô thị mẹ đã ở
   dang_theo_doi thì dùng dup_of,
 "name": tên hiển thị theo QUY TẮC ĐẶT TÊN bên dưới (tên thương mại chủ đầu tư công bố, địa phương trong ngoặc),
 "category": "Khu đô thị" (khu đô thị / đại đô thị / khu dân cư lớn) hoặc "Toà nhà" (chung cư, tổ hợp căn hộ, cao ốc),
 "aliases": 3–6 cách báo chí gọi dự án, ĐỦ RIÊNG để không khớp nhầm tin khác: luôn gắn tên thương hiệu/chủ đầu tư hoặc tên riêng
   (vd "Vinhomes Cổ Loa", "Vinhomes Global Gate", "Global Gate Cổ Loa"); KHÔNG dùng địa danh trơn ("Cổ Loa", "Thủ Đức"),
   không dùng cụm chung ("khu đô thị mới", "dự án căn hộ"),
 "group": tập đoàn mẹ nếu là Vingroup / Sun Group / Masterise / THACO / Sovico / Novaland / Gamuda Land / CapitaLand / Nam Long / …
   (Vinhomes → Vingroup), không thì tên chủ đầu tư,
 "loc": "quận/huyện cũ hoặc phường/xã, tỉnh/thành sau sáp nhập" nếu biết}

""" + RN.NAMING_RULES + """

Trả về DUY NHẤT một object JSON {"<key>": {...}, ...} cho MỌI key, không thêm chữ nào."""


def _n(x):
    x = unicodedata.normalize("NFD", (x or "").lower())
    x = "".join(c for c in x if not unicodedata.combining(c)).replace("đ", "d")
    return re.sub(r"[^a-z0-9]+", " ", x).strip()


def _slug(x):
    return re.sub(r"\s+", "_", _n(x))[:40]


def ask(payload):
    for _ in range(2):
        r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                           input="HƯỚNG DẪN:\n" + PROMPT + "\n\nDỮ LIỆU:\n" + json.dumps(payload, ensure_ascii=False),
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
    ap.add_argument("--batch", type=int, default=120, help="cả lô trong một lần hỏi để Claude thấy toà nằm trong khu đô thị nào")
    ap.add_argument("--max", type=int, default=120)
    a = ap.parse_args()
    db = MongoClient(mongo_uri())["dc_commodity"]
    reg, trk = db["Infra_Projects_Registry"], db["Infra_Project_Tracker"]
    known = set()
    for r in reg.find({}, {"name": 1, "aliases": 1, "display_name": 1, "re_name": 1}):
        for t in [r.get("name"), r.get("display_name"), r.get("re_name")] + list(r.get("aliases") or []):
            if t:
                known.add(_n(t))
    cand = [d for d in db["Infra_RE_Status"].find({"stage": "building", "onboarded": {"$ne": True}}, {"_id": 0})
            if _n(d["n"]) not in known][:a.max]
    print(f"BĐS đang xây chưa theo dõi: {len(cand)}", flush=True)
    if not cand:
        json.dump([], open(os.path.join(HERE, "re_onboard_new.json"), "w")); return
    import build_re_site as B
    R = MongoClient(mongo_uri())["dc_realestate"]
    P, L = B.price_series(R), B.listing_series(R)
    act = {d["tid"] for d in reg.find({"active": True}, {"tid": 1}) if d.get("tid")}
    tracked = {str(d["id"]): d.get("name") for d in trk.find({"_key": "project"}, {"id": 1, "name": 1}) if d["id"] in act}
    nxt = max(d["tid"] for d in reg.find({"tid": {"$type": "int"}}, {"tid": 1})) + 1
    added, dups, parts, key2tid = [], [], [], {}
    for i in range(0, len(cand), a.batch):
        part = cand[i:i + a.batch]
        moi = {str(k): {"name": d["n"], "dev": (P.get(d["n"]) or {}).get("dev") or (L.get(d["n"]) or {}).get("brand") or "",
                        "city": (P.get(d["n"]) or {}).get("city") or (L.get(d["n"]) or {}).get("prov") or "", "label": d.get("label")}
               for k, d in enumerate(part)}
        res = ask({"moi": moi, "dang_theo_doi": tracked})
        for k, d in enumerate(part):
            v = res.get(str(k)) or {}
            if not v.get("name"):
                print(f"  ? {d['n']}: Claude không trả lời — lần sau chạy lại"); continue
            if v.get("dup_of") and str(v["dup_of"]) in tracked:
                t = int(v["dup_of"]); dups.append((d["n"], t, tracked[str(t)]))
                if not a.dry:          # trùng: thêm tên trang rao bán làm bí danh của dự án đã theo dõi
                    reg.update_one({"tid": t}, {"$addToSet": {"aliases": {"$each": [x for x in [d["n"]] + (v.get("aliases") or [])
                                                                                     if len(_n(x).split()) >= 2]}}})
                    db["Infra_RE_Status"].update_one({"n": d["n"]}, {"$set": {"onboarded": True, "tid": t}})
                continue
            if v.get("part_of") not in (None, "", str(k)) and str(v["part_of"]) in moi:
                parts.append((d, v, str(v["part_of"]))); continue
            als = [x for x in dict.fromkeys([v["name"]] + list(v.get("aliases") or [])) if len(_n(x).split()) >= 2]
            doc = {"id": "re_" + _slug(d["n"]), "tid": nxt, "active": True, "added_at": dt.date.today().isoformat(),
                   "name": v["name"], "aliases": als[:8], "category": v.get("category") or "Khu đô thị",
                   "group": v.get("category") or "Khu đô thị", "location": v.get("loc") or moi[str(k)]["city"],
                   "origin": "re_onboard", "re_name": d["n"], "re_group": v.get("group") or ""}
            print(f"  + {nxt} {v['name']} · {v.get('group')} · bí danh {als[:4]}")
            if not a.dry:
                reg.insert_one(doc)
                db["Infra_RE_Status"].update_one({"n": d["n"]}, {"$set": {"onboarded": True, "tid": nxt}})
            key2tid[(i, str(k))] = nxt
            added.append(nxt); nxt += 1
        for d, v, pk in parts:                 # toà/phân khu trong khu đô thị cùng lô → bí danh của khu đô thị mẹ
            t = key2tid.get((i, pk))
            if not t:
                continue
            extra = [x for x in [v.get("name")] + list(v.get("aliases") or []) if x and len(_n(x).split()) >= 2]
            print(f"  ⊂ {d['n']} → thuộc {t} ({moi[pk]['name']})")
            if not a.dry:
                reg.update_one({"tid": t}, {"$addToSet": {"aliases": {"$each": extra[:4]}}})
                db["Infra_RE_Status"].update_one({"n": d["n"]}, {"$set": {"onboarded": True, "tid": t, "part_of": t}})
        parts = []
    for n, t, nm in dups:
        print(f"  = trùng: {n} → {t} {nm}")
    json.dump(added, open(os.path.join(HERE, "re_onboard_new.json"), "w"))
    print(f"Thêm {len(added)} dự án vào registry · {len(dups)} trùng dự án đã theo dõi (thêm bí danh)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

"""
re_status.py — TÌNH TRẠNG các dự án bất động sản chỉ có giá/tin rao (RE.projects, không nằm trong danh mục chấm tiến độ):
đã hoàn thành (bàn giao từ lâu) hay đang xây dựng / chưa khởi công. Claude phán từ tên + chủ đầu tư + địa phương +
trạng thái Cafeland (nếu khớp) + dấu hiệu tin rao (nhiều tin cho thuê = đã có người ở). Không regex.

Ghi dc_commodity.Infra_RE_Status: {n, stage: done|building|notyet, label, year, why, at}. build_re_site gắn vào RE.projects[*].st.
  python re_status.py            # dự án chưa có tình trạng hoặc cũ hơn 30 ngày
  python re_status.py --all
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor

from pymongo import MongoClient

import re_names as NM
from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "status_batches")

PROMPT = """Bạn là chuyên viên bất động sản Việt Nam. Đầu vào (stdin) là JSON {key: dự án}, mỗi dự án: name, dev (chủ đầu tư),
city, cafeland (trạng thái trên Cafeland nếu có: "Đã bàn giao" / "Đang mở bán" / "Sắp mở bán" / "Kế hoạch" / "Đang triển khai"),
n_sale / n_rent (số tin rao bán / cho thuê đang có).

VIỆC: cho biết dự án ĐÃ HOÀN THÀNH (đã bàn giao, có cư dân) hay CÒN ĐANG XÂY, theo hiểu biết của bạn về dự án + các dấu hiệu trên.
- stage: "done" (toàn bộ hoặc gần như toàn bộ đã bàn giao), "building" (đang xây — kể cả khu đô thị lớn đã bàn giao một phần
  nhưng còn phân khu/giai đoạn đang xây), "notyet" (chưa khởi công / mới công bố).
- label: nhãn ngắn ≤ 32 ký tự, vd "Đã bàn giao 2019", "Đang xây phân khu mới", "Đang xây, bàn giao 2027", "Chưa khởi công".
- year: năm bàn giao (done) hoặc năm dự kiến bàn giao (building) nếu biết, không biết để "".
- why: ≤ 15 từ, căn cứ chính.
- Cafeland "Đã bàn giao" có thể chỉ là giai đoạn đầu; khu đô thị lớn (Vinhomes, Ecopark, Celadon, Aqua City…) thường còn xây.
  Nhiều tin cho thuê so với tin bán là dấu hiệu đã có người ở. Không chắc → chọn theo dấu hiệu mạnh nhất, ghi rõ trong why.

Trả về DUY NHẤT một object JSON {"<key>": {"stage": "...", "label": "...", "year": "", "why": "..."}, ...} cho MỌI key."""


def _n(x):
    x = unicodedata.normalize("NFD", (x or "").lower())
    x = "".join(c for c in x if not unicodedata.combining(c)).replace("đ", "d")
    return re.sub(r"[^a-z0-9]+", " ", x).strip()


def ask(part, k):
    r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                       input="HƯỚNG DẪN:\n" + PROMPT + "\n\nDỮ LIỆU:\n" + json.dumps(part, ensure_ascii=False),
                       capture_output=True, text=True, encoding="utf-8", shell=(os.name == "nt"))
    open(os.path.join(OUT, f"re_raw_{k}.txt"), "w", encoding="utf-8").write(r.stdout or "")
    m = re.search(r"\{.*\}", r.stdout or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    import build_re_site as B
    c = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)
    R = c["dc_realestate"]
    P, L = B.price_series(R), B.listing_series(R)
    names = sorted(set(P) | set(L))
    col = c["dc_commodity"]["Infra_RE_Status"]
    cut = (dt.date.today() - dt.timedelta(days=a.days)).isoformat()
    old = {d["n"]: d.get("at", "") for d in col.find({}, {"n": 1, "at": 1})}
    caf = {}
    for d in c["dc_commodity"]["Infra_RealEstate"].find({}, {"_id": 0, "title": 1, "status_name": 1}):
        for t in {_n(d.get("title")), _n(NM.caf_title(d.get("title") or ""))}:
            caf.setdefault(t, d.get("status_name") or "")
    todo = [nm for nm in names if a.all or old.get(nm, "") < cut]
    if not todo:
        print("Không có dự án BĐS cần xét tình trạng — xong."); return
    items = {}
    for i, nm in enumerate(todo):
        p, l = P.get(nm, {}), L.get(nm, {})
        lst = l.get("list") or []
        items[str(i)] = {"name": nm, "dev": p.get("dev") or l.get("brand") or "", "city": p.get("city") or l.get("prov") or "",
                         "cafeland": caf.get(_n(nm), ""),
                         "n_sale": len(p.get("sale") or []), "n_rent": len(p.get("rent") or []), "n_list_months": len(lst)}
    keys = list(items)
    parts = [{k: items[k] for k in keys[i:i + a.batch]} for i in range(0, len(keys), a.batch)]
    print(f"Tình trạng BĐS: {len(todo)} dự án, {len(parts)} lô", flush=True)
    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(lambda x: ask(x[1], x[0]), enumerate(parts)))
    today = dt.date.today().isoformat()
    k = 0
    for part, got in zip(parts, res):
        for key, v in (got or {}).items():
            if key in part and isinstance(v, dict) and v.get("stage") in ("done", "building", "notyet"):
                col.update_one({"n": part[key]["name"]},
                               {"$set": {"n": part[key]["name"], "stage": v["stage"], "label": str(v.get("label") or "")[:40],
                                         "year": str(v.get("year") or "")[:4], "why": str(v.get("why") or "")[:120],
                                         "cafeland": part[key]["cafeland"], "at": today}}, upsert=True)
                k += 1
    print(f"Đã ghi {k}/{len(todo)} dự án vào Infra_RE_Status")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

"""
tmdt_breakdown.py — CHIA TỔNG MỨC ĐẦU TƯ THEO HẠNG MỤC / DỰ ÁN THÀNH PHẦN cho khung thông tin dự án (tab Dự án).

Claude (claude -p, gói Pro/Max) đọc các tin đã gắn với dự án có nhắc số tiền (tỷ đồng, nghìn tỷ, USD) + danh sách
hạng mục đang theo dõi, rồi trích vốn của TỪNG hạng mục/dự án thành phần. CHỈ lấy số có trong tin (kèm nguồn,
ngày) — không suy đoán, không chia đều. Không có tin nêu số → bỏ trống (khung web chỉ hiện tổng).

Ghi Infra_Project_Tracker.tmdtParts = [{"name", "ty", "src", "date"}]  (ty = tỷ đồng).
  python tmdt_breakdown.py                  # mọi dự án đã chấm tiến độ
  python tmdt_breakdown.py --only 11,20     # vài dự án
  python tmdt_breakdown.py --dry
"""
import argparse
import json
import os
import re
import subprocess
import sys

from pymongo import MongoClient

from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "tmdt_batches")
PART = re.compile(r"(thành phần|giai đoạn|gói thầu|đoạn |hạng mục|giải phóng mặt bằng|GPMB|tái định cư|nhà ga|đường băng|phân kỳ|dự án con)", re.I)
MONEY = re.compile(r"(tỷ|tỉ|nghìn tỷ|ngàn tỷ|triệu USD|tỷ USD|triệu đô|tổng mức|vốn đầu tư)", re.I)

PROMPT = """Bạn là chuyên viên phân tích dự án hạ tầng/bất động sản Việt Nam. Đầu vào (stdin) là JSON {tid: dự án}, mỗi dự án có:
name, tmdt (tổng mức đầu tư hiện dùng, tỷ đồng), items (các hạng mục đang theo dõi), news (tin có nhắc số tiền: date, source, title, text).

VIỆC: chia TỔNG MỨC ĐẦU TƯ của dự án theo HẠNG MỤC hoặc DỰ ÁN THÀNH PHẦN — CHỈ dựa trên số tiền NÊU RÕ trong tin.
- Mỗi phần: {"name": tên hạng mục/dự án thành phần (ngắn gọn, ưu tiên khớp tên trong items nếu cùng nghĩa),
  "ty": vốn của phần đó quy ra TỶ ĐỒNG (số; "28.800 tỷ" → 28800; "1,2 tỷ USD" → quy đổi 1 USD = 25.000 đồng → 30000),
  "src": tên báo + tháng/năm (vd "VnExpress 10/2026"), "date": "YYYY-MM"}.
- Chỉ lấy phần là MỘT BỘ PHẬN CỦA dự án này (dự án thành phần, gói thầu lớn, giai đoạn, đoạn tuyến, GPMB/tái định cư,
  nhà ga, đường băng…). KHÔNG lấy: tổng mức của cả dự án, số giải ngân/kế hoạch vốn năm, giá trị hợp đồng nhỏ lẻ dưới 1% tổng,
  dự án KHÁC được nhắc trong cùng bài, doanh thu/lợi nhuận, giá bán.
- Nhiều tin cùng một phần → lấy số MỚI NHẤT (theo date).
- Các phần không được trùng nhau (vd đã có "Giai đoạn 1" thì không lấy thêm các gói con nằm trong giai đoạn 1).
- Không có tin nào nêu số cho các phần → trả về [] cho dự án đó. TUYỆT ĐỐI KHÔNG bịa, không chia đều, không ước lượng.

Trả về DUY NHẤT một object JSON {"<tid>": [ {...}, ... ], ...} cho MỌI tid trong đầu vào, không thêm chữ nào khác."""


def bundles(db, tids):
    nf = db["Infra_Newsflow"]
    out = {}
    for d in db["Infra_Project_Tracker"].find({"_key": "project", "id": {"$in": tids}},
                                               {"id": 1, "name": 1, "tmdt": 1, "items": 1}):
        news, part_hits = [], []
        for n in nf.find({"projects": d["id"]}, {"date": 1, "source": 1, "title": 1, "summary": 1}).sort("date", -1):
            txt = f"{n.get('title', '')} {n.get('summary', '')}"
            if MONEY.search(txt):
                x = {"date": (n.get("date") or "")[:10], "source": n.get("source", ""),
                     "title": n.get("title", ""), "text": (n.get("summary") or "")[:500]}
                (part_hits if PART.search(txt) else news).append(x)
        news = part_hits[:60] + news[:25]          # ưu tiên tin nói về thành phần/giai đoạn/gói thầu, cả tin cũ
        out[str(d["id"])] = {"name": d.get("name"), "tmdt": d.get("tmdt"),
                             "items": [it.get("name") for it in d.get("items") or [] if it.get("name")],
                             "news": news}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--batch", type=int, default=5)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--part", default="", help="i/k: chỉ chạy các lô n %% k == i (chạy song song), không ghi DB")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    db = MongoClient(mongo_uri())["dc_commodity"]
    tr = db["Infra_Project_Tracker"]
    act = {r["tid"] for r in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if r.get("tid")}
    only = {int(x) for x in a.only.split(",") if x.strip()}
    tids = sorted(d["id"] for d in tr.find({"_key": "project", "paceLLM": {"$ne": None}}, {"id": 1})
                  if d["id"] in act and (not only or d["id"] in only))
    B = bundles(db, tids)
    tids = [t for t in tids if B.get(str(t), {}).get("news")]
    print(f"Chia TMĐT theo hạng mục: {len(tids)} dự án có tin nhắc số tiền", flush=True)
    done = {}
    for n, i in enumerate(range(0, len(tids), a.batch)):
        part = {str(t): B[str(t)] for t in tids[i:i + a.batch]}
        raw = os.path.join(OUT, f"raw_{n}.txt")
        if a.part:
            pi, pk = map(int, a.part.split("/"))
            if n % pk != pi or (os.path.exists(raw) and os.path.getsize(raw) > 10):
                continue
        if os.path.exists(raw) and os.path.getsize(raw) > 10:
            txt = open(raw, encoding="utf-8").read()
        else:
            r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                               input="HƯỚNG DẪN:\n" + PROMPT + "\n\nDỮ LIỆU:\n" + json.dumps(part, ensure_ascii=False),
                               capture_output=True, text=True, encoding="utf-8", shell=(os.name == "nt"))
            txt = r.stdout
            open(raw, "w", encoding="utf-8").write(txt)
        m = re.search(r"\{.*\}", txt, re.S)
        try:
            got = json.loads(m.group(0)) if m else {}
        except Exception:
            got = {}
        k = 0
        for t, parts in got.items():
            if t not in part or not isinstance(parts, list):
                continue
            ok = [{"name": str(p.get("name", "")).strip(), "ty": round(float(p["ty"]), 1),
                   "src": str(p.get("src", "")).strip(), "date": str(p.get("date", ""))[:7]}
                  for p in parts if isinstance(p, dict) and p.get("name") and isinstance(p.get("ty"), (int, float)) and p["ty"] > 0]
            tm = part[t].get("tmdt") or 0
            if tm:                                    # phần nào lớn hơn tổng (đọc nhầm đơn vị) → bỏ
                ok = [p for p in ok if p["ty"] <= tm * 1.05]
            done[t] = ok
            k += bool(ok)
        print(f"  lô {n}: {k}/{len(part)} dự án có chia hạng mục", flush=True)
    if a.part:
        return
    json.dump(done, open(os.path.join(OUT, "parts.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if a.dry:
        return
    for t, parts in done.items():
        tr.update_one({"_key": "project", "id": int(t)}, {"$set": {"tmdtParts": parts}})
    print(f"Đã ghi {len(done)} dự án ({sum(bool(v) for v in done.values())} có chia hạng mục).")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

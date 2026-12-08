"""
tmdt_breakdown.py — CHIA TỔNG MỨC ĐẦU TƯ THEO HẠNG MỤC / DỰ ÁN THÀNH PHẦN cho khung thông tin dự án (tab Dự án).

Claude (claude -p, gói Pro/Max) đọc các tin đã gắn với dự án có nhắc số tiền (tỷ đồng, nghìn tỷ, USD) + danh sách
hạng mục đang theo dõi, rồi trích vốn của TỪNG hạng mục/dự án thành phần. CHỈ lấy số có trong tin (kèm nguồn,
ngày) — không suy đoán, không chia đều. Không có tin nêu số → bỏ trống (khung web chỉ hiện tổng).

Ghi Infra_Project_Tracker.tmdtParts = [{"name", "ty", "src", "date"}]  (ty = tỷ đồng).
  python tmdt_breakdown.py                  # mọi dự án đã chấm tiến độ
  python tmdt_breakdown.py --only 11,20     # vài dự án
  python tmdt_breakdown.py --dry
  python tmdt_breakdown.py --recheck        # chỉ chạy lại các dự án có phần vốn không khớp TMĐT hiển thị (run_onboard.sh chạy hằng ngày)

KIỂM TRA CHÉO (check_parts, dùng chung với step5): phần vốn phải nằm TRONG tổng mức đang hiển thị. Phần ≥ tổng thường là
chính tổng (vd "gần 4,7 tỷ USD" quy đổi lại 25.000 đ/USD thành 117.500 tỷ, trong khi TMĐT là 109.717 tỷ) → bỏ; cộng các
phần vượt tổng → khác phạm vi (dự án khác, đề xuất mở rộng chưa duyệt, TMĐT cũ) → không hiện, chạy lại --recheck.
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

def check_parts(tmdt, parts):
    """Phần vốn ↔ TMĐT hiển thị. Trả (phần giữ lại, lý do nếu có sai lệch)."""
    parts = [x for x in parts or [] if isinstance(x, dict) and (x.get("ty") or 0) > 0]
    if not tmdt or not parts:
        return parts, ""
    big = [x for x in parts if x["ty"] >= tmdt * 0.98]
    keep = [x for x in parts if x not in big]
    why = []
    if big:
        why.append("phần ≥ tổng: " + ", ".join(f"{x['name']} {x['ty']:,.0f}" for x in big))
    sm = sum(x["ty"] for x in keep)
    if sm > tmdt * 1.05:
        why.append(f"cộng các phần {sm:,.0f} > TMĐT {tmdt:,.0f}")
        keep = []
    return keep, "; ".join(why)


def basis_tmdt(d):
    """TMĐT đúng như trang hiển thị (step5): báo cáo/QĐ ghi đè > curated > LLM > regex."""
    from step5_build_site import REPORT_OVERRIDE
    rep = REPORT_OVERRIDE.get(d.get("id"))
    return (rep[0] if rep else None) or d.get("tmdt") or d.get("tmdtLLM") or d.get("tmdtAuto")


GENERIC = set("cao toc san bay duong sat duong bo vanh dai cang cau nut giao du an mo rong giai doan tuyen khu do thi "
              "metro so quoc lo ha noi tp hcm tp.hcm nha may dien thuy dien khi lng ket noi".split())


def _nrm(x):
    import unicodedata
    x = unicodedata.normalize("NFD", x or "")
    return "".join(c for c in x if not unicodedata.combining(c)).replace("đ", "d").replace("Đ", "d").lower()


def related_projects(name, all_names):
    """Dự án KHÁC đang theo dõi có chung địa danh/tên riêng → Claude không được tính là phần vốn của dự án này."""
    w = [t for t in re.findall(r"[a-z0-9]+", _nrm(name)) if t not in GENERIC]
    keys = {" ".join(w[i:i + 2]) for i in range(len(w) - 1)}
    out = []
    for other in all_names:
        if other == name:
            continue
        o = " ".join(t for t in re.findall(r"[a-z0-9]+", _nrm(other)))
        if any(k and k in o for k in keys):
            out.append(other)
    return out[:20]


PROMPT = """Bạn là chuyên viên phân tích dự án hạ tầng/bất động sản Việt Nam. Đầu vào (stdin) là JSON {tid: dự án}, mỗi dự án có:
name, tmdt (tổng mức đầu tư ĐANG HIỂN THỊ trên trang, tỷ đồng — các phần phải nằm TRONG con số này), items (các hạng mục đang
theo dõi), other_projects (dự án KHÁC đang được theo dõi riêng), news (tin có nhắc số tiền: date, source, title, text).

VIỆC: chia TỔNG MỨC ĐẦU TƯ của dự án theo HẠNG MỤC hoặc DỰ ÁN THÀNH PHẦN — CHỈ dựa trên số tiền NÊU RÕ trong tin.
- Mỗi phần: {"name": tên hạng mục/dự án thành phần (ngắn gọn, ưu tiên khớp tên trong items nếu cùng nghĩa),
  "ty": vốn của phần đó quy ra TỶ ĐỒNG (số; "28.800 tỷ" → 28800; "1,2 tỷ USD" → quy đổi 1 USD = 25.000 đồng → 30000),
  "src": tên báo + tháng/năm (vd "VnExpress 10/2026"), "date": "YYYY-MM"}.
- Chỉ lấy phần là MỘT BỘ PHẬN CỦA dự án này (dự án thành phần, gói thầu lớn, giai đoạn, đoạn tuyến, GPMB/tái định cư,
  nhà ga, đường băng…). KHÔNG lấy: tổng mức của cả dự án, số giải ngân/kế hoạch vốn năm, giá trị hợp đồng nhỏ lẻ dưới 1% tổng,
  dự án KHÁC được nhắc trong cùng bài, doanh thu/lợi nhuận, giá bán.
- KHÔNG lấy: phần trùng với một dự án trong other_projects (đó là dự án riêng, vd đường/cầu/cao tốc KẾT NỐI tới sân bay);
  đề xuất mở rộng/nâng cấp CHƯA được duyệt vào TMĐT; con số bằng CHÍNH tổng mức (vd tin "giai đoạn 1 tăng vốn lên 4,7 tỷ USD"
  khi dự án này chính là giai đoạn 1 — đó là tổng, không phải phần).
- Tin chỉ nêu USD mà dự án đã có tmdt → ưu tiên tìm số tỷ đồng trong tin; quy đổi USD dễ lệch vì tỷ giá lúc phê duyệt khác.
- KIỂM TRA CUỐI: mỗi phần < tmdt và cộng các phần ≤ tmdt. Không thoả → bỏ phần sai phạm vi; không chắc → trả [].
- Nhiều tin cùng một phần → lấy số MỚI NHẤT (theo date).
- Các phần không được trùng nhau (vd đã có "Giai đoạn 1" thì không lấy thêm các gói con nằm trong giai đoạn 1).
- Không có tin nào nêu số cho các phần → trả về [] cho dự án đó. TUYỆT ĐỐI KHÔNG bịa, không chia đều, không ước lượng.

Trả về DUY NHẤT một object JSON {"<tid>": [ {...}, ... ], ...} cho MỌI tid trong đầu vào, không thêm chữ nào khác."""


def bundles(db, tids):
    nf = db["Infra_Newsflow"]
    out = {}
    act = {r["tid"] for r in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if r.get("tid")}
    all_names = [d.get("name") or "" for d in db["Infra_Project_Tracker"].find({"_key": "project", "id": {"$in": list(act)}}, {"name": 1})]
    for d in db["Infra_Project_Tracker"].find({"_key": "project", "id": {"$in": tids}},
                                               {"id": 1, "name": 1, "tmdt": 1, "tmdtLLM": 1, "tmdtAuto": 1, "items": 1}):
        news, part_hits = [], []
        for n in nf.find({"projects": d["id"]}, {"date": 1, "source": 1, "title": 1, "summary": 1}).sort("date", -1):
            txt = f"{n.get('title', '')} {n.get('summary', '')}"
            if MONEY.search(txt):
                x = {"date": (n.get("date") or "")[:10], "source": n.get("source", ""),
                     "title": n.get("title", ""), "text": (n.get("summary") or "")[:500]}
                (part_hits if PART.search(txt) else news).append(x)
        news = part_hits[:60] + news[:25]          # ưu tiên tin nói về thành phần/giai đoạn/gói thầu, cả tin cũ
        out[str(d["id"])] = {"name": d.get("name"), "tmdt": basis_tmdt(d),
                             "items": [it.get("name") for it in d.get("items") or [] if it.get("name")],
                             "other_projects": related_projects(d.get("name"), all_names),
                             "news": news}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--batch", type=int, default=5)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--recheck", action="store_true", help="chỉ các dự án có phần vốn lệch TMĐT hiển thị, bỏ cache cũ")
    ap.add_argument("--part", default="", help="i/k: chỉ chạy các lô n %% k == i (chạy song song), không ghi DB")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    db = MongoClient(mongo_uri())["dc_commodity"]
    tr = db["Infra_Project_Tracker"]
    act = {r["tid"] for r in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if r.get("tid")}
    only = {int(x) for x in a.only.split(",") if x.strip()}
    if a.recheck:                                 # dự án có phần vốn lệch TMĐT hiển thị (cùng phép kiểm với step5)
        only = {d["id"] for d in tr.find({"_key": "project", "tmdtParts.0": {"$exists": True}},
                                         {"id": 1, "tmdt": 1, "tmdtLLM": 1, "tmdtAuto": 1, "tmdtParts": 1})
                if check_parts(basis_tmdt(d), d["tmdtParts"])[1]}
        if not only:
            print("Không có dự án nào lệch TMĐT — xong."); return
    if only:                                      # cache raw_n.txt đánh số theo lô của lần chạy TOÀN BỘ → chạy lẻ phải bỏ cache
        for f in os.listdir(OUT):
            if f.startswith("raw_"):
                os.remove(os.path.join(OUT, f))
    tids = sorted(d["id"] for d in tr.find({"_key": "project", "paceLLM": {"$ne": None},
                                            "tmdtPartsManual": {"$ne": True}}, {"id": 1})   # đã đối chiếu tay theo QĐ → không ghi đè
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
            ok, why = check_parts(part[t].get("tmdt"), ok)    # cùng kiểm tra với step5: phần < tổng, cộng ≤ tổng
            if why:
                print(f"    {t} {part[t].get('name')}: {why}", flush=True)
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

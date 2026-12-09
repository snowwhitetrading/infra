"""
status_labels.py — NHÃN TÌNH TRẠNG ngắn cho cột "Tình trạng" ở tab Tiến độ (Claude đọc tin, không regex).

Mỗi dự án một nhãn ≤ 32 ký tự nói dự án ĐANG Ở BƯỚC NÀO, kèm tháng + nguồn, ví dụ:
  "Sovico đề xuất" · "Có chủ trương đầu tư" · "Đã chọn nhà đầu tư" · "Đang giải phóng mặt bằng" ·
  "Đã bàn giao mặt bằng" · "Đã khởi công" · "Đang thi công" · "Thông xe một phần" · "Đang chạy thử" ·
  "Đã hoàn thành" · "Tạm dừng"
Ghi Infra_Project_Tracker.statusLabel = {"label", "month": "YYYY-MM", "src", "at": "YYYY-MM-DD"}.

  python status_labels.py              # dự án chưa có nhãn hoặc nhãn cũ hơn 14 ngày
  python status_labels.py --all        # tất cả
  python status_labels.py --only 19,41
  python status_labels.py --dry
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

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "status_batches")

PROMPT = """Bạn là chuyên viên theo dõi dự án hạ tầng/bất động sản Việt Nam. Đầu vào (stdin) là JSON {tid: dự án}, mỗi dự án có:
name, owner, proposal (nếu doanh nghiệp tự đề xuất: by, stage), stage (giai đoạn đã chấm), parts (A chuẩn bị, G mặt bằng,
C xây lắp, F hoàn thành — 0..1), items (hạng mục + diễn biến), note, news (tin mới nhất trước: date, source, title).

VIỆC: viết MỘT nhãn tình trạng ngắn cho mỗi dự án — dự án ĐANG Ở BƯỚC NÀO tại thời điểm tin mới nhất.
- Tiếng Việt, viết hoa chữ đầu, ≤ 32 ký tự, không dấu chấm cuối. Chọn nhãn cụ thể nhất mà tin cho phép, ví dụ:
  "<Đơn vị> đề xuất" (vd "Sovico đề xuất", "Vingroup đề xuất" — dùng tên tập đoàn/doanh nghiệp đề xuất), "Đang lập dự án",
  "Có chủ trương đầu tư", "Đã chọn nhà đầu tư", "Đang giải phóng mặt bằng", "Đã bàn giao mặt bằng", "Đã khởi công",
  "Đang thi công", "Đang hoàn thiện", "Thông xe một phần", "Đang chạy thử", "Đã hoàn thành", "Đã đưa vào khai thác",
  "Tạm dừng", "Đã hủy".
- Dự án nhiều hạng mục: nêu bước của PHẦN CHÍNH đang diễn ra (vd tuyến chính đang thi công dù hạng mục phụ còn GPMB → "Đang thi công").
  Đã khai thác + đang có dự án mở rộng ở bước đề xuất → nhãn theo phần đang diễn ra, vd "Đề xuất mở rộng".
- month = tháng (YYYY-MM) của tin xác nhận bước đó; src = tên báo của tin đó (vd "VnExpress"). Không có tin nào nói rõ → dựa vào
  stage/parts/items, src = "hồ sơ dự án", month = "".
- Nhãn là BƯỚC/TRẠNG THÁI, không phải sự kiện hay đánh giá: KHÔNG viết "lùi hạn", "kiến nghị", "chậm", "rà soát", "thống nhất…".
  Chậm hay lùi hạn đã có cột nhịp độ riêng. Vd dự án đang hoàn thiện nhưng lùi ngày khai thác → "Đang hoàn thiện".
- Đã khai thác + đang có dự án mở rộng/nâng cấp chưa thi công → "Khai thác, đề xuất mở rộng" (hoặc "…, chuẩn bị mở rộng"
  nếu mở rộng đã có chủ trương); mở rộng đang thi công → "Đang thi công mở rộng".
- Không bịa: chỉ nói điều tin/hồ sơ cho thấy.

Trả về DUY NHẤT một object JSON {"<tid>": {"label": "...", "month": "YYYY-MM", "src": "..."}, ...} cho MỌI tid, không thêm chữ nào."""


def bundles(db, tids):
    nf = db["Infra_Newsflow"]
    out = {}
    for d in db["Infra_Project_Tracker"].find({"_key": "project", "id": {"$in": tids}},
                                               {"id": 1, "name": 1, "owner": 1, "proposal": 1, "paceStage": 1, "status": 1,
                                                "paceParts": 1, "items": 1, "note": 1}):
        news = [{"date": (n.get("date") or "")[:10], "source": re.sub(r"^gnews:", "", n.get("source") or ""), "title": n.get("title", "")}
                for n in nf.find({"projects": d["id"]}, {"date": 1, "source": 1, "title": 1}).sort("date", -1).limit(15)]
        pr = d.get("proposal") if isinstance(d.get("proposal"), dict) else None
        out[str(d["id"])] = {
            "name": d.get("name"), "owner": d.get("owner"),
            "proposal": {k: pr.get(k) for k in ("by", "stage") if pr.get(k)} if pr else None,
            "stage": d.get("paceStage") or d.get("status"), "parts": d.get("paceParts"),
            "items": [f"{it.get('name', '')}: {(it.get('prog') or '')[-220:]}" for it in (d.get("items") or [])[:8] if it.get("name")],
            "note": (d.get("note") or "")[-400:], "news": news}
    return out


def ask(part, n):
    raw = os.path.join(OUT, f"raw_{n}.txt")
    r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                       input="HƯỚNG DẪN:\n" + PROMPT + "\n\nDỮ LIỆU:\n" + json.dumps(part, ensure_ascii=False),
                       capture_output=True, text=True, encoding="utf-8", shell=(os.name == "nt"))
    open(raw, "w", encoding="utf-8").write(r.stdout or "")
    m = re.search(r"\{.*\}", r.stdout or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--days", type=int, default=14, help="làm lại nhãn cũ hơn N ngày")
    ap.add_argument("--batch", type=int, default=12)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    db = MongoClient(mongo_uri())["dc_commodity"]
    tr = db["Infra_Project_Tracker"]
    act = {r["tid"] for r in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if r.get("tid")}
    only = {int(x) for x in a.only.split(",") if x.strip()}
    cut = (dt.date.today() - dt.timedelta(days=a.days)).isoformat()
    tids = sorted(d["id"] for d in tr.find({"_key": "project"}, {"id": 1, "statusLabel": 1})
                  if d["id"] in act and (d["id"] in only if only else
                                         (a.all or (d.get("statusLabel") or {}).get("at", "") < cut)))
    if not tids:
        print("Không có dự án cần đặt nhãn tình trạng — xong."); return
    B = bundles(db, tids)
    parts = [{str(t): B[str(t)] for t in tids[i:i + a.batch] if str(t) in B} for i in range(0, len(tids), a.batch)]
    print(f"Nhãn tình trạng: {len(tids)} dự án, {len(parts)} lô", flush=True)
    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(lambda x: ask(x[1], x[0]), enumerate(parts)))
    today = dt.date.today().isoformat()
    done = {}
    for part, got in zip(parts, res):
        for t, v in (got or {}).items():
            if t in part and isinstance(v, dict) and str(v.get("label", "")).strip():
                lab = str(v["label"]).strip().rstrip(".")[:40]
                mo = str(v.get("month") or "")[:7]
                done[t] = {"label": lab, "month": mo if re.match(r"^\d{4}-\d{2}$", mo) else "",
                           "src": str(v.get("src") or "").strip()[:60], "at": today}
    json.dump(done, open(os.path.join(OUT, "labels.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Có nhãn: {len(done)}/{len(tids)}")
    if a.dry:
        return
    for t, v in done.items():
        tr.update_one({"_key": "project", "id": int(t)}, {"$set": {"statusLabel": v}})
    print("Đã ghi Infra_Project_Tracker.statusLabel")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

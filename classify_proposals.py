# -*- coding: utf-8 -*-
"""
classify_proposals.py — NHÓM "DỰ ÁN ĐỀ XUẤT": dự án do một doanh nghiệp / nhà đầu tư cụ thể tự đề xuất (vd THACO đề xuất
đường sắt Thủ Thiêm – Long Thành) mà cấp có thẩm quyền CHƯA quyết định chủ trương đầu tư.

Claude (claude -p, gói Pro/Max) đọc tên, ghi chú, chủ đầu tư và tin của từng dự án → trả:
  loai  : "de_xuat" | "khong"
  by    : đơn vị đề xuất (tên ngắn: THACO, Vingroup, Sun Group, liên danh …)
  stage : "đề xuất" → "nghiên cứu tiền khả thi" → "đã có chủ trương"  |  "bị bác"
  date  : tháng đề xuất đầu tiên theo tin (YYYY-MM), approved: tháng được duyệt chủ trương (nếu có), src: nguồn
Ghi Infra_Project_Tracker.proposal = {by, stage, date, approved, src, why, checked}; proposal_checked = ngày.
Chuyển giai đoạn tự động:
  stage "đã có chủ trương" → không còn là đề xuất (trang hiện như dự án chuẩn bị đầu tư; giữ lịch sử trong proposal)
  stage "bị bác"            → status "đã hủy"
step5_build_site.py: proposal.stage ∈ {đề xuất, nghiên cứu tiền khả thi} → p.proposal = true (nhãn, bộ lọc, vốn tách riêng).

  python classify_proposals.py            # dự án chưa phân loại + dự án đang là đề xuất (chạy hằng ngày)
  python classify_proposals.py --all      # quét lại toàn bộ dự án ứng viên
  python classify_proposals.py --only 1266,104 [--dry]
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

ACTIVE = ("đề xuất", "nghiên cứu tiền khả thi")
STAGES = ACTIVE + ("đã có chủ trương", "bị bác")
CAND_STATUS = ("chuẩn bị đầu tư", "giải phóng mặt bằng", "đã hủy")
HINT = {27, 104, 30, 34, 139, 1266}          # đề xuất đã biết (PROPOSAL_OWNER cũ) — luôn là ứng viên

PROMPT = """Bạn là chuyên viên theo dõi dự án hạ tầng / bất động sản Việt Nam. Đầu vào (stdin, sau HƯỚNG DẪN) là JSON
{tid: {ten, tinh_trang, chu_dau_tu, tmdt_ty, ghi_chu, de_xuat_hien_tai, tin:[{date, source, title, summary}]}}.

Xác định dự án có phải "DỰ ÁN ĐỀ XUẤT" không:
- "de_xuat": một DOANH NGHIỆP / NHÀ ĐẦU TƯ / LIÊN DANH cụ thể (tư nhân hoặc doanh nghiệp nhà nước) đã TỰ ĐỀ XUẤT đầu tư
  hoặc xin nghiên cứu dự án (vd "THACO đề xuất đầu tư đường sắt Thủ Thiêm – Long Thành", "Vingroup đề xuất làm tuyến đường sắt…").
- "khong": dự án do Nhà nước (bộ, UBND, ban quản lý) chủ động lập và làm chủ đầu tư, không có doanh nghiệp đề xuất; hoặc doanh nghiệp
  chỉ là nhà thầu; hoặc dự án đã được giao/chọn nhà đầu tư theo thủ tục thông thường từ đầu (đấu thầu / đấu giá lựa chọn nhà
  đầu tư do Nhà nước tổ chức — "phương án / tiến độ theo đề xuất của nhà đầu tư tại hồ sơ dự thầu", "nhà đầu tư duy nhất
  quan tâm / nộp hồ sơ", "muốn đầu tư" trên tin mời thầu, "phê duyệt kết quả lựa chọn nhà đầu tư" KHÔNG phải tự đề xuất).

Với "de_xuat", xác định GIAI ĐOẠN MỚI NHẤT theo tin (chỉ dựa vào tin, không suy đoán):
- "đề xuất": mới có văn bản đề xuất / xin chủ trương / được địa phương, bộ "nghiên cứu, xem xét".
- "nghiên cứu tiền khả thi": được giao/cho phép lập báo cáo nghiên cứu tiền khả thi, đã trình hồ sơ, đang thẩm định — nhưng CHƯA có quyết định chủ trương đầu tư.
- "đã có chủ trương": Quốc hội / Thủ tướng / HĐND / UBND có thẩm quyền đã QUYẾT ĐỊNH (phê duyệt) chủ trương đầu tư, hoặc đã chấp thuận nhà đầu tư, hoặc đã khởi công.
- "bị bác": cơ quan có thẩm quyền từ chối / dừng xem xét, hoặc nhà đầu tư rút đề xuất.

Trả về DUY NHẤT JSON {"<tid>": {"loai": "de_xuat|khong", "by": "đơn vị đề xuất, tên ngắn (THACO, Vingroup, Sun Group, Sovico, liên danh X – Y…) hoặc null",
"stage": một trong """ + json.dumps(list(STAGES), ensure_ascii=False) + """ hoặc null, "date": "YYYY-MM tháng đề xuất đầu tiên theo tin" hoặc null,
"approved": "YYYY-MM tháng có chủ trương / bị bác" hoặc null, "src": "báo + tháng/năm của tin chứng minh giai đoạn" hoặc null,
"ly_do": "1 câu tiếng Việt: ai đề xuất gì, đang ở bước nào"}} cho MỌI tid. Không thêm chữ nào khác."""


def _ask(payload):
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
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--batch", type=int, default=6)
    ap.add_argument("--par", type=int, default=4)
    a = ap.parse_args()
    db = MongoClient(mongo_uri())["dc_commodity"]
    trk, raw = db["Infra_Project_Tracker"], MongoClient(mongo_uri())["dc_news"]["project_news_raw"]
    active = {d["tid"] for d in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if d.get("tid")}
    only = {int(x) for x in a.only.split(",") if x.strip()}
    todo = []
    for p in trk.find({"_key": "project"}, {"_id": 0, "id": 1, "name": 1, "status": 1, "owner": 1, "tmdt": 1, "note": 1,
                                             "proposal": 1, "proposal_checked": 1}):
        t = p.get("id")
        if t not in active or (only and t not in only):
            continue
        cur = (p.get("proposal") or {}).get("stage")
        cand = p.get("status") in CAND_STATUS or t in HINT or cur in ACTIVE
        if only or (cand and (a.all or not p.get("proposal_checked") or cur in ACTIVE)):
            todo.append(p)
    print(f"Phân loại dự án đề xuất: {len(todo)} dự án", flush=True)

    def item(p):
        return {"ten": p.get("name"), "tinh_trang": p.get("status"), "chu_dau_tu": p.get("owner") or "",
                "tmdt_ty": p.get("tmdt"), "ghi_chu": (p.get("note") or "")[:600], "de_xuat_hien_tai": p.get("proposal"),
                "tin": [{"date": (n.get("date") or "")[:10], "source": n.get("source", ""), "title": n.get("title", ""),
                         "summary": re.sub(r"<[^>]+>|\s+", " ", n.get("description") or "")[:300]}       # kho tin có mô tả (sapo)
                        for n in raw.find({"projects": p["id"]}, {"date": 1, "source": 1, "title": 1, "description": 1}).sort("date", -1).limit(30)]}

    batches = [{str(p["id"]): item(p) for p in todo[i:i + a.batch]} for i in range(0, len(todo), a.batch)]
    for b in batches:                       # proposal cũ có thể chứa kiểu ngày → chuỗi
        for v in b.values():
            if v["de_xuat_hien_tai"]:
                v["de_xuat_hien_tai"] = {k: str(x) for k, x in v["de_xuat_hien_tai"].items() if k != "why"}
    res = {}
    with ThreadPoolExecutor(a.par) as ex:
        for r in ex.map(_ask, batches):
            res.update(r or {})
    today = dt.date.today().isoformat()
    byid = {str(p["id"]): p for p in todo}
    stat = {"đề xuất": 0, "nghiên cứu tiền khả thi": 0, "đã có chủ trương": 0, "bị bác": 0, "khong": 0, "?": 0}
    for t, p in byid.items():
        v = res.get(t)
        if not isinstance(v, dict) or v.get("loai") not in ("de_xuat", "khong"):
            stat["?"] += 1
            print(f"  ? {t:>5} {p.get('name','')[:60]} (Claude không trả — để lần sau)")
            continue
        old = (p.get("proposal") or {}).get("stage")
        st = {"proposal_checked": today}
        uns = {}
        if v["loai"] == "khong" or v.get("stage") not in STAGES or not v.get("by"):
            stat["khong"] += 1
            if p.get("proposal"):
                uns["proposal"] = ""
                print(f"  - {t:>5} {p.get('name','')[:60]} · bỏ nhãn đề xuất · {v.get('ly_do','')[:100]}")
        else:
            stg = v["stage"]
            stat[stg] += 1
            st["proposal"] = {"by": str(v["by"])[:60], "stage": stg,
                              "date": v.get("date") if re.match(r"^\d{4}-\d{2}$", str(v.get("date") or "")) else None,
                              "approved": v.get("approved") if re.match(r"^\d{4}-\d{2}$", str(v.get("approved") or "")) else None,
                              "src": str(v.get("src") or "")[:80], "why": str(v.get("ly_do") or "")[:300], "checked": today}
            if stg == "bị bác" and p.get("status") != "đã hủy":
                st["status"] = "đã hủy"
            flag = "" if old == stg else (f"  (trước: {old})" if old else "  (mới)")
            print(f"  {'+' if stg in ACTIVE else '·'} {t:>5} {p.get('name','')[:55]:55} · {v['by']} · {stg}{flag}")
        if not a.dry:
            upd = {"$set": st}
            if uns:
                upd["$unset"] = uns
            trk.update_one({"_key": "project", "id": int(t)}, upd)
    print("Xong: " + " · ".join(f"{k} {n}" for k, n in stat.items()) + (" (chạy thử)" if a.dry else ""))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

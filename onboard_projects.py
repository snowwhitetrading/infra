# -*- coding: utf-8 -*-
"""
onboard_projects.py — TỰ ĐƯA DỰ ÁN MỚI VÀO DANH MỤC THEO DÕI (khép vòng radar → trang web).

Vì sao: step2_radar.py --auto-add (chạy mỗi giờ) chỉ thêm dự án vào Infra_Projects_Registry để gắn tin; KHÔNG có bước
nào tạo hồ sơ Infra_Project_Tracker → dự án không hiện ở Tiến độ/Bản đồ/Tập đoàn và bước chấm nhịp độ bỏ qua
(apply_pace_llm chỉ cập nhật hồ sơ đã có). Script này lấp chỗ hở đó.

Với mỗi dự án ĐANG BẬT trong registry mà CHƯA có hồ sơ tracker và đã có ≥ --min-news tin:
  Claude (claude -p, gói Pro/Max) đọc tin của dự án + danh sách dự án đang theo dõi rồi quyết định:
    keep  → viết hồ sơ tối thiểu (tên hiển thị, loại hình, tình trạng, địa điểm, chủ đầu tư, TMĐT có nguồn,
            hạng mục, ghi chú) → upsert Infra_Project_Tracker (origin_ai, origin="onboard")
    merge → là hạng mục/trùng của dự án đã theo dõi → gộp (merge_projects.merge_one: tắt con, chuyển bí danh + tin)
    drop  → không phải dự án xây dựng cụ thể / quá nhỏ / tin nhiễu → tắt trong registry (drop_reason)
Ghi danh sách tid vừa thêm vào onboard_new.json để run_onboard.sh chấm nhịp độ ngay.

  python onboard_projects.py --dry          # in quyết định, không ghi
  python onboard_projects.py                # ghi
  python onboard_projects.py --only 265,237
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys

from pymongo import MongoClient

from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
import re_names as RN

CATS = RN.CATS
STATUS = ["chuẩn bị đầu tư", "giải phóng mặt bằng", "thi công", "hoàn thành", "đối ứng", "đã hủy"]
ECOS = ["Vingroup", "Sun Group", "Masterise", "THACO", "Sovico"]

PROMPT = """Bạn là chuyên viên theo dõi dự án hạ tầng và bất động sản Việt Nam. Đầu vào (stdin, sau HƯỚNG DẪN) là JSON:
"moi": {tid: {ten_ho_so, bi_danh, tin:[{date, source, title, summary}]}} — các dự án radar vừa phát hiện;
"dang_theo_doi": {tid: tên} — danh mục hiện có.

Với MỖI tid trong "moi", quyết định:
- "keep": là dự án/công trình xây dựng CỤ THỂ, đáng theo dõi (hạ tầng giao thông, năng lượng, công trình công cộng lớn,
  khu đô thị lớn), CHƯA có trong danh mục. GỒM CẢ DỰ ÁN ĐỀ XUẤT: một doanh nghiệp/nhà đầu tư cụ thể đề xuất đầu tư một công trình
  cụ thể mà chưa có quyết định chủ trương — GIỮ nếu đơn vị đề xuất là tập đoàn lớn (""" + ", ".join(["Vingroup", "Sun Group", "Masterise", "THACO", "Sovico"]) + """, Becamex…)
  hoặc vốn đề xuất từ khoảng 10.000 tỷ đồng; với các đề xuất này status = "chuẩn bị đầu tư", owner = đơn vị đề xuất.
  GỒM CẢ DỰ ÁN VỪA CHỌN NHÀ ĐẦU TƯ / VỪA CÓ CHỦ TRƯƠNG (goi_y_de_xuat.giai_doan = "đã chọn nhà đầu tư / có chủ trương"): đây KHÔNG
  phải đề xuất — ghi rõ nhà đầu tư được chọn, số quyết định, thời gian thực hiện dự kiến; công ty con của tập đoàn (vd "Mặt Trời …"
  của Sun Group, "Vinhomes …" của Vingroup) → owner = tên tập đoàn, developer_groups gồm tập đoàn đó.
- "merge": thực chất là hạng mục / đoạn / giai đoạn / tên gọi khác của MỘT dự án đang theo dõi → ghi "vao": <tid đó>.
  CHỈ merge khi công trình NẰM TRONG cụm/khuôn viên dự án đó (đài không lưu, nhà ga, khu tái định cư của sân bay; một đoạn của cùng tuyến
  đường). Công trình RIÊNG chỉ liên kết với dự án lớn (đường/cầu/cao tốc nối tới sân bay, cảng, khu đô thị; có chủ đầu tư, quyết định
  hoặc hợp đồng riêng) → KHÔNG merge, xét như dự án độc lập.
- "drop": không phải dự án cụ thể (chính sách/định hướng chung chưa gắn công trình nào, sự kiện, địa danh, tin nhiễu do trùng tên), hoặc quá nhỏ (dưới khoảng
  200 tỷ đồng và không có ý nghĩa vùng), hoặc tin không nói về công trình đó.

Với "keep", viết "ho_so" CHỈ từ thông tin trong tin (không bịa; thiếu thì null):
{"name": "tên hiển thị theo QUY TẮC ĐẶT TÊN bên dưới",
 "g": một trong """ + json.dumps(CATS, ensure_ascii=False) + """,
 "status": một trong """ + json.dumps(STATUS, ensure_ascii=False) + """ (tình trạng MỚI NHẤT theo tin),
 "loc": "địa điểm (xã/huyện, tỉnh sau sáp nhập nếu tin ghi)", "prov": "tỉnh/thành", "region": "Miền Bắc|Miền Trung|Miền Nam",
 "owner": "chủ đầu tư / nhà đầu tư (null nếu tin không nêu)",
 "developer_groups": [tập đoàn trong """ + json.dumps(ECOS, ensure_ascii=False) + """ nếu tin nêu rõ là nhà đầu tư; còn lại []],
 "tmdt": tổng mức đầu tư MỚI NHẤT quy ra TỶ ĐỒNG (số; USD × 25.000 đồng) hoặc null, "tmdtSrc": "báo + tháng/năm",
 "items": [{"name": "hạng mục/dự án thành phần nếu tin nêu"}],
 "note": "2–4 câu: dự án là gì, quy mô, mốc đã có (khởi công/hạn hoàn thành nếu tin nêu, kèm nguồn), điểm lệch giữa các nguồn"}

""" + RN.NAMING_RULES + """

Trả về DUY NHẤT một object JSON: {"<tid>": {"quyet_dinh": "keep|merge|drop", "vao": <tid hoặc null>, "ly_do": "1 câu", "ho_so": {...} hoặc null}, ...}
cho MỌI tid trong "moi". Không thêm chữ nào khác."""


def pending(db, min_news, only):
    trk = {d["id"] for d in db["Infra_Project_Tracker"].find({"_key": "project"}, {"id": 1})}
    out = []
    for r in db["Infra_Projects_Registry"].find({"active": True}, {"_id": 0, "tid": 1, "name": 1, "aliases": 1, "radar_proposal": 1,
                                                                    "proposal_hint": 1, "origin": 1}):
        t = r.get("tid")
        if not t or t in trk or (only and t not in only):
            continue
        n = db["Infra_Newsflow"].count_documents({"projects": t})
        if n >= (1 if r.get("radar_proposal") or r.get("origin") == "re_onboard" else min_news):   # đề xuất / BĐS đang xây từ
                                                                    # danh sách rao bán (dự án thật, chủ đầu tư rõ): tin ít → ngưỡng 1
            out.append((n, r))
    return [r for _, r in sorted(out, key=lambda x: -x[0])]


def news_of(db, tid, k=40):
    return [{"date": (n.get("date") or "")[:10], "source": n.get("source", ""), "title": n.get("title", ""),
             "summary": (n.get("summary") or "")[:350]}
            for n in db["Infra_Newsflow"].find({"projects": tid}, {"date": 1, "source": 1, "title": 1, "summary": 1}).sort("date", -1).limit(k)]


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
    ap.add_argument("--only", default="")
    ap.add_argument("--min-news", type=int, default=3)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--max", type=int, default=40, help="tối đa số dự án xử lý mỗi lần chạy")
    a = ap.parse_args()
    client = MongoClient(mongo_uri())
    db = client["dc_commodity"]
    only = {int(x) for x in a.only.split(",") if x.strip()}
    todo = pending(db, a.min_news, only)[:a.max]
    print(f"Dự án trong registry chưa có hồ sơ theo dõi (≥{a.min_news} tin): {len(todo)}", flush=True)
    if not todo:
        json.dump([], open(os.path.join(HERE, "onboard_new.json"), "w"))
        return
    active = {d["tid"] for d in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if d.get("tid")}
    tracked = {str(d["id"]): d.get("name") for d in db["Infra_Project_Tracker"].find({"_key": "project"}, {"id": 1, "name": 1})
               if d["id"] in active}
    from merge_projects import merge_one
    reg, trk = db["Infra_Projects_Registry"], db["Infra_Project_Tracker"]
    added, stat = [], {"keep": 0, "merge": 0, "drop": 0, "?": 0}
    for i in range(0, len(todo), a.batch):
        part = todo[i:i + a.batch]
        moi = {str(r["tid"]): {"ten_ho_so": r.get("name"), "bi_danh": (r.get("aliases") or [])[:8], "tin": news_of(db, r["tid"]),
                               **({"goi_y_de_xuat": r["proposal_hint"]} if r.get("proposal_hint") else {})}
               for r in part}
        res = ask({"moi": moi, "dang_theo_doi": tracked})
        for r in part:
            t = r["tid"]
            v = res.get(str(t)) or {}
            q = v.get("quyet_dinh")
            why = str(v.get("ly_do") or "")[:200]
            if q == "keep" and isinstance(v.get("ho_so"), dict) and v["ho_so"].get("name"):
                h = v["ho_so"]
                doc = {"_key": "project", "id": t, "name": str(h["name"])[:120],
                       "g": h.get("g") if h.get("g") in CATS else "Đường bộ",
                       "status": h.get("status") if h.get("status") in STATUS else "chuẩn bị đầu tư",
                       "loc": h.get("loc") or "", "prov": h.get("prov") or "", "region": h.get("region") or "",
                       "owner": h.get("owner") or "", "developer_groups": [x for x in h.get("developer_groups") or [] if x in ECOS],
                       "tmdt": h.get("tmdt") if isinstance(h.get("tmdt"), (int, float)) and h["tmdt"] > 0 else None,
                       "tmdtSrc": h.get("tmdtSrc") or "",
                       "items": [{"name": str(x.get("name"))[:100], "phases": [], "marks": []}
                                 for x in h.get("items") or [] if isinstance(x, dict) and x.get("name")][:12],
                       "note": str(h.get("note") or "")[:1200], "phases": [], "marks": [], "capex": {}, "huyDong": 0,
                       "origin_ai": True, "origin": "onboard", "onboard_at": dt.date.today().isoformat()}
                print(f"  + giữ  {t:5} {doc['name'][:60]} · {doc['g']} · {doc['status']}" + (f" · {doc['tmdt']:.0f} tỷ" if doc["tmdt"] else ""))
                if not a.dry:
                    trk.update_one({"_key": "project", "id": t}, {"$set": doc}, upsert=True)
                    if not RN.lint_name(doc["name"]):          # tên đạt quy tắc → thành tên hiển thị chuẩn luôn
                        reg.update_one({"tid": t}, {"$set": {"display_name": doc["name"], "category": doc["g"],
                                                             "name_at": dt.date.today().isoformat()}})
                    tracked[str(t)] = doc["name"]
                added.append(t)
                stat["keep"] += 1
            elif q == "merge" and str(v.get("vao")) in tracked and int(v["vao"]) != t:
                print(f"  ⇢ gộp  {t:5} {r.get('name','')[:50]} → {v['vao']} {tracked[str(v['vao'])][:40]} · {why}")
                if not a.dry:
                    merge_one(client, t, int(v["vao"]))
                stat["merge"] += 1
            elif q == "drop":
                print(f"  - bỏ   {t:5} {r.get('name','')[:50]} · {why}")
                if not a.dry:
                    reg.update_one({"tid": t}, {"$set": {"active": False, "drop_reason": "onboard: " + why,
                                                         "dropped_at": dt.date.today().isoformat()}})
                stat["drop"] += 1
            else:
                print(f"  ? chưa rõ {t:5} {r.get('name','')[:50]} (để lần sau)")
                stat["?"] += 1
    json.dump(added if not a.dry else [], open(os.path.join(HERE, "onboard_new.json"), "w"))
    print(f"Xong: giữ {stat['keep']} · gộp {stat['merge']} · bỏ {stat['drop']} · chưa rõ {stat['?']}" + (" (chạy thử)" if a.dry else ""))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

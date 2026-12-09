"""
tmdt_fill.py — BỔ SUNG TMĐT cho dự án đang theo dõi mà CHƯA CÓ (không curated / không LLM / không regex), từ tiêu đề tin đã gắn.

Claude (claude -p) đọc toàn bộ tiêu đề tin của dự án (có ngày, nguồn) → TMĐT CẢ DỰ ÁN (tỷ đồng) theo quyết định/chủ trương/công bố
của chủ đầu tư, kèm tiêu đề tin làm nguồn; không chắc thì null. KHÔNG lấy vốn một hạng mục, vốn điều lệ, doanh số, dư nợ, giá bán.
Ghi tracker.tmdtLLM + tmdtLLMSrc (cùng trường apply_pace_llm dùng; step5 ưu tiên curated/báo cáo trước).

  python tmdt_fill.py                 # mọi dự án thiếu TMĐT có ≥ 10 tin
  python tmdt_fill.py --only 1388,1384 --dry
"""
import argparse
import json
import os
import re
import subprocess
import sys

from pymongo import MongoClient

from lib_db import mongo_uri

PROMPT = """Bạn là chuyên viên đầu tư hạ tầng và bất động sản Việt Nam. Đầu vào (stdin) là JSON {tid: {name, news: [[ngày, nguồn, tiêu đề], ...]}}.
Với MỖI dự án, tìm TỔNG MỨC ĐẦU TƯ (TMĐT) CỦA CẢ DỰ ÁN đúng như tên (không phải dự án khác cùng địa phương, không phải một hạng mục/phân
khu/giai đoạn trừ khi tên dự án chính là giai đoạn đó), theo quyết định đầu tư / chủ trương / chủ đầu tư công bố, ghi trong tiêu đề tin.
KHÔNG lấy: vốn điều lệ, doanh thu/doanh số bán hàng, dư nợ, vốn vay một ngân hàng, tiền sử dụng đất, giá bán, giá trị một gói thầu.
Nhiều con số → lấy con số mới nhất cho toàn dự án (vd điều chỉnh tăng vốn). USD → quy đổi 25.000 đồng/USD và ghi rõ trong src.
Trả về DUY NHẤT JSON {"<tid>": {"tmdt": số tỷ đồng hoặc null, "src": "<ngày> · <tiêu đề tin làm căn cứ>", "why": "≤20 chữ"}} cho MỌI tid."""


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
    ap.add_argument("--only", default="")
    ap.add_argument("--min-news", type=int, default=10)
    ap.add_argument("--batch", type=int, default=6)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    db = MongoClient(mongo_uri())["dc_commodity"]
    trk, nf = db["Infra_Project_Tracker"], db["Infra_Newsflow"]
    act = {d["tid"] for d in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if d.get("tid")}
    q = {"_key": "project", "id": {"$in": list(act)}}
    if a.only:
        q["id"] = {"$in": [int(x) for x in a.only.split(",") if x.strip()]}
    cand = [d for d in trk.find(q, {"id": 1, "name": 1, "tmdt": 1, "tmdtLLM": 1, "tmdtAuto": 1, "status": 1})
            if not (d.get("tmdt") or d.get("tmdtLLM") or d.get("tmdtAuto")) and d.get("status") != "đã hủy"]
    bundle = {}
    for d in cand:
        news = [[n.get("date", ""), (n.get("source") or "").replace("gnews:", ""), n.get("title", "")]
                for n in nf.find({"projects": d["id"]}, {"date": 1, "source": 1, "title": 1}).sort("date", -1)]
        if len(news) >= (1 if a.only else a.min_news):
            bundle[str(d["id"])] = {"name": d.get("name"), "news": news[:120]}
    print(f"Thiếu TMĐT: {len(cand)} dự án · đủ tin để hỏi: {len(bundle)}", flush=True)
    ks, n_ok = list(bundle), 0
    for i in range(0, len(ks), a.batch):
        res = ask({k: bundle[k] for k in ks[i:i + a.batch]})
        for k in ks[i:i + a.batch]:
            v = res.get(k) or {}
            tm = v.get("tmdt")
            try:
                tm = float(tm) if tm not in (None, "", "null") else None
            except Exception:
                tm = None
            print(f"  {k:>5} {bundle[k]['name'][:48]:48} → {('%s tỷ' % f'{tm:,.0f}') if tm else '—':>14}  {(v.get('src') or '')[:90]}")
            if tm and tm >= 50 and not a.dry:
                trk.update_one({"_key": "project", "id": int(k)}, {"$set": {"tmdtLLM": tm, "tmdtLLMSrc": (v.get("src") or "").strip()}})
                n_ok += 1
    print(f"Ghi TMĐT: {n_ok} dự án")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

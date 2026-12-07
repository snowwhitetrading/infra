"""
rewrite_why.py — Viết lại NHẬN XÉT TIẾN ĐỘ (paceWhyLLM) của các dự án theo hướng dẫn "LÝ DO" mới trong
pace_agent_prompt.txt: một nhận xét duy nhất gộp tin + vệ tinh (phân khu/dọc tuyến) + thước phim + giải ngân,
nói rõ từng hạng mục đang ở đâu. KHÔNG chấm lại nhịp độ/%: giữ nguyên paceLLM, paceProgress, chỉ thay câu nhận xét.

Dùng Claude Code CLI (`claude -p`, gói Pro/Max) như run_pace.sh.
  python rewrite_why.py                 # mọi dự án có tin
  python rewrite_why.py --only 11,12    # vài dự án
  python rewrite_why.py --dry           # chỉ in, không ghi DB
"""
import argparse
import json
import os
import re
import subprocess
import sys

from pymongo import MongoClient

import prepare_pace_bundles as PB
from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "why_batches")


def why_rules():
    s = open(os.path.join(HERE, "pace_agent_prompt.txt"), encoding="utf-8").read()
    i = s.index("   - LÝ DO (why)")
    j = s.index("   - VƯỚNG MẮC (blockers)")
    return s[i:j].strip()


PROMPT = """Bạn là chuyên gia theo dõi tiến độ dự án hạ tầng, bất động sản Việt Nam. Đầu vào (stdin) là JSON {tid: dữ liệu dự án}:
tin gần đây (news), hạng mục (items), mốc (marks), giải ngân (disbursement), ảnh vệ tinh (satellite, satellite_zones,
satellite_line), thước phim công trường theo tháng (footage), và "current" = kết luận nhịp độ + % hoàn thành ĐÃ CHẤM.

Việc DUY NHẤT: viết lại trường "why" cho từng dự án, GIỮ NGUYÊN kết luận trong "current" (không đổi nhãn, không đổi %).
Không bắt đầu bằng nhãn nhịp độ (nhãn đã hiện riêng). Tiếng Việt. Đúng khuôn nhiều dòng trong hướng dẫn (dùng \n trong chuỗi JSON).

{rules}

Trả về DUY NHẤT một object JSON {{"<tid>": "<why>", ...}}, không thêm chữ nào khác."""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    bpath = os.path.join(OUT, "bundles.json")
    PB.run(8, 24, bpath)
    B = json.load(open(bpath, encoding="utf-8"))
    c = MongoClient(mongo_uri())
    tr = c[PB.DB]["Infra_Project_Tracker"]
    cur = {str(d["id"]): d for d in tr.find({"_key": "project"},
                                            {"id": 1, "paceLLM": 1, "paceProgress": 1, "status": 1})}
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    tids = [t for t in B if (not only or t in only) and (cur.get(t) or {}).get("paceLLM")]
    for t in tids:
        d = cur[t]
        B[t]["current"] = {"pace": d.get("paceLLM"), "progress": d.get("paceProgress")}
    print(f"Viết lại nhận xét: {len(tids)} dự án")
    prompt = PROMPT.replace("{rules}", why_rules()).replace("{{", "{").replace("}}", "}")
    done = {}
    for n, i in enumerate(range(0, len(tids), a.batch)):
        part = {t: B[t] for t in tids[i:i + a.batch]}
        raw = os.path.join(OUT, f"raw_{n}.txt")
        if os.path.exists(raw) and os.path.getsize(raw) > 50:       # chạy lại: dùng kết quả lô đã có
            txt = open(raw, encoding="utf-8").read()
        else:
            r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                               input="HƯỚNG DẪN:\n" + prompt + "\n\nDỮ LIỆU:\n" + json.dumps(part, ensure_ascii=False),
                               capture_output=True, text=True, encoding="utf-8", shell=(os.name == "nt"))
            txt = r.stdout
            open(raw, "w", encoding="utf-8").write(txt)
        m = re.search(r"\{.*\}", txt, re.S)
        try:
            got = json.loads(m.group(0)) if m else {}
        except Exception:
            got = {}
        got = {k: v.strip() for k, v in got.items() if k in part and isinstance(v, str) and len(v.strip()) > 40}
        done.update(got)
        print(f"  lô {n}: {len(got)}/{len(part)}", flush=True)
    json.dump(done, open(os.path.join(OUT, "why.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if a.dry:
        for t, w in list(done.items())[:5]:
            print(t, w)
        return
    for t, w in done.items():
        tr.update_one({"_key": "project", "id": int(t)}, {"$set": {"paceWhyLLM": w}})
    print(f"Đã ghi {len(done)} nhận xét.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

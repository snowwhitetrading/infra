# -*- coding: utf-8 -*-
"""
video_series_batch.py — chạy chuỗi tiến độ theo tháng (video_series_demo.py) cho nhiều dự án chaebol.

  python video_series_batch.py --from 2026-06 --to 2026-11              # toàn bộ dự án chaebol có video
  python video_series_batch.py --ids 1296,1308 --from 2026-06 --to 2026-11

Mỗi dự án × mỗi tháng tốn ~101 đơn vị hạn mức YouTube Data API (10.000/ngày → ~15 dự án × 6 tháng).
Tháng đã có kết quả được bỏ qua; hết hạn mức thì dừng, chạy lại hôm sau sẽ làm tiếp.
"""
import argparse
import os
import re
import subprocess
import sys

from dotenv import load_dotenv
from pymongo import MongoClient

import tracker as T

load_dotenv()

# thứ tự ưu tiên: dự án lớn / nhiều video trước
PRIORITY = [1297, 1296, 1308, 1306, 1280, 88, 9, 236, 79, 11, 1314, 2, 1, 184, 1304, 65]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="frm", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--ids", help="chỉ chạy các id này (mặc định: mọi dự án chaebol có video tháng gần nhất)")
    args = ap.parse_args()

    m = MongoClient(os.getenv("MONGODB_URI"))
    projects = {p["pid"]: p for p in T.load_chaebol_projects(m)}
    if args.ids:
        ids = [int(x) for x in args.ids.split(",")]
    else:
        have_video = {d["pid"] for d in m["dc_commodity"]["Infra_Tracker_Video"].find(
            {"pid": {"$in": list(projects)}, "video_urls.0": {"$exists": True}}, {"pid": 1})}
        ids = [i for i in PRIORITY if i in have_video] + sorted(have_video - set(PRIORITY))
    m.close()

    for n, pid in enumerate(ids, 1):
        p = projects.get(pid)
        if not p:
            continue
        q = (p.get("yt_queries") or [re.sub(r"\s*mới nhất youtube$", "", p["search_query"])])[0]
        print(f"\n##### [{n}/{len(ids)}] {pid} {p['project_name']}", flush=True)
        r = subprocess.run([sys.executable, "-u", "video_series_demo.py", "--pid", str(pid),
                            "--name", p["project_name"], "--query", q, "--from", args.frm, "--to", args.to])
        if r.returncode == 3:
            print("\nHết hạn mức YouTube Data API hôm nay — dừng. Chạy lại lệnh này ngày mai để làm tiếp.")
            return
    print("\nXong tất cả.")


if __name__ == "__main__":
    main()

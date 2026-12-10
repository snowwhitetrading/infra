"""Danh sách DỰ ÁN QUAN TRỌNG — nguồn duy nhất (important_projects.json + quy tắc).
Quy tắc: đang thi công, TMĐT > min_tmdt, và (thuộc tập đoàn HOẶC trong 'state'); 'include' luôn vào, 'exclude' luôn ra.
Dùng: tracker.py (thước phim), ranh quy hoạch, vệ tinh. Chạy `python important_projects.py` để xem danh sách."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def cfg():
    return json.load(open(os.path.join(HERE, "important_projects.json"), encoding="utf-8"))


def projects(mongo):
    """[{pid, project_name, group, ...}] — dùng chung bộ nạp của tracker (đã áp quy tắc + include/exclude)."""
    import tracker
    out = {}
    for st in (False, True):
        for p in tracker.load_chaebol_projects(mongo, state=st):
            out.setdefault(p["pid"], p)
    return list(out.values())


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    from pymongo import MongoClient
    from lib_db import mongo_uri
    ps = projects(MongoClient(mongo_uri()))
    by = {}
    for p in ps:
        by.setdefault(p["group"], []).append(p)
    print(f"{len(ps)} dự án quan trọng")
    for g in sorted(by):
        print(f"\n{g} ({len(by[g])})")
        for p in sorted(by[g], key=lambda p: p["pid"]):
            print(f"  {p['pid']:>5}  {p['project_name']}")

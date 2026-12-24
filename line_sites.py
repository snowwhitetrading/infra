# -*- coding: utf-8 -*-
"""
line_sites.py — Điểm chụp ảnh vệ tinh CÁCH ĐỀU dọc tuyến cho dự án dạng tuyến (cao tốc, quốc lộ, vành đai,
đường sắt, metro). Một ảnh ở "điểm giữa tuyến" không nói được gì về tuyến dài vài chục km, nên mỗi tuyến lấy
một ảnh mỗi STEP km dọc theo hình tuyến.

Hình tuyến lấy từ đúng các nguồn bản đồ đang dùng: Cafeland_Lines (khớp tên qua alias registry), OSM_Infra
và Cafeland_Metro (đã gắn tid). Nhiều đoạn rời của cùng một dự án được nối theo thứ tự gần nhau nhất.

  python line_sites.py --stats             # thống kê: số tuyến, tổng km, số điểm theo từng bước
  python line_sites.py --step 5            # in danh sách điểm (dùng trong export_line_satellite.py)
"""
import argparse
import math

from pymongo import MongoClient

from lib_db import mongo_uri

LINE_STATUS = {"thi công", "giải phóng mặt bằng"}          # chỉ tuyến đang làm; tuyến chưa khởi công chưa có gì để xem


def dist_km(a, b):
    return math.hypot((a[0] - b[0]) * 111.0, (a[1] - b[1]) * 111.0 * math.cos(math.radians(a[0])))


def _len(seg):
    return sum(dist_km(a, b) for a, b in zip(seg, seg[1:]))


def chain(segs):
    """Nối các đoạn rời thành một chuỗi theo kiểu tham lam: bắt đầu từ đoạn dài nhất, lần lượt gắn đoạn có đầu
    gần đuôi chuỗi nhất (đảo chiều nếu cần). Trả danh sách đoạn đã xếp thứ tự + chiều."""
    segs = [s for s in segs if len(s) > 1]
    if not segs:
        return []
    segs = sorted(segs, key=_len, reverse=True)
    # điểm xuất phát: một đầu của đoạn nằm xa trọng tâm nhất → chuỗi chạy từ đầu này tới đầu kia của tuyến
    cx = sum(p[0] for s in segs for p in s) / sum(len(s) for s in segs)
    cy = sum(p[1] for s in segs for p in s) / sum(len(s) for s in segs)
    ends = [(dist_km(s[0], (cx, cy)), i, 0) for i, s in enumerate(segs)] + [(dist_km(s[-1], (cx, cy)), i, 1) for i, s in enumerate(segs)]
    _, i0, e0 = max(ends)
    cur = segs[i0] if e0 == 0 else segs[i0][::-1]
    out, left = [cur], [s for j, s in enumerate(segs) if j != i0]
    while left:
        tail = out[-1][-1]
        j, rev, d = min(((j, r, dist_km(tail, s[-1] if r else s[0])) for j, s in enumerate(left) for r in (0, 1)), key=lambda x: x[2])
        s = left.pop(j)
        out.append(s[::-1] if rev else s)
    return out


def dedupe(segs, tol_km=0.15):
    """Bỏ đoạn gần như trùng một đoạn dài hơn (hai chiều ray/hai làn vẽ thành hai way): đoạn nào có ≥80% số điểm
    nằm cách một đoạn đã giữ < tol_km thì bỏ."""
    keep = []
    for s in sorted(segs, key=_len, reverse=True):
        pts = [p for k in keep for p in k[::3]]
        if pts:
            near = sum(1 for p in s if any(dist_km(p, q) < tol_km for q in pts))
            if near >= 0.8 * len(s):
                continue
        keep.append(s)
    return keep


def sample(segs, step):
    """Điểm cách đều `step` km dọc chuỗi đoạn (tính theo chiều dài cộng dồn, bỏ khoảng hở giữa các đoạn)."""
    pts, acc, nxt, total = [], 0.0, step / 2.0, sum(_len(s) for s in segs)
    if total < step:                                          # tuyến ngắn hơn một bước → một điểm ở giữa
        nxt = total / 2.0
    for s in segs:
        for a, b in zip(s, s[1:]):
            d = dist_km(a, b)
            while d > 0 and nxt <= acc + d:
                t = (nxt - acc) / d
                pts.append((round(a[0] + t * (b[0] - a[0]), 5), round(a[1] + t * (b[1] - a[1]), 5), round(nxt, 1)))
                nxt += step
            acc += d
    return pts, total


def tracked_lines(client, statuses=LINE_STATUS):
    """{tid: {'name','status','segs':[...]}} cho dự án dạng tuyến đang theo dõi có hình tuyến."""
    from lib_projects import build_alias_regex, pid2tid
    db = client["dc_commodity"]
    trk = {d["id"]: d for d in db["Infra_Project_Tracker"].find(
        {"_key": "project"}, {"_id": 0, "id": 1, "name": 1, "status": 1, "kind": 1})}
    arx, p2t = build_alias_regex(), pid2tid()
    rx = [(r, p2t[pid]) for pid, r in arx.items() if pid in p2t and p2t[pid] in trk]
    # hình tuyến OSM đánh dấu prefer = đã đối chiếu là đúng đường đang thi công → không trộn hình Cafeland (có tuyến lệch vài km)
    prefer = set(db["OSM_Infra"].distinct("tid", {"prefer": True}))
    out = {}

    def add(tid, seg):
        if tid in trk and len(seg) > 1:
            out.setdefault(tid, []).append([[float(p[0]), float(p[1])] for p in seg])
    for d in db["Cafeland_Lines"].find({"coords.1": {"$exists": True}}, {"_id": 0, "title": 1, "coords": 1}):
        t = d.get("title") or ""
        tid = next((tid for r, tid in rx if r.search(t)), None)
        if tid and tid not in prefer:
            add(tid, d["coords"])
    for col in ("OSM_Infra", "Cafeland_Metro"):
        for d in db[col].find({"tid": {"$ne": None}}, {"_id": 0, "tid": 1, "segments": 1}):
            for seg in d.get("segments", []):
                add(d["tid"], seg)
    res = {}
    for tid, segs in out.items():
        p = trk[tid]
        if p.get("kind") == "township" or (statuses and p.get("status") not in statuses):
            continue
        segs = chain(dedupe(segs))
        if segs:
            res[tid] = {"name": p["name"], "status": p.get("status"), "segs": segs}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=float, default=5.0)
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--all-status", action="store_true")
    a = ap.parse_args()
    L = tracked_lines(MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000), None if a.all_status else LINE_STATUS)
    tot = sum(sum(_len(s) for s in v["segs"]) for v in L.values())
    print(f"{len(L)} tuyến có hình, tổng {tot:.0f} km")
    if a.stats:
        for st in (3, 5, 8, 10):
            n = sum(len(sample(v["segs"], st)[0]) for v in L.values())
            print(f"  cách {st} km: {n} điểm chụp")
    for tid, v in sorted(L.items(), key=lambda x: -sum(_len(s) for s in x[1]["segs"])):
        pts, total = sample(v["segs"], a.step)
        print(f"  {tid:>5} {total:6.1f} km  {len(v['segs']):>2} đoạn  {len(pts):>3} điểm  [{v['status']}] {v['name'][:60]}")


if __name__ == "__main__":
    main()

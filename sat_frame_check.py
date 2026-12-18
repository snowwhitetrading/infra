"""
sat_frame_check.py — TỰ SOÁT KHUNG ẢNH VỆ TINH (user 18/12/2026: "Thêm bước soát", sau lỗi khung cầu Trần Hưng Đạo lệch).
Khung vệ tinh dự án mới do media_onboard.py / seed đặt theo toạ độ Claude tra web → thỉnh thoảng lệch (thấy công trình khác,
công trường nằm sát mép, khung quá hẹp so với dự án).

Mỗi khung (registry lat/lon/sat_radius_km) MỚI hoặc VỪA ĐỔI — tức chưa có dấu `frame_check` khớp đúng khung hiện tại:
  Claude XEM ảnh mới nhất (Read ảnh) + thông tin dự án (+ tuyến trên bản đồ nếu có) + WebSearch khi cần →
  phán: ok | move (toạ độ tâm + bán kính mới) | unknown (chưa thi công / không đủ căn cứ).
  move (tin cậy cao/vừa, trong Việt Nam, dời ≤ 60 km) → ghi registry, xoá ảnh cũ + dòng manifest, xuất lại 13 tháng gần nhất.
  Ghi `frame_check` = {lat, lon, r, verdict, why, at} → khung đã soát không soát lại cho tới khi khung đổi
  (khung vừa dời sẽ được soát lại ở lượt sau, nên tự hội tụ).
Claude phán, không dùng luật cứng (xem qa_crosscheck). 11 site cũ chỉnh tay (LEGACY_TID) không động tới.
Chạy trong satellite.yml ngay sau bước Export (ngày 1 hằng tháng).

  python sat_frame_check.py [--max 25] [--dry] [--tids 184,72] [--seed]
  --seed: đánh dấu mọi khung hiện có là đã soát (dùng 1 lần — các khung đã được rà tay/agent 12/2026).
"""
import argparse
import csv
import datetime as dt
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys

from pymongo import MongoClient

from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
SHELL = os.name == "nt"
EXPORT = os.path.join(HERE, "satellite_export")
MANIFEST = os.path.join(EXPORT, "manifest.csv")
LEGACY = set(range(1, 12))

PROMPT = """Bạn soát KHUNG ẢNH VỆ TINH của một dự án hạ tầng/BĐS Việt Nam trên web theo dõi dự án.
Mục tiêu của khung: nhìn TỔNG QUAN được dự án — công trường/công trình chính (cầu thì đoạn vượt sông, sân bay thì đường băng + nhà ga,
cảng thì bến, khu đô thị thì khu đất, tuyến dài thì một đoạn tiêu biểu đang thi công) nằm GẦN GIỮA khung, không cắt mất, không bị
công trình khác (cầu/sân bay lân cận) chiếm chỗ.

DỰ ÁN: {name}
LOẠI: {cat} · ĐỊA PHƯƠNG: {loc} · TÌNH TRẠNG: {status}
GHI CHÚ: {note}
KHUNG HIỆN TẠI: tâm {lat:.5f}, {lon:.5f} · nửa cạnh {r} km (ảnh vuông {side} km × {side} km, Bắc ở trên).
  Mép khung: vĩ độ {la0:.4f} → {la1:.4f}, kinh độ {lo0:.4f} → {lo1:.4f}.
{line}
ẢNH MỚI NHẤT ({month}): {img}
Dùng Read để XEM ảnh này. Đối chiếu với vị trí thật của dự án (WebSearch: quyết định quy hoạch, bản đồ, tin thi công) nếu cần.
Lưu ý: dự án CHƯA KHỞI CÔNG thì ảnh chỉ thấy đất/sông/ruộng là bình thường — chỉ cần khung đặt đúng khu đất dự kiến.

Trả về DUY NHẤT JSON:
{{"verdict": "ok"|"move"|"unknown", "lat": số, "lon": số, "radius_km": số, "conf": "cao"|"vừa"|"thấp", "why": "1–2 câu: thấy gì trong ảnh, vì sao"}}
- ok: khung đạt mục tiêu (lat/lon/radius_km = khung hiện tại).
- move: khung lệch/hẹp/rộng quá → toạ độ tâm + nửa cạnh (0,8–5 km) MỚI sao cho công trình chính nằm gần giữa và thấy tổng quan.
  Ước toạ độ từ vị trí công trình nhìn thấy trong ảnh (theo mép khung ở trên) hoặc từ nguồn web.
- unknown: không đủ căn cứ để nói đúng/sai."""


def claude(prompt, timeout=900):
    cmd = ["claude", "-p", "Làm đúng theo HƯỚNG DẪN trong stdin.", "--output-format", "text", "--allowedTools", "Read,WebSearch"]
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", shell=SHELL,
                           timeout=timeout, cwd=HERE)
        return r.stdout or ""
    except Exception as e:
        print("  ! claude:", e)
        return ""


def _json(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except Exception:
        return {}


def _key(r):
    return [round(float(r["lat"]), 5), round(float(r["lon"]), 5), round(float(r.get("sat_radius_km") or 1.0), 2)]


def _checked(r):
    fc = r.get("frame_check") or {}
    return [fc.get("lat"), fc.get("lon"), fc.get("r")] == _key(r)


def _latest_img(site):
    fs = sorted(glob.glob(os.path.join(EXPORT, site, "*_OK.jpg")) + glob.glob(os.path.join(EXPORT, site, "*_CLOUDY.jpg")))
    ok = [f for f in fs if f.endswith("_OK.jpg")]
    f = (ok or fs or [None])[-1]
    return f, (os.path.basename(f)[:7] if f else "")


def _line_txt(r):
    g = r.get("geo") or {}
    c = g.get("coords") or []
    if g.get("type") not in ("line", "multiline") or not c:
        return ""
    pts = [p for x in c for p in x] if isinstance(c[0][0], (list, tuple)) else c
    if len(pts) < 3:
        return ""
    las, los = [p[0] for p in pts], [p[1] for p in pts]
    return (f"TUYẾN TRÊN BẢN ĐỒ (có thể thô): {len(pts)} điểm, từ {pts[0][0]:.4f},{pts[0][1]:.4f} đến {pts[-1][0]:.4f},{pts[-1][1]:.4f}; "
            f"bao vĩ {min(las):.4f}–{max(las):.4f}, kinh {min(los):.4f}–{max(los):.4f}.")


def _dist_km(a, b, c, d):
    return math.hypot((a - c) * 111, (b - d) * 111 * math.cos(math.radians(a)))


def reexport(site):
    shutil.rmtree(os.path.join(EXPORT, site), ignore_errors=True)
    if os.path.exists(MANIFEST):
        rows = list(csv.DictReader(open(MANIFEST, encoding="utf-8")))
        if rows:
            keep = [x for x in rows if x.get("site_key") != site]
            with open(MANIFEST, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(keep)
    today = dt.date.today().replace(day=1)
    start = (today - dt.timedelta(days=380)).strftime("%Y-%m")
    subprocess.run([sys.executable, "export_satellite.py", "--projects", site, "--from", start], cwd=HERE, timeout=1800)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=25, help="tối đa số khung mỗi lượt")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--tids", help="chỉ các tid này (CSV), soát lại kể cả khi đã soát")
    ap.add_argument("--seed", action="store_true", help="đánh dấu mọi khung hiện có là đã soát")
    a = ap.parse_args()
    db = MongoClient(mongo_uri())["dc_commodity"]
    reg, trk = db["Infra_Projects_Registry"], db["Infra_Project_Tracker"]
    ids = (trk.find_one({"_key": "site_index"}) or {}).get("ids") or []
    ids = set(json.loads(ids) if isinstance(ids, str) else ids)
    prof = {d["id"]: d for d in trk.find({"_key": "project"}, {"id": 1, "name": 1, "loc": 1, "status": 1, "note": 1})}
    q = {"active": True, "lat": {"$ne": None}, "tid": {"$in": list(ids)}}
    now = dt.datetime.now(dt.timezone.utc)

    if a.seed:
        n = 0
        for r in reg.find(q):
            if not _checked(r):
                k = _key(r)
                reg.update_one({"_id": r["_id"]}, {"$set": {"frame_check": {"lat": k[0], "lon": k[1], "r": k[2], "verdict": "seed", "at": now}}})
                n += 1
        print(f"Đánh dấu đã soát: {n} khung")
        return

    want = {int(x) for x in a.tids.split(",")} if a.tids else None
    todo = [r for r in reg.find(q).sort("tid", -1)
            if r["tid"] not in LEGACY and (r["tid"] in want if want else not _checked(r))][:a.max]
    print(f"Khung cần soát: {len(todo)}", flush=True)
    moved = 0
    for r in todo:
        t, site = r["tid"], r["id"]
        img, month = _latest_img(site)
        if not img:
            print(f"  · {t} {site}: chưa có ảnh — để lượt sau")
            continue
        p = prof.get(t, {})
        lat, lon, rad = _key(r)
        dla, dlo = rad / 111, rad / (111 * math.cos(math.radians(lat)))
        v = _json(claude(PROMPT.format(
            name=p.get("name") or r.get("display_name") or r.get("name"), cat=r.get("category") or "", loc=p.get("loc") or r.get("location") or "",
            status=p.get("status") or "", note=(p.get("note") or "")[:400], lat=lat, lon=lon, r=rad, side=round(2 * rad, 1),
            la0=lat - dla, la1=lat + dla, lo0=lon - dlo, lo1=lon + dlo, line=_line_txt(r), month=month,
            img=os.path.relpath(img, HERE).replace("\\", "/"))))
        verdict, why = v.get("verdict") or "unknown", (v.get("why") or "")[:300]
        fc = {"lat": lat, "lon": lon, "r": rad, "verdict": verdict, "why": why, "img": month, "at": now}
        if verdict == "move":
            try:
                nla, nlo, nr = float(v["lat"]), float(v["lon"]), float(v.get("radius_km") or rad)
            except Exception:
                nla = None
            nr = min(5.0, max(0.8, nr)) if nla is not None else rad
            if (nla is None or v.get("conf") not in ("cao", "vừa") or not (8 <= nla <= 23.5 and 102 <= nlo <= 110)
                    or _dist_km(lat, lon, nla, nlo) > 60):
                print(f"  ? {t} {site}: đề xuất dời chưa đủ tin cậy ({v.get('conf')}) — giữ khung · {why[:120]}")
                fc["verdict"] = "move_rejected"
            else:
                print(f"  → {t} {site}: dời {lat:.4f},{lon:.4f} r{rad} → {nla:.4f},{nlo:.4f} r{nr} · {why[:140]}", flush=True)
                if not a.dry:
                    reg.update_one({"_id": r["_id"]}, {"$set": {"lat": round(nla, 5), "lon": round(nlo, 5), "sat_radius_km": round(nr, 2),
                                                                "sat_px": max(320, min(900, round(2 * nr * 100))),
                                                                "frame_prev": {"lat": lat, "lon": lon, "r": rad, "at": now, "why": why}},
                                                       "$unset": {"frame_check": ""}})   # khung mới → lượt sau soát lại
                    reexport(site)
                moved += 1
                continue
        else:
            print(f"  {'✓' if verdict == 'ok' else '·'} {t} {site}: {verdict} · {why[:140]}")
        if not a.dry:
            reg.update_one({"_id": r["_id"]}, {"$set": {"frame_check": fc}})
    print(f"Đã soát {len(todo)} khung · dời {moved}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

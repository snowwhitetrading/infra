# -*- coding: utf-8 -*-
"""
build_re_site.py — Dữ liệu phần BẤT ĐỘNG SẢN của trang chung (build() → const RE trong vn-infra-tracker.template.html,
do step5_build_site.py gọi) từ cơ sở dữ liệu dc_realestate. Trang bds/ riêng đã gộp vào trang chung (nút "Lĩnh vực");
chạy file này chỉ ghi bds/index.html chuyển hướng sang ../#s=re cho các đường dẫn cũ.

CHỈ dùng dữ liệu có nguồn công khai / công bố của doanh nghiệp:
  RE_Project_Price_History_Clean  giá rao bán, giá thuê theo dự án (batdongsan.com.vn)
  RE_Project_Listing_Counts       số tin rao bán đang hoạt động theo ngày
  RE_Company_Presales_Quarterly   doanh số bán hàng theo quý (công bố IR của doanh nghiệp)
  RE_News_Collection_*            tóm tắt tin thị trường hằng ngày / hằng tuần
KHÔNG đưa lên trang (trang công khai): mô hình định giá RNAV, giá mục tiêu, NPV, tên chuyên viên.

  python build_re_site.py --out dist/bds/index.html     # trang chuyển hướng
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import unicodedata
from collections import defaultdict

from pymongo import MongoClient

from lib_db import mongo_uri

HERE = os.path.dirname(os.path.abspath(__file__))
NQ, NLIST = 12, 26          # số quý giá giữ lại · số điểm tin rao (theo tuần)
# Cùng một dự án nhưng bảng giá và bảng tin rao đặt tên khác nhau → gộp về một tên (chỉ các cặp chắc chắn).
CANON = {"VHM Grand Park": "Vinhomes Grand Park", "VHM Smart City": "Vinhomes Smart City",
         "VHM OCP1": "Vinhomes Ocean Park Gia Lâm", "VHM Royal City": "Vinhomes Royal City", "Royal City": "Vinhomes Royal City",
         "Global City": "The Global City", "Akari City Nam Long": "Akari City",
         "Khu đô thị Vạn Phúc City": "Vạn Phúc City", "Vinhomes Wonder City": "Vinhomes Wonder City Đan Phượng"}
_canon = lambda n: CANON.get(n, n)


def _qkey(k):
    """'2026-Q3' → (2026,3) · '2026-10' → (2026,4). None nếu không đọc được."""
    m = re.match(r"(\d{4})-Q(\d)$", k or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"(\d{4})-(\d{2})$", k or "")
    if m:
        return int(m.group(1)), (int(m.group(2)) - 1) // 3 + 1
    return None


def price_series(R):
    """{dự án: {dev,ticker,city, sale:[[quý,avg,min,max]], rent:[[quý,avg]]}} — theo QUÝ.
    Có dòng quý thì dùng dòng quý; quý nào chỉ có số tháng thì lấy trung bình các tháng trong quý."""
    P = {}
    acc = defaultdict(lambda: {"q": {}, "m": defaultdict(list)})
    for x in R["RE_Project_Price_History_Clean"].find(
            {"price_avg": {"$ne": None}},
            {"_id": 0, "project": 1, "developer": 1, "ticker": 1, "city": 1, "deal_type": 1, "frequency": 1,
             "period_key": 1, "price_min": 1, "price_avg": 1, "price_max": 1}):
        qk = _qkey(x.get("period_key"))
        if not qk or not x.get("project") or x.get("deal_type") not in ("sale", "rent"):
            continue
        x["project"] = _canon(x["project"])
        p = P.setdefault(x["project"], {"dev": x.get("developer") or "", "ticker": x.get("ticker") or "", "city": x.get("city") or ""})
        for f, k in (("dev", "developer"), ("ticker", "ticker"), ("city", "city")):
            if not p[f] and x.get(k):
                p[f] = x[k]
        a = acc[(x["project"], x["deal_type"])]
        row = (x["price_avg"], x.get("price_min"), x.get("price_max"))
        if x.get("frequency") == "quarterly":
            a["q"][qk] = row
        else:
            a["m"][qk].append(row)
    for (name, deal), a in acc.items():
        ser = {}
        for qk, rows in a["m"].items():
            mins = [r[1] for r in rows if r[1] is not None]
            maxs = [r[2] for r in rows if r[2] is not None]
            ser[qk] = (sum(r[0] for r in rows) / len(rows), min(mins) if mins else None, max(maxs) if maxs else None)
        ser.update(a["q"])
        out = [[f"{y}-Q{q}", round(v[0], 1), v[1], v[2]] for (y, q), v in sorted(ser.items())][-NQ:]
        P[name][deal] = out if deal == "sale" else [[r[0], r[1]] for r in out]
    return P


def listing_series(R):
    """{dự án: {brand, prov, list:[[ngày, số tin]]}} — lấy mẫu theo tuần (điểm cuối luôn là ngày mới nhất)."""
    by = defaultdict(dict)
    meta = {}
    for x in R["RE_Project_Listing_Counts"].find(
            {"segment": "sale"}, {"_id": 0, "project": 1, "brand": 1, "province": 1, "snapshot_date": 1, "total_listings": 1}):
        if x.get("project") and x.get("snapshot_date") and x.get("total_listings") is not None:
            nm = _canon(x["project"])
            by[nm][x["snapshot_date"]] = x["total_listings"]
            meta.setdefault(nm, (x.get("brand") or "", x.get("province") or ""))
    out = {}
    for name, d in by.items():
        days = sorted(d)
        pick = days[::-1][::7][::-1]                     # mỗi 7 ngày, tính lùi từ ngày mới nhất
        out[name] = {"brand": meta[name][0], "prov": meta[name][1], "list": [[k, d[k]] for k in pick][-NLIST:]}
    return out


def presales(R):
    """Doanh số bán hàng: công ty theo quý {mã: [[kỳ, tỷ đồng, độ tin cậy]]} + dự án [{mã, dự án, kỳ, tỷ, tin cậy}]."""
    comp, proj = defaultdict(dict), []
    for x in R["RE_Company_Presales_Quarterly"].find(
            {"channel": "total", "basis": "quarterly", "value_vnd_bn": {"$ne": None}},
            {"_id": 0, "ticker": 1, "level": 1, "period_key": 1, "value_vnd_bn": 1, "confidence": 1, "project_name": 1}):
        if not x.get("ticker") or not re.match(r"\d{4}Q\d$", x.get("period_key") or ""):
            continue
        if x.get("level") == "company_total":
            comp[x["ticker"]][x["period_key"]] = [x["period_key"], round(x["value_vnd_bn"]), x.get("confidence") or ""]
        elif x.get("level") == "project" and x.get("project_name"):
            proj.append({"t": x["ticker"], "n": x["project_name"], "k": x["period_key"],
                         "v": round(x["value_vnd_bn"]), "c": x.get("confidence") or ""})
    return {t: [d[k] for k in sorted(d)][-12:] for t, d in comp.items()}, proj


def _texts(v, n=6):
    """Danh sách [{text, citations}] hoặc [str] → [{t, src:[{title,url,source}]}] gọn."""
    out = []
    for it in (v or [])[:n]:
        if isinstance(it, str):
            out.append({"t": it, "src": []})
        elif isinstance(it, dict):
            t = it.get("text") or it.get("theme") or it.get("description") or ""
            src = [{"title": (c.get("title") or "")[:140], "url": c.get("url") or "", "source": c.get("source") or ""}
                   for c in (it.get("citations") or [])[:3] if isinstance(c, dict) and c.get("url")]
            if t:
                out.append({"t": t, "src": src, "s": it.get("sentiment") or ""})
    return out


def news(R):
    daily = []
    for x in R["RE_News_Collection_Daily_Snapshot"].find(
            {"segment": {"$in": ["residential", "industrial", "construction"]}},
            {"_id": 0, "date": 1, "segment": 1, "headline": 1, "summary_narrative": 1, "sentiment": 1,
             "article_count": 1, "investment_signals": 1, "risk_events": 1}).sort("date", -1).limit(120):
        daily.append({"d": x.get("date"), "seg": x.get("segment"), "h": x.get("headline") or "",
                      "s": x.get("summary_narrative") or "", "tone": x.get("sentiment") or "", "n": x.get("article_count") or 0,
                      "sig": _texts(x.get("investment_signals"), 4), "risk": _texts(x.get("risk_events"), 3)})
    weekly = {}
    for seg in ("residential", "industrial", "construction"):
        w = R["RE_News_Collection_Weekly_Digest"].find_one({"segment": seg}, sort=[("week_of", -1)])
        if w:
            weekly[seg] = {"week": w.get("week_of"), "period": w.get("period") or "", "n": w.get("article_count") or 0,
                           "tone": w.get("sentiment") or "", "summary": w.get("summary") or "",
                           "price": _texts(w.get("price_signals")), "policy": _texts(w.get("policy_updates")),
                           "fin": _texts(w.get("financing_banking")), "gov": _texts(w.get("government_intention"))}
    return daily, weekly


# ---------------------------------------------------------------- vị trí + ảnh vệ tinh
def _n(s):
    t = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


_GEO_STOP = set("khu do thi du an chung cu can ho the kdt tai to hop moi phuc nha o va city".split())
# dải vĩ độ hợp lệ theo tỉnh/thành của dự án — chặn ghép nhầm sang dự án trùng tên ở vùng khác
_LAT_BAND = [(r"ha noi|hung yen|hai phong|bac ninh|quang ninh|vinh phuc|ha nam|thai nguyen", 20.2, 21.6),
             (r"hcm|ho chi minh|binh duong|vung tau|dong nai|long an|tay ninh", 10.2, 11.5),
             (r"da nang|quang nam", 15.4, 16.3), (r"khanh hoa", 11.6, 12.9)]


def _lat_ok(city, lat):
    c = _n(city)
    for rx, lo, hi in _LAT_BAND:
        if re.search(rx, c):
            return lo <= lat <= hi
    return True


def geo_match(client, projects, use_cache=True):
    """Gắn toạ độ cho dự án theo tên trên map.cafeland.vn (Infra_RealEstate). Chỉ nhận khi tên dự án nằm trọn
    trong tên Cafeland (≥2 từ đặc trưng) và vĩ độ hợp với tỉnh của dự án; không khớp thì để trống, KHÔNG đoán."""
    caf = [(_n(x.get("title")), x) for x in client["dc_commodity"]["Infra_RealEstate"].find(
        {"lat": {"$ne": None}}, {"_id": 0, "title": 1, "lat": 1, "lng": 1})]
    n = 0
    for p in projects:
        k = _n(p["n"]); kt = set(k.split()) - _GEO_STOP
        best = None
        for t, x in caf:
            if not _lat_ok(p.get("city"), x["lat"]):
                continue
            if t == k:
                best = (99, x); break
            tt = set(t.split())
            if len(kt) >= 2 and kt <= tt:
                sc = 2 - 0.01 * len(tt)                 # tên Cafeland càng ngắn càng sát
                if not best or sc > best[0]:
                    best = (sc, x)
        if best:
            p["lat"], p["lng"] = round(best[1]["lat"], 5), round(best[1]["lng"], 5); n += 1
    if use_cache:                                       # bù chỗ trống bằng kết quả geocode_re.py (chạy tay, lưu Infra_RE_Geo)
        cache = {d["n"]: d for d in client["dc_commodity"]["Infra_RE_Geo"].find({"lat": {"$ne": None}}, {"_id": 0, "n": 1, "lat": 1, "lng": 1})}
        for p in projects:
            g = cache.get(p["n"])
            if not p.get("lat") and g:
                p["lat"], p["lng"] = round(g["lat"], 5), round(g["lng"], 5); n += 1
    return n


import re_names as NM


def townships(client):
    """Khu đô thị đối ứng đang theo dõi ở trang hạ tầng (kind=township + Khu đô thị Olympic): tên, chủ đầu tư,
    quy mô vốn, toạ độ (registry, lấy từ đúng dự án trên Cafeland) và ảnh vệ tinh theo tháng (manifest)."""
    db = client["dc_commodity"]
    reg = {d["tid"]: d for d in db["Infra_Projects_Registry"].find({"tid": {"$ne": None}}, {"_id": 0, "tid": 1, "id": 1, "lat": 1, "lon": 1})}
    sat = {}
    mf = os.path.join(HERE, "satellite_export", "manifest.csv")
    if os.path.exists(mf):
        for r in csv.DictReader(open(mf, encoding="utf-8")):
            sat.setdefault(r["site_key"], []).append({"m": r["month"], "d": r["capture_date"], "f": r["file"],
                                                      "c": float(r["aoi_cloud_pct"] or 0), "ok": r["status"] == "OK"})
    out = []
    from step5_build_site import fetch_plan_zones
    zones = fetch_plan_zones()                     # ranh phân khu quy hoạch — cùng tệp plan_data với trang hạ tầng
    for d in db["Infra_Project_Tracker"].find({"_key": "project", "$or": [{"kind": "township"}, {"id": {"$in": [1280, 3]}}]},
                                              {"_id": 0, "id": 1, "name": 1, "loc": 1, "developer_groups": 1, "tmdt": 1, "status": 1,
                                               "planWin": 1, "paceWhyLLM": 1, "paceStage": 1,
                                               "satObs": 1, "satTrend": 1, "satLast": 1, "satConf": 1}):
        r = reg.get(d["id"], {})
        imgs = sorted(sat.get(r.get("id"), []), key=lambda x: x["m"])
        out.append({"id": d["id"], "n": NM.town_name(d["id"], d["name"]), "loc": d.get("loc") or "", "dev": ", ".join(d.get("developer_groups") or []) or "Vingroup",
                    "tmdt": d.get("tmdt"), "win": [(d.get("planWin") or {}).get("from"), (d.get("planWin") or {}).get("to")],
                    "stage": d.get("paceStage") or "", "why": d.get("paceWhyLLM") or "", "st": d.get("status") or "",
                    "lat": r.get("lat"), "lng": r.get("lon"), "sat": imgs,
                    "so": d.get("satObs") or "", "str": d.get("satTrend") or "", "sl": d.get("satLast") or "", "sc": d.get("satConf") or ""})
        out[-1]["g"] = NM.group_of(out[-1]["dev"])
        if d["id"] in NM.TOWN_PN:
            out[-1]["pn"] = NM.TOWN_PN[d["id"]]
        if d["id"] in zones:
            out[-1]["pz"] = zones[d["id"]]
    out.sort(key=lambda x: -(x["tmdt"] or 0))
    return out


# ---------------------------------------------------------------- ảnh vệ tinh: dự án ĐANG TRIỂN KHAI theo Cafeland
# Danh sách khung ảnh lấy thẳng từ map.cafeland.vn (Infra_RealEstate) — mọi loại hình, kể cả khu/cụm công nghiệp.
# "Đang triển khai" theo tình trạng của Cafeland: nhà ở = "Sắp mở bán" + "Đang mở bán"; khu công nghiệp =
# "Đang triển khai". Loại: "Đã bàn giao", "Đang hoạt động" (xong rồi) và "Kế hoạch" (chưa làm).
# Lưu ý: "Đang mở bán" trên Cafeland có lẫn dự án đã xây xong còn hàng bán — trang ghi rõ điều này.
CAF_DEV = {"khu_cong_nghiep": {"Đang triển khai"}}
CAF_DEV_DEFAULT = {"Sắp mở bán", "Đang mở bán"}
_CAF_RADIUS = {"khu_do_thi": 1.5, "khu_cong_nghiep": 1.5, "bat_dong_san_nghi_duong": 1.2}     # km; còn lại 0.8
_CAF_ORDER = ["khu_do_thi", "khu_cong_nghiep", "bat_dong_san_nghi_duong", "dat_nen_du_an", "nha_pho_biet_thu",
              "nha_o_xa_hoi", "can_ho_chung_cu", "loai_hinh_khac"]


def _near(a, b, m=350):
    return ((a[0] - b[0]) * 111000) ** 2 + ((a[1] - b[1]) * 105000) ** 2 <= m * m


def _caf_title(t):
    """Tên gọn: bỏ đuôi mô tả sau dấu hai chấm ("Khu đô thị Hưng Long: Dự án khu đô thị tại TP.HCM")."""
    return NM.caf_title(t)


def sat_sites(client):
    """Khung ảnh vệ tinh cho dự án đang triển khai trên Cafeland. Dự án nằm sát một khung đã có (≤ 350 m) thì dùng
    chung ảnh (members) — không xuất trùng. Khu lớn (khu đô thị, khu công nghiệp) xếp trước để làm khung chủ."""
    rows = []
    for d in client["dc_commodity"]["Infra_RealEstate"].find(
            {"lat": {"$ne": None}, "lng": {"$ne": None}},
            {"_id": 0, "caf_id": 1, "title": 1, "lat": 1, "lng": 1, "type_name": 1, "status_name": 1, "city": 1, "company": 1}):
        tp = d.get("type_name") or "loai_hinh_khac"
        if d.get("status_name") not in CAF_DEV.get(tp, CAF_DEV_DEFAULT) or not d.get("caf_id"):
            continue
        if not (8.0 <= d["lat"] <= 23.5 and 102.0 <= d["lng"] <= 110.0):
            continue
        rows.append((_CAF_ORDER.index(tp) if tp in _CAF_ORDER else 9, d["caf_id"], tp, d))
    rows.sort(key=lambda x: (x[0], x[1]))
    sites, grid = [], {}
    for _, cid, tp, d in rows:
        name = _caf_title(d.get("title"))
        rad = _CAF_RADIUS.get(tp, 0.8)
        if tp == "khu_cong_nghiep" and _n(name).startswith("cum"):
            rad = 1.0                                       # cụm công nghiệp nhỏ hơn khu công nghiệp
        gk = (int(d["lat"] * 200), int(d["lng"] * 200))     # ô lưới ~550 m để tìm khung kề bên cho nhanh
        host = None
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                for s in grid.get((gk[0] + a, gk[1] + b), ()):
                    if _near((d["lat"], d["lng"]), (s["lat"], s["lon"])):
                        host = s; break
        if host:
            host["members"].append(name)
            continue
        s = {"key": f"cf{cid}", "name": name, "tp": tp, "stt": d.get("status_name") or "", "city": d.get("city") or "",
             "dev": (d.get("company") or "").strip(), "lat": round(d["lat"], 5), "lon": round(d["lng"], 5),
             "radius_km": rad, "members": []}
        sites.append(s); grid.setdefault(gk, []).append(s)
    return sites


def re_sat_sites(client, projects):
    """Ảnh vệ tinh của dự án đang triển khai trên Cafeland (export_re_satellite.py → satellite_export/re_manifest.csv).
    Khung trùng vị trí với một dự án có chuỗi giá/tin rao thì gắn tên dự án đó (pn) để trang hiện kèm giá."""
    mf = os.path.join(HERE, "satellite_export", "re_manifest.csv")
    if not os.path.exists(mf):
        return []
    by = {}
    cur = __import__("datetime").date.today().strftime("%Y-%m")
    for r in csv.DictReader(open(mf, encoding="utf-8")):
        if r["month"] >= cur:                         # chỉ tháng trọn (đồng bộ với ảnh hạ tầng)
            continue
        by.setdefault(r["site_key"], []).append({"m": r["month"], "d": r["capture_date"], "f": r["file"],
                                                 "c": float(r["aoi_cloud_pct"] or 0), "ok": r["status"] == "OK"})
    priced = [p for p in projects if p.get("lat")]
    out = []
    for s in sat_sites(client):                       # CHỈ dự án đang triển khai; ảnh của dự án đã rời danh sách không hiện
        imgs = by.get(s["key"])
        if not imgs:
            continue
        o = {"id": s["key"], "n": s["name"], "tp": _TYPE_VN.get(s["tp"], "Khác"), "stt": s["stt"], "loc": s["city"], "re": 1,
             "sat": sorted(imgs, key=lambda x: x["m"])}
        if s["dev"]:
            o["dev"] = s["dev"]
        g = NM.group_of(s["dev"], s["name"])
        if g:
            o["g"] = g
        if s["members"]:
            o["members"] = s["members"]
        pn = next((p["n"] for p in priced if _near((p["lat"], p["lng"]), (s["lat"], s["lon"]), 60)
                   and NM.same_project(p["n"], s["name"])), None)      # trùng chỗ nhưng khác tên = dự án khác, không gắn giá
        if pn:
            o["pn"] = pn
        out.append(o)
    return sorted(out, key=lambda x: (x["tp"], x["loc"], x["n"]))


_TYPE_VN = {"can_ho_chung_cu": "Căn hộ", "khu_do_thi": "Khu đô thị", "dat_nen_du_an": "Đất nền", "nha_pho_biet_thu": "Nhà phố, biệt thự",
            "bat_dong_san_nghi_duong": "Nghỉ dưỡng", "nha_o_xa_hoi": "Nhà ở xã hội", "khu_cong_nghiep": "Khu công nghiệp"}


def cafeland_bg(client):
    """Lớp nền bản đồ: toàn bộ dự án bất động sản trên map.cafeland.vn (không có chuỗi giá trong cơ sở dữ liệu).
    Mỗi dự án: [tên, vĩ độ, kinh độ, loại, tình trạng, giá/m² (chuỗi nguồn)] — gọn để trang nhẹ."""
    out = []
    for d in client["dc_commodity"]["Infra_RealEstate"].find(
            {"lat": {"$ne": None}}, {"_id": 0, "title": 1, "lat": 1, "lng": 1, "type_name": 1, "status_name": 1, "price_m2": 1}):
        out.append([(d.get("title") or "")[:80], round(d["lat"], 4), round(d["lng"], 4), _TYPE_VN.get(d.get("type_name"), "Khác"),
                    d.get("status_name") or "", (d.get("price_m2") or "").strip()])
    return out


def infra_layers(client):
    """Lớp hạ tầng DÙNG CHUNG với bản đồ trang hạ tầng (cùng hàm step5_build_site.fetch_cafeland_map): tuyến đường,
    đường sắt, metro (kể cả mạng metro quy hoạch), cầu hầm + điểm sân bay, cảng. Hai bản đồ vì thế cùng một dữ liệu.
    Rút gọn cho nhẹ trang: tuyến = [tên, loại, tình trạng/ghi chú, [[lat,lng]...]], điểm = [tên, lat, lng, loại]."""
    from step5_build_site import fetch_cafeland_map
    lines, points, _ = fetch_cafeland_map(client)
    L = []
    for l in lines:
        det = l.get("detail") or {}
        note = " · ".join(str(det[k]) for k in ("Trạng thái", "Tiến độ", "Chiều dài", "Chiều dài toàn tuyến", "Nguồn") if det.get(k))
        L.append([l.get("title") or "", l.get("cat") or "", note[:220], l.get("coords") or []])
    P = [[p.get("title") or "", round(p["lat"], 5), round(p["lng"], 5), p.get("cat") or ""] for p in points if p.get("lat")]
    return {"lines": L, "pts": P}


def build(with_infra=True):
    c = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)
    R = c["dc_realestate"]
    P, L = price_series(R), listing_series(R)
    for D in (P, L):                                # dự án bị ghi hai tên → gộp về tên chuẩn (giữ chuỗi dài hơn)
        for a, b in NM.PROJECT_ALIAS.items():
            if a in D:
                v = D.pop(a)
                if b not in D or sum(len(x) for x in v.values() if isinstance(x, list)) > sum(len(x) for x in D[b].values() if isinstance(x, list)):
                    D[b] = v
    names = sorted(set(P) | set(L))
    projects = []
    for nm in names:
        p, l = P.get(nm, {}), L.get(nm, {})
        projects.append({"n": nm, "dev": p.get("dev") or l.get("brand") or "", "ticker": p.get("ticker") or "",
                         "city": p.get("city") or l.get("prov") or "", "sale": p.get("sale") or [], "rent": p.get("rent") or [],
                         "list": l.get("list") or []})
        projects[-1]["g"] = NM.group_of(projects[-1]["dev"], nm)
    st = {d["n"]: {k: d.get(k) for k in ("stage", "label", "year", "why") if d.get(k)}           # re_status.py (Claude):
          for d in c["dc_commodity"]["Infra_RE_Status"].find({}, {"_id": 0})}                     # đã xong / đang xây
    for p in projects:
        if p["n"] in st:
            p["st"] = st[p["n"]]
    ngeo = geo_match(c, projects)
    towns = townships(c)
    satx = re_sat_sites(c, projects)
    bg = cafeland_bg(c)
    infra = infra_layers(c) if with_infra else None     # trang chung lấy lớp hạ tầng từ dữ liệu bản đồ sẵn có
    comp, proj = presales(R)
    daily, weekly = news(R)
    # dự án hạ tầng đang theo dõi có khối BĐS → liên kết ngược (chỉ tên, không số mô hình)
    data = {"asof": dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).strftime("%d/%m/%Y %H:%M"),
            "projects": projects, "towns": towns, "satx": satx, "bg": bg, "presales": comp, "presalesProj": proj, "daily": daily, "weekly": weekly}
    print(f"Bất động sản: {len(projects)} dự án ({sum(1 for p in projects if p['sale'])} có giá bán, "
          f"{sum(1 for p in projects if p['list'])} có tin rao) · {len(comp)} doanh nghiệp có doanh số · "
          f"{len(daily)} bản tin ngày · {len(weekly)} bản tin tuần · {ngeo} dự án có toạ độ · "
          f"{len(towns)} khu đô thị đối ứng ({sum(1 for t in towns if t['sat'])} có ảnh vệ tinh) · "
          f"{len(satx)} dự án Cafeland đang triển khai có ảnh vệ tinh · lớp nền {len(bg)} dự án Cafeland")
    if infra:
        data["infra"] = infra
    return data


REDIRECT = """<!doctype html><html lang="vi"><head><meta charset="utf-8">
<title>Theo dõi dự án hạ tầng và bất động sản</title>
<meta http-equiv="refresh" content="0; url=../#s=re">
<link rel="canonical" href="../"></head>
<body><p>Trang bất động sản đã gộp vào trang chung. <a href="../#s=re">Mở trang chung (lĩnh vực Bất động sản)</a>.</p>
<script>location.replace('../#s=re');</script></body></html>
"""


def main():
    """Trang bds/ cũ đã gộp vào trang chung (step5_build_site.py) → bds/index.html chỉ còn chuyển hướng sang ../#s=re."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="vn-re-tracker.html")
    a = ap.parse_args()
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    open(a.out, "w", encoding="utf-8", newline="").write(REDIRECT)
    print(f"Đã ghi trang chuyển hướng: {a.out}")


if __name__ == "__main__":
    main()

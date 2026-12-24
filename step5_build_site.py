# -*- coding: utf-8 -*-
"""
step5_build_site.py — Dựng trang theo dõi tiến độ từ DB (nguồn sự thật).

Đọc dc_commodity.Infra_Project_Tracker → chèn GROUPS + P vào template HTML →
xuất vn-infra-tracker.built.html (self-contained, mở trực tiếp được).

  python step5_build_site.py                 # dựng lại từ DB
  python step5_build_site.py --out foo.html  # đổi tên file ra
"""
import argparse, csv, datetime as dt, html, json, os, re, sys
from pymongo import MongoClient


def _dec(d):
    """Giải mã HTML entity (&agrave;→à, &ocirc;→ô…) trong dict detail của cafeland."""
    return {html.unescape(k): html.unescape(v) for k, v in (d or {}).items()}


# Tỉnh (tên chuẩn hoá) → vùng, cho filter Vùng trên bản đồ
_REGION = {"Miền Bắc": ["Hà Nội", "Hải Phòng", "Quảng Ninh", "Bắc Ninh", "Bắc Giang", "Vĩnh Phúc",
                        "Phú Thọ", "Thái Nguyên", "Lạng Sơn", "Cao Bằng", "Hà Giang", "Tuyên Quang",
                        "Lào Cai", "Yên Bái", "Điện Biên", "Lai Châu", "Sơn La", "Hòa Bình", "Hưng Yên",
                        "Hải Dương", "Thái Bình", "Nam Định", "Hà Nam", "Ninh Bình", "Bắc Kạn"],
           "Miền Trung": ["Thanh Hóa", "Nghệ An", "Hà Tĩnh", "Quảng Bình", "Quảng Trị", "Thừa Thiên Huế",
                          "Đà Nẵng", "Quảng Nam", "Quảng Ngãi", "Bình Định", "Phú Yên", "Khánh Hòa",
                          "Ninh Thuận", "Bình Thuận", "Kon Tum", "Gia Lai", "Đắk Lắk", "Đắk Nông", "Lâm Đồng"],
           "Miền Nam": ["Hồ Chí Minh", "Bà Rịa - Vũng Tàu", "Bình Dương", "Bình Phước", "Đồng Nai",
                        "Tây Ninh", "Long An", "Tiền Giang", "Bến Tre", "Vĩnh Long", "Trà Vinh", "Đồng Tháp",
                        "An Giang", "Kiên Giang", "Cần Thơ", "Hậu Giang", "Sóc Trăng", "Bạc Liêu", "Cà Mau"]}
PROV_REGION = {p: r for r, ps in _REGION.items() for p in ps}


def _geo_of(name, loc=""):
    """Suy (vùng, tỉnh) từ tên+địa điểm — cho filter Vùng/Tỉnh tab Tiến độ (giống Bản đồ)."""
    low = (str(loc) + " " + str(name)).lower()
    if "tp.hcm" in low or "tphcm" in low or "hồ chí minh" in low or " hcm" in low:
        return "Miền Nam", "Hồ Chí Minh"
    for prov, reg in PROV_REGION.items():
        if prov.lower() in low:
            return reg, prov
    return "", ""

from lib_db import mongo_uri
from tmdt_breakdown import check_parts
TMDT_ISSUES = []   # dự án có phần vốn không khớp TMĐT hiển thị → in cuối build (tmdt_breakdown --recheck sửa)

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "vn-infra-tracker.template.html")
MONGO_URI = mongo_uri()
DB, COLL = "dc_commodity", "Infra_Project_Tracker"
NEWSFLOW_COLL = "Infra_Newsflow"   # nguồn ĐỘC LẬP với progress (do step3_newsflow.py ghi)

# CHỦ ĐẦU TƯ: chỉ 2 loại — TẬP ĐOÀN TƯ NHÂN (whitelist) hoặc "Nhà nước" (còn lại: state/tỉnh/EVN/unknown).
# CHỦ ĐẦU TƯ — whitelist do Claude thẩm định (KHÔNG regex). Chỉ liệt kê dự án có chủ đầu tư TƯ NHÂN THẬT
# (chủ đầu tư/vận hành, không phải đề xuất/nghiên cứu hay liên danh nhà thầu). Còn lại mặc định "Nhà nước".
OWNER_OVERRIDE = {
    # Vingroup / VinSpeed  (id88 Vượt biển Cần Giờ–Vũng Tàu là PPP TP.HCM, chưa chọn NĐT tư → Nhà nước)
    9: "Vingroup", 10: "Vingroup", 236: "Vingroup", 1280: "Vingroup",   # 1280 = Khu đô thị thể thao Olympic (Vinhomes)
    # Sun Group (vận hành sân bay / dự án du lịch)
    1: "Sun Group", 2: "Sun Group", 6: "Sun Group",
    73: "Sun Group", 184: "Sun Group", 269: "Sun Group",
    7: "Sun Group", 8: "Sun Group",   # đường Gia Bình – Hà Nội: hợp đồng BT với liên danh có Mặt Trời Cát Bà (Báo Xây dựng 12/2026)
    # Masterise (cụm sân bay Gia Bình: sân bay + ATC + BT; + Cầu Cần Giờ) — theo audit CSV
    11: "Masterise", 12: "Masterise", 13: "Masterise", 14: "Masterise", 15: "Masterise",
    16: "Masterise", 17: "Masterise", 18: "Masterise", 102: "Masterise",
    # PPP/BOT tư nhân xác nhận (tin nêu rõ chủ đầu tư/nhà đầu tư)
    74: "T&T", 57: "MSC/TIL", 83: "Geleximco", 36: "Geleximco",
}
# Dự án 1 ĐƠN VỊ tư nhân ĐỀ XUẤT/nghiên cứu (chưa được giao chính thức): ghi tên đơn vị + trạng thái "đang đề xuất".
PROPOSAL_OWNER = {27: "Sovico", 104: "Vingroup", 30: "Đức Long Gia Lai",
                  34: "THACO – Becamex", 139: "Thaco (liên danh)"}
# TOẠ ĐỘ ĐÚNG (lat, lng) ghi đè cho dự án bị cắm sai trên bản đồ — key theo pid (tid).
COORD_OVERRIDE = {11: (21.0487, 106.1994)}   # Sân bay Gia Bình — node OSM chính danh 106.2015 ≈ Cafeland/AOI gia_binh
# Site_key vệ tinh SAI toạ độ (AOI lệch) — bỏ khỏi tab Vệ tinh.
SAT_SITE_BLOCK = {"giabinh_airport",         # AOI 106.28 lệch ~8km (đúng phải 106.20, dùng site 'gia_binh')
                  # khung cũ của tuyến dài: chỉ thấy một đoạn, cỡ khung đổi giữa các tháng (có tháng bị cắt theo mép cảnh)
                  # → đã có ảnh cách đều dọc tuyến thay thế (user 24/12/2026)
                  "gb_road_hn", "gb_road_bn", "cangio_depot", "halong_depot",
                  # khung registry của chính các tuyến này đặt lệch tuyến
                  "road_giabinh_hanoi", "road_giabinh_bacninh", "rail_benthanh_cangio", "rail_hanoi_quangninh"}
# Dự án PPP (đối tác công-tư) — tách riêng khỏi công/tư trong tab Tổng quan. (theo báo cáo BTC/S&I: các cao tốc PPP)
PPP_TIDS = {62, 63, 64, 65, 37, 59, 60, 230}   # Đồng Đăng-Trà Linh · Hữu Nghị-Chi Lăng · Tân Phú-Bảo Lộc · Dầu Giây-Tân Phú · Bảo Lộc-Liên Khương · TP.HCM-Mộc Bài · Gia Nghĩa-Chơn Thành · Pháp Vân-Cầu Giẽ
# TMĐT (tỷ đồng) + HẠN từ báo cáo S&I Ratings Q2/2026 — nguồn có thẩm quyền, ƯU TIÊN CAO NHẤT.
# {tid: (tmdt, "YYYY"|"YYYY-MM"[, nguồn TMĐT nếu không phải S&I])}
REPORT_OVERRIDE = {
    20: (1713548, "2035"), 11: (196378, "2027"), 21: (183856, "2030"),
    19: (109717, "2026-12", "QĐ 692/QĐ-TTg 29/3/2025"),   # Long Thành GĐ1 sau điều chỉnh (S&I còn ghi 109.111 bản 2020)
    10: (147370, "2029"), 56: (85813, "2027"), 32: (72000, "2029"), 26: (51750, "2030"),
    112: (34826, "2027"), 57: (128872, "2030"), 61: (46300, "2030"), 102: (13200, "2029"),
    83: (9200, "2028"), 214: (45268, "2028"), 2: (22588, "2027"),
    251: (146990, "2026-07"),   # Cao tốc Bắc–Nam phía Đông GĐ2 (BĐS Q2/2026)
    268: (24269, "2028"),       # Cao tốc TP.HCM–Thủ Dầu Một–Chơn Thành (BĐS Q2/2026)
    269: (46279, "2028"),       # Sân bay Vân Đồn – mở rộng GĐ2 (BĐS Q2/2026)
}
_PRIVATE_OWNERS = [
    (re.compile(r"vinspeed|vingroup|vinhomes|\bvic\b"), "Vingroup"),
    (re.compile(r"sun ?group|mặt trời"), "Sun Group"),
    (re.compile(r"masterise|\bmai\b"), "Masterise"),
    (re.compile(r"đèo cả"), "Đèo Cả"),
    (re.compile(r"becamex"), "Becamex"),
    (re.compile(r"geleximco"), "Geleximco"),
    (re.compile(r"t ?& ?t|cienco ?-? ?4"), "T&T"),          # T&T và Cienco4 → chung T&T
    (re.compile(r"tasco"), "Tasco"),
    (re.compile(r"trung nam"), "Trung Nam"),
    (re.compile(r"xuân trường"), "Xuân Trường"),
    (re.compile(r"cường thuận"), "Cường Thuận"),
    (re.compile(r"đức long"), "Đức Long"),
    (re.compile(r"thaco|trường hải"), "Thaco"),
    (re.compile(r"him lam"), "Him Lam"),
    (re.compile(r"ecopark"), "Ecopark"),
    (re.compile(r"sovico"), "Sovico"),
    (re.compile(r"\bipp\b|hạnh nguyễn"), "IPP Group"),
    (re.compile(r"hateco"), "Hateco"),
    (re.compile(r"đại dũng"), "Đại Dũng"),
    (re.compile(r"\bmsc\b|maersk|\btil\b"), "MSC/Maersk"),
]


def canon_owner(o):
    low = (o or "").lower()
    for rx, nm in _PRIVATE_OWNERS:
        if rx.search(low):
            return nm
    return "Nhà nước"                                       # còn lại → Nhà nước


# Đổi TÊN từ Title-Case (mọi từ viết hoa) → proper text (chỉ từ đầu + tên riêng viết hoa).
_LOWER_WORDS = set("đường sắt tốc độ số sân bay tuyến nút giao vành đai ven biển lộ tỉnh "
                   "nâng cấp mở rộng dự án đoạn nối dài kết trục đô thị xây dựng đầu tư hạ tầng cải tạo "
                   "giai với đến của và hầm nhẹ hàng không bộ trên khu".split())


def proper_case(name):
    ws = (name or "").split()
    out = []
    for i, w in enumerate(ws):
        core = re.sub(r"[^\wÀ-ỹ]", "", w).lower()
        low = i > 0 and core in _LOWER_WORDS
        if low and core == "hạ":           # "hạ tầng" viết thường, nhưng "Hạ Long", "An Hạ", "Cái Mép Hạ" là tên riêng
            nxt = re.sub(r"[^\wÀ-ỹ]", "", ws[i + 1]).lower() if i + 1 < len(ws) else ""
            low = nxt == "tầng"
        out.append(w.lower() if low else w)
    s = " ".join(out)
    return (s[:1].upper() + s[1:]) if s else s


SITEKEY2TID = {"apec_center": 1, "pq_airport": 2, "bai_dat_do": 3, "nui_ong_quan": 4,
               "pq_tram": 5, "rach_chiec": 6, "gb_road_hn": 7, "gb_road_bn": 8,
               "cangio_depot": 9, "halong_depot": 10, "gia_binh": 11}

# Nhóm tab Tiến độ — theo LOẠI HẠ TẦNG, khớp taxonomy tab Bản đồ (_infra_cat / ICON_INFRA).
CAT_META = [   # (id, tên hiển thị, meta) — thứ tự hiển thị loại hình
    ("Đường bộ", "Đường bộ", "cao tốc, quốc lộ, vành đai, tỉnh lộ"),
    ("Đường sắt/Metro", "Đường sắt / Metro", "đường sắt, metro, tàu điện"),
    ("Sân bay", "Sân bay", "cảng hàng không"),
    ("Kênh/Rạch", "Kênh / Rạch", "kênh, rạch, nạo vét"),
    ("Cầu/Hầm", "Cầu / Hầm", "cầu, hầm"),
    ("Nút giao", "Nút giao", "nút giao, ngã tư"),
    ("Cảng", "Cảng biển", "cảng biển, cảng sông"),
    ("Toà nhà", "Toà nhà", "trung tâm hội nghị, sân vận động, nhà thi đấu, công trình công cộng"),
    ("Năng lượng", "Năng lượng", "nhà máy điện, lưới truyền tải 500 kV, kho LNG, lọc hoá dầu"),
    ("Công nghiệp", "Nhà máy / Công nghiệp", "nhà máy thép, ô tô – xe điện, khu công nghiệp chuyên ngành của các tập đoàn"),
    ("Khu đô thị", "Khu đô thị đối ứng", "khu đô thị, nghỉ dưỡng gắn với hệ sinh thái nhà đầu tư hạ tầng"),
]


def categorize(name, loc=""):
    """Nhóm dự án theo LOẠI HẠ TẦNG — cùng taxonomy với tab Bản đồ (_infra_cat)."""
    return _infra_cat(name)


def category_map(client):
    """tid -> nhóm droplist (categorize theo name+location trong registry)."""
    out = {}
    from re_names import CATS
    for d in client["dc_commodity"]["Infra_Projects_Registry"].find(
            {}, {"tid": 1, "name": 1, "location": 1, "group": 1, "category": 1}):
        if d.get("tid") and d.get("category") in CATS:      # loại hình đã chuẩn hoá (normalize_names.py)
            out[d["tid"]] = d["category"]
        elif d.get("tid"):
            # dự án năng lượng: lấy theo nhóm ghi trong registry — _infra_cat chỉ biết loại hạ tầng giao thông nên xếp nhầm vào Đường bộ
            out[d["tid"]] = "Năng lượng" if d.get("group") == "Năng lượng" else categorize(d.get("name", ""), d.get("location", ""))
    return out


def fetch_plan_zones():
    """Ranh phân khu theo quy hoạch 1/500 + nhận xét giai đoạn thi công (plan_data/<khu>/zones.json) → {tid: {...}}.
    Đỉnh đa giác đổi từ px bản vẽ sang px ảnh vệ tinh của site bằng phép đồng dạng 'fit' ghi trong tệp."""
    out = {}
    root = os.path.join(HERE, "plan_data")
    if not os.path.isdir(root):
        return out
    for d in sorted(os.listdir(root)):
        fp = os.path.join(root, d, "zones.json")
        if not os.path.exists(fp):
            continue
        try:
            import math
            z = json.load(open(fp, encoding="utf-8"))
            fit = z["fit"]
            c, s = math.cos(math.radians(fit.get("rot_deg", 0))), math.sin(math.radians(fit.get("rot_deg", 0)))

            def to_sat(p):
                x, y = p[0] - fit["plan_px"][0], p[1] - fit["plan_px"][1]
                return [round(fit["sat_px"][0] + fit["scale"] * (c * x - s * y), 1), round(fit["sat_px"][1] + fit["scale"] * (s * x + c * y), 1)]
            w, h = fit["sat_size"]
            out[z["tid"]] = {"w": w, "h": h, "plan": z.get("plan", ""), "asof": z.get("assess_asof", ""), "note": z.get("assess_note", ""),
                             "zones": [{"id": q["id"], "n": q["name"], "lots": q.get("lots", ""), "ha": round(q.get("area_m2", 0) / 1e4, 1),
                                        "fl": q.get("max_floors"), "st": q.get("stage", ""), "obs": q.get("obs", ""),
                                        "pts": [to_sat(p) for p in q["poly"]]} for q in z["zones"]]}
        except Exception as e:
            print(f"  (bỏ qua {fp}: {e})")
    return out


# CHỈ HIỆN THÁNG TRỌN (user 09/12: dự án có tháng 12, dự án không) — ảnh vệ tinh/thước phim của tháng đang chạy bị ẩn;
# tháng đó lên cùng lúc cho mọi dự án sau job đầu tháng sau.
CUR_MONTH = dt.date.today().strftime("%Y-%m")


# hai đoạn của CÙNG một dự án trong mô hình vốn → cộng vào một dự án trên trang
SAME_PROJECT = {8: 7}   # đường Gia Bình – Hà Nội: đoạn Bắc Ninh + đoạn Hà Nội


def fetch_capex_model(c):
    """Mô hình NHU CẦU VỐN theo năm của DC (Infra_Project_Capex_Estimates — nguồn của Dragon Day 2026) → CAPEX_MODEL.
    Mỗi dòng: tid (dự án đang theo dõi; None nếu chỉ có trong mô hình), tên, tập đoàn, loại, vốn từng năm 2026–2032 (tỷ đồng),
    tách chi phát triển / mua dự án nếu có, đề xuất (ngoài kịch bản cơ sở) hay không. Chỉ phía CẦU vốn.
    Quy tắc tránh đếm trùng: tập đoàn có danh mục 'approved base' (Masterise: masterise_approved_base; Sun: model_included)
    thì CHỈ lấy danh mục đó; các tập đoàn khác lấy capex_YYYY_bn."""
    ECO = {"Sun": "Sun Group", "VIC": "Vingroup", "Masterise": "Masterise", "Sovico": "Sovico", "THACO": "THACO"}
    YS = list(range(2026, 2033))
    try:
        docs = list(c["dc_commodity"]["Infra_Project_Capex_Estimates"].find({}, {"comments_source": 0, "source_urls": 0}))
    except Exception as e:
        print(f"  (mô hình nhu cầu vốn bỏ qua: {e})")
        return {"rows": [], "asof": None}
    # dự án con đã gộp vào dự án mẹ (merge_projects.py) → trang biết để không đếm cả mẹ lẫn con
    par = {d["tid"]: d["merged_into"] for d in c["dc_commodity"]["Infra_Projects_Registry"].find(
        {"merged_into": {"$exists": True}}, {"_id": 0, "tid": 1, "merged_into": 1}) if d.get("merged_into")}
    has_mab = {d.get("ecosystem") for d in docs if (d.get("masterise_approved_base") or {}).get("model_included")}
    has_inc = {d.get("ecosystem") for d in docs if d.get("model_included")}
    rows, asof = [], []
    for d in docs:
        eco = d.get("ecosystem"); mab = d.get("masterise_approved_base") or {}
        dev, acq = {}, {}
        if eco in has_mab:
            if not mab.get("model_included"):
                continue
            for y in YS:
                a = (mab.get("annual") or {}).get(str(y)) or {}
                dev[y] = float(a.get("development_bn") or 0); acq[y] = float(a.get("acquisition_bn") or 0)
            cat = mab.get("category") or ""; asof.append(mab.get("estimate_as_of") or d.get("estimate_as_of"))
        else:
            if eco in has_inc and not d.get("model_included"):
                continue
            v = {y: d.get(f"capex_{y}_bn") for y in YS}
            if all(x is None for x in v.values()):
                g = ((d.get("megaproject_credit_model") or {}).get("gross_capex_bn")) or {}
                v = {y: g.get(str(y)) for y in YS}
            dev = {y: float(x or 0) for y, x in v.items()}
            cat = ""; asof.append(d.get("estimate_as_of"))
        if sum(dev.values()) + sum(acq.values()) <= 0:
            continue
        m = d.get("megaproject_credit_model") or {}
        opt = bool(m.get("outside_base_case") or m.get("included_in_optional_capex")) or "outside base case" in str(d.get("portfolio_rollup") or "").lower()
        pid = SAME_PROJECT.get(d.get("project_id"), d.get("project_id"))
        rows.append({"tid": pid if isinstance(pid, int) and pid > 0 else None, "par": par.get(pid), "name": d.get("project_name") or mab.get("project_name"),
                     "eco": ECO.get(eco, eco), "type": d.get("project_type"), "cat": cat, "opt": opt,
                     "size": d.get("total_capex_bn"), "st": d.get("estimate_status"), "loc": d.get("location"),
                     "dev": [round(dev.get(y, 0), 1) for y in YS], "acq": [round(acq.get(y, 0), 1) for y in YS]})
    a = sorted(x for x in asof if x)
    print(f"  mô hình nhu cầu vốn: {len(rows)} dòng có số theo năm · cập nhật {a[-1] if a else '?'}")
    base = sorted(ECO.get(e, e) for e in (has_mab | has_inc) if e)      # tập đoàn có danh mục cơ sở TRỌN VẸN → không cộng thêm ước tính
    return {"rows": rows, "years": YS, "asof": a[-1] if a else None, "base_ecos": base}


def fetch_line_sat():
    """Ảnh vệ tinh cách đều dọc tuyến (export_line_satellite.py → satellite_export/line_manifest.csv)
    → {tid: [{km, lat, lng, sat:[{month,date,cloud,ok,file}]}]} xếp theo km từ đầu tuyến."""
    path = os.path.join(HERE, "satellite_export", "line_manifest.csv")
    if not os.path.exists(path):
        return {}
    pts = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["month"] >= CUR_MONTH:
                continue
            p = pts.setdefault((r["tid"], r["key"]), {"k": r["key"], "km": float(r["km"]), "lat": float(r["lat"]), "lng": float(r["lon"]), "sat": []})
            p["sat"].append({"month": r["month"], "date": r["capture_date"], "cloud": round(float(r["aoi_cloud_pct"])),
                             "ok": r["status"] == "OK", "file": "satellite_export/" + r["file"]})
    out = {}
    for (tid, _), p in pts.items():
        p["sat"].sort(key=lambda x: x["month"])
        out.setdefault(tid, []).append(p)
    for tid in out:
        out[tid].sort(key=lambda p: p["km"])
    return out


def fetch_line_assess():
    """Nhận xét tiến độ theo từng điểm dọc tuyến, đọc từ ảnh vệ tinh (line_assess.json — Claude đọc ảnh, không phải
    thuật toán): {tid: {asof, summary, pts: {key: [giai đoạn, ghi chú]}}}. Điểm không còn trong line_manifest thì bỏ."""
    path = os.path.join(HERE, "line_assess.json")
    if not os.path.exists(path):
        return {}
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception as e:
        print(f"  (bỏ qua line_assess.json: {e})")
        return {}


def fetch_satellite(client):
    """Đọc satellite_export/manifest.csv -> {tid: [{month,date,cloud,ok,file}]}.
    site_key khớp id registry (ảnh mới từ export_satellite.py) hoặc SITEKEY2TID (11 site cũ)."""
    path = os.path.join(HERE, "satellite_export", "manifest.csv")
    if not os.path.exists(path):
        print("  (không có satellite_export/manifest.csv — bỏ qua tab Vệ tinh)")
        return {}
    reg_id2tid = {d["id"]: d["tid"] for d in
                  client["dc_commodity"]["Infra_Projects_Registry"].find({}, {"id": 1, "tid": 1})
                  if d.get("tid")}
    data = {}
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sk = row.get("site_key")
            if row["month"] >= CUR_MONTH:                # tháng chưa trọn
                continue
            if sk in SAT_SITE_BLOCK:                     # site AOI lệch → bỏ
                continue
            tid = reg_id2tid.get(sk) or SITEKEY2TID.get(sk)
            if not tid:
                continue
            data.setdefault(str(tid), []).append({
                "month": row["month"], "date": row["capture_date"],
                "cloud": round(float(row["aoi_cloud_pct"])),
                "ok": row["status"] == "OK",
                "file": "satellite_export/" + row["file"],
                "sk": sk,
            })
    for tid in data:
        # 1 SITE_KEY/dự án: chọn chuỗi NHIỀU ẢNH NHẤT (framing nhất quán) — tránh 2 AOI khác nhau lẫn lộn
        bysk = {}
        for im in data[tid]:
            bysk.setdefault(im["sk"], []).append(im)
        chosen = max(bysk.values(), key=lambda v: (len(v), -sum(x["cloud"] for x in v) / len(v)))
        best = {}                                        # rồi 1 ẢNH/THÁNG: ưu tiên OK, ít mây nhất
        for im in chosen:
            k = im["month"]
            if k not in best or (im["ok"], -im["cloud"]) > (best[k]["ok"], -best[k]["cloud"]):
                best[k] = im
        data[tid] = sorted(({k: v for k, v in im.items() if k != "sk"} for im in best.values()),
                           key=lambda x: x["month"])
    return data


def fetch_disbursement(client):
    """Tiến độ giải ngân (Bộ Tài chính) theo tid: {tid: {name, kh, gn, pct, as_of, series:[{ky,pct}]}}."""
    out = {}
    for d in client[DB]["Infra_Disbursement"].find({}, {"_id": 0}):
        out[str(d["tid"])] = {"name": d.get("name", ""), "kh": d.get("kh"), "gn": d.get("gn"),
                              "pct": d.get("pct"), "as_of": d.get("as_of", ""),
                              "series": d.get("series", [])}
    return out


# Ghép dự án trên trang (tid) ↔ tên trong dc_realestate. CHỈ ghép khi chắc chắn là cùng dự án
# (vd "Vinhomes Global Gate" là dự án ở Cổ Loa, Hà Nội — KHÔNG phải Hạ Long Xanh / Global Gate Hạ Long).
RE_MAP = {
    1296: {"presales": ["Vinhomes Ha Long Xanh (Global Gate Ha Long)"]},
    1297: {"presales": ["Vinhomes Long Beach Can Gio", "Green Paradise Can Gio"],
           "price": ["Vinhomes Green Paradise Cần Giờ", "Vinhomes Green Paradise"], "listing": "Vinhomes Green Paradise"},
    1306: {"listing": "Vinhomes Saigon Park"},
}


def fetch_realestate(client):
    """Dữ liệu bất động sản (dc_realestate) cho các khu đô thị đối ứng: {tid: {presales, price, listing}}.
    presales = doanh số bán hàng (công bố IR) · price = giá rao bán · listing = số tin rao đang hoạt động.
    KHÔNG đọc mô hình định giá RNAV (tổng vốn, doanh thu dự kiến...): số liệu nghiên cứu nội bộ, trang này công khai."""
    try:
        R = client["dc_realestate"]
        out = {}
        for tid, m in RE_MAP.items():
            o = {}
            if m.get("presales"):
                rows = list(R["RE_Company_Presales_Quarterly"].find(
                    {"project_name": {"$in": m["presales"]}, "level": "project", "channel": "total"}, {"_id": 0}))
                q = sorted((r for r in rows if r.get("basis") == "quarterly" and r.get("value_vnd_bn") is not None),
                           key=lambda r: r.get("period_key") or "")
                if q:
                    o["presales"] = [{"k": r["period_key"], "v": round(r["value_vnd_bn"]), "conf": r.get("confidence")} for r in q[-6:]]
            if m.get("price"):
                rows = list(R["RE_Project_Price_History_Clean"].find(
                    {"project": {"$in": m["price"]}, "deal_type": "sale", "unit": "million_vnd_per_m2"},
                    {"_id": 0, "period_key": 1, "period_sort": 1, "price_min": 1, "price_avg": 1, "price_max": 1, "last_refreshed": 1}))
                best = {}
                for r in rows:                         # mỗi kỳ 1 dòng (ưu tiên dòng có giá trung bình)
                    if r.get("price_avg") is not None:
                        best.setdefault(r["period_key"], r)
                ser = sorted(best.values(), key=lambda r: r.get("period_sort") or 0)
                if ser:
                    o["price"] = [{"k": r["period_key"], "min": r.get("price_min"), "avg": r.get("price_avg"), "max": r.get("price_max")}
                                  for r in ser[-6:]]
            if m.get("listing"):
                rows = list(R["RE_Project_Listing_Counts"].find(
                    {"project": m["listing"], "segment": "sale"}, {"_id": 0, "snapshot_date": 1, "total_listings": 1})
                    .sort("snapshot_date", -1).limit(40))
                if rows:
                    o["listing"] = {"date": rows[0]["snapshot_date"], "n": rows[0]["total_listings"],
                                    "prev": rows[-1]["total_listings"], "prevDate": rows[-1]["snapshot_date"]}
            if o:
                out[str(tid)] = o
        return out
    except Exception as e:                           # thiếu quyền dc_realestate → trang vẫn dựng, chỉ không có khối BĐS
        print(f"  (bỏ qua dữ liệu bất động sản: {str(e)[:80]})")
        return {}


def fetch_disb_reports(client):
    """Báo cáo nguồn của từng kỳ giải ngân: {ky: {title, url, source, as_of}} (apply_disb_mongo.py ghi)."""
    return {d["ky"]: {"title": d.get("title", ""), "url": d.get("url", ""), "source": d.get("source", ""),
                      "as_of": d.get("as_of", ""), "total_pct": d.get("total_pct"),
                      "total_kh": d.get("total_kh"), "total_gn": d.get("total_gn")}
            for d in client[DB]["Infra_Disbursement_Reports"].find({}, {"_id": 0}) if d.get("ky")}


def fetch_pace_history(client):
    """Lịch sử theo tháng: {tid: [[month, score, progress], ...]} (sắp theo thời gian).
    score = điểm nhịp độ -5..+5 (null nếu chưa chấm); progress = % hoàn thành 0..100 (null nếu chưa có)."""
    from collections import defaultdict
    h = defaultdict(dict)                                # {tid: {month: [score, progress]}}
    for d in client[DB]["Infra_Pace_History"].find(
            {}, {"_id": 0, "tid": 1, "month": 1, "score": 1, "progress": 1}):
        m = d.get("month")
        if not m or (d.get("score") is None and d.get("progress") is None):
            continue
        h[str(d["tid"])][m] = [d.get("score"), d.get("progress")]
    return {t: [[m, v[0], v[1]] for m, v in sorted(mv.items())] for t, mv in h.items()}


def fetch_newsflow(client, projects, tid2cat):
    """Dòng tin từng bài — đọc thẳng từ Infra_Newsflow (tách khỏi progress/digest)."""
    from lib_projects import project_names_by_tid
    tid2name = dict(project_names_by_tid())              # registry (gồm dự án mới ngoài Gantt)
    tid2name.update({p["id"]: p["name"] for p in projects})   # tên curated trên tracker ưu tiên
    from lib_marks import news_tag, RX_NOISE
    out = []
    for doc in client[DB][NEWSFLOW_COLL].find({}):
        title = doc.get("title", "")
        if RX_NOISE.search(title):        # bỏ nhiễu (kẹt xe/CSGT/tai nạn/mở bán…) khỏi Dòng tin & đếm tin
            continue
        tag = news_tag(title)
        dtv = doc.get("dt") or ""     # giờ đăng thật 'YYYY-MM-DDTHH:MM' nếu có
        for tid in doc.get("projects", []):
            out.append({"date": doc.get("date", ""), "dt": dtv, "pname": tid2name.get(tid, ""),
                        "summary": title, "source": doc.get("source", "?"), "tag": tag,
                        "url": doc.get("url", ""), "g": tid2cat.get(tid, "Khác")})
    # sort theo giờ thật khi có (dt), else theo ngày (đầu ngày); date rỗng → chìm cuối
    out.sort(key=lambda n: n["dt"] or (n["date"] + "T00:00" if n["date"] else ""), reverse=True)
    return out


def extract_array(text, anchor):
    """Lấy literal mảng [...] ngay sau anchor (quét cân bằng ngoặc, tôn trọng chuỗi/comment)."""
    i = text.index(anchor) + len(anchor)
    while text[i] != '[':
        i += 1
    start, depth, in_str, esc = i, 0, None, False
    while i < len(text):
        c = text[i]
        if in_str:
            if esc: esc = False
            elif c == '\\': esc = True
            elif c == in_str: in_str = None
        elif c in "'\"":
            in_str = c
        elif c == '/' and text[i+1:i+2] == '*':
            i = text.index('*/', i+2) + 2; continue
        elif c == '/' and text[i+1:i+2] == '/':
            i = text.index('\n', i+2); continue
        elif c == '[':
            depth += 1
        elif c == ']':
            depth -= 1
            if depth == 0:
                return text[start:i+1]
        i += 1
    raise ValueError('không tìm thấy ngoặc đóng cho ' + anchor)


PROPOSED_CSS = """
/* mark đề xuất từ tin tức (chờ duyệt) — nét mờ, xám, tách khỏi mark đã duyệt */
.mk.tier-proposed{background:var(--ink3)!important;opacity:.4}
.mk.done.tier-proposed{background:transparent!important;border-bottom-color:var(--ink3)!important;opacity:.4}
</style>"""


def apply_proposed(out, client):
    """Chèn mark đề xuất (Infra_Project_Tracker_Proposed) vào từng dự án trong HTML đã build,
    gắn tier='proposed' để hiển thị mờ. Không đụng marks curated trong DB."""
    import json as _json
    prop = {d["id"]: d["proposed"] for d in client[DB]["Infra_Project_Tracker_Proposed"].find({})}
    if not prop:
        return out
    # nhúng bảng đề xuất + đoạn JS trộn vào mảng P sau khi P được khai báo
    inject = ("\n;(function(){var PROP=" + _json.dumps(prop, ensure_ascii=False) + ";"
              "P.forEach(function(p){var a=PROP[p.id];if(!a)return;"
              "a.forEach(function(m){p.marks.push({date:m.date,type:m.type,label:m.label,"
              "tier:'proposed',src:m.src+' · đề xuất',url:m.url});});});})();\n")
    out = out.replace("/* ---------- helpers ----------", inject + "\n/* ---------- helpers ----------", 1)
    # đăng ký tier 'proposed'
    out = out.replace("inferred:0, superseded:0};", "inferred:0, superseded:0, proposed:0};", 1)
    out = out.replace("superseded:'mốc cũ đã lùi'};",
                      "superseded:'mốc cũ đã lùi', proposed:'đề xuất từ tin (chờ duyệt)'};", 1)
    out = out.replace("</style>", PROPOSED_CSS, 1)
    return out


def fetch_mappts(client):
    """Điểm bản đồ cho các dự án có toạ độ trong registry."""
    def kind(n):
        n = n.lower()
        if "sân bay" in n or "hàng không" in n:
            return "airport"
        if "metro" in n or "đường sắt" in n or "tàu điện" in n:
            return "rail"
        if "cảng" in n:
            return "port"
        if "cầu" in n or "hầm" in n:
            return "bridge"
        if "cao tốc" in n or "vành đai" in n or "đường" in n:
            return "road"
        return "other"
    out = []
    for p in client["dc_commodity"]["Infra_Projects_Registry"].find(
            {"active": True, "lat": {"$exists": True}}):
        rec = {"lat": p["lat"], "lon": p["lon"], "name": p.get("name", ""),
               "tid": p.get("tid"), "kind": kind(p.get("name", "")),
               "g": categorize(p.get("name", ""), p.get("location", ""))}
        if p.get("geo"):                       # line/area khoanh vùng (nếu đã nhập toạ độ)
            rec["geo"] = p["geo"]
        out.append(rec)
    return out


_TC_KEEP = {"TPHCM", "TP.HCM", "QL", "ĐT", "HN", "KCN", "CCN", "ATC", "LRT", "BRT", "HCM", "APEC", "SLP"}


def _titlecase(s):
    """Chuẩn hoá tên IN HOA cafeland → Title Case (giữ viết tắt QL/ĐT/TPHCM + mã có số)."""
    out = []
    for w in (s or "").split():
        if w.upper() in _TC_KEEP:
            out.append(w.upper())
        elif re.search(r"\d", w):          # mã số: QL22, ĐT.983C, 2A → giữ nguyên
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out)


def _prov_norm(s):
    s = (s or "").strip()
    for p in ("TP. ", "TP.", "Thành phố ", "thành phố ", "Tỉnh ", "tỉnh "):
        if s.startswith(p):
            return s[len(p):].strip()
    return s


def _infra_cat(t):
    t = (t or "").lower()
    # đường nối/cao tốc/quốc lộ/vành đai TỚI sân bay vẫn là ĐƯỜNG BỘ (không phải sân bay)
    road = any(k in t for k in ("đường kết nối", "đường nối", "đường vào", "đường trục",
                                "đường liên", "cao tốc", "quốc lộ", "vành đai", " ql", "tỉnh lộ"))
    if not road and ("sân bay" in t or "hàng không" in t or "chkqt" in t
                     or "cất hạ cánh" in t or "khu bay" in t):
        return "Sân bay"
    if "metro" in t or "đường sắt" in t or "tàu điện" in t:
        return "Đường sắt/Metro"
    # toà nhà / công trình công cộng-thương mại (TT hội nghị, sân vận động, nhà thi đấu, nhà hát...)
    # xét TRƯỚC cầu/cảng/kênh vì tên có thể chứa địa danh "Rạch/Cầu…" (vd Liên hợp TT Rạch Chiếc)
    if any(k in t for k in ("hội nghị", "sân vận động", "svđ", "nhà thi đấu", "thể thao",
                            "thể dục", "nhà hát", "quảng trường", "triển lãm", "tòa nhà",
                            "toà nhà", "trụ sở", "cung văn hoá", "cung văn hóa",
                            "trung tâm hành chính", "khu hành chính", "trung tâm chính trị",
                            "công viên", "bảo tàng", "trung tâm văn hoá", "trung tâm văn hóa")):
        return "Toà nhà"
    # cao tốc/quốc lộ… mà tên có địa danh "Cầu X" (vd Pháp Vân - Cầu Giẽ) vẫn là Đường bộ
    if road and not re.match(r"^(cầu|hầm|cảng)\b", t):
        return "Đường bộ"
    if "cầu" in t or "hầm" in t:
        return "Cầu/Hầm"
    if "cảng" in t:
        return "Cảng"
    if "kênh" in t or "rạch" in t or "nạo vét" in t:
        return "Kênh/Rạch"
    if "nút giao" in t:
        return "Nút giao"
    return "Đường bộ"


def _point_class(t):
    """Điểm nổi bật cafeland: là DỰ ÁN (khu đô thị/nhà máy/KCN…) hay HẠ TẦNG thật (sân bay/cầu/cảng…)?
    → ('proj', loại dự án) hoặc ('infra', loại hạ tầng)."""
    tl = (t or "").lower()
    # HẠ TẦNG rõ ràng trước
    if "sân bay" in tl or "hàng không" in tl:
        return "infra", "Sân bay"
    if "metro" in tl or "đường sắt" in tl or "tàu điện" in tl:
        return "infra", "Đường sắt/Metro"
    # DỰ ÁN — công nghiệp / đô thị / du lịch...
    if any(k in tl for k in ("khu công nghiệp", "cụm công nghiệp", "ccn ", "nhà máy", "kcn",
                             "công nghệ cao", "công nghệ số", "nhà xưởng", "logistics",
                             "khu kinh tế", "phi thuế quan")):
        return "proj", "Khu công nghiệp"
    if "khu đô thị" in tl or "khu dân cư" in tl or "khu nhà ở" in tl or "tái định cư" in tl:
        return "proj", "Khu đô thị"
    if "nhà ở xã hội" in tl or "noxh" in tl:
        return "proj", "Nhà ở xã hội"
    if "chung cư" in tl or "căn hộ" in tl or "tòa nhà" in tl or "toà nhà" in tl or "complex" in tl:
        return "proj", "Căn hộ"
    if "biệt thự" in tl or "nhà phố" in tl:
        return "proj", "Nhà phố/Biệt thự"
    if any(k in tl for k in ("nghỉ dưỡng", "resort", "khách sạn", "du lịch", "khu nghỉ",
                             "golf", "gofl", "vui chơi", "giải trí")):
        return "proj", "Nghỉ dưỡng"
    if "khu đất" in tl or "lô đất" in tl or "khu đô thị" in tl:
        return "proj", "Khác"
    # cầu / cảng / nút giao (điểm hạ tầng)
    if "cầu" in tl or "hầm" in tl:
        return "infra", "Cầu/Hầm"
    if "cảng" in tl:
        return "infra", "Cảng"
    if "nút giao" in tl or "ngã tư" in tl or "ngã ba" in tl:
        return "infra", "Nút giao"
    # ĐƯỜNG BỘ — chỉ khi có từ khoá đường; bến xe cũng là hạ tầng giao thông
    if any(k in tl for k in ("đường", "quốc lộ", "cao tốc", "vành đai", "tuyến", "tỉnh lộ",
                             " ql", "đt.", "đt ", "bến xe")):
        return "infra", "Đường bộ"
    # còn lại KHÔNG có từ khoá hạ tầng → coi là dự án
    return "proj", "Khác"


_DUAN_LABEL = {"can_ho_chung_cu": "Căn hộ", "khu_do_thi": "Khu đô thị",
               "khu_cong_nghiep": "Khu công nghiệp", "dat_nen_du_an": "Đất nền",
               "nha_pho_biet_thu": "Nhà phố/Biệt thự", "bat_dong_san_nghi_duong": "Nghỉ dưỡng",
               "nha_o_xa_hoi": "Nhà ở xã hội", "loai_hinh_khac": "Khác"}


def fetch_cafeland_map(client):
    """3 lớp bản đồ cafeland — mỗi mục gắn `prov` (tỉnh) + `cat` (loại) để lọc:
    lines (tuyến) · points (điểm/sân bay) · projects (dự án BĐS + KCN gộp)."""
    db = client["dc_commodity"]
    pm = {d["pid"]: d["name"] for d in db["Cafeland_Provinces"].find({}, {"_id": 0, "pid": 1, "name": 1})}
    # danh sách tỉnh chính thức (chuẩn hoá) → chuẩn hoá + validate, bỏ rác (vd "496", trùng hoa/thường)
    canon = {}
    for nm in pm.values():
        d0 = _prov_norm(nm)
        if d0:
            canon[d0.lower()] = d0
    cp = lambda raw: canon.get(_prov_norm(raw).lower(), "")
    lines = [{"title": _titlecase(d.get("title", "")), "coords": d.get("coords", []),
              "color": d.get("line_color") or "#e67e22", "detail": _dec(d.get("detail")),
              "prov": cp(pm.get(d.get("getIdProvince"), "")), "cat": _infra_cat(d.get("title"))}
             for d in db["Cafeland_Lines"].find(
                 {"coords.1": {"$exists": True}},
                 {"_id": 0, "title": 1, "coords": 1, "line_color": 1, "detail": 1, "getIdProvince": 1})]
    for d in db["OSM_Infra"].find({}):                     # bổ sung tuyến cafeland thiếu (từ OSM)
        icon_shown = False
        for seg in d.get("segments", []):
            if len(seg) > 1:
                line = {"title": _titlecase(d.get("title", "")), "coords": seg, "color": "#0d9488",
                        "detail": {"Nguồn": "OpenStreetMap", "Loại": d.get("cat", ""),
                                   "Trạng thái": "đã khai thác"},
                        "prov": d.get("prov", ""), "cat": d.get("cat", "Đường bộ"),
                        "noicon": icon_shown}          # chỉ đặt 1 icon cho cả tuyến (nhiều đoạn OSM)
                icon_shown = True
                if d.get("tid"):                            # tuyến tracker → gắn thẳng pid (khỏi re-match)
                    line["pid"] = d["tid"]
                lines.append(line)
    for d in db["Cafeland_Metro"].find({}):                # mạng metro từ lớp quy hoạch giao thông cafeland
        icon_shown = False
        det = {"Nguồn": d.get("src") or "Cafeland · lớp quy hoạch giao thông", "Loại": "Metro"}
        if d.get("status"):
            det["Trạng thái"] = d["status"]
        if d.get("km"):
            det["Chiều dài"] = f"{d['km']} km"
        for seg in d.get("segments", []):
            if len(seg) > 1:
                line = {"title": d.get("title", ""), "coords": seg, "color": "#7c3aed", "detail": det,
                        "prov": cp(d.get("prov", "")), "cat": "Đường sắt/Metro", "noicon": icon_shown}
                icon_shown = True
                if d.get("tid"):
                    line["pid"] = d["tid"]
                else:
                    line["nomatch"] = True               # tuyến quy hoạch chưa theo dõi → không dò tên (tránh gắn nhầm)
                lines.append(line)
    points, projects = [], []
    for d in db["Cafeland_Points"].find(
            {"lat": {"$ne": None}},
            {"_id": 0, "title": 1, "lat": 1, "lng": 1, "detail": 1, "getIdProvince": 1}):
        prov = cp(pm.get(d.get("getIdProvince"), ""))
        kind, cat = _point_class(d.get("title"))
        if kind == "infra":
            points.append({"title": _titlecase(d.get("title", "")), "lat": d.get("lat"), "lng": d.get("lng"),
                           "detail": _dec(d.get("detail")), "prov": prov, "cat": cat})
        else:      # điểm là DỰ ÁN → đưa sang lớp dự án (kèm detail chi tiết)
            projects.append({"t": _titlecase((d.get("title") or ""))[:90], "a": d.get("lat"), "o": d.get("lng"),
                             "cat": cat, "prov": prov, "detail": _dec(d.get("detail"))})
    for d in db["Infra_RealEstate"].find(
            {"lat": {"$ne": None}},
            {"_id": 0, "title": 1, "lat": 1, "lng": 1, "type_name": 1, "status_name": 1,
             "price_min": 1, "price_m2": 1, "city": 1}):
        projects.append({"t": _titlecase((d.get("title") or ""))[:90], "a": d.get("lat"), "o": d.get("lng"),
                         "cat": _DUAN_LABEL.get(d.get("type_name"), "Khác"),
                         "prov": cp(d.get("city")), "s": d.get("status_name", ""),
                         "pm2": (d.get("price_m2") or "").strip(), "p": (d.get("price_min") or "").strip()})
    for d in db["Infra_IndustrialPark"].find(
            {"lat": {"$ne": None}},
            {"_id": 0, "title": 1, "lat": 1, "lng": 1, "acreage": 1, "status": 1, "address": 1}):
        projects.append({"t": _titlecase((d.get("title") or ""))[:90], "a": d.get("lat"), "o": d.get("lng"),
                         "cat": "Khu công nghiệp",
                         "prov": cp((d.get("address") or "").split(",")[-1]),
                         "s": d.get("status", ""), "ac": d.get("acreage", "")})
    # dedup dự án theo tên chuẩn hoá (hoa/thường + khoảng trắng) — ưu tiên bản có detail chi tiết
    uniq, extra = {}, []
    for p in projects:
        k = " ".join((p.get("t") or "").split()).lower()
        if not k:
            extra.append(p)
        elif k not in uniq or (p.get("detail") and not uniq[k].get("detail")):
            uniq[k] = p
    projects = list(uniq.values()) + extra
    return lines, points, projects


def build_auto_rows(client, projects):
    """Sinh dòng Gantt SƠ BỘ cho dự án trong registry chưa có trên Gantt (từ newsflow).
    1 thanh 'thi công' theo khoảng tin + mốc 'auto' từ tiêu đề tin (dedup theo tháng)."""
    from collections import defaultdict
    from lib_projects import load_registry
    curated = {p["id"] for p in projects}
    reg_loc = {d["id"]: d.get("location", "") for d in
               client["dc_commodity"]["Infra_Projects_Registry"].find({}, {"id": 1, "location": 1})}
    nf = defaultdict(list)
    for d in client[DB][NEWSFLOW_COLL].find({}):
        m = (d.get("date") or "")[:7]
        if len(m) != 7:
            continue
        for tid in d.get("projects", []):
            nf[tid].append({"date": m, "title": d.get("title", ""), "src": d.get("source", "?")})
    import re_names as _RN

    def _cat(p, loc):              # loại hình chuẩn (normalize_names) ưu tiên, rồi suy từ tên
        return p.get("category") if p.get("category") in _RN.CATS else categorize(p["name"], loc)
    auto = []
    for p in load_registry(force=True):
        tid = p.get("tid")
        if not tid or tid in curated:
            continue
        if tid not in nf:                     # dự án chưa có tin → vẫn hiện (đang theo dõi)
            loc = reg_loc.get(p["id"], "")
            auto.append({"id": tid, "g": _cat(p, loc), "name": p.get("display_name") or p["name"],
                         "status": "theo dõi", "owner": "", "loc": loc,
                         "phases": [], "marks": [], "items": [], "huyDong": 0, "capex": [],
                         "note": "Chưa có tin cập nhật — đang theo dõi"})
            continue
        items = sorted(nf[tid], key=lambda x: x["date"])
        seen, marks = set(), []
        for x in items:
            if x["date"] in seen:
                continue
            seen.add(x["date"])
            marks.append({"date": x["date"], "type": "ms", "label": x["title"],
                          "tier": "auto", "src": x["src"] + " · tự động"})
        loc = reg_loc.get(p["id"], "")
        first, last = items[0]["date"], items[-1]["date"]
        today = dt.date.today().strftime("%Y-%m")
        # KHÔNG có dữ liệu hạn hoàn thành → thanh chỉ kéo tới HIỆN TẠI (không bịa endpoint tương lai).
        # Đặc tới mốc tin gần nhất (doneTo=last), dashed tới nay + chevron › = đang thi công, chưa rõ hạn.
        end = max(last, today)
        auto.append({
            "id": tid, "g": _cat(p, loc), "name": p.get("display_name") or p["name"], "status": "thi công",
            "owner": "", "loc": loc,
            "autoRow": True,          # thanh suy từ khoảng tin, KHÔNG phải ngày khởi động thật → không vẽ đường kế hoạch
            "phases": [{"kind": "build", "from": first, "to": end,
                        "state": "ongoing", "doneTo": last}],
            "marks": marks[-30:], "items": [], "huyDong": 0, "capex": [],
        })
    return auto


def build_projects(c):
    """Danh sách dự án ĐÃ XỬ LÝ như trên trang (lọc active, hạn, TMĐT, chủ đầu tư, nhóm) + groups + tid2cat.
    Tách khỏi main() để các script khác (vd overview_commentary.py) dùng CÙNG dữ liệu với trang."""
    col = c[DB][COLL]

    projects = list(col.find({"_key": "project"}, {"_id": 0, "_key": 0}).sort("id", 1))
    if not projects:
        sys.exit("Chưa có dự án trong DB — chạy nạp dữ liệu trước.")
    active = {d["tid"] for d in c[DB]["Infra_Projects_Registry"].find(
             {"active": True}, {"tid": 1}) if d.get("tid")}
    projects = [p for p in projects if p.get("id") in active]   # bỏ dự án đã tắt trong registry
    _aka = {d["tid"]: d.get("aliases") or [] for d in c[DB]["Infra_Projects_Registry"].find(
            {"active": True}, {"tid": 1, "aliases": 1}) if d.get("tid")}
    for p in projects:                    # bí danh (gồm của dự án con đã gộp) → ô tìm khớp cả tên gọi khác
        al = [x for x in _aka.get(p["id"], []) if isinstance(x, str) and 3 <= len(x) <= 80]
        if al:
            p["aka"] = al[:15]
    import re_names as _NM
    _ECOS = ("Vingroup", "Sun Group", "Masterise", "THACO", "Sovico")          # tập đoàn có ở tab Tập đoàn
    _dn = {d["tid"]: d["display_name"] for d in c[DB]["Infra_Projects_Registry"].find(
           {"display_name": {"$nin": [None, ""]}}, {"tid": 1, "display_name": 1}) if d.get("tid")}
    for p in projects:                    # tên hiển thị: tên chuẩn hoá (normalize_names.py → registry.display_name) > quy tắc re_names
        p["name"] = _dn.get(p.get("id")) or _NM.town_name(p.get("id"), p.get("name", ""))
    for p in projects:                    # default an toàn (entry AI có thể thiếu vài field) → tránh lỗi JS khi bung
        p.setdefault("capex", {}); p.setdefault("huyDong", 0)
        p.setdefault("items", []); p.setdefault("marks", []); p.setdefault("phases", [])
        p.setdefault("owner", ""); p.setdefault("loc", "")
        _todayM = dt.date.today().strftime("%Y-%m")
        def _fixphs(phs):                     # phase thiếu 'to' → kéo tới nay (đang thi công); tránh vỡ Gantt
            for ph in phs:
                if ph.get("from") and not ph.get("to"):
                    ph["to"] = max(ph["from"], _todayM)
                    ph.setdefault("state", "ongoing")
        _fixphs(p["phases"])
        p["marks"] = [m for m in p["marks"] if m.get("date")]   # bỏ mark thiếu ngày
        for it in p["items"]:
            it.setdefault("phases", []); it.setdefault("marks", [])
            _fixphs(it["phases"])
            it["marks"] = [m for m in it["marks"] if m.get("date")]
    tid2cat = category_map(c)
    # Sửa nhóm sai (audit CSV): cao tốc/đường nối/đường liên-cảng bị xếp nhầm Kênh/Cảng/Cầu/Đường sắt → Đường bộ;
    # bến xe (không phải đường) → Toà nhà.
    GROUP_OVERRIDE = {180: "Đường bộ", 113: "Đường bộ", 7: "Đường bộ", 106: "Đường bộ",
                      8: "Đường bộ", 189: "Toà nhà",
                      1320: "Toà nhà", 1321: "Toà nhà", 1325: "Toà nhà"}   # Thủ Thiêm: tháp tài chính, Lotte Eco Smart City, Empire City
    for p in projects:                    # phân 18 dự án gốc vào 8 nhóm như các dự án khác (bỏ I-IV)
        p["g"] = GROUP_OVERRIDE.get(p["id"]) or tid2cat.get(p["id"]) or categorize(p.get("name", ""), p.get("loc", ""))
        if p.get("kind") == "township":   # khu đô thị / BĐS đối ứng (không phải công trình hạ tầng) → nhóm riêng
            p["g"] = "Khu đô thị"
    # BĐS đang xây đưa vào theo dõi từ danh sách giá rao (onboard_re.py): lĩnh vực Bất động sản (kể cả toà nhà), tính phần BĐS
    # ở tab Tập đoàn — giữ loại hình Khu đô thị / Toà nhà của registry
    _re_onb = {d["tid"] for d in c["dc_commodity"]["Infra_Projects_Registry"].find({"origin": "re_onboard"}, {"tid": 1})}
    for p in projects:
        if p.get("id") in _re_onb:
            p["kind"] = "township"; p["re"] = True
    print(f"Đọc từ DB: {len(projects)} dự án curated")

    projects = projects + build_auto_rows(c, projects)
    _dnset = set(_dn)
    for p in projects:                    # vùng+tỉnh cho filter tab Tiến độ (giống Bản đồ)
        p["region"], p["prov"] = _geo_of(p.get("name", ""), p.get("loc") or p.get("location") or "")
        # CHỦ ĐẦU TƯ: override thủ công > LLM (có nguồn) > curated > regex
        p["_owner_ai"] = p.get("owner") or ""
        p["owner"] = OWNER_OVERRIDE.get(p.get("id"), "Nhà nước")                  # whitelist Claude thẩm định, KHÔNG regex
        if p.get("origin") == "onboard" and p.get("_owner_ai") and not p.get("developer_groups"):   # dự án onboard: nhà đầu tư là công ty con
            g = _NM.group_of(p["_owner_ai"])                                     # của tập đoàn (Mặt Trời Khánh Hòa → Sun Group)
            if g in _ECOS:
                p["developer_groups"] = [g]
        if p.get("developer_groups") and (p.get("kind") == "township" or p.get("origin") == "onboard"):
            p["owner"] = p["developer_groups"][0]                                 # khu đô thị đối ứng / dự án onboard của tập đoàn
        elif p["owner"] == "Nhà nước" and p.get("developer_groups") and canon_owner(p["_owner_ai"]) != "Nhà nước":
            # user 09/12: dự án có nhà đầu tư là tập đoàn (BT/PPP/BOT, đã chọn hoặc đang đề xuất) không phải dự án Nhà nước
            # — trước đây chỉ whitelist OWNER_OVERRIDE nên Đại lộ sông Hồng (Đại Quang Minh – THACO – Hòa Phát) bị xếp Nhà nước
            low = p["_owner_ai"].lower()
            p["owner"] = ("Đại Quang Minh – THACO – Hòa Phát" if "đại quang minh" in low and "hòa phát" in low
                          else p["developer_groups"][0])
        # DỰ ÁN ĐỀ XUẤT (classify_proposals.py → tracker.proposal): doanh nghiệp tự đề xuất, chưa có chủ trương đầu tư
        pr = p.pop("proposal", None); chk = p.pop("proposal_checked", None)
        if isinstance(pr, dict) and pr.get("by"):
            p["prop"] = {k: pr.get(k) for k in ("by", "stage", "date", "approved", "src", "why") if pr.get(k)}
            if pr.get("stage") in ("đề xuất", "nghiên cứu tiền khả thi"):
                p["proposal"] = True; p["owner"] = pr["by"]
            g = _NM.group_of(re.sub(r"(?i)vinspeed", "Vingroup", re.sub(r"(?i)vietjet|hdbank", "Sovico", pr["by"])))
            if g in _ECOS and g not in (p.get("developer_groups") or []):
                p["developer_groups"] = (p.get("developer_groups") or []) + [g]   # đề xuất của tập đoàn → hiện ở tab Tập đoàn
        elif not chk and p.get("id") in PROPOSAL_OWNER:                          # chưa phân loại → danh sách cũ
            p["owner"] = PROPOSAL_OWNER[p["id"]]; p["proposal"] = True
        p.pop("_owner_ai", None)
        p["ppp"] = p.get("id") in PPP_TIDS                                         # đối tác công-tư (tab Tổng quan)
        if p.get("id") not in _dnset:                                             # tên chuẩn (display_name) giữ nguyên
            p["name"] = proper_case(p.get("name", ""))                            # Title-Case → proper text
        froms = [ph["from"] for ph in p.get("phases", []) if ph.get("kind") in ("build", "gpmb") and ph.get("from")]
        rep = REPORT_OVERRIDE.get(p.get("id"))                                     # báo cáo S&I: TMĐT+hạn ưu tiên cao nhất
        if rep:
            p["tmdt"] = rep[0]; p["tmdtSrc"] = rep[2] if len(rep) > 2 else "S&I Ratings Q2/2026"
            rd = rep[1] if len(rep[1]) == 7 else rep[1] + "-12"                    # chỉ có năm → cuối năm
            if not froms or rd >= min(froms):
                p["marks"] = [m for m in p.get("marks", []) if m.get("tier") != "deadline"]
                p["marks"].append({"date": rd, "type": "ms", "tier": "deadline",
                                   "label": "Hạn dự kiến hoàn thành (S&I Ratings)", "src": "S&I Ratings Q2/2026"})
        # TMĐT: report > curated (Phụ lục I) > LLM (có nguồn) > regex; LLM/regex phải ≥ vốn tự có+huy động
        if not p.get("tmdt"):
            floor = (p.get("tuCo") or 0) + (p.get("huyDong") or 0)
            for cand, src in ((p.get("tmdtLLM"), p.get("tmdtLLMSrc")),
                              (p.get("tmdtAuto"), p.get("tmdtAutoSrc"))):
                if cand and cand >= floor * 0.5:                                  # chỉ loại khi NHỎ HƠN NHIỀU (gán nhầm hạng mục); dung sai nhiễu số liệu
                    p["tmdt"] = cand; p["tmdtSrc"] = src or "theo tin"; break
            if not p.get("tmdt") and floor > 0:                                   # TMĐT ≥ vốn tự có + huy động đã biết (Phụ lục I)
                p["tmdt"] = floor; p["tmdtSrc"] = "vốn tự có + huy động (Phụ lục I)"
        # TMĐT ↔ PHẦN VỐN phải cùng gốc: phần nào ≥ tổng (thường là CHÍNH tổng, quy đổi USD khác tỷ giá) → bỏ;
        # cộng các phần vẫn vượt tổng → hai con số khác phạm vi → không hiện phần, in cảnh báo; tmdt_breakdown --recheck (hằng ngày) chia lại
        if p.get("tmdtParts"):
            p["tmdtParts"], why = check_parts(p.get("tmdt"), p["tmdtParts"])
            if why:
                TMDT_ISSUES.append({"id": p.get("id"), "name": p.get("name"), "tmdt": p.get("tmdt"), "why": why})
        # HẠN: report đã lo ở trên; nếu chưa có → LLM (có nguồn) thay mark regex (guard: ≥ lúc khởi công)
        dl = p.get("deadlineLLM")
        # Báo cáo và tin LỆCH nhau: tin (mới hơn) nêu hạn hoàn thành TOÀN BỘ muộn hơn hạn trong báo cáo
        # (báo cáo thường ghi hạn của giai đoạn 1 / mốc khai thác đầu) → giữ cả hai để trang nói rõ và
        # đường kế hoạch chạy tới mốc hoàn thành toàn bộ, không ép về 100% ở hạn sớm hơn.
        if rep and dl and dl > (rep[1] if len(rep[1]) == 7 else rep[1] + "-12"):
            p["deadlineNews"] = dl
            p["deadlineNewsSrc"] = p.get("deadlineLLMSrc") or "theo tin"
        if not rep and dl and (not froms or dl >= min(froms)):
            p["marks"] = [m for m in p.get("marks", []) if m.get("tier") != "deadline"]
            p["marks"].append({"date": dl, "type": "ms", "tier": "deadline",
                               "label": "Hạn dự kiến hoàn thành (theo tin)",
                               "src": p.get("deadlineLLMSrc") or "theo tin"})
        # HẠN VÔ LÝ: mốc HOÀN THÀNH không thể TRƯỚC khi bắt đầu thi công → bỏ (chống đọc nhầm, vd tid 97)
        bfroms = [ph["from"] for ph in p.get("phases", []) if ph.get("kind") == "build" and ph.get("from")]
        if bfroms:
            p["marks"] = [m for m in p.get("marks", [])
                          if not (m.get("tier") == "deadline" and m.get("date") and m["date"] < min(bfroms))]
        # ĐỒNG BỘ hạn ↔ Gantt: kéo phase thi công CUỐI về đúng hạn → thanh vẽ mũi tên hạn CÓ NGUỒN
        # (nếu không, phase.to lệch mark hạn → barsHTML coi là "chưa có hạn từ nguồn").
        dls = [m["date"] for m in p.get("marks", []) if m.get("tier") == "deadline" and m.get("date")]
        if dls:
            rd2 = max(dls)
            bphs = [ph for ph in p.get("phases", []) if ph.get("kind") not in ("gpmb", "swap") and ph.get("from")]
            if bphs:
                last = max(bphs, key=lambda ph: ph["from"])
                if rd2 >= last["from"]:
                    last["to"] = rd2
        # NHỊP ĐỘ: agent đọc-hiểu ưu tiên hơn regex
        if p.get("paceLLM") is not None:
            p["paceAuto"] = p["paceLLM"]
            p["paceWhy"] = p.get("paceWhyLLM") or p.get("paceWhy", "")
    used = {p["g"] for p in projects}
    groups = [{"id": cid, "name": cname, "meta": cmeta, "huyDong": 0}
              for cid, cname, cmeta in CAT_META if cid in used]
    print(f"  {len(projects)} dòng · {len(groups)} nhóm: {', '.join(g['id'] for g in groups)}")

    # PASS CUỐI: sửa nhóm sai (audit CSV) trên TOÀN BỘ projects (gồm cả registry-only auto) trước khi serialize
    _GRP_FIX = {180: "Đường bộ", 113: "Đường bộ", 7: "Đường bộ", 106: "Đường bộ",
                8: "Đường bộ", 189: "Toà nhà"}
    for p in projects:
        if p.get("id") in _GRP_FIX:
            p["g"] = _GRP_FIX[p["id"]]

    return projects, groups, tid2cat


VIDEO_MIN_TMDT = 10000   # thước phim chỉ cho dự án tổng mức đầu tư trên 10 nghìn tỷ
VIDEO_FROM = "2026-07"   # thước phim hiện từ tháng 7/2026 trở đi (mỗi tháng một thước phim)


def fetch_video(c, projects):
    """Infra_Tracker_Video (tracker.py): mỗi dự án × mỗi tháng một THƯỚC PHIM (ảnh cắt từ video YouTube công trường).
    Chỉ hiện THÁNG TRỌN (tháng đang chạy chưa hiện).
    VIDEO[pid] = bản ghi tháng mới nhất + "ms": danh sách các tháng (cũ → mới) để so sánh qua từng tháng."""
    big = {p["id"] for p in projects if float(p.get("tmdt") or 0) > VIDEO_MIN_TMDT}
    out = {}
    for d in c["dc_commodity"]["Infra_Tracker_Video"].find({"pid": {"$in": list(big)}, "report_month": {"$gte": VIDEO_FROM, "$lt": dt.date.today().strftime("%Y-%m")}}).sort("report_month", 1):
        a = d.get("assessment") or {}
        # ảnh đã được Gemini duyệt (cảnh công trường thật) kèm chú thích: [ảnh, video_id, giây, chú thích]
        frames = [list(f) for f in d.get("frames") or []]
        if not frames:                              # bản ghi cũ: khung hình cắt đều theo thời lượng, không chú thích
            for f in d.get("web_images") or []:
                m = re.match(r"(.{11})_frame_\d+_(\d+)s\.jpg$", os.path.basename(f))
                frames.append([f, m.group(1) if m else "", int(m.group(2)) if m else 0, ""])
        if not frames:                              # tháng không có ảnh công trường dùng được → không thành thước phim
            continue
        rec = {
            "m": d.get("report_month"), "at": (d.get("checked_at") or "")[:10],
            "st": a.get("overall_status") or "", "d": a.get("month_over_month_delta") or "",
            "z": [[z.get("zone_or_item", ""), z.get("current_stage", ""), z.get("observed_details", "")]
                  for z in a.get("zones_breakdown") or []],
            "r": a.get("blockers_and_risks") or [], "n": a.get("visual_vs_claim_notes") or [],
            "v": d.get("video_urls") or [], "f": frames,
            # Gemini xem thẳng video: danh sách video + đoạn đáng xem [video (1..), giây, thấy gì]
            "vv": [[v.get("id", ""), v.get("title") or "", v.get("channel") or "", v.get("date") or ""]
                   for v in (d.get("videos") or [])],
            "km": [[k.get("video", 1), k.get("second", 0), k.get("what", "")] for k in (a.get("key_moments") or [])],
        }
        out.setdefault(d["pid"], []).append(rec)
    return {pid: {**ms[-1], "ms": ms} for pid, ms in out.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "vn-infra-tracker.built.html"))
    args = ap.parse_args()

    c = MongoClient(MONGO_URI, serverSelectionTimeoutMS=20000)
    c.admin.command("ping")
    projects, groups, tid2cat = build_projects(c)

    tpl = open(TEMPLATE, encoding="utf-8").read()
    old_g = extract_array(tpl, "const GROUPS")
    old_p = extract_array(tpl, "const P =")
    new_g = json.dumps(groups, ensure_ascii=False)
    new_p = json.dumps(projects, ensure_ascii=False)

    newsflow = fetch_newsflow(c, projects, tid2cat)
    print(f"Newsflow: {len(newsflow)} tin")
    satellite = fetch_satellite(c)
    print(f"Vệ tinh: {len(satellite)} dự án có ảnh")
    disb = fetch_disbursement(c)
    re_data = fetch_realestate(c)
    print(f"Bất động sản (dc_realestate): {len(re_data)} dự án có dữ liệu")
    print(f"Giải ngân: {len(disb)} dự án")
    pace_hist = fetch_pace_history(c)
    print(f"Lịch sử nhịp độ: {len(pace_hist)} dự án · {sum(len(v) for v in pace_hist.values())} điểm")
    caf_lines, caf_points, caf_projects = fetch_cafeland_map(c)
    print(f"Bản đồ (Cafeland): {len(caf_lines)} tuyến · {len(caf_points)} điểm · "
          f"{len(caf_projects)} dự án+KCN")

    # Khớp tên tuyến/điểm cafeland ↔ dự án đang theo dõi (tab Tiến độ) qua alias registry đã vetted
    # → gắn pid=tid để panel Bản đồ hiển thị thông tin + Dòng tin của dự án.
    from lib_projects import build_alias_regex, pid2tid
    _arx, _p2t = build_alias_regex(), pid2tid()
    _tracked = {p["id"] for p in projects}
    _rx_tracked = [(rx, _p2t[pid]) for pid, rx in _arx.items()
                   if pid in _p2t and _p2t[pid] in _tracked]

    def _pid_of(title):
        t = title or ""
        for rx, tid in _rx_tracked:
            if rx.search(t):
                return tid
        return None

    nmatch = 0
    for it in caf_lines + caf_points:
        if it.get("pid") or it.pop("nomatch", None):   # đã gắn sẵn (tuyến OSM tracker) / cấm dò tên → giữ nguyên
            continue
        tid = _pid_of(it.get("title"))
        if tid:
            it["pid"] = tid
            nmatch += 1
    print(f"Khớp Bản đồ↔Tiến độ: {nmatch}/{len(caf_lines)+len(caf_points)} tuyến/điểm gắn dự án")

    # Toạ độ dự án theo dõi: geocode tay (Infra_Tracker_Geo) ưu tiên, rồi toạ độ hồ sơ (registry)
    geo = {d["tid"]: d for d in c["dc_commodity"]["Infra_Tracker_Geo"].find(
        {"lat": {"$ne": None}}, {"_id": 0, "tid": 1, "lat": 1, "lng": 1})}
    for r in c["dc_commodity"]["Infra_Projects_Registry"].find(
            {"lat": {"$ne": None}, "lon": {"$ne": None}}, {"_id": 0, "tid": 1, "lat": 1, "lon": 1}):
        if r.get("tid") and r["tid"] not in geo:
            geo[r["tid"]] = {"tid": r["tid"], "lat": r["lat"], "lng": r["lon"]}

    def _km(a, b, c2, d2):
        import math
        la1, la2 = math.radians(a), math.radians(c2)
        h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin(math.radians(d2 - b) / 2) ** 2
        return 12742 * math.asin(math.sqrt(h))

    # Dự án BĐS Cafeland trùng dự án đang theo dõi (khớp bí danh + gần toạ độ ≤5 km) → gắn pid, không thành ghim lạc thứ hai
    npj = 0
    for d in caf_projects:
        if d.get("pid") or d.get("a") is None:
            continue
        tid = _pid_of(d.get("t"))
        g = geo.get(tid) if tid else None
        if tid and (not g or _km(g["lat"], g["lng"], d["a"], d["o"]) <= 5):
            d["pid"] = tid
            npj += 1
    print(f"Khớp dự án BĐS Cafeland↔Tiến độ: {npj}")

    # Dự án theo dõi KHÔNG có tuyến/điểm/dự án nào trên bản đồ → chấm điểm từ toạ độ
    pmeta = {p["id"]: p for p in projects}
    covered = {it["pid"] for it in caf_lines + caf_points + caf_projects if it.get("pid")}
    nadd = 0
    for tid in _tracked - covered:
        g, p = geo.get(tid), pmeta.get(tid)
        if not g or not p:
            continue
        caf_points.append({"title": p.get("name", f"Dự án {tid}"), "lat": g["lat"], "lng": g["lng"],
                           "detail": {}, "prov": p.get("prov", ""), "cat": "Dự án theo dõi",
                           "pid": tid, "src": "tracker"})
        nadd += 1
    print(f"Chấm điểm dự án thiếu bản đồ (geocode/hồ sơ): {nadd} · còn thiếu toạ độ: "
          f"{len(_tracked - covered) - nadd}")

    # Ghi đè toạ độ dự án bị cắm sai (COORD_OVERRIDE) — điểm + marker dự án
    for it in caf_points:
        if it.get("pid") in COORD_OVERRIDE:
            it["lat"], it["lng"] = COORD_OVERRIDE[it["pid"]]
    for d in caf_projects:
        if d.get("pid") in COORD_OVERRIDE:
            d["a"], d["o"] = COORD_OVERRIDE[d["pid"]]

    # danh sách dự án ĐANG HIỂN THỊ trên trang → job chấm %/thước phim chỉ làm các dự án này (user 09/12: "cái nào không hiển thị thì không cần làm")
    try:
        _ids = sorted({int(p["id"]) for p in projects if str(p.get("id", "")).isdigit()})
        _vids = sorted({int(p["id"]) for p in projects if str(p.get("id", "")).isdigit() and float(p.get("tmdt") or 0) > VIDEO_MIN_TMDT})
        c["dc_commodity"]["Infra_Project_Tracker"].update_one({"_key": "site_index"}, {"$set": {
            "ids": _ids, "video_ids": _vids, "at": dt.datetime.utcnow().isoformat()}}, upsert=True)
        print(f"  site_index: {len(_ids)} dự án hiển thị · {len(_vids)} có thước phim")
    except Exception as e:
        print(f"  (site_index bỏ qua: {e})")
    out = tpl.replace(old_g, new_g, 1).replace(old_p, new_p, 1)
    out = out.replace("const NEWSFLOW = []", "const NEWSFLOW = " + json.dumps(newsflow, ensure_ascii=False), 1)
    out = out.replace("const SATELLITE = {}", "const SATELLITE = " + json.dumps(satellite, ensure_ascii=False), 1)
    out = out.replace("const PLAN_ZONES = {}", "const PLAN_ZONES = " + json.dumps(fetch_plan_zones(), ensure_ascii=False), 1)
    out = out.replace("const CAPEX_MODEL = {rows:[]}", "const CAPEX_MODEL = " + json.dumps(fetch_capex_model(c), ensure_ascii=False), 1)
    out = out.replace("const LINE_SAT = {}", "const LINE_SAT = " + json.dumps(fetch_line_sat(), ensure_ascii=False), 1)
    out = out.replace("const VIDEO = {}", "const VIDEO = " + json.dumps(fetch_video(c, projects), ensure_ascii=False), 1)
    out = out.replace("const LINE_ASSESS = {}", "const LINE_ASSESS = " + json.dumps(fetch_line_assess(), ensure_ascii=False), 1)
    out = out.replace("const CAT_ORDER = []", "const CAT_ORDER = " + json.dumps([c[0] for c in CAT_META], ensure_ascii=False), 1)
    out = out.replace("const CAF_LINES = []", "const CAF_LINES = " + json.dumps(caf_lines, ensure_ascii=False), 1)
    out = out.replace("const CAF_POINTS = []", "const CAF_POINTS = " + json.dumps(caf_points, ensure_ascii=False), 1)
    out = out.replace("const CAF_PROJECTS = []", "const CAF_PROJECTS = " + json.dumps(caf_projects, ensure_ascii=False), 1)
    out = out.replace("const PROV_REGION = {}", "const PROV_REGION = " + json.dumps(PROV_REGION, ensure_ascii=False), 1)
    out = out.replace("const DISB = {}", "const DISB = " + json.dumps(disb, ensure_ascii=False), 1)
    try:                                         # phần BẤT ĐỘNG SẢN (gộp từ trang bds/ cũ): giá, tin rao, doanh số, bản tin, vệ tinh Cafeland
        import build_re_site
        re_page = build_re_site.build(with_infra=False)
        ndup = 0                                 # ảnh vệ tinh Cafeland trùng dự án đang theo dõi → gắn tid (trang ẩn bản trùng)
        for s in re_page.get("satx") or []:
            tid = _pid_of(s.get("n"))
            if tid:
                s["tid"] = tid
                ndup += 1
        print(f"Vệ tinh Cafeland trùng dự án theo dõi: {ndup}")
        out = out.replace("const RE = {};", "const RE = " + json.dumps(re_page, ensure_ascii=False, default=str).replace("</", "<\\/") + ";", 1)
    except Exception as e:                       # thiếu quyền dc_realestate / lỗi mạng → trang vẫn dựng, phần BĐS trống
        print(f"! Bỏ qua phần bất động sản: {type(e).__name__}: {str(e)[:160]}")
        out = out.replace("const RE = {};", 'const RE = {"projects":[],"towns":[],"satx":[],"bg":[],"daily":[],"weekly":{},"presales":{},"presalesProj":[],"asof":""};', 1)
    out = out.replace("const RE_DATA = {}", "const RE_DATA = " + json.dumps(re_data, ensure_ascii=False, default=str), 1)
    # NHẬN XÉT TỔNG QUAN + CHÍNH SÁCH do Claude viết (overview_commentary.py ghi vào Infra_Overview)
    ov = {d["_id"]: {k: v for k, v in d.items() if k != "_id"} for d in c[DB]["Infra_Overview"].find({})}
    out = out.replace("const OVERVIEW = {}", "const OVERVIEW = " + json.dumps(ov, ensure_ascii=False, default=str), 1)
    ctx_path = os.path.join(HERE, "overview_context.json")          # bối cảnh curate tay (vĩ mô, chính sách, mục tiêu, BĐS hưởng lợi)
    if os.path.exists(ctx_path):
        with open(ctx_path, encoding="utf-8") as f:
            ctx = json.load(f)
        ctx.pop("_doc", None)
        out = out.replace("const CONTEXT = {}", "const CONTEXT = " + json.dumps(ctx, ensure_ascii=False), 1)
    out = out.replace("const DISB_META = {}", "const DISB_META = " + json.dumps(fetch_disb_reports(c), ensure_ascii=False), 1)
    out = out.replace("const PACE_HIST = {}", "const PACE_HIST = " + json.dumps(pace_hist, ensure_ascii=False), 1)
    # dấu vết build để biết trang đang chạy bằng dữ liệu DB
    out = out.replace("</title>", "</title>\n<!-- built from dc_commodity.Infra_Project_Tracker -->", 1)   # chỉ thẻ <title> của trang (JS cũng có </title> trong SVG)

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(out)
    print(f"Đã dựng: {args.out}")
    if TMDT_ISSUES:
        print(f"! {len(TMDT_ISSUES)} dự án có phần vốn không khớp TMĐT (đã ẩn/bỏ phần sai): "
              + "; ".join(f"{x['id']} {x['name']}" for x in TMDT_ISSUES[:15]))


if __name__ == "__main__":
    main()

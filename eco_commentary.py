# -*- coding: utf-8 -*-
"""
eco_commentary.py — NHẬN XÉT TIẾN ĐỘ THEO TẬP ĐOÀN (tab Tập đoàn) do Claude viết.

Mỗi tập đoàn (developer_groups: Vingroup, Sun Group, Masterise, THACO, Sovico): gom số liệu từng dự án
(cùng dữ liệu với trang qua step5.build_projects) — vốn, % hoàn thành, nhịp độ + lý do, hạn, vướng mắc, vệ tinh,
thước phim, tin 30 ngày — rồi `claude -p` viết nhận xét đa chiều: tổng thể · hạ tầng · bất động sản · từng dự án ·
điều cần theo dõi. Chỉ dựa trên dữ liệu đưa vào, không bịa số.

Ghi Infra_Overview {_id: "eco:<tập đoàn>"}; step5_build_site.py đưa mọi tài liệu Infra_Overview vào hằng OVERVIEW.
  python eco_commentary.py                 # mọi tập đoàn
  python eco_commentary.py --only Vingroup
  python eco_commentary.py --dry           # in, không ghi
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

HERE = os.path.dirname(os.path.abspath(__file__))
ECOS = ["Vingroup", "Sun Group", "Masterise", "THACO", "Sovico"]
RE_IDS = {1280, 3, 1320, 1321, 1325}

PROMPT = """Bạn là chuyên viên phân tích đầu tư hạ tầng và bất động sản Việt Nam, viết cho nhà đầu tư chứng khoán.
Đầu vào (stdin, sau phần HƯỚNG DẪN) là JSON về MỘT tập đoàn: danh sách dự án thuộc hệ sinh thái, mỗi dự án có
loai (ha_tang | bat_dong_san), nhom, trang_thai, tmdt_ty (tổng mức đầu tư, tỷ đồng), hoan_thanh_pct (% khối lượng ước),
nhip_do (vượt/đúng/chậm tiến độ…), ly_do (đánh giá nhịp độ đã có), han (hạn hoàn thành), vuong_mac, ve_tinh (quan sát
ảnh vệ tinh), thuoc_phim (quan sát video công trường), giai_ngan, tin_30_ngay (số tin), tin_moi (tiêu đề tin gần nhất),
nguon_von (cơ chế vốn, căn cứ, vốn vay cần huy động, vốn tự có — tỷ đồng) và von_con_lai_theo_nam (ƯỚC vốn còn phải chi
theo năm, tỷ đồng: theo lịch vốn đã curate nếu có, nếu không thì rải đều phần chưa làm tới hạn; "chua_xac_dinh" = chưa có hạn).

VIỆC: viết nhận xét TIẾN ĐỘ các dự án của tập đoàn — sâu, có nhận định, đa chiều (khối lượng, nhịp độ, vốn, mặt bằng,
hạn, tín hiệu vệ tinh/công trường, tin gần đây) chứ không đọc lại số liệu. Nêu điều nhà đầu tư cần biết: phần vốn lớn
đang dồn vào đâu, dự án nào kéo tiến độ chung, rủi ro trễ hạn/đội vốn, mốc sắp tới.
QUY TẮC: chỉ dùng thông tin trong dữ liệu; không bịa số, mốc hay sự kiện. Số tiền ghi "nghìn tỷ đồng" hoặc "tỷ đồng".
Tiếng Việt chuẩn, câu gọn, không dùng từ tiếng Anh, không emoji. Gọi dự án bằng tên ngắn dễ hiểu.

Trả về DUY NHẤT một object JSON:
{"tong_quan": "1 đoạn 4–6 câu: bức tranh chung, đánh giá tổng thể nhịp độ theo vốn, điểm nhấn lớn nhất",
 "ha_tang": "1 đoạn 3–5 câu về khối hạ tầng (bỏ trống \\"\\" nếu tập đoàn không có dự án hạ tầng)",
 "bat_dong_san": "1 đoạn 3–5 câu về khối bất động sản (bỏ trống \\"\\" nếu không có)",
 "du_an": [{"id": <id>, "nx": "1–2 câu nhận định riêng cho dự án đó"}  ... cho các dự án quan trọng nhất, tối đa 8, xếp theo mức quan trọng],
 "theo_doi": ["3–5 điều cần theo dõi trong 3–6 tháng tới, mỗi điều một câu"],
 "von": {"tom_tat": "2–3 câu kể câu chuyện NHU CẦU VỐN các năm tới của tập đoàn: vốn dồn vào giai đoạn nào, vì sao (dự án nào đẩy đỉnh), hạ tầng hay bất động sản chiếm phần lớn",
         "y": [{"tieu_de": "nhãn ngắn 2–5 chữ", "nd": "1–2 câu"}  ... 3–5 ý: dự án dẫn dắt nhu cầu vốn; cơ cấu nguồn vốn (vay/tự có/ngân sách/hợp tác công tư) và áp lực huy động; rủi ro dịch chuyển hoặc đội vốn; điều làm thay đổi bức tranh]}}
Với "von": nói theo tỉ trọng, giai đoạn, dự án dẫn dắt — KHÔNG nêu tổng vốn từng năm (biểu đồ bên cạnh đã có, số ước có thể lệch nhẹ)."""


def _ym(s):
    return (s or "")[:7]


def von_theo_nam(p):
    """Ước vốn còn phải chi theo năm (tỷ đồng) — gần đúng, chỉ làm đầu vào cho nhận xét."""
    T = float(p.get("tmdt") or 0)
    if T <= 0:
        return None
    cx = {int(y): float(v or 0) for y, v in (p.get("capex") or {}).items() if str(y).isdigit()}
    if cx and 0.8 * T <= sum(cx.values()) <= 1.2 * T:
        y0 = dt.date.today().year
        return {str(y): round(v) for y, v in sorted(cx.items()) if y >= y0}
    if p.get("status") == "hoàn thành":
        return {}
    R = T * (1 - float(p.get("paceProgress") or 0) / 100)
    dl = str(p.get("deadlineLLM") or p.get("deadline") or "")
    m = re.match(r"(\d{4})(?:-(\d{2}))?", dl)
    if not m:
        return {"chua_xac_dinh": round(R)}
    t = dt.date.today()
    end = (int(m.group(1)), int(m.group(2) or 12))
    months = max(1, (end[0] - t.year) * 12 + end[1] - t.month + 1)
    out = {}
    y, mo = t.year, t.month
    for _ in range(months):
        out[str(y)] = out.get(str(y), 0) + R / months
        mo += 1
        if mo > 12:
            y, mo = y + 1, 1
    return {k: round(v) for k, v in out.items()}


def bundle(client, g, projects, newsflow, disb):
    out = []
    cut = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    for p in projects:
        if g not in (p.get("developer_groups") or []) or p.get("status") == "đã hủy":
            continue
        ns = sorted([n for n in newsflow if n.get("pname") == p["name"]], key=lambda n: n.get("date") or "", reverse=True)
        d = disb.get(p["id"]) or {}
        vid = None
        v = client["dc_commodity"]["Infra_Tracker_Video"].find_one({"pid": p["id"]}, sort=[("report_month", -1)])
        if v:
            asm = v.get("assessment") or {}
            vid = f"{v.get('report_month')}: " + str(asm.get("overall_status") or "")[:400] if asm.get("overall_status") else None
        out.append({
            "id": p["id"], "ten": p["name"],
            "loai": "bat_dong_san" if (p.get("g") == "Khu đô thị" or p["id"] in RE_IDS) else "ha_tang",
            "nhom": p.get("g"), "trang_thai": p.get("status"), "tmdt_ty": p.get("tmdt"),
            "hoan_thanh_pct": p.get("paceProgress"), "nhip_do": p.get("paceLLM") or p.get("sched"),
            "ly_do": (p.get("paceWhyLLM") or p.get("schedWhy") or "")[:900],
            "han": p.get("deadlineLLM") or p.get("deadline"), "vuong_mac": p.get("paceBlockers"),
            "ve_tinh": (f"{p.get('satTrend') or ''}: {p.get('satObs') or ''}")[:500] if p.get("satObs") else None,
            "thuoc_phim": vid,
            "giai_ngan": ({"pct": d.get("pct"), "gn_ty": d.get("gn"), "kh_ty": d.get("kh"), "ky": d.get("as_of")} if d else None),
            "tin_30_ngay": sum(1 for n in ns if (n.get("date") or "") >= cut),
            "tin_moi": [f"{(n.get('date') or '')[:10]} {n.get('summary') or n.get('title') or ''}"[:220] for n in ns[:6]],
            "nguon_von": {"co_che": p.get("funding_model"), "can_cu": str(p.get("funding_basis") or "")[:300],
                          "hop_tac_cong_tu": p.get("ppp"), "vay_can_huy_dong_ty": p.get("huyDong") or None, "tu_co_ty": p.get("tuCo")},
            "von_con_lai_theo_nam": von_theo_nam(p),
        })
    return sorted(out, key=lambda x: -(x["tmdt_ty"] or 0))


def ask(g, items, tries=2):
    for _ in range(tries):
        r = _ask1(g, items)
        if r:
            return r
    return None


def _ask1(g, items):
    data = {"tap_doan": g, "ngay": dt.date.today().isoformat(), "du_an": items}
    r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                       input="HƯỚNG DẪN:\n" + PROMPT + "\n\nDỮ LIỆU:\n" + json.dumps(data, ensure_ascii=False, default=str),
                       capture_output=True, text=True, encoding="utf-8", shell=(os.name == "nt"))
    m = re.search(r"\{.*\}", r.stdout or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    import step5_build_site as s5
    client = MongoClient(mongo_uri())
    projects, _g, tid2cat = s5.build_projects(client)
    newsflow = s5.fetch_newsflow(client, projects, tid2cat)
    disb = s5.fetch_disbursement(client)
    gs = [g for g in ECOS if not a.only or g in a.only.split(",")]
    jobs = {g: bundle(client, g, projects, newsflow, disb) for g in gs}
    jobs = {g: it for g, it in jobs.items() if it}
    with ThreadPoolExecutor(len(jobs) or 1) as ex:
        res = dict(zip(jobs, ex.map(lambda g: ask(g, jobs[g]), jobs)))
    col = client["dc_commodity"]["Infra_Overview"]
    for g, r in res.items():
        if not r:
            print(f"! {g}: Claude không trả JSON hợp lệ")
            continue
        ids = {x["id"] for x in jobs[g]}
        r["du_an"] = [x for x in r.get("du_an") or [] if isinstance(x, dict) and x.get("id") in ids and x.get("nx")]
        r["asof"] = dt.date.today().isoformat()
        print(f"== {g} ({len(jobs[g])} dự án) ==\n{r.get('tong_quan', '')[:300]}…")
        if not a.dry:
            col.replace_one({"_id": "eco:" + g}, r, upsert=True)
    print("Xong." + (" (không ghi)" if a.dry else " Đã ghi Infra_Overview eco:*"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

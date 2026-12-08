# -*- coding: utf-8 -*-
"""
scout_proposals.py — DÒ DỰ ÁN LỚN MỚI CHƯA CÓ TRONG DANH MỤC:
  (a) ĐỀ XUẤT: doanh nghiệp tự đề xuất đầu tư, chưa có chủ trương (vd THACO đề xuất metro Thủ Thiêm – Long Thành);
  (b) MỚI CHỌN NHÀ ĐẦU TƯ / MỚI CÓ CHỦ TRƯƠNG: tỉnh duyệt kết quả lựa chọn nhà đầu tư, chấp thuận chủ trương, giao làm chủ đầu tư
      (vd Sun Group trúng thầu khu đô thị Vĩnh Lương gần 49.000 tỷ ở Nha Trang).

Vì sao: radar (step2_radar.py) trích tên bằng regex "LOẠI + Tên Riêng" — tin đề xuất thường viết kiểu
"Tập đoàn X đề xuất làm tuyến metro đầu tiên ở khu Nam TP.HCM" nên regex không tách được tên, và tin ít (1–3 báo).

  1) Gom tin: kho tin chưa khớp dự án (dc_news.unmatched_raw) có cụm "đề xuất / muốn đầu tư / xin chủ trương…"
     + Google News RSS cho các truy vấn đề xuất (tập đoàn lớn, loại công trình) trong --days ngày gần đây.
  2) Claude (claude -p, Pro/Max) đọc tin + danh mục đang theo dõi → trích từng ĐỀ XUẤT CỤ THỂ:
     tên chuẩn (re_names.NAMING_RULES), loại hình, đơn vị đề xuất, vốn, địa phương, tin chứng minh, khớp dự án có sẵn hay mới.
  3) Khớp dự án có sẵn → gắn tin vào dự án đó (project_news_raw). Mới → thêm registry (origin "proposal_scout",
     radar_proposal) + gắn tin. Sau đó: step3_newsflow → onboard_projects (ngưỡng 1 tin cho radar_proposal) →
     classify_proposals gắn nhãn "đề xuất".

  python scout_proposals.py --dry
  python scout_proposals.py --days 45
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from urllib.parse import quote

import httpx
from pymongo import MongoClient, UpdateOne

from lib_db import mongo_uri
import re_names as RN
from step1b_gnews import GNEWS, UA, _date, _dt

SIG = re.compile(r"đề xuất|muốn đầu tư|xin (?:chủ trương|đầu tư|nghiên cứu)|kiến nghị (?:đầu tư|cho phép)|ngỏ ý|"
                 r"nghiên cứu đầu tư|xin làm|"
                 r"lựa chọn nhà đầu tư|trúng thầu|nhà đầu tư duy nhất|được chọn làm (?:nhà|chủ) đầu tư|làm chủ đầu tư|"
                 r"chấp thuận (?:chủ trương|nhà đầu tư)|(?:phê )?duyệt chủ trương|quyết định chủ trương", re.IGNORECASE)
WORK = re.compile(r"đường sắt|metro|cao tốc|sân bay|cảng|cầu|hầm|đường|vành đai|khu đô thị|đô thị|lấn biển|điện|"
                  r"trung tâm|sân vận động|tổ hợp|quảng trường|nhà ga|TOD|logistics", re.IGNORECASE)
QUERIES = ["Vingroup đề xuất đầu tư", "VinSpeed đề xuất", "Sun Group đề xuất", "THACO đề xuất", "Đại Quang Minh đề xuất",
           "Sovico đề xuất", "Masterise đề xuất", "Becamex đề xuất", "tập đoàn đề xuất đầu tư đường sắt",
           "đề xuất đầu tư tuyến metro", "đề xuất đầu tư cao tốc", "đề xuất đầu tư sân bay", "đề xuất đầu tư cảng biển",
           "đề xuất lấn biển", "doanh nghiệp xin chủ trương đầu tư", "nhà đầu tư đề xuất dự án nghìn tỷ",
           # (b) mới chọn nhà đầu tư / mới có chủ trương
           "Sun Group trúng thầu", "Vinhomes trúng thầu", "Vingroup làm nhà đầu tư", "Masterise trúng thầu", "THACO trúng thầu",
           "phê duyệt kết quả lựa chọn nhà đầu tư khu đô thị", "nhà đầu tư duy nhất khu đô thị nghìn tỷ",
           "chấp thuận chủ trương đầu tư khu đô thị", "chấp thuận chủ trương đầu tư nghìn tỷ"]

PROMPT = """Bạn theo dõi dự án hạ tầng / bất động sản lớn ở Việt Nam. Đầu vào (stdin, sau HƯỚNG DẪN) là JSON:
"tin": [{i, date, source, title, desc}] — tin gần đây nói tới việc ĐỀ XUẤT đầu tư hoặc CHỌN NHÀ ĐẦU TƯ / DUYỆT CHỦ TRƯƠNG;
"dang_theo_doi": {tid: "tên · bí danh"} — danh mục hiện có.

Trích MỌI DỰ ÁN CỤ THỂ thuộc một trong hai loại (công trình: tuyến đường sắt/metro, cao tốc, sân bay, cảng, cầu, khu đô thị lớn,
tổ hợp lấn biển, nhà máy điện…):
- giai_doan "de_xuat": một doanh nghiệp / nhà đầu tư / liên danh cụ thể TỰ đề xuất đầu tư hoặc xin nghiên cứu, chưa có chủ trương;
- giai_doan "da_chon": cơ quan có thẩm quyền vừa phê duyệt kết quả lựa chọn nhà đầu tư (trúng thầu / đấu giá), chấp thuận
  chủ trương kèm nhà đầu tư, hoặc giao doanh nghiệp làm chủ đầu tư — "đề xuất của nhà đầu tư tại hồ sơ dự thầu" vẫn là "da_chon".
Quy mô: hạ tầng từ khoảng 1.000 tỷ đồng hoặc có ý nghĩa vùng; khu đô thị / bất động sản / du lịch từ khoảng 5.000 tỷ đồng
HOẶC do tập đoàn lớn làm (Vingroup/Vinhomes, Sun Group, Masterise, THACO, Sovico, Becamex, Novaland, Ecopark…). Bỏ qua:
- đề xuất chính sách / cơ chế chung, kiến nghị tháo gỡ, đề xuất của cơ quan nhà nước tự làm (không có doanh nghiệp đề xuất);
- công trình dưới ngưỡng quy mô trên, khu dân cư / nhà ở thông thường;
- tin không nói rõ công trình nào ("đầu tư hạ tầng, logistics" chung chung).

Với mỗi đề xuất:
{"name": "tên hiển thị theo QUY TẮC ĐẶT TÊN", "cat": một trong """ + json.dumps(RN.CATS, ensure_ascii=False) + """,
 "giai_doan": "de_xuat" | "da_chon",
 "by": "đơn vị đề xuất / nhà đầu tư, tên ngắn; công ty con của tập đoàn thì ghi 'Tập đoàn (công ty con)' nếu tin nêu rõ, vd 'Sun Group (Mặt Trời Khánh Hòa)'", "tmdt": vốn đề xuất quy ra TỶ ĐỒNG (USD × 25.000) hoặc null, "loc": "tỉnh/thành (sau sáp nhập)",
 "aliases": ["2–5 cụm tên ĐÚNG NHƯ báo viết, đủ riêng để dò tin sau này (vd 'metro Thủ Thiêm – Long Thành'); không dùng cụm chung kiểu 'tuyến metro', 'dự án lớn nhất'"],
 "tin": [các i chứng minh], "khop_tid": tid trong dang_theo_doi nếu là CÙNG công trình (kể cả tên gọi khác / một đoạn của nó), ngược lại null}

""" + RN.NAMING_RULES + """

Trả về DUY NHẤT JSON {"de_xuat": [ ... ]} (mảng chứa cả hai loại). Không có dự án nào thì {"de_xuat": []}."""


def _ask(payload):
    for _ in range(2):
        r = subprocess.run(["claude", "-p", "Làm đúng theo HƯỚNG DẪN ở đầu dữ liệu stdin, trả về JSON.", "--output-format", "text"],
                           input="HƯỚNG DẪN:\n" + PROMPT + "\n\nDỮ LIỆU:\n" + json.dumps(payload, ensure_ascii=False),
                           capture_output=True, text=True, encoding="utf-8", shell=(os.name == "nt"))
        m = re.search(r"\{.*\}", r.stdout or "", re.S)
        try:
            return json.loads(m.group(0)).get("de_xuat") or []
        except Exception:
            continue
    return []


def gather(c, days):
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out, seen = [], set()

    def add(d):
        k = re.sub(r"\W+", "", (d.get("title") or "").lower())[:80]
        if not k or k in seen:
            return
        text = (d.get("title") or "") + ". " + (d.get("description") or "")
        if SIG.search(text) and WORK.search(text):
            seen.add(k)
            out.append(d)

    for it in c["dc_news"]["unmatched_raw"].find({}, {"_id": 0, "title": 1, "description": 1, "source": 1, "url": 1, "date": 1, "dt": 1}):
        if (it.get("date") or "9999") >= since or not it.get("date"):
            it["description"] = re.sub("<[^>]+>", " ", it.get("description") or "")[:400]
            add(it)
    nq = 0
    with httpx.Client() as h:
        for q in QUERIES:
            try:
                r = h.get(GNEWS.format(q=quote(f"{q} when:{days}d")), timeout=12, follow_redirects=True, headers=UA)
                import xml.etree.ElementTree as ET
                items = ET.fromstring(r.text).findall(".//item")
            except Exception:
                continue
            nq += 1
            for it in items:
                title = (it.findtext("title") or "").strip()
                src = (it.findtext("source") or "gnews").strip()
                title = re.sub(r"\s*-\s*" + re.escape(src) + r"\s*$", "", title).strip()
                pd = it.findtext("pubDate", "")
                add({"title": title, "source": "gnews:" + src, "url": (it.findtext("link") or "").strip(),
                     "description": re.sub("<[^>]+>", " ", it.findtext("description") or "")[:400], "date": _date(pd), "dt": _dt(pd)})
            time.sleep(1.2)
    print(f"Tin có tín hiệu đề xuất: {len(out)} (Google News: {nq}/{len(QUERIES)} truy vấn trả lời)", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--batch", type=int, default=60)
    a = ap.parse_args()
    c = MongoClient(mongo_uri())
    db = c["dc_commodity"]
    reg, raw = db["Infra_Projects_Registry"], c["dc_news"]["project_news_raw"]
    news = gather(c, a.days)
    if not news:
        return
    docs = list(reg.find({"active": True}, {"_id": 0, "id": 1, "tid": 1, "name": 1, "display_name": 1, "aliases": 1}))
    tracked = {str(d["tid"]): (d.get("display_name") or d.get("name") or "") + " · " + "; ".join(
               [x for x in (d.get("aliases") or []) if isinstance(x, str)][:4]) for d in docs if d.get("tid")}
    allreg = list(reg.find({}, {"id": 1, "tid": 1}))
    used = {d.get("id") for d in allreg}
    tid = max((d.get("tid") or 0 for d in allreg), default=0)
    from step2_radar import _slug
    today = dt.date.today().isoformat()
    key = lambda x: re.sub(r"[^a-z0-9]", "", __import__("unicodedata").normalize("NFKD", x.lower().replace("đ", "d")).encode("ascii", "ignore").decode())
    newkeys = {}                                  # tên chuẩn hoá → tid mới trong lần chạy này (chặn trùng giữa các lô)
    nnew = nmatch = nprop = 0
    for i in range(0, len(news), a.batch):       # TUẦN TỰ: đề xuất mới của lô trước có trong dang_theo_doi của lô sau
        part = news[i:i + a.batch]
        props = _ask({"tin": [{"i": i + j, "date": n.get("date"), "source": n.get("source"), "title": n.get("title"),
                               "desc": (n.get("description") or "")[:300]} for j, n in enumerate(part)], "dang_theo_doi": tracked})
        print(f"  lô {i // a.batch + 1}: {len(props)} đề xuất", flush=True)
        for p in props:
            if not isinstance(p, dict) or not p.get("name") or not p.get("by"):
                continue
            ids = [n for n in p.get("tin") or [] if isinstance(n, int) and 0 <= n < len(news)]
            if not ids:
                continue
            nprop += 1
            name = re.sub(r"\s+", " ", str(p["name"])).strip()
            k = str(p.get("khop_tid"))
            if k not in tracked and key(name) in newkeys:
                k = str(newkeys[key(name)])
            if k in tracked:
                t = int(k); nmatch += 1
                print(f"  = {t:>5} {tracked[k][:60]} ← {p['by']} · {len(ids)} tin")
            else:
                if RN.lint_name(name):
                    print(f"  ! bỏ tên chưa đạt quy tắc: {name} {RN.lint_name(name)}")
                    continue
                al = [x for x in (p.get("aliases") or []) if isinstance(x, str) and 6 <= len(x) <= 80][:5]
                tid += 1; t = tid; nnew += 1
                print(f"  + {t:>5} {name} · {p['by']} · {p.get('cat')} · {p.get('giai_doan')}" + (f" · {p['tmdt']:,.0f} tỷ" if isinstance(p.get("tmdt"), (int, float)) else "")
                      + f" · {len(ids)} tin · bí danh {al}")
                if not a.dry:
                    reg.update_one({"id": _slug(name, used)}, {"$set": {
                        "tid": t, "name": name, "display_name": name, "name_at": today,
                        "category": p.get("cat") if p.get("cat") in RN.CATS else "Đường bộ",
                        "aliases": [name] + al, "active": True, "origin": "proposal_scout", "radar_proposal": True,
                        "proposal_hint": {"by": str(p["by"])[:60], "tmdt": p.get("tmdt"), "loc": p.get("loc"),
                                          "giai_doan": "đã chọn nhà đầu tư / có chủ trương" if p.get("giai_doan") == "da_chon" else "đề xuất"},
                        "added_at": today}},
                        upsert=True)
                tracked[str(t)] = name + " · " + "; ".join(al[:4])
                newkeys[key(name)] = t
            if not a.dry:
                ops = [UpdateOne({"url": news[n]["url"]}, {
                    "$setOnInsert": {k2: v for k2, v in news[n].items() if k2 not in ("projects", "_id")} | {"scraped_at": today},
                    "$addToSet": {"projects": t}}, upsert=True) for n in ids if news[n].get("url")]
                if ops:
                    raw.bulk_write(ops)
    print(f"Xong: {nprop} đề xuất · khớp dự án có sẵn {nmatch} · thêm mới {nnew}" + (" (chạy thử)" if a.dry else ""))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

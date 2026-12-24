# -*- coding: utf-8 -*-
"""
step3_newsflow.py — Dòng tin infra từ project_news_raw (do step1 scrape trực tiếp 16 báo).

ĐỘC LẬP với dc_news. Deterministic, KHÔNG cần AI. Đọc dc_news.project_news_raw (đã khớp
dự án, có field `projects`=[id tracker]) → lọc CỘT MỐC tiến độ (is_progress) →
ghi dc_commodity.Infra_Newsflow (1 doc/bài, upsert theo url).

  python step3_newsflow.py            # toàn bộ project_news_raw
  python step3_newsflow.py --days 30  # chỉ 30 ngày gần đây
"""
import argparse
import datetime as dt

from pymongo import MongoClient, UpdateOne

from lib_db import mongo_uri
from lib_marks import is_relevant, news_tag, re_tids
from lib_projects import split_linked

SRC_DB, SRC_COLL = "dc_news", "project_news_raw"
OUT_DB, OUT_COLL = "dc_commodity", "Infra_Newsflow"


def run(days=None, dry=False):
    c = MongoClient(mongo_uri(), serverSelectionTimeoutMS=20000)
    src = c[SRC_DB][SRC_COLL]
    coll = c[OUT_DB][OUT_COLL]
    coll.create_index("url", unique=True)
    coll.create_index("date")
    RE = re_tids(c[OUT_DB])
    cutoff = (dt.date.today() - dt.timedelta(days=days)).isoformat() if days else None

    matched = added = 0
    ops = []

    def flush():
        nonlocal added
        if ops:
            added += coll.bulk_write(ops, ordered=False).upserted_count
            ops.clear()

    for doc in src.find({}):
        date = (doc.get("date") or "")[:10]
        if cutoff and date and date < cutoff:
            continue
        title = (doc.get("title") or "").strip()
        desc = doc.get("description") or ""
        # Dòng tin lấy MỌI tin về dự án (không đòi cột mốc), chỉ bỏ rác (tai nạn/án/PR bán hàng).
        # Post Facebook đã lọc tay lúc thu thập → miễn lọc.
        tids = doc.get("projects") or []
        if not tids:
            continue
        fixed = split_linked(title, tids)          # đường nối sân bay ≠ sân bay, cầu gần cảng ≠ cảng (dự án riêng)
        if fixed != sorted(tids):
            tids = fixed
            if not dry:
                src.update_one({"_id": doc["_id"]}, {"$set": {"projects": tids}})
        if doc.get("source") != "facebook" and not is_relevant(title + " " + desc, all(t in RE for t in tids)):
            continue
        matched += 1
        url = doc.get("url") or str(doc.get("_id"))
        # dt = giờ đăng thật 'YYYY-MM-DDTHH:MM' (nếu nguồn có meta giờ), else '' → web sort theo giờ
        rec = {"url": url, "date": date, "dt": doc.get("dt") or "", "source": doc.get("source", "?"),
               "title": title, "projects": tids, "tag": news_tag(title)}
        if not dry:
            # $set để REFRESH projects (sau khi thêm alias / re-match); upsert bài mới
            ops.append(UpdateOne({"url": url}, {"$set": rec}, upsert=True))
            if len(ops) >= 1000:
                flush()
    flush()
    total = "dry" if dry else coll.estimated_document_count()
    print(f"Cột mốc: {matched} bài · thêm mới: {added} · tổng Infra_Newsflow: {total}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None, help="Chỉ N ngày gần đây (mặc định: tất cả)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    run(a.days, a.dry_run)

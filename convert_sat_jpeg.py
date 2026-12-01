# -*- coding: utf-8 -*-
"""convert_sat_jpeg.py — Chuyển ảnh vệ tinh PNG của trang hạ tầng (satellite_export/manifest.csv) sang JPEG để giảm
dung lượng (PNG nặng gấp 3–4 lần). Giữ nguyên kích thước và tên, chỉ đổi đuôi; cập nhật manifest. Chạy lại vô hại.
  python convert_sat_jpeg.py [--quality 85] [--dry-run]"""
import argparse, csv, os
from concurrent.futures import ThreadPoolExecutor
from PIL import Image

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "satellite_export")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--quality", type=int, default=85); ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    path = os.path.join(ROOT, "manifest.csv")
    with open(path, encoding="utf-8") as f:
        rd = csv.DictReader(f); fields = rd.fieldnames; rows = list(rd)
    todo = [r for r in rows if r["file"].lower().endswith(".png") and os.path.exists(os.path.join(ROOT, r["file"]))]
    before = sum(os.path.getsize(os.path.join(ROOT, r["file"])) for r in todo)
    print(f"{len(todo)} ảnh PNG, {before/1e6:.0f} MB")
    if a.dry_run or not todo:
        return

    def conv(r):
        src = os.path.join(ROOT, r["file"]); rel = r["file"][:-4] + ".jpg"; dst = os.path.join(ROOT, rel)
        Image.open(src).convert("RGB").save(dst, "JPEG", quality=a.quality, optimize=True)
        os.remove(src); r["file"] = rel
        return os.path.getsize(dst)
    with ThreadPoolExecutor(8) as ex:
        after = sum(ex.map(conv, todo))
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)
    print(f"→ JPEG {after/1e6:.0f} MB (giảm {100*(1-after/before):.0f}%)")


if __name__ == "__main__":
    main()

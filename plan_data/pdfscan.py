# -*- coding: utf-8 -*-
"""Liệt kê theo trang: số ký tự chữ, ảnh lớn nhất — để tìm trang bản vẽ trong PDF. python pdfscan.py <pdf> [kw ...]"""
import sys, pymupdf
doc = pymupdf.open(sys.argv[1]); kws = [k.lower() for k in sys.argv[2:]]
print(sys.argv[1], len(doc), "trang")
for i, p in enumerate(doc, 1):
    t = p.get_text(); ims = p.get_images(full=True)
    big = max(((im[2], im[3]) for im in ims), default=(0, 0), key=lambda x: x[0] * x[1])
    hit = [k for k in kws if k in t.lower()]
    if big[0] * big[1] > 400000 or hit or len(doc) <= 14:
        print(f"  tr.{i}: {len(t.strip())} ky tu, {len(ims)} anh, lon nhat {big[0]}x{big[1]} {hit} | {t.strip()[:70]!r}")

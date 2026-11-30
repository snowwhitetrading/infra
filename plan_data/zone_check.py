# -*- coding: utf-8 -*-
"""Vẽ ranh phân khu lên bản vẽ và lên ảnh vệ tinh các tháng; tính tỷ lệ mặt phủ theo phân khu.
  python zone_check.py <thư mục dự án> <thư mục satellite_export>
Ra: work/zones_on_plan.jpg, work/zone_<tháng>.png (ảnh phóng 4x có ranh), work/zone_stats.csv
Phân loại mặt phủ từ ảnh màu thật (chỉ để THAM KHẢO, kết luận do người/Claude đọc ảnh):
  nước · cây xanh · đất trống/san nền (nâu, sáng) · bề mặt xây dựng (xám/trắng sáng) · khác."""
import csv
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

proj, satroot = sys.argv[1], sys.argv[2]
Z = json.load(open(os.path.join(proj, "zones.json"), encoding="utf-8"))
fit = Z["fit"]
W = os.path.join(proj, "work")
c, s = math.cos(math.radians(fit["rot_deg"])), math.sin(math.radians(fit["rot_deg"]))


def to_sat(p):
    x, y = p[0] - fit["plan_px"][0], p[1] - fit["plan_px"][1]
    return (fit["sat_px"][0] + fit["scale"] * (c * x - s * y), fit["sat_px"][1] + fit["scale"] * (s * x + c * y))


COL = ["#ff3b30", "#ff9500", "#ffcc00", "#34c759", "#00c7be", "#007aff", "#5856d6", "#af52de", "#ffffff"]
os.makedirs(W, exist_ok=True)
pv = Image.open(os.path.join(proj, Z.get("plan_image", "work/plan_view.jpg"))).convert("RGB")
d = ImageDraw.Draw(pv)
for i, z in enumerate(Z["zones"]):
    pts = [tuple(p) for p in z["poly"]]
    d.line(pts + [pts[0]], fill="black", width=5); d.line(pts + [pts[0]], fill=COL[i % 9], width=2)
    cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    d.text((cx - 6, cy - 8), z["id"], fill="black")
pv.save(os.path.join(W, "zones_on_plan.jpg"), quality=88)

rows = [r for r in csv.DictReader(open(os.path.join(satroot, "manifest.csv"), encoding="utf-8")) if r["site_key"] == Z["site_key"]]
rows.sort(key=lambda r: r["month"])
out = []
K = 4
for r in rows:
    im = Image.open(os.path.join(satroot, r["file"])).convert("RGB")
    a = np.asarray(im, dtype="float32")
    R, G, B = a[..., 0], a[..., 1], a[..., 2]
    br = (R + G + B) / 3
    water = (B >= R) & (G >= R * 0.95) & (br < 120) & (G < B * 1.25)
    veg = (G > R * 1.06) & (G > B * 1.10) & ~water
    soil = (R > G * 1.06) & (G > B * 1.04) & (br > 95) & ~water
    built = (br > 150) & ~soil & ~veg & ~water
    big = im.resize((im.size[0] * K, im.size[1] * K), Image.LANCZOS)
    dd = ImageDraw.Draw(big)
    for i, z in enumerate(Z["zones"]):
        sp = [to_sat(p) for p in z["poly"]]
        m = Image.new("L", im.size, 0)
        ImageDraw.Draw(m).polygon(sp, fill=1)
        mk = np.asarray(m, dtype=bool)
        n = int(mk.sum())
        bp = [(x * K, y * K) for x, y in sp]
        dd.line(bp + [bp[0]], fill="black", width=4); dd.line(bp + [bp[0]], fill=COL[i % 9], width=2)
        cx, cy = sum(p[0] for p in bp) / len(bp), sum(p[1] for p in bp) / len(bp)
        dd.text((cx - 4, cy - 6), z["id"], fill="white", stroke_width=2, stroke_fill="black")
        if n:
            out.append({"month": r["month"], "date": r["capture_date"], "cloud": r["aoi_cloud_pct"], "zone": z["id"], "px": n,
                        "veg": round(100 * veg[mk].mean()), "soil": round(100 * soil[mk].mean()),
                        "built": round(100 * built[mk].mean()), "water": round(100 * water[mk].mean()),
                        "bright": round(float(br[mk].mean()))})
    big.save(os.path.join(W, f"zone_{r['month']}.png"))
with open(os.path.join(W, "zone_stats.csv"), "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
print(len(rows), "tháng,", len(Z["zones"]), "phân khu →", os.path.join(W, "zone_stats.csv"))

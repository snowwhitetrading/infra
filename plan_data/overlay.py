# -*- coding: utf-8 -*-
"""Chồng bản vẽ quy hoạch lên ảnh vệ tinh bằng phép đồng dạng (tỷ lệ + xoay + tịnh tiến) để dò tham số khớp.
  python overlay.py <plan.png> <sat.png> <out.png> <scale> <rot_deg> <plan_x> <plan_y> <sat_x> <sat_y> [alpha]
(plan_x, plan_y) trên bản vẽ sẽ trùng (sat_x, sat_y) trên ảnh vệ tinh; scale = px ảnh vệ tinh / px bản vẽ."""
import math
import sys

from PIL import Image

plan, sat, out = sys.argv[1:4]
s, rot, px, py, sx, sy = map(float, sys.argv[4:10])
alpha = float(sys.argv[10]) if len(sys.argv) > 10 else 0.5
P = Image.open(plan).convert("RGBA")
S = Image.open(sat).convert("RGBA")
c, n = math.cos(math.radians(rot)), math.sin(math.radians(rot))
# ảnh vệ tinh (X,Y) → bản vẽ (x,y):  [x;y] = R(-rot)/s · ([X;Y] − [sx;sy]) + [px;py]
a, b, d, e = c / s, n / s, -n / s, c / s
W = P.transform(S.size, Image.AFFINE, (a, b, px - a * sx - b * sy, d, e, py - d * sx - e * sy), resample=Image.BILINEAR)
W.putalpha(W.getchannel("A").point(lambda v: int(v * alpha)))
Image.alpha_composite(S, W).convert("RGB").save(out)

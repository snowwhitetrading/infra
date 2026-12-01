# -*- coding: utf-8 -*-
"""
re_names.py — MỘT bảng tên gọi dùng chung cho trang hạ tầng và trang bất động sản.

  group_of(dev, name)   tên chủ đầu tư viết đủ kiểu ("Công ty Cổ phần Vinhomes", "Tập đoàn Vingroup - Công ty Cổ phần",
                        "Sungroup", "Masterise Homes"...) → MỘT tên tập đoàn. Nhãn trùng với developer_groups của trang hạ
                        tầng (Vingroup, Sun Group, Masterise, THACO, Sovico) nên tab Tập đoàn hai trang gọi cùng một tên.
  caf_title(title)      tên dự án trên Cafeland bỏ phần mô tả ("Căn hộ chung cư ...", "... tại TP.HCM").
  PROJECT_ALIAS         dự án bị ghi hai tên trong dữ liệu giá / tin rao → gộp về một tên.
  TOWN_PN               khu đô thị theo dõi ở trang hạ tầng ↔ tên dự án có giá ở trang bất động sản (cùng một dự án).

Nguyên tắc: tên dự án theo tên thương mại chủ đầu tư công bố; địa danh để trong ngoặc. Thêm tập đoàn mới thì thêm một dòng
vào GROUPS — mẫu khớp trên chuỗi đã bỏ dấu, viết thường.
"""
import re
import unicodedata


def norm(s):
    t = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


# (tên tập đoàn, mẫu trên tên chủ đầu tư, mẫu trên tên dự án — dùng khi dữ liệu không ghi chủ đầu tư)
GROUPS = [
    ("Vingroup", r"vinhomes|vingroup|vinpearl|vincom|^times city$|^smart city$", r"\bvinhomes\b|\bvinpearl\b|times city|royal city"),
    ("Sun Group", r"sun ?group|mat troi|sun property", r"^sun (elite|porto|urban|grand|cosmo|symphony|ponte|neo|marina|riverside)\b"),
    ("Masterise", r"masteri", r"\bmasteri\b|^lumiere\b|grand marina|the global city"),
    ("THACO", r"\bthaco\b|truong hai|dai quang minh", r"sala\b.*dai quang minh"),
    ("Sovico", r"\bsovico\b|phu long", None),
    ("Novaland", r"\bnova", r"\bnovaworld\b|^aqua city\b"),
    ("Sunshine", r"sunshine", r"^sunshine\b"),
    ("Ecopark", r"ecopark", r"\becopark\b"),
    ("Gamuda Land", r"gamuda", r"\bgamuda\b|celadon city"),
    ("MIK Group", r"\bmik ?group|^imperia$", r"^imperia\b"),
    ("Nam Long", r"nam long|^waterpoint$|^izumi city$", r"waterpoint|izumi city|\bmizuki\b|\bakari\b"),
    ("CapitaLand", r"capitaland|^sycamore$|^lumi$", None),
    ("Khang Điền", r"khang dien", None),
    ("Phú Mỹ Hưng", r"phu my hung", None),
    ("Phát Đạt", r"phat dat", None),
    ("Hưng Thịnh", r"hung thinh", None),
    ("TNR Holdings", r"\btnr\b", None),
    ("DIC Corp", r"dic corp", None),
    ("Đất Xanh", r"dat xanh", None),
    ("Hải Phát", r"hai phat", None),
    ("Vạn Phúc", r"van phuc", r"^van phuc\b"),
    ("Ciputra", r"ciputra", None),
    ("Hoàng Huy", r"hoang huy", None),
    ("Bcons", r"bcons", None),
]


def group_of(dev, name=""):
    d, n = norm(dev), norm(name)
    for g, pd, pn in GROUPS:
        if d and re.search(pd, d):
            return g
    for g, pd, pn in GROUPS:                    # chủ đầu tư trống hoặc chỉ ghi tên thương hiệu → suy từ tên dự án
        if True:
            if pn and re.search(pn, n + " | " + d):
                return g
    return ""


_PRE = re.compile(r"^(dự án (khu )?(căn hộ |chung cư )?|căn hộ chung cư |khu căn hộ |phân khu căn hộ |chung cư |căn hộ |phân khu )", re.I)
_SUF = re.compile(r"\s+tại\s+\S.*$", re.I)


def caf_title(t):
    """"Căn hộ chung cư Metrolines Vinhomes Smart City: Dự án..." → "Metrolines Vinhomes Smart City"."""
    s = re.sub(r"\s+", " ", (t or "").split(":")[0]).strip()
    s2 = _SUF.sub("", _PRE.sub("", s)).strip()
    s = s2 if len(s2) >= 4 else s
    return (s[:1].upper() + s[1:])[:70]


_STOP = set("khu do thi du an chung cu can ho the kdt tai to hop moi phuc nha o va city park phan tp hcm ha noi".split())


def same_project(a, b):
    """Hai tên có chung ít nhất một từ riêng (không tính từ chung như 'khu đô thị', 'the', 'park')."""
    return bool((set(norm(a).split()) - _STOP) & (set(norm(b).split()) - _STOP))


PROJECT_ALIAS = {                       # tên trong dữ liệu giá / tin rao → tên chuẩn
    "Vinhomes Green Paradise Cần Giờ": "Vinhomes Green Paradise",
}

TOWN_PN = {                             # tid ở trang hạ tầng → dự án có giá ở trang bất động sản
    1297: "Vinhomes Green Paradise",
    1306: "Vinhomes Saigon Park",
}


# Tên hiển thị CHUẨN của khu đô thị theo dõi (cả hai trang): "<tên thương mại / tên gọi> (<địa danh>)".
# Dự án Vingroup có tên thương mại thì dùng "Vinhomes <tên>"; còn lại "Khu đô thị <tên gọi>", bỏ tính từ chung
# (mới, hỗn hợp, đa mục tiêu...). Tên gốc trong DB giữ nguyên (tin tức và bí danh khớp theo tên gốc).
TOWN_NAME = {
    3: "Khu đô thị Bãi Đất Đỏ (Phú Quốc)",
    1280: "Khu đô thị thể thao Olympic (Thượng Phúc, Hà Nội)",
    1296: "Vinhomes Hạ Long Xanh (Quảng Ninh)",
    1297: "Vinhomes Green Paradise (Cần Giờ, TP.HCM)",
    1298: "Da Nang Downtown (Đà Nẵng)",
    1299: "Khu đô thị Bình Quới - Thanh Đa (TP.HCM)",
    1300: "Khu đô thị vịnh Cam Ranh (Khánh Hòa)",
    1301: "Khu đô thị Tam Hưng - Bình Minh (Hà Nội)",
    1302: "Khu đô thị Vĩnh Hưng (Hà Nội)",
    1303: "Khu đô thị Cam Lâm (Khánh Hòa)",
    1304: "Sun Elite City (Bãi Cháy, Quảng Ninh)",
    1305: "Khu đô thị - cảng An Tây (TP.HCM)",
    1306: "Vinhomes Saigon Park (Hóc Môn, TP.HCM)",
    1307: "Blanca City (Vũng Tàu, TP.HCM)",
    1308: "Vinhomes King Park (Bắc Ninh)",
    1309: "Khu đô thị Bà Nà - Suối Mơ (Đà Nẵng)",
    1310: "Tổ hợp nghỉ dưỡng casino Vân Đồn (Quảng Ninh)",
    1311: "Ba khu đô thị Sun Group (Quảng Trị)",
    1312: "Khu đô thị sân bay Gia Bình 1 (Bắc Ninh)",
    1313: "Khu đô thị Nha Trang (Khánh Hòa)",
    1314: "Hanoi Seasons Garden (Cao Xà Lá, Hà Nội)",
    1315: "Khu nghỉ dưỡng U Bò - Thác Chuối (Quảng Trị)",
    1316: "Khu đô thị Tu Bông (Khánh Hòa)",
    1317: "Khu nghỉ dưỡng vịnh Cát Bà (Hải Phòng)",
}


def town_name(tid, name):
    return TOWN_NAME.get(tid, name)

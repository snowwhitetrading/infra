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


# Tên hiển thị CHUẨN cho các dự án hạ tầng (cả hai trang). Quy ước:
#  - gọi theo cách phổ biến: "Sân bay X" (tên chính thức "Cảng hàng không ..." để trong bí danh), "Cao tốc A – B",
#    "Metro số N <thành phố> (<đoạn>)", "Nhiệt điện ...", "Thủy điện ...", "Quốc lộ N", "Vành đai N <thành phố>";
#  - chỉ viết hoa chữ đầu và tên riêng; bỏ tiền tố "Dự án", "Đầu tư";
#  - phạm vi/địa danh để trong ngoặc ở cuối: "(mở rộng)", "(giai đoạn 2)", "(nhà ga T3)", "(TP.HCM)";
#  - một kiểu gạch "–" giữa hai địa danh; bỏ tên tập đoàn trong ngoặc (đã có cột tập đoàn).
# Tên gốc trong DB giữ nguyên (tin tức và bí danh khớp theo tên gốc). Dự án mới chưa có ở đây → display_name() tự
# sửa những lỗi phổ biến (viết hoa từng chữ, "Dự án", viết tắt NMNĐ/NMTĐ...).
DISPLAY_NAME = {
    # sân bay
    2: "Sân bay Phú Quốc (mở rộng)",
    11: "Sân bay Gia Bình",
    12: "Đài kiểm soát không lưu sân bay Gia Bình",
    19: "Sân bay Long Thành",
    1329: "Sân bay Long Thành (giai đoạn 2)",
    40: "Sân bay Tân Sơn Nhất (nhà ga T3)",
    250: "Sân bay Tân Sơn Nhất",
    192: "Sân bay Phù Cát (đường cất hạ cánh số 2)",
    258: "Sân bay Phù Cát",
    209: "Sân bay Rạch Giá",
    208: "Sân bay Thổ Chu",
    185: "Sân bay Tây Ninh",
    190: "Sân bay Liên Khương",
    269: "Sân bay Vân Đồn (mở rộng giai đoạn 2)",
    75: "Sân bay Nội Bài (mở rộng)",
    205: "Sân bay Cà Mau (nâng cấp, mở rộng)",
    7: "Đường kết nối sân bay Gia Bình – Hà Nội",
    1259: "Đường Trần Quốc Hoàn – Cộng Hòa (TP.HCM)",
    8: "Đường kết nối sân bay Gia Bình – Hà Nội (đoạn Bắc Ninh)",
    13: "BT1 – Đường kết nối trực tiếp sân bay Gia Bình",
    14: "BT2 – Khu tái định cư sân bay Gia Bình",
    15: "BT3 – Hoàn trả hạ tầng sân bay Gia Bình (sông, điện, trường học)",
    16: "Dự án đối ứng BT1 (sân bay Gia Bình)",
    17: "Dự án đối ứng BT2 (sân bay Gia Bình)",
    18: "Dự án đối ứng BT3 (sân bay Gia Bình)",
    # Phú Quốc
    1: "Trung tâm hội nghị APEC (Phú Quốc)",
    4: "Khu du lịch sinh thái Núi Ông Quán (Phú Quốc)",
    5: "Tàu điện LRT Phú Quốc (đoạn 1)",
    1326: "Nhà máy suất ăn hàng không (Phú Quốc)",
    6: "Khu liên hợp thể thao quốc gia Rạch Chiếc (TP.HCM)",
    # metro
    26: "Metro số 2 Hà Nội (Nam Thăng Long – Trần Hưng Đạo)",
    27: "Metro số 4 TP.HCM",
    32: "Metro số 5 Hà Nội (Văn Cao – Hòa Lạc)",
    34: "Metro TP.HCM – Bình Dương",
    61: "Metro số 2 TP.HCM (Bến Thành – Tham Lương)",
    90: "Metro số 1 TP.HCM (Bến Thành – Suối Tiên)",
    95: "Metro số 2A TP.HCM (Bến Thành – Thủ Thiêm)",
    109: "Metro số 2A Hà Nội (Cát Linh – Hà Đông)",
    112: "Metro số 3 Hà Nội (Nhổn – ga Hà Nội)",
    253: "Metro số 1 TP.HCM kéo dài (Suối Tiên – Long Thành)",
    1196: "Metro số 1 Hà Nội (Thường Tín – Ngọc Hồi – Yên Viên – Nội Bài)",
    1197: "Metro số 8 Hà Nội (Hòa Lạc – Sơn Đồng – Mai Dịch – Dương Xá)",
    1198: "Metro số 10 Hà Nội (Cổ Loa – Võ Chí Công – Times City)",
    1199: "Metro số 14 Hà Nội (cầu Thăng Long – Hồng Hà – Ocean Park)",
    1286: "Metro số 3 Hà Nội (ga Hà Nội – Hoàng Mai)",
    1262: "Metro số 3 TP.HCM (An Hạ – Hiệp Bình Phước)",
    1266: "Đường sắt nối hai sân bay Tân Sơn Nhất – Thủ Thiêm – Long Thành (TP.HCM)",
    1267: "Đường sắt đô thị Đà Nẵng",
    # đường bộ, cầu, nút giao — sửa viết hoa từng chữ, tiền tố, phạm vi
    85: "Cầu đường Nguyễn Khoái (TP.HCM)",
    87: "Đường Trần Bình Trọng (mở rộng, TP.HCM)",
    88: "Đường vượt biển Cần Giờ – Vũng Tàu",
    89: "Quốc lộ 13 (mở rộng)",
    91: "Đường Võ Văn Kiệt nối dài",
    92: "Vành đai 2 TP.HCM",
    97: "Cầu đường Bình Tiên (TP.HCM)",
    98: "Rạch Xuyên Tâm (TP.HCM)",
    99: "Đường liên phường Thới An – Thạnh Xuân (TP.HCM)",
    100: "Cải tạo kênh Tham Lương – Bến Cát – rạch Nước Lên (TP.HCM)",
    106: "Đường liên cảng Cát Lái – Vành đai 3 (TP.HCM)",
    108: "Nút giao Phạm Tu – Xa La (Hà Nội)",
    113: "Trục không gian Quốc lộ 1A (Vành đai 1 – nút giao Cầu Giẽ, Hà Nội)",
    125: "Cao tốc CT.33",
    129: "Cầu vượt biển Thuận An",
    130: "Cao tốc Bắc Kạn – Cao Bằng",
    131: "Cao tốc Chợ Mới – Bắc Kạn",
    132: "Đường nối Long An – Tân Ninh",
    133: "Cao tốc Gò Dầu – Xa Mát",
    137: "Đường ven biển Nghi Sơn – Cửa Lò",
    138: "Cao tốc Dầu Giây – Liên Khương",
    139: "Đường kết nối di sản văn hóa, du lịch dọc sông Hồng",
    140: "Cao tốc TP.HCM – Trung Lương – Mỹ Thuận (mở rộng)",
    141: "Đường phát triển vùng Đồng Tháp Mười",
    142: "Đường Cao Lãnh – Lộ Tẻ",
    144: "Đường giao thông hai bên bờ sông Bảo Định",
    146: "Trục giao thông đô thị TP.HCM – Long An – Tiền Giang",
    147: "Cao tốc Cao Lãnh – An Hữu",
    150: "Đường tỉnh 769 (nâng cấp, mở rộng)",
    151: "Đường ven sông Cái",
    155: "Cầu Mã Đà và đường kết nối",
    156: "Đường liên cảng Nhơn Trạch",
    158: "Đường tỉnh 25B",
    159: "Đường Bưng Môn",
    161: "Cao tốc Sơn La – Điện Biên – cửa khẩu Tây Trang",
    162: "Cao tốc Chí Thạnh – Vân Phong",
    163: "Cao tốc Khánh Hòa – Buôn Ma Thuột",
    164: "Cầu vượt biển ra đảo Hòn Khoai",
    165: "Cao tốc Cà Mau – Đất Mũi",
    167: "Đường vành đai ngoài Bạc Liêu",
    170: "Đường tỉnh ĐT.978 (nâng cấp)",
    173: "Đường tỉnh 941 (đoạn nối dài)",
    174: "Đường trục chính ven biển vào trung tâm Hà Tiên",
    178: "Quốc lộ 91 (nâng cấp, mở rộng)",
    180: "Cao tốc Lộ Tẻ – Rạch Sỏi",
    182: "Đường ven biển (đoạn qua Bạc Liêu)",
    186: "Cầu sông Lô",
    191: "Quốc lộ 28B (cải tạo, nâng cấp)",
    193: "Cầu vượt ngã tư Đồng Tâm",
    194: "Đường tỉnh 878",
    198: "Đường tỉnh ĐT.753 (nâng cấp, mở rộng)",
    200: "Quốc lộ 51",
    204: "Quốc lộ 1 (nâng cấp, mở rộng, Cà Mau)",
    213: "Đường tránh nam Hải Vân (nâng cấp, mở rộng)",
    215: "Quốc lộ 60 (nâng cấp, mở rộng)",
    219: "Đường 991B",
    220: "Cảng cạn Cái Mép",
    222: "Khu vực cảng Nhà Rồng – Khánh Hội",
    223: "Nút giao Gò Công",
    226: "Nút giao Mỹ Thủy",
    230: "Cao tốc Pháp Vân – Cầu Giẽ",
    231: "Cao tốc Vĩnh Hảo – Phan Thiết",
    232: "Hầm đường bộ qua đèo Hoàng Liên",
    233: "Cao tốc Cam Lộ – La Sơn",
    234: "Quảng trường trung tâm Gia Nghĩa",
    297: "Cao tốc Quảng Ngãi – Kon Tum",
    1071: "Nút giao Tân Vạn",
    1258: "Đường Hồ Chí Minh (các đoạn cao tốc, nâng cấp)",
    1261: "Cao tốc Long Thành – Hồ Tràm",
    1281: "Nút giao cao tốc Bến Lức – Long Thành với Quốc lộ 50",
    1282: "Công viên văn hóa Bến Nhà Rồng – Khánh Hội, bến Bạch Đằng và đường Nguyễn Tất Thành (TP.HCM)",
    1283: "Tổ hợp cảng Cái Mép Hạ hạ lưu, trung tâm logistics và khu công nghiệp – đô thị – dịch vụ",
    1284: "Cải tạo khu vực Hồ Tây và đường ven hồ (Hà Nội)",
}

_ABBR = [  # viết tắt khó đọc → chữ đầy đủ (áp cho cả dự án chưa có trong DISPLAY_NAME)
    (r"^NMNĐ LNG\b", "Nhiệt điện LNG"), (r"^NMNĐ\b", "Nhiệt điện"), (r"^NMTĐ\b", "Thủy điện"),
    (r"^NMĐ Hạt nhân\b", "Điện hạt nhân"), (r"\bNMĐ Hạt nhân\b", "điện hạt nhân"), (r"\bNMĐ\b", "nhà máy điện"), (r"^ĐD 500kV\b", "Đường dây 500kV"),
]
_COMMON = ("Cao Tốc", "Sân Bay", "Cầu Vượt", "Quốc Lộ", "Đường Tỉnh", "Nút Giao", "Vành Đai", "Mở Rộng", "Nâng Cấp",
           "Nối Dài", "Đường Ven Biển", "Ven Biển", "Kết Nối", "Cải Tạo", "Đoạn", "Và", "Liên Cảng", "Đường Bộ")


# ---------------------------------------------------------------- QUY TẮC ĐẶT TÊN (một nguồn duy nhất)
# Dùng cho: normalize_names.py (Claude chuẩn hoá tên mọi dự án → registry.display_name), onboard_projects.py (dự án mới),
# lint_name() (kiểm tra tự động). step5 ưu tiên registry.display_name; không có thì display_name() bên dưới.
CATS = ["Đường bộ", "Đường sắt/Metro", "Sân bay", "Cảng", "Cầu/Hầm", "Nút giao", "Kênh/Rạch", "Năng lượng", "Công nghiệp", "Toà nhà", "Khu đô thị"]
NAMING_RULES = """QUY TẮC ĐẶT TÊN HIỂN THỊ DỰ ÁN:
1. Khuôn: <Loại công trình> <Tên riêng hoặc Điểm đầu – Điểm cuối> (<phạm vi>, <địa phương>). Ngoặc chỉ khi cần.
2. Loại công trình theo cách gọi phổ biến, viết hoa chữ đầu, phần còn lại viết thường trừ tên riêng: "Cao tốc", "Đường sắt",
   "Đường sắt tốc độ cao", "Metro số N <Hà Nội|TP.HCM>", "Sân bay" (không dùng "Cảng hàng không quốc tế"), "Cảng", "Cầu",
   "Hầm", "Nút giao", "Quốc lộ N", "Đường tỉnh N", "Vành đai N <thành phố>", "Đường ven biển", "Nhiệt điện LNG", "Thủy điện",
   "Điện gió ngoài khơi", "Đường dây 500kV", "Khu đô thị", "Quảng trường", "Trung tâm hội nghị"…
   Khu đô thị/bất động sản mang thương hiệu thì giữ thương hiệu làm tên (vd "Vinhomes Green Paradise").
3. Tên riêng viết hoa đúng chính tả từng âm tiết (Cam Lộ, Thị Vải, Tân Sơn Nhất); không viết hoa từ thường (mở rộng, phía Tây → phía tây).
4. Giữa hai địa danh dùng gạch dài có cách: " – ". Không dùng "-" hay "—".
5. Phạm vi/giai đoạn để trong ngoặc ở cuối, đứng trước địa phương: "(mở rộng)", "(giai đoạn 2)", "(đoạn A – B)", "(nhà ga T3)".
6. Thêm địa phương (tỉnh/thành theo tên HIỆN HÀNH sau sáp nhập, hoặc quận/huyện + tỉnh với dự án đô thị) trong ngoặc
   khi tên chưa cho biết nơi chốn; không thêm khi tên đã có địa danh đủ rõ (Cao tốc Ninh Bình – Hải Phòng, Vành đai 3 TP.HCM).
   Viết "TP.HCM", "Hà Nội", "Đà Nẵng"… thống nhất; không viết "Tp", "TPHCM".
7. KHÔNG có trong tên: tiền tố "Dự án", "Đầu tư", "Xây dựng"; số tiền; tên nhà đầu tư/tập đoàn (trừ thương hiệu BĐS);
   hình thức đầu tư (BT, BOT, PPP, đề xuất); viết tắt khó hiểu (NMNĐ, TBA, ĐD → viết đầy đủ; giữ "LNG", "kV", "QL" → "Quốc lộ").
8. Ngắn gọn: tối đa khoảng 70 ký tự. Dự án gồm nhiều công trình thì gọi tên chung + nêu số lượng ("Lưới truyền tải 500kV
   cấp điện miền Bắc (9 công trình)") thay vì liệt kê.
9. Tên phải là tên người đọc báo nhận ra ngay; ưu tiên tên báo chí dùng nhiều nhất."""
_BAD = [(r"\s-\s|—", "gạch nối phải là ' – '"), (r"^(Dự án|Đầu tư|Xây dựng)\b", "bỏ tiền tố Dự án/Đầu tư"),
        (r"\d[\d.,]*\s*(tỷ|nghìn tỷ|triệu USD|tỷ USD)", "không ghi số tiền"), (r"\b(BOT|BT|PPP)\b|đề xuất", "không ghi hình thức đầu tư"),
        (r"\bTp\b|TPHCM|\bTp\.", "viết TP.HCM / tên thành phố chuẩn"), (r"Cảng [Hh]àng [Kk]hông", "dùng 'Sân bay'"),
        (r"\b(NMNĐ|NMTĐ|TBA|ĐD)\b", "viết đầy đủ, không viết tắt"),
        (r"\b(Mở Rộng|Nâng Cấp|Giai Đoạn|Phía Tây|Phía Đông|Chuyên Dùng|Liên Tỉnh)\b", "từ thường không viết hoa")]


def lint_name(name):
    """Danh sách lỗi so với NAMING_RULES (rỗng = đạt)."""
    s = name or ""
    out = [msg for pat, msg in _BAD if re.search(pat, s)]
    if len(s) > 80:
        out.append("quá dài (>80 ký tự)")
    return out


def display_name(tid, name):
    """Tên hiển thị chuẩn: khu đô thị (TOWN_NAME) → dự án hạ tầng (DISPLAY_NAME) → tự sửa lỗi phổ biến."""
    if tid in TOWN_NAME:
        return re.sub(r"\s+-\s+", " – ", TOWN_NAME[tid])
    if tid in DISPLAY_NAME:
        return DISPLAY_NAME[tid]
    s = re.sub(r"\s+", " ", name or "").strip()
    s = re.sub(r"^(Dự [Áá]n|Đầu tư)\s+", "", s)
    s = re.sub(r"^Cảng [Hh]àng [Kk]hông( [Qq]uốc [Tt]ế)?\s+", "Sân bay ", s)
    for pat, rep in _ABBR:
        s = re.sub(pat, rep, s)
    for w in _COMMON:                               # "Cao Tốc Gò Dầu" → "Cao tốc Gò Dầu" (giữ hoa ở chữ đầu câu)
        s = re.sub(r"(?<=\S )" + w + r"\b", w.lower(), s)
        if s.startswith(w):
            s = w[0] + w[1:].lower() + s[len(w):]
    s = re.sub(r"\s+\((Sun Group|Vingroup|Masterise|THACO|Sovico)\)$", "", s)
    s = re.sub(r"\s+-\s+", " – ", s)
    if "(" not in s:                                # phạm vi ở cuối tên → trong ngoặc: "... mở rộng" → "... (mở rộng)"
        s = re.sub(r"\s+((?:mở rộng|giai đoạn [0-9IV]+)(?:,? (?:mở rộng|giai đoạn [0-9IV]+))*)$", r" (\1)", s)
    return s[:1].upper() + s[1:]


def town_name(tid, name):
    """(giữ tên hàm cũ) — giờ áp quy ước tên chuẩn cho mọi dự án, không chỉ khu đô thị."""
    return display_name(tid, name)

# -*- coding: utf-8 -*-
"""
lib_marks.py — Sinh MARK ứng viên cho tracker từ tin tức tuần.

Nguồn: dc_commodity.Infra_News_Collection_Weekly_Digest (project_status.events,
        đã quét từ 4 báo cafef/vietstock/vneconomy/nguoiquansat).
Đích:  dc_commodity.Infra_Project_Tracker_Proposed — 1 doc/dự án, mảng marks
        "chờ duyệt" (tier thấp, có src + url + week_of). KHÔNG đụng data curated.

Nguyên tắc: MÁY chỉ đề xuất (tier company/directive), NGƯỜI duyệt nâng tier
rồi promote sang Infra_Project_Tracker.marks.

  python lib_marks.py                 # sinh đề xuất + in báo cáo
  python lib_marks.py --report-only   # chỉ in, không ghi DB
  python lib_marks.py --promote 11 2026-07  # đưa 1 đề xuất (id,tháng) vào tracker
"""
import argparse, os, re, sys, datetime as dt
from pymongo import MongoClient
from lib_db import mongo_uri

MONGO_URI = mongo_uri()
DB = "dc_commodity"
SRC_COLL = "Infra_News_Collection_Weekly_Digest"
TRACKER = "Infra_Project_Tracker"
PROPOSED = "Infra_Project_Tracker_Proposed"

# Map project_id (news backfill) -> id số của tracker (CV 5386)
PID2TID = {
    "apec_center": 1, "phu_quoc_airport": 2, "bai_dat_do": 3, "nui_ong": 4,
    "phu_quoc_tram": 5, "rach_chiec": 6, "road_giabinh_hanoi": 7,
    "road_giabinh_bacninh": 8, "rail_benthanh_cangio": 9, "rail_hanoi_quangninh": 10,
    "giabinh_airport": 11, "atc_tower": 12, "bt1": 13, "bt2": 14, "bt3": 15,
    "bt1_doiung": 16, "bt2_doiung": 17, "bt3_doiung": 18,
}

RX_DIRECTIVE = re.compile(
    r"thủ tướng|phó thủ tướng|chính phủ|quốc hội|ubnd|bộ (công an|xây dựng|tài chính)|"
    r"phê duyệt|chủ trương|chỉ đạo|quyết định|nghị quyết|yêu cầu hoàn thành|chốt hạn|háº¡n",
    re.I)
RX_CONTRACT = re.compile(r"ký hợp đồng|hợp đồng dự án|trúng thầu|chọn nhà (thầu|đầu tư)", re.I)
RX_START = re.compile(r"khởi công|động thổ|bấm nút|khởi động", re.I)
RX_DONE = re.compile(r"hoàn thành|khánh thành|vận hành|về đích|thông xe|cất nóc|đưa vào khai thác", re.I)
# Ngôn ngữ Ý ĐỊNH / HẠN (đề xuất/dự kiến/sắp/yêu cầu... + mốc) = CHƯA xảy ra.
# → KHÔNG đánh 'start'/'done' (tránh chấm "đã khởi công/đã xong" giả); Dòng tin gắn nhãn 'chỉ đạo'.
RX_INTENT = re.compile(
    r"(đề xuất|kiến nghị|đề nghị|dự kiến|kế hoạch|phương án|ý tưởng|nghiên cứu|xem xét|"
    r"muốn|mong muốn|xin chủ trương|phấn đấu|mục tiêu|quyết tâm|cam kết|yêu cầu|chốt|"
    r"hạn|trước ngày|trước tháng|trong năm|đặt mục tiêu|sắp|chuẩn bị)\s+\S*\s{0,3}\S{0,18}"
    r"(khởi công|động thổ|hoàn thành|thông xe|về đích|khánh thành|đưa vào|vận hành|hợp long)", re.I)

# CHỈ giữ CỘT MỐC TIẾN ĐỘ rời rạc: khởi công, hoàn thành hạng mục, GPMB, pháp lý,
# đấu thầu/hợp đồng/góp vốn. Whitelist hẹp + blacklist tin PR/bán hàng/tài chính DN.
RX_PROGRESS = re.compile(
    r"khởi công|động thổ|bấm nút|"
    r"cất nóc|hợp long|thông xe|khánh thành|nghiệm thu|hoàn thành|hoàn tất|về đích|"
    r"thi công|mũi thi công|đẩy nhanh|tăng tốc|tiến độ|lao dầm|đúc dầm|hầm|"
    r"đường băng|lắp đủ|\d+\s*/\s*\d+\s*nhịp|mái thép.*(nhịp|lắp)|cọc khoan nhồi|"
    r"đạt\s*\d+\s*%|\d+\s*%\s*(khối lượng|tiến độ|hoàn thành|kế hoạch|thô)|"
    r"giải phóng mặt bằng|gpmb|thu hồi đất|bàn giao (mặt bằng|\d)|tái định cư|cưỡng chế|"
    r"bồi thường|đền bù|bốc thăm|kiểm kê|dỡ nhà|nhường đất|di dời|\d+[\.,]?\d*\s*/\s*\d+[\.,]?\d*\s*ha|"
    r"phê duyệt|chủ trương đầu tư|điều chỉnh (quy hoạch|dự án|chủ trương|tổng mức)|quy hoạch phân khu|duyệt quy hoạch|"
    r"định mức|dự toán|khởi động|"
    r"ký hợp đồng|đấu thầu|chọn nhà (thầu|đầu tư)|trúng thầu|chốt (doanh nghiệp|nhà đầu tư)|"
    r"chốt hạn|yêu cầu hoàn thành|góp \d+% vốn|góp vốn|chấp thuận nhà đầu tư|"
    r"triển khai (theo hình thức|tuyến|siêu dự án)",
    re.I)

# Nếu trúng các mẫu này -> BỎ, dù có khớp progress (tin PR/thị trường/tài chính DN).
RX_NOISE = re.compile(
    r"giới đầu tư|săn dự án|săn |bán hàng|mở bán|ra mắt|căn hộ|biệt thự|"
    r"lợi nhuận|báo lãi|lãi kỷ lục|cổ phiếu|tài sản.*(triệu tỷ|tỷ usd)|tỷ phú|"
    r"kỷ lục|chứng minh năng lực|kỳ tích|made in vietnam|đô thị toàn cầu|"
    r"thương hiệu|nghỉ dưỡng|du lịch|đường bay|đón (chuyến bay|tàu bay)|"
    r"room tín dụng|năng lực tài chính|hưởng lợi|đẹp nhất|sức hút|"
    r"tai nạn|va chạm|lật xe|tông|bốc cháy|cháy xe|tử vong|thương vong|"
    r"bắt tạm giam|bạo hành|khởi tố|truy tố|trộm|cướp|đánh nhau|bạo lực|"
    r"cảnh sát giao thông|csgt|xử phạt|phạt nguội|nồng độ cồn|vi phạm (giao thông|tốc độ|nồng độ|trật tự)|"
    r"tuần tra|kiểm soát tải trọng|xe quá tải|phân luồng giao thông|đua xe|"
    r"cướp giật|ma túy|đánh bạc|lừa đảo|"
    r"ùn tắc|kẹt xe|ùn ứ|ách tắc|quá tải giao thông|giảm kẹt xe|thường xuyên kẹt",
    re.I)


def is_progress(stage, summary):
    blob = (stage or "") + " " + (summary or "")
    if RX_NOISE.search(blob):
        return False
    return bool(RX_PROGRESS.search(blob))


# Khu đô thị / toà nhà / BĐS du lịch: "căn hộ, mở bán, nghỉ dưỡng, du lịch…" LÀ nội dung của dự án → không coi là rác
# (vd "Sun Group làm khu đô thị … dịch vụ và du lịch nghỉ dưỡng" bị RX_NOISE chặn). Chỉ bỏ tai nạn/án/giao thông/chứng khoán.
RX_NOISE_RE = re.compile("|".join(x for x in RX_NOISE.pattern.split("|") if x not in (
    "săn dự án", "săn ", "bán hàng", "mở bán", "ra mắt", "căn hộ", "biệt thự", "đô thị toàn cầu", "thương hiệu",
    "nghỉ dưỡng", "du lịch", "đẹp nhất", "sức hút")), re.I)
RE_CATS = ("Khu đô thị", "Toà nhà")


def re_tids(db):
    """tid dự án bất động sản (registry category Khu đô thị / Toà nhà) — dùng bộ lọc rác nhẹ RX_NOISE_RE."""
    return {d["tid"] for d in db["Infra_Projects_Registry"].find({"category": {"$in": list(RE_CATS)}}, {"tid": 1}) if d.get("tid")}


def is_relevant(summary, realestate=False):
    """Tin VỀ dự án cho Dòng tin (không đòi cột mốc): chỉ bỏ rác (tai nạn/án/PR bán hàng...).
    realestate=True (mọi dự án của tin là khu đô thị / toà nhà): bỏ qua các từ BĐS/du lịch trong bộ lọc rác."""
    return not (RX_NOISE_RE if realestate else RX_NOISE).search(summary or "")


RX_GPMB = re.compile(r"giải phóng mặt bằng|gpmb|thu hồi đất|bàn giao (mặt bằng|\d)|tái định cư|"
                     r"đền bù|bồi thường|cưỡng chế|di dời|kiểm kê|bốc thăm|dỡ nhà", re.I)
RX_APPROVE = re.compile(r"phê duyệt|chủ trương đầu tư|điều chỉnh (quy hoạch|dự án|chủ trương|tổng mức)|"
                        r"duyệt quy hoạch|quy hoạch phân khu", re.I)


def news_tag(text):
    """Nhãn loại tin để hiện cạnh tin trong tab Tiến độ ('' = tin thường)."""
    t = text or ""
    # đề xuất/dự kiến/sắp khởi công-hoàn thành = định hướng, CHƯA xảy ra → 'chỉ đạo', không 'khởi công/hoàn thành'
    if RX_INTENT.search(t) and (RX_START.search(t) or RX_DONE.search(t)):
        return "chỉ đạo"
    if RX_START.search(t):
        return "khởi công"
    if RX_DONE.search(t):
        return "hoàn thành"
    if RX_CONTRACT.search(t):
        return "trúng thầu"
    if RX_APPROVE.search(t):
        return "phê duyệt"
    if RX_GPMB.search(t):
        return "mặt bằng"
    if RX_DIRECTIVE.search(t):
        return "chỉ đạo"
    if RX_PROGRESS.search(t):
        return "tiến độ"
    return ""


def infer_tier(text):
    if RX_CONTRACT.search(text):
        return "contract"
    if RX_DIRECTIVE.search(text):
        return "directive"
    return "company"


RX_DMY = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b")            # 15/1/2026
RX_MY = re.compile(r"(?:tháng\s*)?\b(\d{1,2})[/-](20\d{2})\b", re.I)       # tháng 1/2026
RX_Q = re.compile(r"quý\s*(iv|iii|ii|i|[1-4])\s*[/-]?\s*(20\d{2})", re.I)  # quý IV/2026
RX_YP = re.compile(r"(cuối|đầu|giữa)\s*(?:năm\s*)?(20\d{2})", re.I)        # cuối năm 2026 / cuối 2026
_QMO = {"i": 2, "ii": 5, "iii": 8, "iv": 11, "1": 2, "2": 5, "3": 8, "4": 11}
_YPMO = {"đầu": 2, "giữa": 6, "cuối": 12}


def event_month(text, pub_month):
    """Suy THÁNG SỰ KIỆN (YYYY-MM) từ ngày rõ trong text; CHỈ nhận mốc ≤ tháng đăng
    (sự kiện quá khứ/hiện tại — loại ngày tương lai vì đó là HẠN). Không có → '' (dùng tháng đăng)."""
    if not text or len(pub_month) < 7:
        return ""
    c = []
    for m in RX_DMY.finditer(text):
        mo = int(m.group(2))
        if 1 <= mo <= 12:
            c.append(f"{m.group(3)}-{mo:02d}")
    for m in RX_MY.finditer(text):
        mo = int(m.group(1))
        if 1 <= mo <= 12:
            c.append(f"{m.group(2)}-{mo:02d}")
    for m in RX_Q.finditer(text):
        c.append(f"{m.group(2)}-{_QMO[m.group(1).lower()]:02d}")
    for m in RX_YP.finditer(text):
        c.append(f"{m.group(2)}-{_YPMO[m.group(1).lower()]:02d}")
    past = [x for x in c if x <= pub_month]        # chỉ mốc đã tới (loại hạn tương lai)
    return max(past) if past else ""               # gần tháng đăng nhất = sự kiện đang được thuật


def _all_months(text):
    c = []
    for m in RX_DMY.finditer(text):
        mo = int(m.group(2))
        if 1 <= mo <= 12:
            c.append(f"{m.group(3)}-{mo:02d}")
    for m in RX_MY.finditer(text):
        mo = int(m.group(1))
        if 1 <= mo <= 12:
            c.append(f"{m.group(2)}-{mo:02d}")
    for m in RX_Q.finditer(text):
        c.append(f"{m.group(2)}-{_QMO[m.group(1).lower()]:02d}")
    for m in RX_YP.finditer(text):
        c.append(f"{m.group(2)}-{_YPMO[m.group(1).lower()]:02d}")
    return c


# 'hoàn thành/thông xe/về đích...' gắn với HẠN (ý-định) = tin nêu HẠN HOÀN THÀNH.
RX_FINISH = re.compile(r"hoàn thành|thông xe|về đích|khánh thành|đưa vào (khai thác|vận hành)|"
                       r"vận hành|thông tuyến|hợp long|xong", re.I)


def deadline_month(text, pub_month):
    """DETERMINISTIC: tin nêu HẠN HOÀN THÀNH (ý-định + mốc hoàn thành + ngày TƯƠNG LAI) →
    trả tháng hạn gần nhất (YYYY-MM); else ''. Dùng để trích hạn TỪ TIN (có nguồn), không để LLM bịa."""
    if not text or len(pub_month) < 7:
        return ""
    if not (RX_INTENT.search(text) and RX_FINISH.search(text)):
        return ""
    fut = sorted(x for x in _all_months(text) if x > pub_month)   # chỉ mốc TƯƠNG LAI
    return fut[0] if fut else ""                                   # hạn gần nhất


# Tín hiệu NHỊP ĐỘ từ tin (để đánh giá chậm/vượt/đúng khi TIN NÓI RÕ — mở rộng để phủ nhiều cách diễn đạt).
RX_DELAY = re.compile(                                        # 'chậm' RÕ RÀNG + rủi ro trễ RÕ (bỏ vướng MB/gia hạn/đội vốn — quá phổ biến)
    r"chậm tiến độ|chậm trễ|thi công chậm|chậm nhất là|chậm so với (kế hoạch|tiến độ|dự kiến)|"
    r"lùi (tiến độ|thời điểm hoàn thành|thời gian hoàn thành|mốc hoàn thành|ngày hoàn thành|thời hạn|tiến độ hoàn thành)|"
    r"trễ hẹn|lỡ hẹn|lỡ tiến độ|trễ tiến độ|trượt tiến độ|vỡ tiến độ|nguy cơ (chậm|trễ|vỡ tiến độ|không kịp|lỡ tiến độ)|"
    r"cản tiến độ|cản trở tiến độ|khó (về đích|hoàn thành đúng|đúng hạn|kịp tiến độ)|chưa thể hoàn thành|"
    r"đình trệ|đắp chiếu|thi công cầm chừng|ngừng thi công|quá hạn|nợ tiến độ|thất hứa|ì ạch|dậm chân tại chỗ", re.I)
RX_AHEAD = re.compile(
    r"về đích sớm|vượt tiến độ|sớm hơn (kế hoạch|dự kiến|tiến độ|hạn|so)|vượt kế hoạch|vượt mốc tiến độ|"
    r"hoàn thành sớm|xong sớm|trước (thời hạn|hạn|kế hoạch|tiến độ)|rút ngắn (tiến độ|thời gian)|thần tốc|"
    r"băng băng về đích|đích sớm", re.I)
# WHITELIST nhà đầu tư tư nhân (hạ tầng) — tên (regex str) + tên canonical.
_INVESTORS = [
    (r"vinspeed|vingroup|vinhomes", "Vingroup"),
    (r"sun ?group|tập đoàn mặt trời", "Sun Group"),
    (r"masterise|\bmai\b", "Masterise"),
    (r"đèo cả", "Đèo Cả"),
    (r"becamex", "Becamex"),
    (r"geleximco", "Geleximco"),
    (r"t ?& ?t|cienco ?-? ?4", "T&T"),
    (r"tasco", "Tasco"),
    (r"trung nam", "Trung Nam"),
    (r"xuân trường", "Xuân Trường"),
    (r"cường thuận", "Cường Thuận"),
    (r"đức long", "Đức Long"),
    (r"thaco|trường hải", "Thaco"),
    (r"him lam", "Him Lam"),
    (r"ecopark", "Ecopark"),
    (r"sovico", "Sovico"),
    (r"\bipp\b|hạnh nguyễn", "IPP Group"),
    (r"hateco", "Hateco"),
    (r"đại dũng", "Đại Dũng"),
    (r"\bmsc\b|maersk", "MSC/Maersk"),
]
_INV_LEAD = r"(?:tập đoàn |liên danh |ctcp |tổng công ty |công ty (?:cổ phần |cp |tnhh )?)?"
# Trích CHỦ ĐẦU TƯ THẬT: tên phải KỀ cụm xác nhận sở hữu — KHÔNG tính 'đề xuất/rút/trúng thầu'.
_INV_RX = [(re.compile(r"chủ đầu tư (?:dự án )?(?:là |gồm |:)?\s*" + _INV_LEAD + r"(?:" + s + r")", re.I),
            re.compile(r"(?:" + s + r")[^.]{0,30}(?:làm chủ đầu tư|được giao (?:làm )?chủ đầu tư|là chủ đầu tư)", re.I),
            nm) for s, nm in _INVESTORS]


def extract_investor(text):
    """Chủ đầu tư tư nhân THẬT (tên KỀ 'chủ đầu tư là X' / 'X làm chủ đầu tư'); '' nếu chỉ đề xuất/bỏ thầu."""
    t = text or ""
    for rx1, rx2, nm in _INV_RX:
        if rx1.search(t) or rx2.search(t):
            return nm
    return ""


RX_STATE = re.compile(                                       # tín hiệu DỰ ÁN CÔNG (vốn nhà nước)
    r"đầu tư công|ban quản lý dự án|bqlda|ban qlda|pmu|"
    r"(bộ (giao thông|xây dựng|gtvt)|ubnd[^.]{0,40})\s*(làm\s*)?chủ đầu tư|"
    r"chủ đầu tư (là )?(bộ|ubnd|ban quản lý dự án|sở giao thông)|"
    r"do (bộ|ubnd|ban quản lý)[^.]{0,30}(đầu tư|làm chủ đầu tư)|vốn ngân sách nhà nước", re.I)
RX_ONTRACK = re.compile(
    r"đúng tiến độ|đảm bảo tiến độ|bám sát (tiến độ|kế hoạch)|đúng kế hoạch|đúng hẹn|đáp ứng tiến độ|"
    r"theo đúng tiến độ|giữ vững tiến độ|đúng cam kết|hoàn thành đúng (hạn|hẹn|kế hoạch|tiến độ)|đúng mốc|"
    r"đảm bảo (hoàn thành|về đích) đúng", re.I)
# % khối lượng/tiến độ đã đạt (để so với kỳ vọng theo timeline)
RX_PCT = re.compile(r"(?:đạt|hoàn thành|thi công|thực hiện|tiến độ|khối lượng|sản lượng)\s*(?:khoảng\s*|hơn\s*|gần\s*)?"
                    r"(\d{1,3})\s*%|(\d{1,3})\s*%\s*(?:khối lượng|kế hoạch|tiến độ|hoàn thành|giá trị hợp đồng|sản lượng)",
                    re.I)


def progress_pct(text):
    """% khối lượng/tiến độ CAO NHẤT nêu trong text (0-100); None nếu không có. (Bỏ % lặt vặt như lãi suất.)"""
    best = None
    for m in RX_PCT.finditer(text or ""):
        v = int(m.group(1) or m.group(2))
        if 0 <= v <= 100:
            best = v if best is None else max(best, v)
    return best


RX_TMDT = re.compile(
    r"(?:tổng mức đầu tư|tổng vốn đầu tư|tổng vốn|vốn đầu tư|tổng mức|tmđt|mức đầu tư|kinh phí đầu tư)"
    r"[^.\d]{0,28}?(?:khoảng |hơn |gần |dự kiến |trên |lên (?:đến|tới) )?"
    r"([\d.,]+)\s*(triệu tỷ|nghìn tỷ|tỷ usd|tỉ usd|tỷ đô|triệu usd|triệu đô|tỷ đồng|tỷ|tỉ)", re.I)
_USD_VND = 25400   # tỷ đồng cho mỗi tỷ USD (quy đổi thô để so sánh quy mô)


def _parse_tmdt(s, unit):
    try:
        if re.match(r"^\d{1,3}(\.\d{3})+$", s):        # 16.000 / 147.370 -> dấu . là hàng nghìn
            v = float(s.replace(".", ""))
        else:
            v = float(s.replace(".", "").replace(",", "."))   # 16,5 -> 16.5
    except ValueError:
        return None
    if "triệu tỷ" in unit:
        v *= 1_000_000
    elif "nghìn tỷ" in unit:
        v *= 1000
    elif "tỷ usd" in unit or "tỉ usd" in unit or "tỷ đô" in unit:
        v *= _USD_VND
    elif "triệu usd" in unit or "triệu đô" in unit:
        v *= _USD_VND / 1000
    v = round(v)
    return v if 50 <= v <= 5_000_000 else None         # loại số vô lý


_RX_CEIL = re.compile(r"lên tới|lên đến|tối đa|có thể lên", re.I)   # "lên tới 100 tỷ USD" = trần, KHÔNG phải TMĐT thực


def extract_tmdt(text):
    """Tổng mức đầu tư (TỶ ĐỒNG) LỚN NHẤT hợp lý nêu trong text; None nếu không có.
    Lấy MAX vì TMĐT tổng dự án luôn lớn hơn con số từng hạng mục/đoạn/vốn năm.
    Bỏ con số kèm 'lên tới/lên đến/tối đa' (trần dự phóng, hay thổi phồng quy mô)."""
    best = None
    for m in RX_TMDT.finditer(text or ""):
        if _RX_CEIL.search(m.group(0)):
            continue
        v = _parse_tmdt(m.group(1), m.group(2).lower())
        if v and (best is None or v > best):
            best = v
    return best


def infer_type(stage, text):
    blob = (stage or "") + " " + (text or "")
    intent = RX_INTENT.search(blob)      # đề xuất/dự kiến/sắp... + mốc = CHƯA xảy ra → 'ms'
    if RX_START.search(blob) and not intent:
        return "start"
    if (RX_DONE.search(blob) or stage in ("hoàn thành", "khai thác")) and not intent:
        return "done"
    return "ms"


def norm(s):
    return re.sub(r"\s+", " ", (s or "").lower()).strip()[:60]


def collect_proposed(client):
    src = client[DB][SRC_COLL]
    tracker = {d["id"]: d for d in client[DB][TRACKER].find({"_key": "project"})}
    # tháng đã có mark curated theo từng tracker id (để đánh dấu trùng)
    curated_months = {tid: {m["date"][:7] for m in d.get("marks", [])}
                      for tid, d in tracker.items()}

    # gom event theo tracker id, dedup theo (tháng, nhãn rút gọn)
    by_tid = {}
    seen = {}
    for doc in src.find({"segment": "vsb_projects"}).sort("week_of", 1):
        wk = doc.get("week_of")
        for ps in doc.get("project_status", []):
            tid = PID2TID.get(ps.get("project_id"))
            if not tid:
                continue
            for ev in ps.get("events", []) or []:
                date = ev.get("date", "")[:10]
                if len(date) < 7:
                    continue
                label = ev.get("summary", "")
                if not is_progress(ev.get("stage"), label):
                    continue  # bỏ tin không phải cột mốc tiến độ
                month = date[:7]
                key = (tid, month, norm(label))
                if key in seen:
                    continue
                seen[key] = True
                mark = {
                    "date": month,
                    "type": infer_type(ev.get("stage"), label),
                    "label": label,
                    "tier": infer_tier((ev.get("stage") or "") + " " + label),
                    "src": f"{ev.get('source','?')} · {wk}",
                    "url": ev.get("url", ""),
                    "week_of": wk,
                    "status": "proposed",
                    "dup_month": month in curated_months.get(tid, set()),
                }
                by_tid.setdefault(tid, []).append(mark)
    # sắp mỗi dự án theo ngày
    for tid in by_tid:
        by_tid[tid].sort(key=lambda m: m["date"])
    return by_tid, tracker


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--promote", nargs=2, metavar=("ID", "MONTH"),
                    help="Đưa 1 mark đề xuất (tracker id, YYYY-MM) vào Infra_Project_Tracker.marks")
    args = ap.parse_args()

    c = MongoClient(MONGO_URI, serverSelectionTimeoutMS=20000)
    c.admin.command("ping")

    if args.promote:
        return promote(c, int(args.promote[0]), args.promote[1])

    by_tid, tracker = collect_proposed(c)

    print("=== ĐỀ XUẤT MARK TỪ TIN TỨC (chờ duyệt) ===")
    total_new = 0
    for tid in sorted(by_tid):
        marks = by_tid[tid]
        new = [m for m in marks if not m["dup_month"]]
        total_new += len(new)
        name = tracker.get(tid, {}).get("name", f"id {tid}")
        print(f"\n[{tid:2d}] {name}  ·  {len(marks)} đề xuất ({len(new)} tháng MỚI)")
        for m in marks:
            flag = " " if m["dup_month"] else "★"
            print(f"   {flag} {m['date']} [{m['tier']:9s}/{m['type']:5s}] {m['label'][:70]}")
        if not args.report_only:
            c[DB][PROPOSED].update_one(
                {"id": tid},
                {"$set": {"id": tid, "name": name, "proposed": marks,
                          "generated_at": now_iso()}}, upsert=True)
    print(f"\nTổng: {sum(len(v) for v in by_tid.values())} đề xuất · "
          f"{total_new} thuộc tháng chưa có mark curated (★)")
    if not args.report_only:
        print(f"Đã ghi -> {DB}.{PROPOSED}. Duyệt xong dùng: "
              f"python lib_marks.py --promote <id> <YYYY-MM>")


def promote(c, tid, month):
    pdoc = c[DB][PROPOSED].find_one({"id": tid})
    if not pdoc:
        sys.exit(f"Không có đề xuất cho id {tid}")
    picks = [m for m in pdoc["proposed"] if m["date"] == month]
    if not picks:
        sys.exit(f"Không có đề xuất tháng {month} cho id {tid}")
    tracker = c[DB][TRACKER]
    added = 0
    for m in picks:
        mark = {k: m[k] for k in ("date", "type", "label", "tier", "src")}
        res = tracker.update_one(
            {"_key": "project", "id": tid,
             "marks": {"$not": {"$elemMatch": {"date": m["date"], "label": m["label"]}}}},
            {"$push": {"marks": mark}})
        added += res.modified_count
    print(f"Đã promote {added} mark (id {tid}, tháng {month}) vào {TRACKER}.marks. "
          f"Chạy step5_build_site.py để cập nhật trang.")


if __name__ == "__main__":
    main()

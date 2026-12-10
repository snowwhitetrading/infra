"""Ranh quy hoạch (plan_data/<slug>/zones.json) TỰ ĐỘNG hằng tháng — chạy trong chuỗi job tháng (sau xuất ảnh vệ tinh).

1) DỰ ÁN QUAN TRỌNG MỚI (important_projects) dạng khu, đã có ảnh vệ tinh mà chưa có plan_data → Claude dựng ranh
   theo zone_agent_prompt.md (bản vẽ quy hoạch chính thức nếu có, không có thì vẽ theo hiện trạng ảnh vệ tinh — user 10/12).
2) DỰ ÁN ĐÃ CÓ RANH: assess_asof cũ hơn tháng trọn vừa qua → Claude xem ảnh mới, cập nhật stage/obs từng phân khu.

Claude Code headless (Pro/Max). Tệp đổi trong plan_data/ do bước commit của workflow đẩy lên.
  python zones_monthly.py [--new-max 3] [--refresh-max 40] [--dry]
"""
import argparse, csv, datetime as dt, glob, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
LINEAR = {"Đường bộ", "Đường sắt/Metro", "Kênh/Rạch"}     # dạng tuyến: dùng ảnh dọc tuyến, không vẽ ranh phân khu
TOOLS = "Read,Write,Edit,Bash,Glob,Grep,WebSearch,WebFetch"


def last_full_month():
    return f"{dt.date.today().replace(day=1) - dt.timedelta(days=1):%Y-%m}"


def plan_dirs():
    """tid → (slug, có zones.json?)"""
    out = {}
    for f in glob.glob(os.path.join(HERE, "plan_data", "*", "zones*.json")):
        try:
            t = json.load(open(f, encoding="utf-8")).get("tid")
        except Exception:
            continue
        if t is None:
            continue
        slug = os.path.basename(os.path.dirname(f))
        has = os.path.exists(os.path.join(HERE, "plan_data", slug, "zones.json"))
        if t not in out or has:
            out[t] = (slug, has)
    return out


def sat_sites():
    """site_key → (số ảnh OK, thư mục ảnh)"""
    n = {}
    with open(os.path.join(HERE, "satellite_export", "manifest.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["status"] == "OK" and r["month"] <= last_full_month():
                d = os.path.dirname(r["file"])
                c, _ = n.get(r["site_key"], (0, d))
                n[r["site_key"]] = (c + 1, d)
    return n


def claude(prompt, timeout):
    try:
        p = subprocess.run(["claude", "-p", "--allowedTools", TOOLS, "--output-format", "text"], input=prompt,
                           capture_output=True, text=True, encoding="utf-8", timeout=timeout, cwd=HERE)
        return p.returncode == 0, (p.stdout or "")[-1500:]
    except Exception as e:
        return False, str(e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--new-max", type=int, default=3, help="tối đa số dự án mới dựng ranh mỗi tháng")
    ap.add_argument("--refresh-max", type=int, default=40)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    from pymongo import MongoClient
    from lib_db import mongo_uri
    import important_projects
    m = MongoClient(mongo_uri())
    reg = {d["tid"]: d for d in m["dc_commodity"]["Infra_Projects_Registry"].find({"tid": {"$ne": None}},
                                                                                   {"tid": 1, "id": 1, "category": 1})}
    imp = important_projects.projects(m)
    have, sites, lm = plan_dirs(), sat_sites(), last_full_month()
    brief = open(os.path.join(HERE, "zone_agent_prompt.md"), encoding="utf-8").read()

    # 1) dự án quan trọng mới
    new = []
    for p in imp:
        t, r = p["pid"], reg.get(p["pid"]) or {}
        if t in have or (r.get("category") or "") in LINEAR:
            continue
        sk = r.get("id")
        if sk not in sites or sites[sk][0] < 6:          # chưa đủ chuỗi ảnh vệ tinh → tháng sau
            continue
        new.append((p, sk))
    print(f"Ranh mới: {len(new)} dự án quan trọng dạng khu chưa có ranh — làm {min(len(new), a.new_max)}")
    for p, sk in new[:a.new_max]:
        slug = sk
        print(f"  + {p['pid']} {p['project_name']} → plan_data/{slug}", flush=True)
        if a.dry:
            continue
        ok, tail = claude(brief + f"\n\n## DỰ ÁN ĐƯỢC GIAO\ntid {p['pid']} \"{p['project_name']}\" ({p['group']}), slug: plan_data/{slug}. "
                          f"site_key ảnh vệ tinh: {sk} (thư mục {sites[sk][1]}/). Chỉ dùng tháng ≤ {lm}.", 3600)
        print("    " + ("xong" if ok else "LỖI") + " · " + tail.strip().splitlines()[-1][:200] if tail.strip() else "")

    # 2) cập nhật nhận xét từng phân khu theo ảnh mới
    todo = []
    for t, (slug, has) in have.items():
        if not has:
            continue
        z = json.load(open(os.path.join(HERE, "plan_data", slug, "zones.json"), encoding="utf-8"))
        if (z.get("assess_asof") or "")[:7] >= lm:
            continue
        todo.append((t, slug, z))
    print(f"Cập nhật nhận xét phân khu: {len(todo)} dự án (assess_asof < {lm}) — làm {min(len(todo), a.refresh_max)}")
    for t, slug, z in todo[:a.refresh_max]:
        print(f"  ~ {t} plan_data/{slug} (asof {z.get('assess_asof')})", flush=True)
        if a.dry:
            continue
        ok, tail = claude(f"""Cập nhật TIẾN ĐỘ THEO PHÂN KHU cho plan_data/{slug} (tid {t}) theo ảnh vệ tinh MỚI.
Đọc plan_data/{slug}/zones.json (khung ảnh site_key {z.get('site_key') or '(xem manifest theo tid)'}, satellite_export/manifest.csv).
Xem (Read) các ảnh tháng SAU {z.get('assess_asof') or '(chưa có)'} tới hết {lm} và ảnh trước đó để so. Với TỪNG phân khu: cập nhật "stage"
(Chưa động thổ / San nền / Hạ tầng, móng / Công trình đang lên / Đã hoàn thành / Chưa rõ) và nối thêm vào "obs" diễn biến các tháng mới
(mốc thời gian cụ thể, chỉ điều thấy trên ảnh; không đổi thì ghi "không đổi tới {lm}"). Đặt "assess_asof" = ngày chụp ảnh mới nhất đã xem.
KHÔNG đổi poly/fit/tên phân khu. Nếu có plan_data/{slug}/work/build.py sinh zones.json thì sửa stage/obs/assess_asof TRONG build.py rồi chạy lại nó;
không thì sửa thẳng zones.json (JSON hợp lệ, utf-8). Không sửa tệp nào khác, không git.""", 1500)
        print("    " + ("xong" if ok else "LỖI"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

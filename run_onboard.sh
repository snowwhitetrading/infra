#!/usr/bin/env bash
# run_onboard.sh — KHÉP VÒNG DỰ ÁN MỚI (chạy hằng ngày trên GitHub Actions, Claude Pro/Max qua CLAUDE_CODE_OAUTH_TOKEN):
#   0) scout_proposals.py  : dò DỰ ÁN ĐỀ XUẤT mới (doanh nghiệp đề xuất, chưa có chủ trương) → registry + gắn tin; step3_newsflow
#   1) onboard_projects.py : dự án radar đã thêm vào registry nhưng chưa có hồ sơ → Claude giữ / gộp / bỏ, viết hồ sơ
#      normalize_names.py --missing : dự án chưa có tên chuẩn → đặt tên + loại hình theo re_names.NAMING_RULES
#      tmdt_breakdown.py --recheck : dự án có phần vốn vượt/lệch TMĐT hiển thị → Claude chia lại
#      status_labels.py : nhãn tình trạng (đề xuất / có chủ trương / đang GPMB / đang thi công / chạy thử…) cho cột Tình trạng
#      + dự án đang làm mà chưa từng có % gộp vào lượt chấm bên dưới
#      classify_proposals.py : gắn nhãn đề xuất cho dự án mới + kiểm lại đề xuất cũ (có chủ trương → bỏ nhãn; bị bác → đã hủy)
#   2) geocode_tracker.py  : ghim bản đồ cho dự án vừa thêm (OpenStreetMap Nominatim)
#   3) chấm nhịp độ + % ngay cho dự án vừa thêm (cùng pipeline với run_pace_monthly.sh, chỉ nhóm này)
# Env: IRIS_MONGO_URI, CLAUDE_CODE_OAUTH_TOKEN.
set -euo pipefail
export PYTHONIOENCODING=utf-8
cd "$(dirname "$0")"
echo "==== $(date '+%F %T') · đưa dự án mới vào danh mục ===="

python3 scout_proposals.py --days 30 || echo "dò đề xuất bỏ qua (lỗi mạng/Claude) — lần sau chạy lại"
python3 re_status.py || echo "tình trạng BĐS giá rao bỏ qua (lỗi Claude) — lần sau chạy lại"   # đã xong / đang xây, làm lại sau 30 ngày
python3 onboard_re.py || echo "đưa BĐS đang xây vào theo dõi bỏ qua (lỗi Claude) — lần sau chạy lại"
[ -s re_onboard_new.json ] && [ "$(cat re_onboard_new.json)" != "[]" ] &&   python3 retag_news.py --tids $(python3 -c 'import json;print(" ".join(map(str,json.load(open("re_onboard_new.json")))))') || true
python3 step3_newsflow.py --days 60 || echo "dòng tin bỏ qua"
python3 onboard_projects.py
python3 normalize_names.py --missing || echo "chuẩn hoá tên bỏ qua (lỗi Claude) — lần sau chạy lại"
python3 classify_proposals.py || echo "phân loại đề xuất bỏ qua (lỗi Claude) — lần sau chạy lại"
python3 tmdt_breakdown.py --recheck || echo "chia lại TMĐT bỏ qua (lỗi Claude) — lần sau chạy lại"   # phần vốn phải nằm trong TMĐT hiển thị
python3 status_labels.py || echo "nhãn tình trạng bỏ qua (lỗi Claude) — lần sau chạy lại"   # cột Tình trạng tab Tiến độ, làm lại nhãn cũ >14 ngày
# Dự án ĐANG làm nhưng CHƯA TỪNG có % hoàn thành (không paceProgress, không lịch sử %; có tin) → chấm cùng lượt với dự án mới.
# Dự án chưa khởi công / đề xuất / chuẩn bị đầu tư thì không có % là đúng — bỏ qua.
python3 - <<'PY'
import json, os
from pymongo import MongoClient
from lib_db import mongo_uri
db = MongoClient(mongo_uri())["dc_commodity"]
act = {r["tid"] for r in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if r.get("tid")}
hist = set(db["Infra_Pace_History"].distinct("tid", {"progress": {"$ne": None}}))
un = [d["id"] for d in db["Infra_Project_Tracker"].find({"_key": "project", "paceProgress": None},
                                                        {"id": 1, "paceStage": 1, "status": 1, "proposal": 1})
      if d["id"] in act and d["id"] not in hist and d.get("paceStage") != "chưa thực hiện" and not d.get("proposal")
      and d.get("status") not in ("chuẩn bị đầu tư", "đã hủy")
      and db["Infra_Newsflow"].count_documents({"projects": d["id"]}, limit=1)]
new = json.load(open("onboard_new.json")) if os.path.exists("onboard_new.json") else []
json.dump(sorted(set(new) | set(un)), open("onboard_new.json", "w"))
print("chưa từng chấm:", len(un))
PY
N=$(python3 -c 'import json;print(len(json.load(open("onboard_new.json"))))' 2>/dev/null || echo 0)
if [ "$N" = "0" ]; then echo "Không có dự án mới cần chấm — xong."; exit 0; fi
TIDS=$(python3 -c 'import json;print(",".join(map(str,json.load(open("onboard_new.json")))))')
echo "Dự án vừa thêm: $TIDS"

python3 geocode_tracker.py --tids "$TIDS" || echo "geocode bỏ qua (lỗi mạng) — trang dùng toạ độ hồ sơ nếu có"

M="$(python3 -c "import datetime as d;t=d.date.today().replace(day=1)-d.timedelta(days=1);print(t.strftime('%Y-%m'))")"
python3 prepare_pace_bundles.py --only onboard_new.json --months 11 --maxn 30 --history 6
rm -rf pace_batches && mkdir -p pace_batches
python3 - <<'PY'
import json
b = json.load(open('pace_bundles.json', encoding='utf-8')); tids = list(b)
for n, i in enumerate(range(0, len(tids), 5)):
    json.dump({t: b[t] for t in tids[i:i+5]}, open(f'pace_batches/batch_{n}.json', 'w', encoding='utf-8'), ensure_ascii=False)
print("lô:", -(-len(tids)//5))
PY
PROMPT="$(cat pace_agent_prompt.txt)"
for f in pace_batches/batch_*.json; do
  i=$(basename "$f" | tr -dc '0-9')
  echo "  → chấm lô $i ..."
  cat "$f" | claude -p "$PROMPT" --output-format text > "pace_batches/raw_${i}.txt" || { echo "  ! lô $i lỗi claude"; continue; }
  python3 - "$i" <<'PY'
import re, sys
i = sys.argv[1]; t = open(f'pace_batches/raw_{i}.txt', encoding='utf-8').read()
m = re.search(r'\{.*\}', t, re.S)
open(f'pace_batches/verdicts_{i}.json', 'w', encoding='utf-8').write(m.group(0) if m else '{}')
PY
done
python3 merge_pace_verdicts.py
python3 apply_pace_llm.py --month "$M"
python3 enforce_progress_monotonic.py
echo "==== $(date '+%F %T') XONG ($N dự án mới) ===="

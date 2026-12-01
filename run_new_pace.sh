#!/usr/bin/env bash
# run_new_pace.sh — chấm nhịp độ/tiến độ cho một danh sách dự án mới thêm (pace_new_only.json), cùng quy trình với
# run_pace.sh nhưng dùng thư mục riêng pace_new/ để không đụng lượt chạy định kỳ.
set -uo pipefail
export PYTHONIOENCODING=utf-8
cd "$(dirname "$0")"
PY=python3; command -v python3 >/dev/null 2>&1 && python3 -c "import pymongo" 2>/dev/null || PY=python
rm -rf pace_new && mkdir -p pace_new
$PY prepare_pace_bundles.py --months 10 --maxn 24 --only pace_new_only.json --out pace_new/bundles.json
$PY - <<'PY'
import json
b = json.load(open('pace_new/bundles.json', encoding='utf-8')); t = list(b)
for n, i in enumerate(range(0, len(t), 10)):
    json.dump({k: b[k] for k in t[i:i+10]}, open(f'pace_new/batch_{n}.json', 'w', encoding='utf-8'), ensure_ascii=False)
print("dự án:", len(t), "· lô:", -(-len(t)//10))
PY
for f in pace_new/batch_*.json; do
  i=$(basename "$f" | tr -dc '0-9')
  echo "  → lô $i"
  cat "$f" | claude -p "$(cat pace_agent_prompt.txt)" --output-format text > "pace_new/raw_${i}.txt" 2>>pace_new/err.log || { echo "  ! lô $i lỗi"; continue; }
done
$PY - <<'PY'
import json, re, glob
out = {}
for f in sorted(glob.glob('pace_new/raw_*.txt')):
    m = re.search(r'\{.*\}', open(f, encoding='utf-8').read(), re.S)
    try: out.update(json.loads(m.group(0)) if m else {})
    except Exception as e: print("  ! không đọc được", f, e)
json.dump(out, open('pace_new/verdicts.json', 'w', encoding='utf-8'), ensure_ascii=False)
print("verdict:", len(out))
PY
$PY apply_pace_llm.py --in pace_new/verdicts.json

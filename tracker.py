from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import argparse
import unicodedata
from urllib.parse import parse_qs, urlparse
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel
from pymongo import MongoClient

load_dotenv()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MONGODB_URI = os.getenv("MONGODB_URI")

BASE_DIR = Path(__file__).resolve().parent
IMAGES_ROOT = BASE_DIR / "images"
TEMP_VIDEO_ROOT = BASE_DIR / "_tmp_videos"

def _find_ffmpeg() -> str:
    """FFMPEG_EXE trong .env → ffmpeg trên PATH → bản cài qua winget (Gyan.FFmpeg)."""
    if os.getenv("FFMPEG_EXE"):
        return os.getenv("FFMPEG_EXE")
    if shutil.which("ffmpeg"):
        return shutil.which("ffmpeg")
    winget = Path(os.getenv("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    hits = sorted(winget.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe"))
    return str(hits[-1]) if hits else "ffmpeg"


FFMPEG_EXE = Path(_find_ffmpeg())
FFPROBE_EXE = FFMPEG_EXE.with_name("ffprobe.exe" if FFMPEG_EXE.suffix == ".exe" else "ffprobe")

PROJECTS = [
    {
        "project_name": "Vinhomes Cần Giờ",
        "pid": 1297,
        "group": "Vingroup",
        "folder_slug": "Vinhomes_Can_Gio",
        "category": "real_estate",
        "search_query": "tiến độ Vinhomes Cần Giờ mới nhất youtube",
    },
    {
        "project_name": "Vành đai 3 TP.HCM",
        "folder_slug": "Vanh_dai_3_TPHCM",
        "category": "infrastructure",
        "search_query": "tiến độ Vành đai 3 TP.HCM mới nhất youtube",
    },
]

# Dự án của các tập đoàn (chaebol) lấy từ Infra_Project_Tracker theo developer_groups.
# Chỉ lấy dự án đã có công trường (video YouTube mới có hình thi công để soi).
CHAEBOL_STATUSES = {"thi công", "giải phóng mặt bằng"}


def slugify(s: str) -> str:
    t = unicodedata.normalize("NFD", s.replace("Đ", "D").replace("đ", "d"))
    t = t.encode("ascii", "ignore").decode()
    t = re.sub(r"\([^)]*\)$", "", t).strip() or t      # bỏ phần địa danh trong ngoặc cuối tên
    return re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_")[:60]


MIN_TMDT = 10000   # tỷ đồng — chỉ làm thước phim cho dự án tổng mức đầu tư trên 10 nghìn tỷ
FRAMES_MAX = 10    # mỗi thước phim (1 dự án × 1 tháng) giữ tối đa 10 ảnh quan trọng nhất về tiến độ
BURST = (0, -4, 4)  # mỗi cảnh Gemini chọn: cắt thêm 2 khung lân cận (giây Gemini báo hay lệch sang cảnh MC/slide)


# Dự án nhà nước quan trọng / sắp xong cũng làm thước phim (--state): sân bay, metro, vành đai, cao tốc cửa ngõ, cảng
# → nay nằm trong important_projects.json (danh sách dự án quan trọng DUY NHẤT, user 10/12)
_IMP = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "important_projects.json"), encoding="utf-8"))
STATE_FOOTAGE = _IMP["state"]
MIN_TMDT = _IMP.get("min_tmdt", MIN_TMDT)


def load_chaebol_projects(mongo, state=False) -> list[dict]:
    """Dự án các tập đoàn (developer_groups); state=True → danh sách dự án nhà nước STATE_FOOTAGE."""
    db = mongo["dc_commodity"]
    rows = db["Infra_Project_Tracker"].find(
        {"_key": "project", "id": {"$in": STATE_FOOTAGE + _IMP.get("include", [])}} if state else
        {"_key": "project", "developer_groups": {"$exists": True, "$ne": []}},
        {"_id": 0, "id": 1, "name": 1, "kind": 1, "developer_groups": 1, "loc": 1, "status": 1, "tmdt": 1},
    )
    import re_names
    reg_alias = {d["tid"]: d.get("aliases") or [] for d in db["Infra_Projects_Registry"].find(
        {"tid": {"$ne": None}, "active": True}, {"tid": 1, "aliases": 1})}   # bỏ dự án đã tắt/gộp vào dự án mẹ
    rows = [r for r in rows if r["id"] in reg_alias]
    si = db["Infra_Project_Tracker"].find_one({"_key": "site_index"}) or {}
    if si.get("video_ids"):                            # chỉ dự án trang có hiện thước phim (step5 ghi mỗi lần build)
        rows = [r for r in rows if r["id"] in set(si["video_ids"])]
    out = []
    for r in sorted(rows, key=lambda r: ((r.get("developer_groups") or ["Nhà nước"])[0], r["id"])):
        if r["id"] in _IMP.get("exclude", []):
            continue
        if r["id"] not in _IMP.get("include", []):     # 'include' luôn vào, bỏ qua quy tắc
            if (r.get("status") or "") not in CHAEBOL_STATUSES:
                continue
            if float(r.get("tmdt") or 0) <= MIN_TMDT:      # thước phim chỉ cho dự án quy mô lớn
                continue
        name = re.sub(r"\s+", " ", r["name"]).strip()
        # Truy vấn tìm video YouTube: tên chuẩn (bỏ phần trong ngoặc) trước, rồi các bí danh trong registry
        # (tên chính thức, tên thường gọi) — thử lần lượt, chỉ tìm thêm khi lần trước không ra video.
        base = re.sub(r"\s*\(([^)]*)\)",            # giữ phần trong ngoặc nếu ngắn (thường là địa danh), bỏ nếu dài
                      lambda m: " " + m.group(1).replace(",", "") if len(m.group(1).split()) <= 3 else "",
                      re_names.display_name(r["id"], name)).strip()
        yt_q, seen = [], set()
        for cand in [base] + sorted(reg_alias.get(r["id"], []), key=len):
            k = re_names.norm(cand)
            if len(k) < 6 or k in seen or any(k in s or s in k for s in seen):
                continue
            seen.add(k)
            yt_q.append("tiến độ " + cand)
            if len(yt_q) == 3:
                break
        group = (r.get("developer_groups") or ["Nhà nước"])[0]
        loc = re.split(r"[—,(;–]", r.get("loc") or "")[0].strip()
        if len(loc) > 25:                          # mô tả vị trí dài → bỏ, chỉ giữ tỉnh/thành ngắn gọn
            loc = ""
        q = f"tiến độ {name}"
        if re.match(r"BT\d", name) and "Gia Bình" not in name:   # hạng mục BT của sân bay Gia Bình
            q += " sân bay Gia Bình"
        if loc and loc.lower() not in name.lower():
            q += f" {loc}"
        if group != "Nhà nước" and group.lower() not in name.lower():
            q += f" {group}"
        out.append({
            "project_name": name,
            "pid": r["id"],
            "group": group,
            "folder_slug": f"{r['id']}_{slugify(name)}",
            "category": "real_estate" if r.get("kind") == "township" else "infrastructure",
            "search_query": q + " mới nhất youtube",
            "yt_queries": yt_q,
            "tmdt": float(r.get("tmdt") or 0),
        })
    return out


class ZoneProgress(BaseModel):
    zone_or_item: str
    current_stage: str
    observed_details: str
    timestamps: list[str]


def scope_text(db, pid, name):
    """Phạm vi dự án cho Gemini: địa điểm, hạng mục TRONG dự án, và các công trình KHÁC dễ nhầm (cùng địa danh / liên kết)."""
    from tmdt_breakdown import _nrm, related_projects
    d = db["Infra_Project_Tracker"].find_one({"_key": "project", "id": pid}, {"loc": 1, "items": 1}) or {}
    act = {r["tid"] for r in db["Infra_Projects_Registry"].find({"active": True}, {"tid": 1}) if r.get("tid")}
    rows = [p for p in db["Infra_Project_Tracker"].find({"_key": "project"}, {"id": 1, "name": 1, "loc": 1}) if p["id"] in act and p["id"] != pid]
    others = related_projects(name, [p["name"] for p in rows if p["name"] != name])
    me = _nrm(d.get("loc") or "")
    near = [p["name"] for p in rows if len(p.get("loc") or "") >= 6 and me and (_nrm(p["loc"]) in me or me in _nrm(p["loc"]))]
    if len(near) <= 12:                                # cùng địa bàn hẹp (vd Phú Quốc); địa bàn rộng như Hà Nội thì bỏ, chỉ gây nhiễu
        others = [n for n in near if n not in others] + others
    out = [f"Địa điểm: {d.get('loc') or 'không rõ'}."]
    if d.get("items"):
        out.append("Hạng mục thuộc dự án: " + "; ".join(i.get("name", "") for i in d["items"][:12]) + ".")
    if others:
        out.append("Công trình KHÁC, theo dõi riêng, KHÔNG tính là dự án này: " + "; ".join(others[:15]) + ".")
    return "\n".join(out)


class VideoMatch(BaseModel):
    video: int            # số thứ tự video
    shows: str            # công trình THỰC SỰ quay trong video (tên + địa danh)
    is_project: str       # "yes" = quay đúng dự án này | "partly" = chỉ một phần | "no" = dự án/công trình khác


class DetailedProgressReport(BaseModel):
    overall_status: str  # on_track | slow | stalled | insufficient_data
    month_over_month_delta: str
    zones_breakdown: list[ZoneProgress]
    visual_vs_claim_notes: list[str]
    blockers_and_risks: list[str]
    referenced_urls: list[str]
    key_moments: list["KeyMoment"] = []   # cảnh công trường thật (giây) — dùng để cắt khung hình
    video_match: list[VideoMatch] = []    # mỗi video quay công trình nào
    off_topic_videos: list[int] = []      # video không thuộc dự án (bỏ khung hình của chúng)


class KeyMoment(BaseModel):
    video: int        # số thứ tự video (1, 2...) theo danh sách trong prompt
    second: int       # giây trong video
    what: str         # thấy gì ở đoạn đó
    subject: str = "" # công trình quay ở đoạn đó
    is_project: bool = True   # đúng là dự án này (không phải công trình bên cạnh / dự án khác)


DetailedProgressReport.model_rebuild()


def extract_youtube_watch_urls(urls: list[str], limit: int = 2) -> list[str]:
    """Lọc các link video YouTube hợp lệ."""
    watch_urls: list[str] = []
    seen_ids: set[str] = set()

    for url in urls:
        if len(watch_urls) >= limit:
            break
        try:
            parsed = urlparse(url)
            host = parsed.netloc.lower()
            vid = None
            if "youtu.be" in host:
                candidate = parsed.path.strip("/").split("/")[0]
                if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
                    vid = candidate
            elif "youtube.com" in host:
                qs = parse_qs(parsed.query)
                if "v" in qs and qs["v"]:
                    candidate = qs["v"][0]
                    if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
                        vid = candidate
                else:
                    m = re.search(
                        r"/(?:shorts|embed|live)/([A-Za-z0-9_-]{11})", parsed.path
                    )
                    if m:
                        vid = m.group(1)

            if vid and vid not in seen_ids:
                seen_ids.add(vid)
                watch_urls.append(f"https://www.youtube.com/watch?v={vid}")
        except Exception:
            continue

    return watch_urls


def get_video_duration_seconds(video_path: Path) -> float:
    """Lấy thời lượng video (giây) bằng ffprobe nếu có."""
    if not FFPROBE_EXE.exists():
        return 0.0
    try:
        cmd = [
            str(FFPROBE_EXE),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ]
        out = subprocess.check_output(cmd, text=True).strip()
        return float(out)
    except Exception:
        return 0.0


def extract_key_frames_from_video(
    video_path: Path, out_dir: Path, prefix: str, num_frames: int = 6
) -> list[Path]:
    """Cắt khung hình bên trong video lưu vào thư mục local."""
    if not FFMPEG_EXE.exists():
        raise FileNotFoundError(f"Không tìm thấy ffmpeg tại: {FFMPEG_EXE}")

    out_dir.mkdir(parents=True, exist_ok=True)
    duration = get_video_duration_seconds(video_path)
    saved_frames: list[Path] = []

    if duration > 10:
        start_sec = duration * 0.05
        end_sec = duration * 0.95
        step = max((end_sec - start_sec) / max(num_frames - 1, 1), 1.0)
        timestamps = [start_sec + i * step for i in range(num_frames)]
    else:
        timestamps = [float(20 + i * 25) for i in range(num_frames)]

    for idx, ts in enumerate(timestamps, start=1):
        out_file = out_dir / f"{prefix}_frame_{idx:02d}_{int(ts)}s.jpg"
        cmd = [
            str(FFMPEG_EXE),
            "-y",
            "-ss",
            str(ts),
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_file),
        ]
        subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
        )
        if out_file.exists() and out_file.stat().st_size > 1000:
            saved_frames.append(out_file)

    return saved_frames


def frame_timestamps(duration: float, num_frames: int) -> list[float]:
    if duration > 10:
        start_sec, end_sec = duration * 0.05, duration * 0.95
        step = max((end_sec - start_sec) / max(num_frames - 1, 1), 1.0)
        return [start_sec + i * step for i in range(num_frames)]
    return [float(20 + i * 25) for i in range(num_frames)]


def extract_frames_from_stream(
    url: str, out_dir: Path, prefix: str, num_frames: int = 6
) -> list[Path]:
    """Cắt khung hình thẳng từ luồng YouTube (không tải cả video)."""
    try:
        out = subprocess.run(
            [
                "yt-dlp", "--no-playlist", "--no-warnings",
                "-f", "bv*[height<=720][vcodec^=avc1][protocol=https]/bv*[height<=720][protocol=https]/b[height<=720]/b",
                "--print", "%(duration)s", "--print", "%(urls)s", url,
            ],
            capture_output=True, text=True, timeout=120, check=False,
        ).stdout.strip().splitlines()
        duration = float(out[0]) if out and out[0] not in ("NA", "None") else 0.0
        stream = out[1].strip() if len(out) > 1 else ""
    except Exception:
        return []
    if not stream.startswith("http"):
        return []

    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for idx, ts in enumerate(frame_timestamps(duration, num_frames), start=1):
        out_file = out_dir / f"{prefix}_frame_{idx:02d}_{int(ts)}s.jpg"
        try:
            subprocess.run(
                [str(FFMPEG_EXE), "-y", "-ss", str(ts), "-i", stream,
                 "-frames:v", "1", "-q:v", "2", str(out_file)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=False,
            )
        except subprocess.TimeoutExpired:
            continue
        if out_file.exists() and out_file.stat().st_size > 1000:
            saved.append(out_file)
    return saved


def download_and_extract_frames(
    video_urls: list[str],
    report_month: str,
    folder_slug: str,
    frames_per_video: int = 6,
) -> list[Path]:
    """Tải tạm video bằng yt-dlp, cắt khung hình về thư mục local rồi xóa file video tạm."""
    target_img_dir = IMAGES_ROOT / report_month / folder_slug
    target_img_dir.mkdir(parents=True, exist_ok=True)
    all_frames: list[Path] = []

    for idx, url in enumerate(video_urls, start=1):
        vid_list = extract_youtube_watch_urls([url], limit=1)
        vid_prefix = vid_list[0].split("v=")[-1] if vid_list else f"vid{idx}"

        # Cách nhanh: lấy link luồng trực tiếp, ffmpeg tua (-ss) tới từng mốc → chỉ tải vài MB
        frames = extract_frames_from_stream(url, target_img_dir, vid_prefix, frames_per_video)
        if frames:
            all_frames.extend(frames)
            continue

        # Dự phòng: tải trọn video rồi cắt
        job_tmp_dir = TEMP_VIDEO_ROOT / f"{folder_slug}_{vid_prefix}"
        job_tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            ydl_cmd = [
                "yt-dlp",
                "-f",
                "mp4[height<=720]/best[height<=720]/best",
                "--no-playlist",
                "-o",
                str(job_tmp_dir / "video.%(ext)s"),
                url,
            ]
            res = subprocess.run(
                ydl_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
            )
            if res.returncode == 0:
                for vfile in [p for p in job_tmp_dir.iterdir() if p.is_file()]:
                    all_frames.extend(
                        extract_key_frames_from_video(
                            video_path=vfile,
                            out_dir=target_img_dir,
                            prefix=vid_prefix,
                            num_frames=frames_per_video,
                        )
                    )
        finally:
            shutil.rmtree(job_tmp_dir, ignore_errors=True)

    if TEMP_VIDEO_ROOT.exists() and not any(TEMP_VIDEO_ROOT.iterdir()):
        TEMP_VIDEO_ROOT.rmdir()

    return all_frames


def analyze_project(
    gemini_client,
    project_name: str,
    search_query: str,
    prev_summary: str,
    image_paths: list[Path],
) -> dict:
    """Phân tích chi tiết tiến độ dự án từ tìm kiếm mới, khung hình thực tế và kỳ trước."""
    prompt = f"""
    Bạn là chuyên viên giám sát tiến độ hạ tầng và bất động sản.
    Hãy phân tích kỹ lưỡng dự án "{project_name}" dựa trên:
    1. Tìm kiếm thông tin/video YouTube mới nhất cho từ khóa: "{search_query}".
    2. Các khung hình cắt trực tiếp từ nội dung video đính kèm (nếu có):
       - Bóc tách từng phân khu hoặc hạng mục công trình (giai đoạn thi công, số tầng/khối lượng, thiết bị/mặt bằng nhìn thấy, mốc thời gian).
       - Đối chiếu thực tế hình ảnh với nhận định/tiêu đề/lời bình (chỉ ra phần khớp hay có độ vênh/cần kiểm chứng).
    3. So sánh biến động rõ ràng với dữ liệu kỳ trước: "{prev_summary}".

    Điền đầy đủ các trường cấu trúc và đưa link tham khảo/video vào referenced_urls.
    """

    parts: list[types.Part] = [types.Part.from_text(text=prompt)]
    for img_path in image_paths:
        parts.append(
            types.Part.from_bytes(
                data=img_path.read_bytes(),
                mime_type="image/jpeg",
            )
        )

    response = gemini_client.models.generate_content(
        model="gemini-3.8-flash",
        contents=types.Content(parts=parts),
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            response_mime_type="application/json",
            response_schema=DetailedProgressReport,
            temperature=0.2,
        ),
    )
    return json.loads(response.text)


def analyze_with_videos(gemini_client, project_name, prev_summary, videos, fps=0.2, period="gần đây", max_sec=None, scope="") -> dict:
    """Gemini xem thẳng các video YouTube qua link (máy chủ Google đọc, máy này không tải gì → không bị YouTube chặn).
    fps thấp + độ phân giải thấp để tiết kiệm token (~50-120 nghìn token cho 2 video 10-30 phút)."""
    lst = "\n".join(f"{i}. {v.get('date') or ''} · {v.get('title') or v['id']} ({v.get('channel') or ''})"
                    for i, v in enumerate(videos, 1))
    prompt = f"""Bạn là chuyên viên giám sát tiến độ hạ tầng và bất động sản. Dự án: "{project_name}".
{scope}
Đính kèm là các video YouTube {period} về công trường, theo thứ tự:
{lst}

- Chỉ dựa vào những gì NHÌN THẤY trong video (tiêu đề, lời bình chỉ để biết vị trí; phần lớn video do môi giới đăng,
  không tin lời quảng cáo). Video không phải dự án này thì bỏ qua và nói rõ trong visual_vs_claim_notes.
- overall_status: 1-2 câu nhận định tiến độ chính. Bóc tách từng phân khu/hạng mục (giai đoạn, số tầng/khối lượng, thiết bị).
- So sánh với kỳ trước: "{prev_summary}".
- visual_vs_claim_notes: chỗ hình ảnh khớp / vênh với tiêu đề, lời bình.
- key_moments: với MỖI video thuộc dự án, chọn 6-10 thời điểm (giây) mà khung hình cho thấy TIẾN ĐỘ THI CÔNG của dự án
  này, rõ nét: flycam toàn cảnh công trường, mặt bằng san lấp, móng/cọc, kết cấu đang lên tầng, cầu/đường đang làm,
  máy móc thi công. KHÔNG chọn: người dẫn/môi giới nói trước máy quay; người đi bộ, đi xe đạp, xe máy, ô tô trên đường;
  cảnh phố xá, hàng quán, cây cối, bầu trời, mặt nước không có công trình; ảnh bìa hoặc màn hình chữ to, bản đồ, sơ đồ,
  phối cảnh 3D, nhà mẫu, văn phòng bán hàng, logo, cảnh chuyển, cảnh của dự án khác. Rải đều các thời điểm qua các hạng
  mục khác nhau. what = 1 câu mô tả cảnh đó.
- off_topic_videos: số thứ tự các video KHÔNG phải dự án này (ví dụ watermark/địa danh của dự án khác) — không chọn
  key_moments từ các video đó.
- video_match: với MỖI video ghi công trình thực sự được quay (shows) và is_project = yes | partly | no. Xét theo lời bình,
  chữ chú thích địa điểm, biển công trường và cảnh vật. Tên dự án khác nằm trong logo kênh, số điện thoại, khung quảng cáo của
  người môi giới KHÔNG phải địa điểm quay. Video tổng hợp nhiều dự án → partly, chỉ chọn đoạn quay đúng dự án.
- key_moments[].subject = công trình quay ở đoạn đó; is_project = false nếu là công trình khác, kể cả công trình ngay bên cạnh hoặc
  liên kết với dự án (đường nối sân bay không phải sân bay; nút giao không phải cây cầu; tàu điện không phải trung tâm hội nghị),
  cảnh minh hoạ lấy từ nơi khác, hoặc không xác định được là ở đâu.
- referenced_urls: link các video đã xem."""
    parts = [types.Part.from_text(text=prompt)]
    for v in videos:
        parts.append(types.Part(file_data=types.FileData(file_uri="https://www.youtube.com/watch?v=" + v["id"]),
                                video_metadata=types.VideoMetadata(fps=fps, end_offset=f"{max_sec}s" if max_sec else None)))
    response = gemini_client.models.generate_content(
        model="gemini-3.8-flash",
        contents=types.Content(parts=parts),
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=DetailedProgressReport,
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW,
            temperature=0.2,
        ),
    )
    out = drop_other_projects(json.loads(response.text), len(videos))
    out["_tokens"] = getattr(response.usage_metadata, "total_token_count", None)
    return out


def drop_other_projects(a, n):
    """Bỏ cảnh của công trình khác: video Gemini phán "no" → off_topic; cảnh is_project=false → bỏ khỏi key_moments."""
    off = set(a.get("off_topic_videos") or [])
    off |= {v["video"] for v in a.get("video_match") or [] if str(v.get("is_project", "")).lower().startswith("no")}
    a["off_topic_videos"] = sorted(v for v in off if 1 <= v <= n)
    a["key_moments"] = [k for k in a.get("key_moments") or [] if k.get("video") not in off and k.get("is_project", True)]
    return a


def stream_url(video_id):
    """Link luồng video (720p, không tiếng) + thời lượng — 1 lần gọi YouTube cho mỗi video."""
    out = subprocess.run(
        ["yt-dlp", "--no-update", "--no-playlist", "--no-warnings",
         "-f", "bv*[height<=720][vcodec^=avc1][protocol=https]/bv*[height<=720][protocol=https]/b[height<=720]/b",
         "--print", "%(duration)s", "--print", "%(urls)s", "https://www.youtube.com/watch?v=" + video_id],
        capture_output=True, text=True, timeout=120, check=False,
    ).stdout.strip().splitlines()
    if len(out) < 2 or not out[1].startswith("http"):
        return None, 0
    try:
        return out[1].strip(), float(out[0])
    except ValueError:
        return out[1].strip(), 0


def cut_frames_at(videos, assessment, report_month, slug, pause=4):
    """Cắt khung hình ĐÚNG các giây Gemini chọn là cảnh công trường (key_moments), bỏ video lạc đề.
    Trả [{path, vid, t, what}]. Gọi YouTube 1 lần/video, nghỉ giữa các video để không bị chặn."""
    import time
    off = set(assessment.get("off_topic_videos") or [])
    out_dir = IMAGES_ROOT / report_month / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, v in enumerate(videos, 1):
        moments = [k for k in assessment.get("key_moments") or [] if k.get("video") == i]
        if i in off or not moments:
            continue
        secs = []                                      # mỗi cảnh: giây Gemini chọn + 2 khung lân cận (bỏ trùng)
        for k in moments:
            for o in BURST:
                t = int(k.get("second") or 0) + o
                if t >= 0 and t not in [x[0] for x in secs]:
                    secs.append((t, k))
        need = [t for t, _ in secs if not (out_dir / f"{v['id']}_t{t:05d}.jpg").exists()]
        url, dur = stream_url(v["id"]) if need else (None, 0)   # ảnh đã cắt sẵn trên máy → không gọi YouTube
        if need and not url:
            continue
        def _cut(t):                                   # 1 khung: ffmpeg đọc thẳng luồng đã có (không gọi lại YouTube)
            f = out_dir / f"{v['id']}_t{t:05d}.jpg"
            if not (f.exists() and f.stat().st_size > 1000) and not (dur and t > dur - 1):
                try:
                    subprocess.run([str(FFMPEG_EXE), "-y", "-rw_timeout", "20000000", "-ss", str(t), "-i", url,
                                    "-frames:v", "1", "-q:v", "2", str(f)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False)
                except subprocess.TimeoutExpired:
                    pass
            return f if f.exists() and f.stat().st_size > 1000 else None
        if need:                                       # thử 1 khung trước: link chết thì bỏ cả video
            ok = _cut(secs[0][0]) or _cut(secs[min(1, len(secs) - 1)][0])
            if not ok:
                time.sleep(pause)
                continue
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(4) as ex:              # 4 khung song song trên cùng một link
            res = list(ex.map(_cut, [t for t, _ in secs]))
        for (t, k), f in zip(secs, res):
            if f:
                frames.append({"path": f, "vid": v["id"], "t": t, "what": k.get("what", "")})
        if need:
            time.sleep(pause)
    return frames


class FrameVerdict(BaseModel):
    index: int        # số thứ tự ảnh (1, 2...)
    subject: str      # công trình trong ảnh
    is_project: bool  # đúng là dự án này
    keep: bool        # True = ảnh công trường thật của dự án, rõ nét
    importance: int   # 1-5: ảnh nói lên tiến độ thi công đến mức nào (5 = toàn cảnh/hạng mục chính rõ nhất)
    caption: str      # 1 câu mô tả ngắn thấy gì (tiếng Việt)


class FrameReview(BaseModel):
    frames: list[FrameVerdict]


def review_frames(gemini_client, project_name, frames, max_keep=FRAMES_MAX, scope=""):
    """Gemini duyệt lại từng khung hình đã cắt: bỏ ảnh môi giới/chữ/bản đồ/phối cảnh/mờ; viết chú thích."""
    if not frames:
        return []
    prompt = f"""Dự án: "{project_name}". Dưới đây là {len(frames)} khung hình cắt từ video YouTube, đánh số theo thứ tự.
{scope}
subject: công trình trong ảnh. is_project = false khi ảnh là công trình KHÁC (kể cả công trình bên cạnh hoặc liên kết với dự án, vd cầu
cạn/bãi đúc dầm của đường nối thì không phải sân bay), hoặc loại công trình trong ảnh không khớp dự án. Logo, số điện thoại, tên dự án
trong khung quảng cáo của kênh môi giới không phải địa điểm quay. Mô tả đi kèm mỗi ảnh là của người xem video ghi lại, dùng để tham khảo.
keep = true nếu ảnh là cảnh công trường/hiện trạng thật, nhìn rõ (flycam, mặt bằng, hạng mục đang thi công, máy móc,
kết cấu). Logo kênh, watermark, số điện thoại, phụ đề, tiêu đề hay nhãn chữ chèn lên ảnh KHÔNG phải lý do loại, miễn là
vẫn nhìn rõ công trường ở phần lớn khung hình. Các ảnh cùng một cảnh cách nhau vài giây: giữ ảnh rõ nhất, loại ảnh kia.
keep = false KHI: người dẫn/môi giới chiếm phần lớn khung hình; người đi bộ, đi xe đạp, xe máy, ô tô là chủ thể; cảnh
phố xá, hàng quán, cây cối, bầu trời, mặt nước không thấy công trình; màn hình chữ/slide/bảng số liệu/ảnh bìa chiếm phần lớn khung hình;
bản đồ, sơ đồ, phối cảnh 3D/render; nhà mẫu, văn phòng bán hàng; nhà dân, người dân dọn đồ, tháo dỡ nhà; cảnh chuyển, mờ hoặc tối; hoặc gần như y hệt một ảnh
khác (giữ ảnh rõ hơn).
importance (1-5): ảnh cho thấy tiến độ thi công đến mức nào — 5: toàn cảnh công trường hoặc hạng mục chính thấy rõ khối
lượng đã làm; 3: cận cảnh một hạng mục đang thi công; 1: chỉ thấy công trường mờ nhạt/xa.
caption: 1 câu ngắn mô tả cảnh (hạng mục, giai đoạn thi công)."""
    parts = [types.Part.from_text(text=prompt)]
    for i, fr in enumerate(frames, 1):
        parts.append(types.Part.from_text(text=f"Ảnh {i} (video ghi: {fr.get('what') or 'không rõ'}):"))
        parts.append(types.Part.from_bytes(data=fr["path"].read_bytes(), mime_type="image/jpeg"))
    r = gemini_client.models.generate_content(
        model="gemini-3.8-flash", contents=types.Content(parts=parts),
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=FrameReview,
                                           media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW, temperature=0.1))
    verdict = {v["index"]: v for v in json.loads(r.text).get("frames", [])}
    kept = []
    for i, fr in enumerate(frames, 1):
        v = verdict.get(i)
        if v and v.get("keep") and v.get("is_project", True):
            kept.append({**fr, "what": v.get("caption") or fr["what"], "_imp": int(v.get("importance") or 0), "_i": i})
    # giữ các ảnh quan trọng nhất về tiến độ, rồi trả lại theo thứ tự trong video
    kept = sorted(kept, key=lambda f: (-f["_imp"], f["_i"]))[:max_keep]
    return [{k: v for k, v in f.items() if not k.startswith("_")} for f in sorted(kept, key=lambda f: f["_i"])]


def frames_for_web(kept, pid, report_month):
    """Nén ảnh đã duyệt → video_export/<pid>/<tháng>/; trả [[đường_dẫn_web, video_id, giây, chú_thích]]."""
    web = export_frames_for_web([str(fr["path"].relative_to(BASE_DIR)) for fr in kept], pid, report_month)
    return [[w, fr["vid"], fr["t"], fr["what"]] for w, fr in zip(web, kept)]


def attach_frames(gemini, collection, doc):
    """Cắt + duyệt khung hình cho một bản ghi đã có assessment (key_moments) rồi ghi lại vào Mongo."""
    videos = doc.get("videos") or [{"id": u.split("v=")[-1]} for u in doc.get("video_urls") or []]
    raw = cut_frames_at(videos, doc["assessment"], doc["report_month"], f"{doc['pid']}_{slugify(doc['project_name'])}")
    kept = review_frames(gemini, doc["project_name"], raw, scope=scope_text(collection.database, doc["pid"], doc["project_name"]))
    frames = frames_for_web(kept, doc["pid"], doc["report_month"])
    doc["frames"] = frames
    doc["local_images"] = [str(fr["path"].relative_to(BASE_DIR)).replace("\\", "/") for fr in kept]
    doc["web_images"] = [f[0] for f in frames]
    collection.update_one({"_id": doc["_id"]} if doc.get("_id") else {"pid": doc["pid"], "report_month": doc["report_month"]},
                          {"$set": {"frames": frames, "local_images": doc["local_images"], "web_images": doc["web_images"]}})
    return len(raw), len(kept)


def find_videos(gemini_client, proj, prev_summary, n=2, skip_api=False):
    """Video tiến độ gần đây của dự án. Có YOUTUBE_API_KEY → YouTube Data API (45 ngày gần nhất, lọc video rao bán);
    API không ra video (hoặc skip_api) → Gemini tìm qua Google rồi lấy link YouTube trong kết quả.
    Trả (videos, assessment_tìm_kiếm_hoặc_None)."""
    import yt_api
    if yt_api.has_key() and not skip_api:
        queries = proj.get("yt_queries") or [re.sub(r"\s*mới nhất youtube$", "", proj["search_query"])]
        picked = []
        for q in queries:                            # tên chuẩn → bí danh; dừng khi đủ video
            try:
                rows = yt_api.search_recent(q, days=45)
            except Exception as e:                   # hết hạn mức (403/429) hoặc lỗi mạng → dùng Gemini + Google
                print(f"   ! YouTube Data API lỗi ({type(e).__name__}: {str(e)[:80]}) → tìm qua Gemini", flush=True)
                break
            have = {v["id"] for v in picked}
            picked += [v for v in yt_api.pick_progress_videos(rows, n) if v["id"] not in have][: n - len(picked)]
            if len(picked) >= n:
                break
        if picked:
            return picked, None
    a = analyze_project(gemini_client, proj["project_name"], proj["search_query"], prev_summary, image_paths=[])
    return [{"id": u.split("v=")[-1]} for u in extract_youtube_watch_urls(a.get("referenced_urls", []), limit=n)], a


VIDEO_EXPORT_ROOT = BASE_DIR / "video_export"   # ảnh nén (800px) để web hiển thị — commit vào repo, CI copy sang dist


def export_frames_for_web(local_images: list[str], pid, report_month: str) -> list[str]:
    """Nén khung hình về 800px rộng vào video_export/<pid>/<tháng>/ — đường dẫn tương đối dùng trên web."""
    from PIL import Image
    if not pid:
        return []
    out_dir = VIDEO_EXPORT_ROOT / str(pid) / report_month
    out_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for rel in local_images:
        src = BASE_DIR / rel
        if not src.exists():
            continue
        dst = out_dir / src.name
        if not dst.exists() or Image.open(dst).width < min(800, Image.open(src).width):
            im = Image.open(src).convert("RGB")
            im.thumbnail((800, 800))
            im.save(dst, "JPEG", quality=72, optimize=True, progressive=True)
        out.append(str(dst.relative_to(BASE_DIR)).replace("\\", "/"))
    return out


def export_all(collection) -> None:
    n = 0
    for d in collection.find({"pid": {"$ne": None}, "local_images.0": {"$exists": True}}):
        web = export_frames_for_web(d["local_images"], d["pid"], d["report_month"])
        collection.update_one({"_id": d["_id"]}, {"$set": {"web_images": web}})
        n += len(web)
    print(f"Đã xuất {n} khung hình nén vào {VIDEO_EXPORT_ROOT.name}/")


def build_project_list(mongo, args) -> list[dict]:
    projects = [] if (args.chaebol_only or getattr(args, "state", False)) else list(PROJECTS)
    if args.chaebol or args.chaebol_only:
        have = {p.get("pid") for p in projects if p.get("pid")}
        projects += [p for p in load_chaebol_projects(mongo) if p["pid"] not in have]
    if getattr(args, "state", False):
        have = {p.get("pid") for p in projects if p.get("pid")}
        projects += [p for p in load_chaebol_projects(mongo, state=True) if p["pid"] not in have]
    if args.group:
        g = args.group.lower()
        projects = [p for p in projects if (p.get("group") or "").lower() == g]
    if args.ids:
        ids = {int(x) for x in args.ids.split(",")}
        projects = [p for p in projects if p.get("pid") in ids]
    return projects


def process_project(gemini, collection, proj, report_month, now, use_frames=False):
    name = proj["project_name"]
    slug = proj["folder_slug"]
    pid = proj.get("pid")
    key = {"pid": pid} if pid else {"project_name": name}

    last_record = collection.find_one(
        {**key, "report_month": {"$ne": report_month}}, sort=[("checked_at", -1)]
    ) or {}
    prev_summary = (
        last_record.get("assessment", {}).get("month_over_month_delta")
        or "Chưa có dữ liệu kỳ trước"
    )

    if not use_frames:
        # Cách mặc định: tìm video (Data API hoặc Gemini+Google) → Gemini xem thẳng link YouTube
        scope = scope_text(collection.database, pid, name) if pid else ""
        videos, search_assessment = find_videos(gemini, proj, prev_summary)
        if videos:
            assessment = analyze_with_videos(gemini, name, prev_summary, videos, scope=scope)
            off = set(assessment.get("off_topic_videos") or [])
            if search_assessment is None and len(off) >= len(videos):   # Data API ra toàn video lạc đề → thử Gemini + Google
                v2, s2 = find_videos(gemini, proj, prev_summary, skip_api=True)
                if v2:
                    videos, search_assessment = v2, s2
                    assessment = analyze_with_videos(gemini, name, prev_summary, videos, scope=scope)
        elif search_assessment:
            assessment = search_assessment
        else:                                       # Data API không ra video tiến độ nào → nhận định từ tìm kiếm Google
            assessment = analyze_project(gemini, name, proj["search_query"], prev_summary, image_paths=[])
        document = {
            "project_name": name, "pid": pid, "group": proj.get("group"), "category": proj["category"],
            "report_month": report_month, "checked_at": now.isoformat(), "search_query": proj["search_query"],
            "source": "youtube_api" if (videos and not search_assessment) else "gemini_search",
            "video_urls": ["https://www.youtube.com/watch?v=" + v["id"] for v in videos],
            "videos": videos, "local_images": [], "web_images": [], "assessment": assessment,
        }
        collection.update_one({**key, "report_month": report_month}, {"$set": document}, upsert=True)
        if videos and assessment.get("key_moments"):
            try:
                n_raw, n_kept = attach_frames(gemini, collection, document)
                print(f"   Khung hình: cắt {n_raw}, giữ {n_kept} sau khi Gemini duyệt", flush=True)
            except Exception as e:                      # không cắt được ảnh vẫn giữ nhận định
                print(f"   ! không cắt được khung hình: {type(e).__name__}: {str(e)[:200]}", flush=True)
        return document

    # Cách cũ (--frames): tự cắt khung hình bằng yt-dlp + ffmpeg — dễ bị YouTube chặn khi chạy nhiều
    assessment = analyze_project(
        gemini, name, proj["search_query"], prev_summary, image_paths=[]
    )

    yt_urls = extract_youtube_watch_urls(
        assessment.get("referenced_urls", []), limit=2
    )
    saved_frames = download_and_extract_frames(
        video_urls=yt_urls,
        report_month=report_month,
        folder_slug=slug,
        frames_per_video=6,
    )

    if yt_urls and not saved_frames:              # có video mà không cắt được ảnh → thường do YouTube chặn tạm (nghi bot)
        raise RuntimeError("không cắt được khung hình từ video (YouTube có thể đang chặn) — chưa lưu, chạy lại sau")

    if saved_frames:
        assessment = analyze_project(
            gemini, name, proj["search_query"], prev_summary, image_paths=saved_frames
        )

    relative_images = [
        str(p.relative_to(BASE_DIR)).replace("\\", "/") for p in saved_frames
    ]

    document = {
        "project_name": name,
        "pid": pid,
        "group": proj.get("group"),
        "category": proj["category"],
        "report_month": report_month,
        "checked_at": now.isoformat(),
        "search_query": proj["search_query"],
        "video_urls": yt_urls,
        "local_images": relative_images,
        "web_images": export_frames_for_web(relative_images, pid, report_month),
        "assessment": assessment,
    }
    collection.update_one(
        {**key, "report_month": report_month}, {"$set": document}, upsert=True
    )
    return document


# ---------------- Thước phim theo tháng ----------------
YT_CACHE = BASE_DIR / "yt_cache"   # kết quả tìm YouTube cả năm cho từng dự án (không commit) — tránh tìm lại, tốn hạn mức


class GeminiOutOfCredit(RuntimeError):
    pass


def _gemini_dead(e):
    t = str(e)
    return "402" in t or "prepayment credits" in t or "RESOURCE_EXHAUSTED" in t and "credit" in t


def month_range(spec):
    """'2026-01:2026-12' → ['2026-01', ..., '2026-12']."""
    a, b = (spec.split(":") + [spec])[:2]
    y, m = map(int, a.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def period_videos(proj, start, end):
    """Mọi video YouTube của dự án đăng trong [start, end] ('YYYY-MM-DD') — tìm 1 lần cho cả khoảng (100 đơn vị/trang
    50 video) rồi lưu yt_cache/<pid>.json; lần sau chỉ tìm thêm phần ngày mới."""
    import datetime as dt
    import yt_api
    f = YT_CACHE / f"{proj['pid']}.json"
    c = json.loads(f.read_text("utf-8")) if f.exists() else {}
    rows = c.get("rows") or []
    queries = (proj.get("yt_queries") or [re.sub(r"\s*mới nhất youtube$", "", proj["search_query"])])[:2]
    in_range = lambda rs: [r for r in rs if start.replace("-", "") <= r["date"] <= end.replace("-", "")]
    if c.get("queries") != queries:                    # đổi tên / bí danh tìm kiếm → bộ nhớ đệm cũ không còn đúng
        c, rows = {}, []
    if c.get("start", "9") <= start and c.get("end", "") >= end:      # bộ nhớ đệm đã phủ khoảng cần → không tìm lại
        return in_range(rows)
    after = start
    if c.get("start", "9") <= start and c.get("end"):     # đã có đến ngày c.end → chỉ tìm phần mới
        after = (dt.date.fromisoformat(c["end"]) + dt.timedelta(days=1)).isoformat()
        start = c["start"]                                # giữ nguyên đầu khoảng của bộ nhớ đệm
    else:
        rows = []
    seen = {r["id"] for r in rows}
    for qi, q in enumerate(queries):
        new = [r for r in yt_api.search_range(q, after, end, pages=2 if qi == 0 and after == start else 1)
               if r["id"] not in seen]
        seen |= {r["id"] for r in new}
        rows += [{**r, "q": q} for r in new]
        months_ok = {r["date"][:6] for r in rows if yt_api.score(r["title"], r["dur"]) >= 0}
        if len(months_ok) >= 8:                       # tên chuẩn đã phủ đủ các tháng → không cần tìm bằng bí danh
            break
    YT_CACHE.mkdir(exist_ok=True)
    f.write_text(json.dumps({"start": start, "end": end, "queries": queries, "rows": rows},
                            ensure_ascii=False, indent=1), "utf-8")
    return in_range(rows)


_GENERIC = set("""tien do du an khu do thi kdt moi nhat cap nhat thi cong xay dung toan canh flycam tp hcm ho chi minh
ha noi tinh thanh pho quoc te cang hang khong san bay duong cao toc cau metro tuyen so mo rong giai doan dau tu va cua
the tai tren den tu nam bac dong tay trung tam nghi duong hon hop dai lo truc khong gian ve viec nhat
quang ninh khanh hoa nang sai gon""".split())


def _title_keys(proj):
    """Từ đặc trưng của dự án (bỏ từ chung như 'khu đô thị', 'cao tốc', tên tỉnh lớn) lấy từ tên chuẩn + bí danh."""
    import yt_api
    out = []                                      # mỗi tên/bí danh một bộ từ đặc trưng
    for q in [proj["project_name"]] + (proj.get("yt_queries") or []):
        k = {w for w in yt_api.norm(q).split() if len(w) >= 3 and w not in _GENERIC}
        if k:
            out.append(k)
    return out


def title_relevant(title, keys):
    """Tiêu đề có nhắc dự án không: ≥2 từ đặc trưng (hoặc đủ hết nếu dự án chỉ có 1 từ đặc trưng).
    Chỉ là bộ lọc rẻ trước khi tốn token Gemini — Gemini vẫn là bên phán video có đúng dự án không."""
    import yt_api
    t = set(yt_api.norm(title).split())
    return any(len(k & t) >= min(2, len(k)) for k in keys) if keys else True


def process_months(gemini, collection, proj, months, now, force=False, search_only=False, cheap=False):
    """Mỗi tháng một thước phim: video đăng trong tháng đó → Gemini xem → 5-6 ảnh tiến độ quan trọng nhất.
    cheap=True (chế độ tiết kiệm): 1 video/tháng, 0,1 khung hình/giây — khoảng một nửa token."""
    import calendar
    import yt_api
    pid, name = proj["pid"], proj["project_name"]
    y, m = map(int, months[-1].split("-"))
    end = min(f"{months[-1]}-{calendar.monthrange(y, m)[1]:02d}", now.strftime("%Y-%m-%d"))
    rows = period_videos(proj, months[0] + "-01", end)
    by_m = {}
    for r in rows:
        by_m.setdefault(f"{r['date'][:4]}-{r['date'][4:6]}", []).append(r)
    prev, line = "Chưa có dữ liệu kỳ trước", []
    scope = scope_text(collection.database, pid, name)
    for mo in months:
        ex = collection.find_one({"pid": pid, "report_month": mo})
        tried = set()                                  # tháng đã thử (kể cả 0 ảnh) thì thôi — thử lại tốn token mà ít khi ra ảnh
        pool = [r for r in by_m.get(mo, []) if r["id"] not in tried]
        keys = _title_keys(proj)                       # bỏ video tiêu đề không nhắc tới dự án (MV, ẩm thực, dự án khác…)
        named = [r for r in pool if title_relevant(r.get("title", ""), keys)]
        pool = named if (cheap or named) else pool     # không có video nào nêu tên → vẫn xem, Gemini phán đúng/sai dự án
        if cheap:                                     # tiết kiệm: ưu tiên video ngắn (≤15 phút) nếu tháng đó có
            short = [r for r in pool if (r.get("dur") or 0) <= 900]
            pool = short if yt_api.pick_progress_videos(short, 1) else pool
        vids = yt_api.pick_progress_videos(pool, 1 if cheap else 2)
        if ex and not force:
            prev = (ex.get("assessment") or {}).get("overall_status") or prev
            line.append(f"{mo[5:]}:có")
            continue
        if not vids:
            line.append(f"{mo[5:]}:-")
            continue
        if search_only:
            line.append(f"{mo[5:]}:{len(vids)}v")
            continue
        try:
            a = analyze_with_videos(gemini, name, prev, vids, fps=0.1 if cheap else 0.2,
                                    max_sec=600 if cheap else None,     # tiết kiệm: chỉ xem 10 phút đầu mỗi video
                                    scope=scope, period=f"đăng trong tháng {int(mo[5:])}/{mo[:4]}")
        except Exception as e:
            if _gemini_dead(e):
                raise GeminiOutOfCredit(str(e)[:200])
            print(f"   {mo}: LỖI Gemini {type(e).__name__}: {str(e)[:160]}", flush=True)
            continue
        doc = {
            "project_name": name, "pid": pid, "group": proj.get("group"), "category": proj["category"],
            "report_month": mo, "checked_at": now.isoformat(), "search_query": vids[0].get("q") or "",
            "source": "youtube_api", "monthly": True,
            "video_urls": ["https://www.youtube.com/watch?v=" + v["id"] for v in vids],
            "videos": [{k: v[k] for k in ("id", "title", "channel", "date", "dur") if k in v} for v in vids],
            "local_images": [], "web_images": [], "frames": [], "assessment": a,
        }
        collection.update_one({"pid": pid, "report_month": mo}, {"$set": doc}, upsert=True)
        kept = 0
        if a.get("key_moments"):
            try:
                _, kept = attach_frames(gemini, collection, doc)
            except Exception as e:
                if _gemini_dead(e):
                    raise GeminiOutOfCredit(str(e)[:200])
                print(f"   {mo}: ! không cắt được khung hình: {type(e).__name__}: {str(e)[:160]}", flush=True)
        prev = a.get("overall_status") or prev
        line.append(f"{mo[5:]}:{kept}ảnh")
        print(f"   {mo}: {len(vids)} video · {kept} ảnh · {a.get('_tokens')} token", flush=True)
    print("   " + "  ".join(line), flush=True)


def relabel_to_video_month(collection):
    """Bản ghi cũ (tìm 45 ngày gần nhất) đang gắn tháng chạy (2026-12) → gắn lại theo tháng đăng video mới nhất,
    để mỗi thước phim đúng tháng của nó. Không gọi Gemini."""
    n = 0
    for d in collection.find({"monthly": {"$ne": True}, "videos.0.date": {"$exists": True}}):
        ds = sorted(v.get("date") or "" for v in d["videos"] if v.get("date"))
        if not ds:
            continue
        mo = f"{ds[-1][:4]}-{ds[-1][4:6]}"
        if mo == d["report_month"] or collection.find_one({"pid": d["pid"], "report_month": mo}):
            continue
        collection.update_one({"_id": d["_id"]}, {"$set": {"report_month": mo, "relabeled_from": d["report_month"]}})
        n += 1
    print(f"Đã gắn lại tháng cho {n} bản ghi theo ngày đăng video")


def main():
    ap = argparse.ArgumentParser(description="Theo dõi tiến độ qua video YouTube + Gemini")
    ap.add_argument("--chaebol", action="store_true", help="thêm dự án các tập đoàn từ Infra_Project_Tracker")
    ap.add_argument("--chaebol-only", action="store_true", help="chỉ chạy dự án các tập đoàn")
    ap.add_argument("--state", action="store_true", help="thêm dự án nhà nước quan trọng (STATE_FOOTAGE)")
    ap.add_argument("--group", help="lọc một tập đoàn: Vingroup, Sun Group, Masterise, THACO, Sovico")
    ap.add_argument("--ids", help="lọc theo id dự án, ví dụ 1297,1298")
    ap.add_argument("--limit", type=int, default=0, help="chỉ xử lý N dự án đầu")
    ap.add_argument("--force", action="store_true", help="chạy lại cả dự án đã có bản ghi tháng này")
    ap.add_argument("--frames", action="store_true", help="cách cũ: tự cắt khung hình bằng yt-dlp + ffmpeg")
    ap.add_argument("--export", action="store_true", help="chỉ xuất lại ảnh nén cho web từ các bản ghi đã có")
    ap.add_argument("--recut", action="store_true",
                    help="cắt lại khung hình tại các cảnh Gemini đã chọn (key_moments) cho bản ghi tháng này, không xem lại video")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in danh sách, không gọi Gemini")
    ap.add_argument("--months", help="thước phim theo tháng, ví dụ 2026-01:2026-12 (mỗi tháng một bản ghi)")
    ap.add_argument("--cheap", action="store_true", help="với --months: chế độ tiết kiệm — 1 video/tháng, fps 0,1 (~½ token)")
    ap.add_argument("--search-only", action="store_true", help="với --months: chỉ tìm video (YouTube API), không gọi Gemini")
    ap.add_argument("--relabel", action="store_true", help="gắn lại tháng bản ghi cũ theo ngày đăng video")
    ap.add_argument("--retrim", action="store_true", help=f"duyệt lại ảnh các bản ghi có hơn {FRAMES_MAX} ảnh, giữ ảnh quan trọng nhất")
    args = ap.parse_args()

    if not GEMINI_API_KEY or not MONGODB_URI:
        raise ValueError("Thiếu GEMINI_API_KEY hoặc MONGODB_URI trong file .env!")

    mongo = MongoClient(MONGODB_URI)
    collection = mongo["dc_commodity"]["Infra_Tracker_Video"]
    now = datetime.now(timezone.utc)
    report_month = now.strftime("%Y-%m")

    if args.export:
        export_all(collection)
        mongo.close()
        return

    if args.relabel:
        relabel_to_video_month(collection)
        mongo.close()
        return

    if args.recut or args.retrim:                    # cắt lại ảnh tại cảnh Gemini đã chọn, không xem lại video
        q = {"report_month": report_month, "pid": {"$ne": None}, "assessment.key_moments.0": {"$exists": True}}
        if args.retrim:
            q = {"pid": {"$ne": None}, "assessment.key_moments.0": {"$exists": True}, f"frames.{FRAMES_MAX}": {"$exists": True}}
        if args.recut and args.months:              # cắt lại mọi tháng trong khoảng (vd 2026-07:2026-12)
            q = {"pid": {"$ne": None}, "assessment.key_moments.0": {"$exists": True},
                 "report_month": {"$in": month_range(args.months)}, "recut_v": {"$ne": 2}}
            live = {r["tid"] for r in mongo["dc_commodity"]["Infra_Projects_Registry"].find({"active": True}, {"tid": 1})}
            q["pid"] = {"$in": sorted(live)}           # bỏ dự án đã gộp/ngừng theo dõi
        if args.ids:
            q["pid"] = {"$in": [int(x) for x in args.ids.split(",")]}
        gemini = genai.Client(api_key=GEMINI_API_KEY, http_options=types.HttpOptions(timeout=180_000))  # tránh treo vô hạn
        docs = list(collection.find(q))
        for i, d in enumerate(docs, 1):
            try:
                n_raw, n_kept = attach_frames(gemini, collection, d)
                collection.update_one({"_id": d["_id"]}, {"$set": {"recut_v": 2}})   # đánh dấu → chạy lại thì bỏ qua
                print(f"[{i}/{len(docs)}] {d['project_name'][:60]}: cắt {n_raw}, giữ {n_kept}", flush=True)
            except Exception as e:
                print(f"[{i}/{len(docs)}] {d['project_name'][:60]}: LỖI {type(e).__name__}: {str(e)[:200]}", flush=True)
        mongo.close()
        return

    projects = build_project_list(mongo, args)
    todo = []
    for p in projects:
        key = {"pid": p["pid"]} if p.get("pid") else {"project_name": p["project_name"]}
        done = collection.find_one({**key, "report_month": report_month}, {"_id": 1})
        if done and not args.force:
            continue
        todo.append(p)
    if args.limit:
        todo = todo[: args.limit]

    print(f"=== KIỂM TRA TIẾN ĐỘ THÁNG {report_month}: {len(todo)}/{len(projects)} dự án cần chạy ===")
    if args.dry_run:
        for p in todo:
            print(f"  [{p.get('group') or '-'}] {p.get('pid') or '-'} {p['project_name']} -> {p['folder_slug']}")
            print(f"      q: {p['search_query']}")
        mongo.close()
        return

    gemini = genai.Client(api_key=GEMINI_API_KEY)
    if args.months:
        months = month_range(args.months)
        projects.sort(key=lambda p: -p.get("tmdt", 0))
        if args.limit:
            projects = projects[: args.limit]
        print(f"=== THƯỚC PHIM {months[0]} → {months[-1]}: {len(projects)} dự án ===", flush=True)
        for i, proj in enumerate(projects, 1):
            print(f"\n-> [{i}/{len(projects)}] {proj['pid']} {proj['project_name']}", flush=True)
            try:
                process_months(gemini, collection, proj, months, now, force=args.force, search_only=args.search_only, cheap=args.cheap)
            except GeminiOutOfCredit as e:
                print(f"\n!!! Gemini hết tiền nạp trước — dừng. ({e})")
                break
            except Exception as e:
                print(f"   LỖI: {type(e).__name__}: {str(e)[:200]}", flush=True)
                if "429" in str(e) or "403" in str(e) or "quota" in str(e).lower():
                    print("\n!!! Hết hạn mức YouTube Data API hôm nay — dừng, chạy lại lệnh này ngày mai để làm tiếp.")
                    break
        mongo.close()
        return
    failed = []
    for i, proj in enumerate(todo, 1):
        print(f"\n-> [{i}/{len(todo)}] {proj['project_name']}...", flush=True)
        try:
            doc = process_project(gemini, collection, proj, report_month, now, use_frames=args.frames)
            print(f"   Video: {len(doc['video_urls'])} ({doc.get('source', 'frames')}) | khung hình: {len(doc['local_images'])}"
                  f" | đoạn đáng xem: {len(doc['assessment'].get('key_moments') or [])} | token: {doc['assessment'].get('_tokens')}")
            print(f"   Trạng thái: {str(doc['assessment'].get('overall_status'))[:160]}", flush=True)
        except Exception as e:
            failed.append(proj["project_name"])
            print(f"   LỖI: {type(e).__name__}: {e}", flush=True)

    mongo.close()
    print(f"\n=== HOÀN THÀNH: {len(todo) - len(failed)} ok, {len(failed)} lỗi ===")
    for n in failed:
        print("   lỗi:", n)
    print("Chạy lại cùng lệnh để làm tiếp các dự án lỗi/chưa xong (dự án đã có bản ghi tháng này được bỏ qua).")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

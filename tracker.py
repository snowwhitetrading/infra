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


def load_chaebol_projects(mongo) -> list[dict]:
    db = mongo["dc_commodity"]
    rows = db["Infra_Project_Tracker"].find(
        {"_key": "project", "developer_groups": {"$exists": True, "$ne": []}},
        {"_id": 0, "id": 1, "name": 1, "kind": 1, "developer_groups": 1, "loc": 1, "status": 1},
    )
    import re_names
    reg_alias = {d["tid"]: d.get("aliases") or [] for d in db["Infra_Projects_Registry"].find(
        {"tid": {"$ne": None}}, {"tid": 1, "aliases": 1})}
    out = []
    for r in sorted(rows, key=lambda r: (r["developer_groups"][0], r["id"])):
        if (r.get("status") or "") not in CHAEBOL_STATUSES:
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
        group = r["developer_groups"][0]
        loc = re.split(r"[—,(;–]", r.get("loc") or "")[0].strip()
        if len(loc) > 25:                          # mô tả vị trí dài → bỏ, chỉ giữ tỉnh/thành ngắn gọn
            loc = ""
        q = f"tiến độ {name}"
        if re.match(r"BT\d", name) and "Gia Bình" not in name:   # hạng mục BT của sân bay Gia Bình
            q += " sân bay Gia Bình"
        if loc and loc.lower() not in name.lower():
            q += f" {loc}"
        if group.lower() not in name.lower():
            q += f" {group}"
        out.append({
            "project_name": name,
            "pid": r["id"],
            "group": group,
            "folder_slug": f"{r['id']}_{slugify(name)}",
            "category": "real_estate" if r.get("kind") == "township" else "infrastructure",
            "search_query": q + " mới nhất youtube",
            "yt_queries": yt_q,
        })
    return out


class ZoneProgress(BaseModel):
    zone_or_item: str
    current_stage: str
    observed_details: str
    timestamps: list[str]


class DetailedProgressReport(BaseModel):
    overall_status: str  # on_track | slow | stalled | insufficient_data
    month_over_month_delta: str
    zones_breakdown: list[ZoneProgress]
    visual_vs_claim_notes: list[str]
    blockers_and_risks: list[str]
    referenced_urls: list[str]
    key_moments: list["KeyMoment"] = []   # cảnh công trường thật (giây) — dùng để cắt khung hình
    off_topic_videos: list[int] = []      # video không thuộc dự án (bỏ khung hình của chúng)


class KeyMoment(BaseModel):
    video: int        # số thứ tự video (1, 2...) theo danh sách trong prompt
    second: int       # giây trong video
    what: str         # thấy gì ở đoạn đó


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


def analyze_with_videos(gemini_client, project_name, prev_summary, videos, fps=0.2) -> dict:
    """Gemini xem thẳng các video YouTube qua link (máy chủ Google đọc, máy này không tải gì → không bị YouTube chặn).
    fps thấp + độ phân giải thấp để tiết kiệm token (~50-120 nghìn token cho 2 video 10-30 phút)."""
    lst = "\n".join(f"{i}. {v.get('date') or ''} · {v.get('title') or v['id']} ({v.get('channel') or ''})"
                    for i, v in enumerate(videos, 1))
    prompt = f"""Bạn là chuyên viên giám sát tiến độ hạ tầng và bất động sản. Dự án: "{project_name}".
Đính kèm là các video YouTube gần đây về công trường, theo thứ tự:
{lst}

- Chỉ dựa vào những gì NHÌN THẤY trong video (tiêu đề, lời bình chỉ để biết vị trí; phần lớn video do môi giới đăng,
  không tin lời quảng cáo). Video không phải dự án này thì bỏ qua và nói rõ trong visual_vs_claim_notes.
- overall_status: 1-2 câu nhận định tiến độ chính. Bóc tách từng phân khu/hạng mục (giai đoạn, số tầng/khối lượng, thiết bị).
- So sánh với kỳ trước: "{prev_summary}".
- visual_vs_claim_notes: chỗ hình ảnh khớp / vênh với tiêu đề, lời bình.
- key_moments: với MỖI video thuộc dự án, chọn 4-6 thời điểm (giây) mà khung hình là CẢNH CÔNG TRƯỜNG THẬT của dự án
  này, rõ nét: flycam toàn cảnh, cận cảnh hạng mục đang thi công, máy móc, kết cấu. KHÔNG chọn: người dẫn/môi giới nói
  trước máy quay, ảnh bìa hoặc màn hình chữ to, bản đồ, sơ đồ, phối cảnh 3D, nhà mẫu, văn phòng bán hàng, logo, cảnh
  chuyển, cảnh của dự án khác. Rải đều các thời điểm qua các hạng mục khác nhau. what = 1 câu mô tả cảnh đó.
- off_topic_videos: số thứ tự các video KHÔNG phải dự án này (ví dụ watermark/địa danh của dự án khác) — không chọn
  key_moments từ các video đó.
- referenced_urls: link các video đã xem."""
    parts = [types.Part.from_text(text=prompt)]
    for v in videos:
        parts.append(types.Part(file_data=types.FileData(file_uri="https://www.youtube.com/watch?v=" + v["id"]),
                                video_metadata=types.VideoMetadata(fps=fps)))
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
    out = json.loads(response.text)
    out["_tokens"] = getattr(response.usage_metadata, "total_token_count", None)
    return out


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
        need = [k for k in moments if not (out_dir / f"{v['id']}_t{int(k.get('second') or 0):05d}.jpg").exists()]
        url, dur = stream_url(v["id"]) if need else (None, 0)   # ảnh đã cắt sẵn trên máy → không gọi YouTube
        if need and not url:
            continue
        for k in moments:
            t = int(k.get("second") or 0)
            f = out_dir / f"{v['id']}_t{t:05d}.jpg"
            if f.exists() and f.stat().st_size > 1000:
                frames.append({"path": f, "vid": v["id"], "t": t, "what": k.get("what", "")})
                continue
            if dur and t > dur - 1:
                continue
            try:
                subprocess.run([str(FFMPEG_EXE), "-y", "-ss", str(t), "-i", url, "-frames:v", "1", "-q:v", "2", str(f)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=False)
            except subprocess.TimeoutExpired:
                continue
            if f.exists() and f.stat().st_size > 1000:
                frames.append({"path": f, "vid": v["id"], "t": t, "what": k.get("what", "")})
        if need:
            time.sleep(pause)
    return frames


class FrameVerdict(BaseModel):
    index: int        # số thứ tự ảnh (1, 2...)
    keep: bool        # True = ảnh công trường thật của dự án, rõ nét
    caption: str      # 1 câu mô tả ngắn thấy gì (tiếng Việt)


class FrameReview(BaseModel):
    frames: list[FrameVerdict]


def review_frames(gemini_client, project_name, frames, max_keep=12):
    """Gemini duyệt lại từng khung hình đã cắt: bỏ ảnh môi giới/chữ/bản đồ/phối cảnh/mờ; viết chú thích."""
    if not frames:
        return []
    prompt = f"""Dự án: "{project_name}". Dưới đây là {len(frames)} khung hình cắt từ video YouTube, đánh số theo thứ tự.
Video đã được xác nhận là của dự án này — KHÔNG cần phán ảnh thuộc dự án nào, chỉ xét chất lượng cảnh.
keep = true nếu ảnh là cảnh công trường/hiện trạng thật, nhìn rõ (flycam, mặt bằng, hạng mục đang thi công, máy móc,
kết cấu). Logo kênh, watermark, dải số điện thoại hoặc chữ nhỏ ở mép ảnh KHÔNG phải lý do loại.
keep = false CHỈ KHI: người dẫn/môi giới chiếm phần lớn khung hình; chữ, bảng số liệu hoặc ảnh bìa che phần lớn cảnh;
bản đồ, sơ đồ, phối cảnh 3D/render; nhà mẫu, văn phòng bán hàng; cảnh chuyển, mờ hoặc tối; hoặc gần như y hệt một ảnh
khác (giữ ảnh rõ hơn). caption: 1 câu ngắn mô tả cảnh (hạng mục, giai đoạn thi công)."""
    parts = [types.Part.from_text(text=prompt)]
    for i, fr in enumerate(frames, 1):
        parts.append(types.Part.from_text(text=f"Ảnh {i}:"))
        parts.append(types.Part.from_bytes(data=fr["path"].read_bytes(), mime_type="image/jpeg"))
    r = gemini_client.models.generate_content(
        model="gemini-3.8-flash", contents=types.Content(parts=parts),
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=FrameReview,
                                           media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW, temperature=0.1))
    verdict = {v["index"]: v for v in json.loads(r.text).get("frames", [])}
    kept = []
    for i, fr in enumerate(frames, 1):
        v = verdict.get(i)
        if v and v.get("keep"):
            kept.append({**fr, "what": v.get("caption") or fr["what"]})
    return kept[:max_keep]


def frames_for_web(kept, pid, report_month):
    """Nén ảnh đã duyệt → video_export/<pid>/<tháng>/; trả [[đường_dẫn_web, video_id, giây, chú_thích]]."""
    web = export_frames_for_web([str(fr["path"].relative_to(BASE_DIR)) for fr in kept], pid, report_month)
    return [[w, fr["vid"], fr["t"], fr["what"]] for w, fr in zip(web, kept)]


def attach_frames(gemini, collection, doc):
    """Cắt + duyệt khung hình cho một bản ghi đã có assessment (key_moments) rồi ghi lại vào Mongo."""
    videos = doc.get("videos") or [{"id": u.split("v=")[-1]} for u in doc.get("video_urls") or []]
    raw = cut_frames_at(videos, doc["assessment"], doc["report_month"], f"{doc['pid']}_{slugify(doc['project_name'])}")
    kept = review_frames(gemini, doc["project_name"], raw)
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
    projects = [] if args.chaebol_only else list(PROJECTS)
    if args.chaebol or args.chaebol_only:
        have = {p.get("pid") for p in projects if p.get("pid")}
        projects += [p for p in load_chaebol_projects(mongo) if p["pid"] not in have]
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
        videos, search_assessment = find_videos(gemini, proj, prev_summary)
        if videos:
            assessment = analyze_with_videos(gemini, name, prev_summary, videos)
            off = set(assessment.get("off_topic_videos") or [])
            if search_assessment is None and len(off) >= len(videos):   # Data API ra toàn video lạc đề → thử Gemini + Google
                v2, s2 = find_videos(gemini, proj, prev_summary, skip_api=True)
                if v2:
                    videos, search_assessment = v2, s2
                    assessment = analyze_with_videos(gemini, name, prev_summary, videos)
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


def main():
    ap = argparse.ArgumentParser(description="Theo dõi tiến độ qua video YouTube + Gemini")
    ap.add_argument("--chaebol", action="store_true", help="thêm dự án các tập đoàn từ Infra_Project_Tracker")
    ap.add_argument("--chaebol-only", action="store_true", help="chỉ chạy dự án các tập đoàn")
    ap.add_argument("--group", help="lọc một tập đoàn: Vingroup, Sun Group, Masterise, THACO, Sovico")
    ap.add_argument("--ids", help="lọc theo id dự án, ví dụ 1297,1298")
    ap.add_argument("--limit", type=int, default=0, help="chỉ xử lý N dự án đầu")
    ap.add_argument("--force", action="store_true", help="chạy lại cả dự án đã có bản ghi tháng này")
    ap.add_argument("--frames", action="store_true", help="cách cũ: tự cắt khung hình bằng yt-dlp + ffmpeg")
    ap.add_argument("--export", action="store_true", help="chỉ xuất lại ảnh nén cho web từ các bản ghi đã có")
    ap.add_argument("--recut", action="store_true",
                    help="cắt lại khung hình tại các cảnh Gemini đã chọn (key_moments) cho bản ghi tháng này, không xem lại video")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in danh sách, không gọi Gemini")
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

    if args.recut:                                   # cắt lại ảnh tại cảnh Gemini đã chọn, không xem lại video
        q = {"report_month": report_month, "pid": {"$ne": None}, "assessment.key_moments.0": {"$exists": True}}
        if args.ids:
            q["pid"] = {"$in": [int(x) for x in args.ids.split(",")]}
        gemini = genai.Client(api_key=GEMINI_API_KEY)
        docs = list(collection.find(q))
        for i, d in enumerate(docs, 1):
            try:
                n_raw, n_kept = attach_frames(gemini, collection, d)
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

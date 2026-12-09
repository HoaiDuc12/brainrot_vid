"""FastAPI Local Web Studio V8 Multi-Cast: 8 Expressive Voices, 11 Background Videos & 14 Viral BGMs."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid
import wave
from io import BytesIO
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field, field_validator

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)
load_dotenv(BASE_DIR / ".env")

from core.bgm_generator import BGM_PACK_FILES, ensure_default_bgm_pack
from core.image_ocr import ImageContentOCR
from core.llm_director import LLMDirector
from core.sfx_generator import ensure_transition_sfx_pack
from core.text_normalizer import VietnameseTextNormalizer
from core.thread_scraper import ThreadScraper
from core.tts_generator import TTSGenerator
from core.video_mixer import VideoMixer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("BrainrotWebGUI")

SFX_DIR = BASE_DIR / "assets" / "sfx"
BG_DIR = BASE_DIR / "assets" / "bg"
BGM_DIR = BASE_DIR / "assets" / "bgm"
MEMES_DIR = BASE_DIR / "assets" / "memes"
BG_VIDEO_PATH = BG_DIR / "minecraft_bg.mp4"
TEMP_DIR = BASE_DIR / "temp"
PREVIEW_CACHE_DIR = BASE_DIR / "preview_cache"
TTS_PREVIEW_DIR = PREVIEW_CACHE_DIR / "_tts_previews"
OUTPUTS_DIR = BASE_DIR / "outputs"
STATIC_DIR = BASE_DIR / "static"
STUDIO_PREFS_PATH = BASE_DIR / "assets" / "studio_prefs.json"

DEFAULT_STUDIO_PREFS: dict[str, Any] = {
    "max_comments": 5,
    "scrape_depth": "deep",
    "auto_meme_count": 2,
    "director_mode": "local",
    "tts_provider": os.getenv("TTS_PROVIDER", "multi_cast"),
    "gtts_tempo": 1.28,
    "bgm_choice": "auto_bgm",
    "bgm_volume": 0.16,
    "bg_choice": "auto_mood_bg",
    "bg_volume": 0.18,
    "subtitle_style": "capcut_yellow",
    "watermark_text": "",
    "read_ocr_aloud": True,
    "enable_motion_fx": True,
    "tiktok_safe": True,
    "auto_outro_cta": False,
    "outro_handle": "@tramhongchuyen",
    "outro_text": "Theo dõi kênh để xem truyện hài ngày mai nhé.",
    "card_scale": 1.0,
    "card_y_offset": 0,
    "sub_y_offset": 0,
    "sub_font_size": 40,
    "meme_gain_db": 0.0,
}

SUPPORTED_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a")
SUPPORTED_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")

for _d in (
    SFX_DIR,
    BG_DIR,
    BGM_DIR,
    MEMES_DIR,
    TEMP_DIR,
    PREVIEW_CACHE_DIR,
    TTS_PREVIEW_DIR,
    OUTPUTS_DIR,
    STATIC_DIR,
):
    _d.mkdir(parents=True, exist_ok=True)

ensure_transition_sfx_pack(SFX_DIR, overwrite=False)
ensure_default_bgm_pack(BGM_DIR, overwrite=False)
_staged_bokeh = Path(r"C:\Users\ADMIN\.gemini\antigravity\brain\23aaf8c1-d587-4529-b7cf-42d70e82e85c\scratch\chill_night_bokeh.mp4")
if _staged_bokeh.exists() and _staged_bokeh.stat().st_size > 1_000_000:
    _dest_bokeh = BG_DIR / "chill_night_bokeh.mp4"
    if not _dest_bokeh.exists() or _dest_bokeh.stat().st_size < 1_000_000:
        shutil.copy2(_staged_bokeh, _dest_bokeh)
for _partial_bg in BG_DIR.glob("*.mp4"):
    if _partial_bg.is_file() and _partial_bg.stat().st_size < 400_000:
        _partial_bg.unlink(missing_ok=True)

app = FastAPI(
    title="Brainrot Studio V8 Multi-Cast",
    description="8 Expressive Character Voices (1 Voice per Comment), 11 Vertical Backgrounds & 14 Viral BGMs",
    version="8.0.0",
)

JOBS: dict[str, dict[str, Any]] = {}


def _load_studio_prefs() -> dict[str, Any]:
    prefs = dict(DEFAULT_STUDIO_PREFS)
    if STUDIO_PREFS_PATH.exists():
        try:
            saved = json.loads(STUDIO_PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for k in DEFAULT_STUDIO_PREFS:
                    if k in saved and saved[k] is not None:
                        prefs[k] = saved[k]
        except Exception as exc:
            logger.warning("Không đọc được studio_prefs.json: %s", exc)
    return prefs


def _save_studio_prefs(incoming: dict[str, Any]) -> dict[str, Any]:
    merged = _load_studio_prefs()
    for k in DEFAULT_STUDIO_PREFS:
        if k in incoming and incoming[k] is not None:
            merged[k] = incoming[k]
    STUDIO_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    STUDIO_PREFS_PATH.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return merged


class ScrapeRequest(BaseModel):
    url: str
    max_comments: int = Field(default=5, ge=1, le=10)
    scrape_depth: str = Field(default="deep")
    auto_meme_count: int = Field(default=2, ge=0, le=4)
    director_mode: str = Field(default="local")
    read_ocr_aloud: bool = True
    tiktok_safe: bool = True
    auto_outro_cta: bool = False
    watermark_text: str = ""
    mock: bool = False


class SceneInputModel(BaseModel):
    text_to_read: str
    image_to_show: str
    post_video: str = ""

    @field_validator("post_video")
    @classmethod
    def validate_post_video(cls, value: str) -> str:
        if value:
            path = (BASE_DIR / value).resolve()
            if path.suffix.lower() != ".mp4" or not any(path.is_relative_to(root) for root in (TEMP_DIR, PREVIEW_CACHE_DIR)):
                raise ValueError("Video phải thuộc thư mục project của Studio.")
        return value

    meme_sfx: str = "none"
    meme_image: str = "none"
    meme_image_duration_sec: float = Field(default=1.45, ge=0.6, le=3.5)
    transition_sfx: str = "trans-whoosh-fast.wav"
    reading_hold_sec: float = Field(default=0.0, ge=0.0, le=12.0)
    has_media: bool = False
    ocr_text: str = ""
    caption_tts: str = ""
    raw_original_text: str = ""
    scene_type: str = "comment"
    preview_img_url: str = ""
    like_count: int = 0
    quality_score: float = 0.0
    author: str = ""
    voice_id: str = "auto"
    voice_emotion: str = "auto"
    # Thông số tinh chỉnh từng cảnh (dành cho người dùng & Muse AI tự căn chỉnh):
    pause_before_ms: int | None = Field(default=None, ge=0, le=5000)
    tts_take: str = Field(default="", max_length=64)
    meme_delay_ms: int = Field(default=0, ge=-300, le=1500)
    crop_top_px: int = Field(default=0, ge=0, le=500)
    crop_bottom_px: int = Field(default=0, ge=0, le=500)
    scene_scale: float = Field(default=1.0, ge=0.60, le=1.25)
    scene_y_offset: int = Field(default=0, ge=-320, le=320)


class RenderRequest(BaseModel):
    mode: str = Field(default="one_click", description="'one_click' hoặc 'studio'")
    url: str = ""
    max_comments: int = Field(default=5, ge=1, le=10)
    scrape_depth: str = Field(default="deep")
    auto_meme_count: int = Field(default=2, ge=0, le=4)
    director_mode: str = Field(default="local")
    read_ocr_aloud: bool = True
    tiktok_safe: bool = True
    auto_outro_cta: bool = False
    tts_provider: str = Field(default="multi_cast")
    gtts_tempo: float = Field(default=1.28, ge=0.85, le=1.75)
    bg_volume: float = Field(default=0.18, ge=0.0, le=0.8)
    bg_choice: str = Field(default="auto_mood_bg")
    bgm_choice: str = Field(default="auto_bgm")
    bgm_volume: float = Field(default=0.16, ge=0.0, le=0.8)
    enable_motion_fx: bool = True
    enable_subtitles: bool = True
    subtitle_style: str = "capcut_yellow"
    watermark_text: str = ""
    card_scale: float = Field(default=1.0, ge=0.60, le=1.20)
    card_y_offset: int = Field(default=0, ge=-380, le=380)
    sub_y_offset: int = Field(default=0, ge=-350, le=220)
    sub_font_size: int = Field(default=40, ge=26, le=62)
    meme_gain_db: float = Field(default=0.0, ge=-15.0, le=8.0)
    scenes: list[SceneInputModel] = Field(default_factory=list)
    reserve_scenes: list[dict[str, Any]] = Field(default_factory=list)
    tiktok_caption: str = ""
    mock: bool = False


class BatchRenderRequest(BaseModel):
    urls: list[str]
    max_comments: int = Field(default=5, ge=1, le=10)
    scrape_depth: str = Field(default="deep")
    auto_meme_count: int = Field(default=2, ge=0, le=4)
    director_mode: str = Field(default="local")
    read_ocr_aloud: bool = True
    tiktok_safe: bool = True
    auto_outro_cta: bool = False
    tts_provider: str = Field(default="multi_cast")
    gtts_tempo: float = Field(default=1.28, ge=0.85, le=1.75)
    bg_volume: float = Field(default=0.18, ge=0.0, le=0.8)
    bg_choice: str = Field(default="auto_mood_bg")
    bgm_choice: str = Field(default="auto_bgm")
    bgm_volume: float = Field(default=0.16, ge=0.0, le=0.8)
    enable_motion_fx: bool = True
    enable_subtitles: bool = True
    subtitle_style: str = "capcut_yellow"
    watermark_text: str = ""
    card_scale: float = Field(default=1.0, ge=0.60, le=1.20)
    card_y_offset: int = Field(default=0, ge=-380, le=380)
    sub_y_offset: int = Field(default=0, ge=-350, le=220)
    sub_font_size: int = Field(default=40, ge=26, le=62)
    meme_gain_db: float = Field(default=0.0, ge=-15.0, le=8.0)


class NormalizeTextRequest(BaseModel):
    text: str = ""
    texts: list[str] = Field(default_factory=list)
    tiktok_safe: bool = True


class RescanOCRRequest(BaseModel):
    image_path: str
    caption_text: str = ""
    tiktok_safe: bool = True


class CustomDictRequest(BaseModel):
    mapping: dict[str, str]


class TTSPreviewRequest(BaseModel):
    text: str
    tts_provider: str = "multi_cast"
    voice_id: str = "auto"
    voice_emotion: str = "auto"
    gtts_tempo: float = Field(default=1.28, ge=0.85, le=1.75)


class CustomCardRequest(BaseModel):
    session_id: str = ""
    handle: str = "@tramhongchuyen"
    display_text: str = "Theo dõi kênh để xem truyện hài Threads mặn nhất ngày mai nhé!"
    tts_text: str = "Theo dõi kênh để xem truyện hài ngày mai nhé"


class RemixScenesRequest(BaseModel):
    scenes: list[dict[str, Any]]
    auto_meme_count: int = Field(default=2, ge=0, le=4)


class StudioPreferencesRequest(BaseModel):
    preferences: dict[str, Any]


def _discover_bgm_tracks() -> list[str]:
    if not BGM_DIR.exists():
        return []
    return sorted(
        (
            f.name
            for f in BGM_DIR.iterdir()
            if f.is_file() and f.suffix.lower() in SUPPORTED_AUDIO_EXTS
        ),
        key=lambda name: (1 if name in BGM_PACK_FILES else 0, name.lower()),
    )


def _discover_meme_images() -> list[str]:
    if not MEMES_DIR.exists():
        return []
    return sorted(
        f.name
        for f in MEMES_DIR.iterdir()
        if f.is_file() and f.suffix.lower() in SUPPORTED_IMAGE_EXTS
    )


def _prune_old_preview_sessions(keep_latest: int = 12) -> None:
    if not PREVIEW_CACHE_DIR.exists():
        return
    dirs = [
        d for d in PREVIEW_CACHE_DIR.iterdir() if d.is_dir() and not d.name.startswith("_")
    ]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for old_dir in dirs[keep_latest:]:
        shutil.rmtree(old_dir, ignore_errors=True)


def _prune_orphan_project_dirs(keep_max: int = 30) -> None:
    if not PREVIEW_CACHE_DIR.exists():
        return
    proj_dirs = [
        d for d in PREVIEW_CACHE_DIR.iterdir() if d.is_dir() and d.name.startswith("_proj_")
    ]
    valid_dirs: list[Path] = []
    for d in proj_dirs:
        stem = d.name[len("_proj_") :]
        if not (OUTPUTS_DIR / f"{stem}.mp4").exists():
            shutil.rmtree(d, ignore_errors=True)
        else:
            valid_dirs.append(d)

    valid_dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for old_d in valid_dirs[keep_max:]:
        shutil.rmtree(old_d, ignore_errors=True)


def _persist_project_scene_dict(
    sc_dict: dict[str, Any],
    proj_dir: Path,
    proj_sess_id: str,
    prefix: str,
) -> dict[str, Any]:
    """Copy a scene's screenshot PNG into persistent `_proj_<stem>` so any video can be re-edited anytime."""
    raw_img = str(sc_dict.get("image_to_show") or "").strip()
    src_path = Path(raw_img)
    if not src_path.is_absolute():
        src_path = BASE_DIR / src_path

    rel_img = raw_img
    preview_url = str(sc_dict.get("preview_img_url") or "")

    if src_path.exists() and src_path.is_file():
        clean_base = re.sub(r"[^a-zA-Z0-9._-]", "_", src_path.name)
        dest_name = f"{prefix}_{clean_base}" if not clean_base.startswith(f"{prefix}_") else clean_base
        dest_path = proj_dir / dest_name
        if src_path.resolve() != dest_path.resolve():
            shutil.copy2(src_path, dest_path)
        rel_img = dest_path.relative_to(BASE_DIR).as_posix()
        preview_url = f"/media/session/{proj_sess_id}/{dest_name}"

    post_video = ""
    if sc_dict.get("post_video"):
        src = (BASE_DIR / sc_dict["post_video"]).resolve()
        if not any(src.is_relative_to(root) for root in (TEMP_DIR, PREVIEW_CACHE_DIR)) or src.suffix.lower() != ".mp4":
            raise ValueError("Đường dẫn clip không hợp lệ.")
        dest = proj_dir / f"{prefix}_post.mp4"
        if src != dest.resolve():
            shutil.copy2(src, dest)
        post_video = dest.relative_to(BASE_DIR).as_posix()

    return {
        "scene_type": str(sc_dict.get("scene_type") or "comment"),
        "author": str(sc_dict.get("author") or ""),
        "voice_id": str(sc_dict.get("voice_id") or "auto"),
        "voice_emotion": str(sc_dict.get("voice_emotion") or "auto"),
        "like_count": int(sc_dict.get("like_count") or 0),
        "quality_score": float(sc_dict.get("quality_score") or 0.0),
        "text_to_read": str(sc_dict.get("text_to_read") or ""),
        "ocr_text": str(sc_dict.get("ocr_text") or ""),
        "caption_tts": str(sc_dict.get("caption_tts") or ""),
        "raw_original_text": str(sc_dict.get("raw_original_text") or ""),
        "image_to_show": rel_img,
        "post_video": post_video,
        "preview_img_url": preview_url,
        "meme_sfx": str(sc_dict.get("meme_sfx") or "none"),
        "meme_image": str(sc_dict.get("meme_image") or "none"),
        "meme_image_duration_sec": float(sc_dict.get("meme_image_duration_sec") or 1.45),
        "transition_sfx": str(sc_dict.get("transition_sfx") or "trans-whoosh-fast.wav"),
        "reading_hold_sec": float(sc_dict.get("reading_hold_sec") or 0.0),
        "has_media": bool(sc_dict.get("has_media", False)),
        "pause_before_ms": sc_dict.get("pause_before_ms"),
        "tts_take": sc_dict.get("tts_take", ""),
        "meme_delay_ms": int(sc_dict.get("meme_delay_ms") or 0),
        "crop_top_px": int(sc_dict.get("crop_top_px") or 0),
        "crop_bottom_px": int(sc_dict.get("crop_bottom_px") or 0),
        "scene_scale": float(sc_dict.get("scene_scale") or 1.0),
        "scene_y_offset": int(sc_dict.get("scene_y_offset") or 0),
    }


def _run_playwright_scrape_in_proactor_thread(
    url: str,
    target_dir: Path,
    max_comments: int,
    mock: bool,
    extra_reserve: int = 20,
    scrape_depth: str = "deep",
) -> list[dict[str, Any]]:
    async def _coro() -> list[dict[str, Any]]:
        scraper = ThreadScraper(
            temp_dir=target_dir,
            max_comments=max_comments,
            headless=True,
            scrape_depth=scrape_depth,
        )
        if mock:
            return await scraper.generate_mock_data(include_reserve=(extra_reserve > 0))
        return await scraper.scrape(url, extra_reserve=extra_reserve, scrape_depth=scrape_depth)

    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(_coro())
    finally:
        loop.close()


@app.get("/", response_class=HTMLResponse)
async def index_page() -> HTMLResponse:
    html_file = STATIC_DIR / "index.html"
    if not html_file.exists():
        raise HTTPException(status_code=500, detail="Thiếu file giao diện static/index.html")
    return HTMLResponse(content=html_file.read_text(encoding="utf-8"))


@app.get("/api/catalog")
async def get_catalog() -> dict[str, Any]:
    director = LLMDirector(sfx_dir=SFX_DIR, memes_dir=MEMES_DIR)
    catalog = director.discover_sfx_catalog()
    bg_videos = sorted(
        f.name for f in BG_DIR.glob("*.mp4") if f.is_file() and f.stat().st_size >= 400_000
    )
    bgm_tracks = _discover_bgm_tracks()
    meme_images = _discover_meme_images()
    return {
        "memes": catalog["memes"],
        "transitions": catalog["transitions"],
        "all_sfx": catalog["all"],
        "meme_images": meme_images,
        "bg_videos": bg_videos,
        "bgm_tracks": bgm_tracks,
        "builtin_bgm_tracks": list(BGM_PACK_FILES),
        "voices": TTSGenerator.get_voice_catalog(),
        "emotions": TTSGenerator.get_emotion_catalog(),
        "has_bg_video": len(bg_videos) > 0,
        "default_tts": os.getenv("TTS_PROVIDER", "multi_cast"),
    }


@app.get("/api/outputs")
async def list_outputs() -> dict[str, Any]:
    """Return gallery of rendered MP4 videos in outputs/ along with Storyboard & QA metadata."""
    items: list[dict[str, Any]] = []
    if OUTPUTS_DIR.exists():
        mp4s = sorted(
            OUTPUTS_DIR.glob("*.mp4"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for p in mp4s[:25]:
            stat = p.stat()
            meta_file = p.with_suffix(".json")
            caption = ""
            has_project = False
            storyboard_url = ""
            used_bgm = ""
            duration_sec = 0.0
            diagnostics: list[str] = []
            suggested_calibration: dict[str, Any] = {}

            sb_file = OUTPUTS_DIR / f"{p.stem}_storyboard.jpg"
            if sb_file.exists():
                storyboard_url = f"/media/storyboard/{sb_file.name}"

            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    caption = meta.get("caption", "")
                    has_project = bool(meta.get("scenes"))
                    used_bgm = meta.get("used_bgm", "")
                    duration_sec = float(meta.get("duration_sec") or 0.0)
                    diagnostics = meta.get("diagnostics", [])
                    suggested_calibration = meta.get("suggested_calibration", {})
                    if not storyboard_url and meta.get("storyboard_url"):
                        storyboard_url = meta["storyboard_url"]
                except Exception:
                    pass

            items.append(
                {
                    "filename": p.name,
                    "video_url": f"/media/video/{p.name}",
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                    "created_at": time.strftime("%d/%m %H:%M", time.localtime(stat.st_mtime)),
                    "caption": caption,
                    "has_project": has_project,
                    "storyboard_url": storyboard_url,
                    "used_bgm": used_bgm,
                    "duration_sec": duration_sec,
                    "diagnostics": diagnostics,
                    "suggested_calibration": suggested_calibration,
                }
            )
    return {"outputs": items}


@app.get("/api/outputs/{filename}/project")
async def get_output_project(filename: str) -> dict[str, Any]:
    """Load full saved Studio blueprint for any rendered MP4 (or `latest`) so Muse AI/User can re-edit without re-scraping."""
    if filename.strip().lower() == "latest":
        mp4s = sorted(
            OUTPUTS_DIR.glob("*.mp4"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        target_meta: Path | None = None
        for p in mp4s:
            cand = p.with_suffix(".json")
            if cand.exists():
                target_meta = cand
                break
        if target_meta is None:
            raise HTTPException(status_code=404, detail="Chưa có dự án video nào được lưu trong outputs/.")
    else:
        safe_name = Path(filename).name
        target_mp4 = OUTPUTS_DIR / safe_name
        target_meta = target_mp4.with_suffix(".json")
        if not target_meta.exists():
            raise HTTPException(status_code=404, detail=f"Không tìm thấy hồ sơ dự án của {safe_name}")

    try:
        data = json.loads(target_meta.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi đọc file dự án: {exc}") from exc

    if not data.get("scenes"):
        raise HTTPException(
            status_code=400,
            detail="Video cũ này được xuất từ phiên bản trước nên chưa lưu kèm ảnh phân cảnh gốc.",
        )

    ts = int(time.time())
    for sc in data.get("scenes", []):
        if sc.get("preview_img_url"):
            base_u = str(sc["preview_img_url"]).split("?")[0]
            sc["preview_img_url"] = f"{base_u}?t={ts}"
    for sc in data.get("reserve_scenes", []):
        if sc.get("preview_img_url"):
            base_u = str(sc["preview_img_url"]).split("?")[0]
            sc["preview_img_url"] = f"{base_u}?t={ts}"

    return data


@app.delete("/api/outputs/{filename}")
async def delete_output_video(filename: str) -> dict[str, bool]:
    safe_name = Path(filename).name
    target = OUTPUTS_DIR / safe_name
    if target.exists():
        target.unlink()
    meta = target.with_suffix(".json")
    if meta.exists():
        meta.unlink()
    storyboard = OUTPUTS_DIR / f"{target.stem}_storyboard.jpg"
    if storyboard.exists():
        storyboard.unlink()
    proj_dir = PREVIEW_CACHE_DIR / f"_proj_{target.stem}"
    if proj_dir.exists():
        shutil.rmtree(proj_dir, ignore_errors=True)
    return {"deleted": True}


@app.post("/api/open-outputs")
async def open_outputs_folder() -> dict[str, str]:
    if sys.platform == "win32":
        os.startfile(str(OUTPUTS_DIR.resolve()))  # type: ignore[attr-defined]
    return {"path": str(OUTPUTS_DIR.resolve())}


@app.post("/api/upload/asset")
async def upload_asset(
    kind: str = Form(..., description="'sfx', 'bgm', 'meme_img' hoặc 'bg'"),
    file: UploadFile = File(...),
) -> dict[str, str]:
    """Upload custom SFX, BGM, Reaction Meme Image, or Background Video from browser."""
    raw_name = Path(file.filename or "uploaded").name
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", raw_name)
    if kind == "bg":
        if not safe_name.lower().endswith(".mp4"):
            raise HTTPException(status_code=400, detail="Video nền phải có định dạng .mp4")
        dest = BG_DIR / safe_name
    elif kind == "bgm":
        if not safe_name.lower().endswith(SUPPORTED_AUDIO_EXTS):
            raise HTTPException(status_code=400, detail="File Nhạc nền BGM phải là .mp3, .wav, .ogg hoặc .m4a")
        dest = BGM_DIR / safe_name
    elif kind == "meme_img":
        if not safe_name.lower().endswith(SUPPORTED_IMAGE_EXTS):
            raise HTTPException(status_code=400, detail="Hình Meme phải là .jpg, .jpeg, .png hoặc .webp")
        dest = MEMES_DIR / safe_name
    else:
        if not safe_name.lower().endswith(SUPPORTED_AUDIO_EXTS):
            raise HTTPException(status_code=400, detail="File SFX phải là .mp3, .wav, .ogg hoặc .m4a")
        dest = SFX_DIR / safe_name

    content = await file.read()
    dest.write_bytes(content)
    return {"filename": safe_name, "kind": kind}


@app.post("/api/bgm/regenerate")
async def regenerate_bgm_pack() -> dict[str, Any]:
    created = ensure_default_bgm_pack(BGM_DIR, overwrite=True)
    return {"created": created, "bgm_tracks": _discover_bgm_tracks()}


@app.get("/api/preferences")
async def get_studio_preferences() -> dict[str, Any]:
    return {"preferences": _load_studio_prefs()}


@app.post("/api/preferences")
async def save_studio_preferences(req: StudioPreferencesRequest) -> dict[str, Any]:
    saved = _save_studio_prefs(req.preferences)
    return {"saved": True, "preferences": saved}


@app.post("/api/director/remix")
async def remix_studio_scenes(req: RemixScenesRequest) -> dict[str, Any]:
    if not req.scenes:
        raise HTTPException(status_code=400, detail="Danh sách phân cảnh trống.")
    director = LLMDirector(sfx_dir=SFX_DIR, memes_dir=MEMES_DIR)
    remixed = director.remix_existing_scenes(req.scenes, auto_meme_count=req.auto_meme_count)
    return {"scenes": remixed}


class RhythmPreviewRequest(BaseModel):
    scenes: list[SceneInputModel]
    index: int = Field(ge=0)
    with_previous: bool = False
    tts_provider: str = "multi_cast"
    gtts_tempo: float = Field(default=1.28, ge=0.85, le=1.75)


@app.post("/api/tts/rhythm")
async def preview_scene_rhythm(req: RhythmPreviewRequest) -> Response:
    if req.index >= len(req.scenes):
        raise HTTPException(400, "Câu thoại không tồn tại.")
    start = max(0, req.index - int(req.with_previous))
    scenes = [scene.model_dump() for scene in req.scenes[:req.index + 1]]
    # The preview ends at the selected voice, before its attached clip starts.
    scenes[-1]["post_video"] = ""
    if any(not scene["text_to_read"].strip() for scene in scenes[start:]):
        raise HTTPException(400, "Điền lời đọc cho các câu muốn nghe.")
    work = TEMP_DIR / f"rhythm_{uuid.uuid4().hex}"
    try:
        tts = TTSGenerator(temp_dir=work, provider=req.tts_provider, cache_dir=TTS_PREVIEW_DIR)
        tts.gtts_tempo = req.gtts_tempo
        clips = await tts.generate_all(scenes, scene_slice=slice(start, None))
        mixer = VideoMixer(temp_dir=work, sfx_dir=SFX_DIR, memes_dir=MEMES_DIR, bgm_volume=0)
        wav = work / "preview.wav"
        nodes, _, _ = await asyncio.to_thread(mixer._build_pcm_master_audio_and_nodes, clips, wav)
        # Start contextual playback at the preceding voice. Keep the first line's lead-in.
        begin = nodes[0].voice_start_ms if start < req.index or start > 0 else 0
        with wave.open(str(wav), "rb") as source:
            rate = source.getframerate()
            source.setpos(begin * rate // 1000)
            audio = BytesIO()
            with wave.open(audio, "wb") as output:
                output.setparams(source.getparams())
                output.writeframes(source.readframes((nodes[-1].voice_end_ms - begin) * rate // 1000))
        return Response(audio.getvalue(), media_type="audio/wav")
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/tts/preview")
async def preview_single_tts(req: TTSPreviewRequest) -> dict[str, Any]:
    clean_text = req.text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Nội dung văn bản trống.")

    work_dir = TEMP_DIR / f"ttsprev_{uuid.uuid4().hex[:6]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        tts = TTSGenerator(
            temp_dir=work_dir,
            provider=req.tts_provider,
            cache_dir=TTS_PREVIEW_DIR,
        )
        tts.gtts_tempo = req.gtts_tempo
        res = await tts.generate_all(
            [
                {
                    "text_to_read": clean_text,
                    "voice_id": req.voice_id,
                    "voice_emotion": req.voice_emotion,
                }
            ],
            force_mock=(req.tts_provider == "mock"),
        )
        sig_str = f"{clean_text}|{req.tts_provider}|{req.voice_id}|{req.voice_emotion}|{req.gtts_tempo:.2f}"
        preview_name = f"prev_{hashlib.md5(sig_str.encode('utf-8')).hexdigest()[:14]}.mp3"
        out_mp3 = TTS_PREVIEW_DIR / preview_name
        shutil.copy2(res[0]["tts_audio_path"], out_mp3)
        dur = res[0]["trimmed_duration_sec"]
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    return {
        "audio_url": f"/media/tts-preview/{out_mp3.name}?t={int(time.time())}",
        "duration_sec": dur,
    }


@app.get("/media/tts-preview/{filename}")
async def serve_tts_preview(filename: str) -> FileResponse:
    path = TTS_PREVIEW_DIR / Path(filename).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file nghe thử TTS")
    return FileResponse(path, media_type="audio/mpeg")


@app.post("/api/scene/custom-card")
async def create_custom_scene_card(req: CustomCardRequest) -> dict[str, Any]:
    """Create a sleek custom CTA / Outro card image and return a ready-to-append scene dict."""
    sess = re.sub(r"[^a-zA-Z0-9_-]", "", req.session_id) or f"sess_{uuid.uuid4().hex[:8]}"
    sess_dir = PREVIEW_CACHE_DIR / sess
    sess_dir.mkdir(parents=True, exist_ok=True)

    fname = f"custom_{uuid.uuid4().hex[:6]}.png"
    out_png = sess_dir / fname
    await asyncio.to_thread(
        VideoMixer.create_custom_outro_card,
        req.display_text,
        req.handle,
        out_png,
    )
    rel_path = out_png.relative_to(BASE_DIR).as_posix()
    return {
        "scene": {
            "scene_type": "comment",
            "author": req.handle.lstrip("@"),
            "voice_id": "hoaimy",
            "voice_emotion": "hype",
            "like_count": 0,
            "quality_score": 0.0,
            "text_to_read": LLMDirector.normalize_vietnamese_for_tts(req.tts_text),
            "image_to_show": rel_path,
            "meme_sfx": "ding-sound.mp3",
            "meme_image": "none",
            "meme_image_duration_sec": 1.45,
            "transition_sfx": "trans-pop-bubble.wav",
            "reading_hold_sec": 0.5,
            "has_media": False,
            "meme_delay_ms": 0,
            "crop_top_px": 0,
            "crop_bottom_px": 0,
            "scene_scale": 1.0,
            "scene_y_offset": 0,
            "preview_img_url": f"/media/session/{sess}/{fname}?t={int(time.time())}",
        }
    }


@app.post("/api/sfx/regenerate")
async def regenerate_sfx_pack() -> dict[str, Any]:
    created = ensure_transition_sfx_pack(SFX_DIR, overwrite=True)
    director = LLMDirector(sfx_dir=SFX_DIR, memes_dir=MEMES_DIR)
    return {"created": created, "catalog": director.discover_sfx_catalog()}


async def _create_auto_outro_scene_dict(
    target_dir: Path,
    watermark_text: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    prefs = _load_studio_prefs()
    raw_handle = watermark_text.strip() or str(prefs.get("outro_handle") or "@tramhongchuyen").strip()
    if not raw_handle.startswith("@"):
        raw_handle = f"@{raw_handle}"
    display_txt = str(prefs.get("outro_text") or "Theo dõi kênh để xem truyện hài ngày mai nhé.").strip()
    fname = f"outro_{uuid.uuid4().hex[:6]}.png"
    out_png = target_dir / fname
    await asyncio.to_thread(
        VideoMixer.create_custom_outro_card,
        display_txt,
        raw_handle,
        out_png,
    )
    rel_path = out_png.relative_to(BASE_DIR).as_posix()
    prev_url = f"/media/session/{session_id}/{fname}?t={int(time.time())}" if session_id else ""
    return {
        "scene_type": "comment",
        "author": raw_handle.lstrip("@"),
        "voice_id": "hoaimy",
        "voice_emotion": "hype",
        "like_count": 0,
        "quality_score": 0.0,
        "text_to_read": LLMDirector.normalize_vietnamese_for_tts(display_txt, tiktok_safe=True),
        "raw_original_text": display_txt,
        "image_to_show": rel_path,
        "meme_sfx": "ding-sound.mp3",
        "meme_image": "none",
        "meme_image_duration_sec": 1.45,
        "transition_sfx": "trans-pop-bubble.wav",
        "reading_hold_sec": 0.5,
        "has_media": False,
        "meme_delay_ms": 0,
        "crop_top_px": 0,
        "crop_bottom_px": 0,
        "scene_scale": 1.0,
        "scene_y_offset": 0,
        "preview_img_url": prev_url,
    }


@app.post("/api/text/normalize")
async def api_normalize_text(req: NormalizeTextRequest) -> dict[str, Any]:
    single = VietnameseTextNormalizer.normalize(req.text, tiktok_safe=req.tiktok_safe) if req.text else ""
    batch = [VietnameseTextNormalizer.normalize(t, tiktok_safe=req.tiktok_safe) for t in req.texts] if req.texts else []
    return {"normalized": single, "normalized_list": batch}


@app.post("/api/ocr/rescan")
async def api_rescan_ocr(req: RescanOCRRequest) -> dict[str, Any]:
    candidate = (BASE_DIR / req.image_path).resolve()
    if not str(candidate).startswith(str(BASE_DIR.resolve())) or not candidate.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file ảnh để quét OCR.")
    ocr = ImageContentOCR()
    if not ocr.is_available:
        raise HTTPException(status_code=400, detail="Không tìm thấy Tesseract-OCR trên máy.")

    raw_ocr = await asyncio.to_thread(
        ocr.extract_from_full_card_screenshot,
        candidate,
        req.caption_text,
    )
    norm_ocr = VietnameseTextNormalizer.normalize(raw_ocr, tiktok_safe=req.tiktok_safe) if raw_ocr else ""
    return {"raw_ocr": raw_ocr, "normalized_ocr": norm_ocr}


@app.get("/api/custom-dict")
async def get_custom_dict() -> dict[str, Any]:
    return {"mapping": VietnameseTextNormalizer.load_custom_dict()}


@app.post("/api/custom-dict")
async def save_custom_dict(req: CustomDictRequest) -> dict[str, Any]:
    VietnameseTextNormalizer.save_custom_dict(req.mapping)
    return {"saved": True, "mapping": VietnameseTextNormalizer.load_custom_dict()}


@app.get("/media/sfx/{filename}")
async def serve_sfx_audio(filename: str) -> FileResponse:
    path = SFX_DIR / Path(filename).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file âm thanh SFX")
    return FileResponse(path)


@app.get("/media/bgm/{filename}")
async def serve_bgm_audio(filename: str) -> FileResponse:
    path = BGM_DIR / Path(filename).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file nhạc nền BGM")
    return FileResponse(path)


@app.get("/media/meme-img/{filename}")
async def serve_meme_image(filename: str) -> FileResponse:
    path = MEMES_DIR / Path(filename).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy hình Meme phản ứng")
    return FileResponse(path)


@app.get("/media/storyboard/{filename}")
async def serve_storyboard_image(filename: str) -> FileResponse:
    path = OUTPUTS_DIR / Path(filename).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy ảnh Storyboard QA")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/media/session/{session_id}/{filename}")
async def serve_session_image(session_id: str, filename: str) -> FileResponse:
    safe_session = re.sub(r"[^a-zA-Z0-9_-]", "", session_id)
    path = PREVIEW_CACHE_DIR / safe_session / Path(filename).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy ảnh preview")
    return FileResponse(path)


@app.get("/media/video/{filename}")
async def serve_output_video(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    for c in (OUTPUTS_DIR / safe_name, BASE_DIR / safe_name):
        if c.exists():
            return FileResponse(c, media_type="video/mp4")
    raise HTTPException(status_code=404, detail="Không tìm thấy video đầu ra")


@app.post("/api/scrape")
async def scrape_and_preview(req: ScrapeRequest) -> dict[str, Any]:
    _prune_old_preview_sessions()
    session_id = f"sess_{uuid.uuid4().hex[:10]}"
    session_dir = PREVIEW_CACHE_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    try:
        scraped_items = await asyncio.to_thread(
            _run_playwright_scrape_in_proactor_thread,
            req.url,
            session_dir.relative_to(BASE_DIR),
            req.max_comments,
            req.mock,
            22,  # Cào sâu & lưu tới 22 bình luận dự phòng đã chấm điểm độ hay!
            req.scrape_depth,
        )

        cutoff = 1 + req.max_comments
        director = LLMDirector(sfx_dir=SFX_DIR, memes_dir=MEMES_DIR)
        use_local = req.director_mode != "api" or req.mock
        script_data = await director.build_script(
            scraped_items,
            use_local_rules=use_local,
            read_ocr_aloud=req.read_ocr_aloud,
            auto_meme_count=req.auto_meme_count,
            active_scene_count=cutoff,
            tiktok_safe=req.tiktok_safe,
        )

        all_ui_scenes: list[dict[str, Any]] = []
        for idx, sc in enumerate(script_data["scenes"]):
            fname = Path(sc["image_to_show"]).name
            raw_orig = scraped_items[idx]["text"] if idx < len(scraped_items) else ""
            item_type = scraped_items[idx]["type"] if idx < len(scraped_items) else "comment"
            all_ui_scenes.append(
                {
                    **sc,
                    "scene_type": item_type,
                    "raw_original_text": raw_orig,
                    "meme_delay_ms": 0,
                    "crop_top_px": 0,
                    "crop_bottom_px": 0,
                    "scene_scale": 1.0,
                    "scene_y_offset": 0,
                    "preview_img_url": f"/media/session/{session_id}/{fname}?t={int(time.time())}",
                }
            )

        active_scenes = all_ui_scenes[:cutoff]
        reserve_scenes = all_ui_scenes[cutoff:]

        if req.auto_outro_cta:
            outro_sc = await _create_auto_outro_scene_dict(
                target_dir=session_dir,
                watermark_text=req.watermark_text,
                session_id=session_id,
            )
            if active_scenes and active_scenes[-1].get("transition_sfx") in (None, "", "none"):
                active_scenes[-1]["transition_sfx"] = "trans-pop-bubble.wav"
            active_scenes.append(outro_sc)

        return {
            "session_id": session_id,
            "scenes": active_scenes,
            "reserve_scenes": reserve_scenes,
            "tiktok_caption": script_data["tiktok_caption"],
            "caption_variants": script_data.get("caption_variants", [script_data["tiktok_caption"]]),
        }
    except Exception as exc:
        logger.exception("Lỗi khi cào preview:")
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/render")
async def start_render_job(req: RenderRequest) -> dict[str, str]:
    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = {
        "job_id": job_id,
        "status": "running",
        "progress_pct": 5,
        "step_label": "Khởi tạo tiến trình Studio V8 Multi-Cast...",
        "logs": ["Bắt đầu tiến trình tạo video Brainrot Studio V8 Multi-Cast..."],
        "video_url": None,
        "output_path": None,
        "project_filename": None,
        "storyboard_url": "",
        "used_bgm": "",
        "duration_sec": 0.0,
        "diagnostics": [],
        "suggested_calibration": {},
        "scenes_metrics": [],
        "caption": "",
        "hashtags": "",
        "elapsed_sec": 0.0,
        "error": None,
    }
    asyncio.create_task(_execute_render_pipeline(job_id, req))
    return {"job_id": job_id}


@app.post("/api/batch")
async def start_batch_job(req: BatchRenderRequest) -> dict[str, str]:
    clean_urls = [u.strip() for u in req.urls if u.strip()]
    if not clean_urls:
        raise HTTPException(status_code=400, detail="Danh sách link Threads trống.")

    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = {
        "job_id": job_id,
        "status": "running",
        "progress_pct": 3,
        "step_label": f"Bắt đầu hàng đợi Batch ({len(clean_urls)} link)...",
        "logs": [f"Nhận hàng đợi xuất tự động gồm {len(clean_urls)} bài đăng Threads."],
        "video_url": None,
        "output_path": None,
        "project_filename": None,
        "storyboard_url": "",
        "used_bgm": "",
        "duration_sec": 0.0,
        "diagnostics": [],
        "suggested_calibration": {},
        "scenes_metrics": [],
        "caption": "",
        "hashtags": "",
        "elapsed_sec": 0.0,
        "error": None,
    }
    asyncio.create_task(_execute_batch_pipeline(job_id, clean_urls, req))
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
async def get_job_status(job_id: str) -> dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy tiến trình này.")
    return job


async def _render_single_item(
    req: RenderRequest,
    job_temp_dir: Path,
    log_fn: Any,
) -> tuple[Path, str, dict[str, Any]]:
    if req.mode == "studio" and req.scenes:
        log_fn(f"Nhận kịch bản Studio ({len(req.scenes)} phân cảnh)...", 25)
        scenes_to_tts = [sc.model_dump() for sc in req.scenes]
        reserve_for_project = list(req.reserve_scenes)
        caption_full = req.tiktok_caption.strip() or "Drama Threads hôm nay 😭💀 #threads #brainrot #xuhuong"
    else:
        log_fn(f"[1/4] Đang cào sâu ({req.scrape_depth}) bài đăng & chấm điểm chọn Top bình luận đắt nhất...", 15)
        scraped_items = await asyncio.to_thread(
            _run_playwright_scrape_in_proactor_thread,
            req.url,
            job_temp_dir.relative_to(BASE_DIR),
            req.max_comments,
            req.mock,
            15,
            req.scrape_depth,
        )
        cutoff = 1 + req.max_comments
        log_fn(f"Đã tuyển chọn từ {len(scraped_items)} phần tử. [2/4] Đang đạo diễn kịch bản & chèn Hình Meme...", 35)
        director = LLMDirector(sfx_dir=SFX_DIR, memes_dir=MEMES_DIR)
        use_local = req.director_mode != "api" or req.mock
        script_data = await director.build_script(
            scraped_items,
            use_local_rules=use_local,
            read_ocr_aloud=req.read_ocr_aloud,
            auto_meme_count=req.auto_meme_count,
            active_scene_count=cutoff,
            tiktok_safe=req.tiktok_safe,
        )
        all_built: list[dict[str, Any]] = []
        for idx, sc in enumerate(script_data["scenes"]):
            raw_orig = scraped_items[idx]["text"] if idx < len(scraped_items) else ""
            item_type = scraped_items[idx]["type"] if idx < len(scraped_items) else "comment"
            all_built.append(
                {
                    **sc,
                    "scene_type": item_type,
                    "raw_original_text": raw_orig,
                    "meme_delay_ms": 0,
                    "crop_top_px": 0,
                    "crop_bottom_px": 0,
                    "scene_scale": 1.0,
                    "scene_y_offset": 0,
                }
            )
        scenes_to_tts = all_built[:cutoff]
        reserve_for_project = all_built[cutoff:]
        caption_full = script_data["tiktok_caption"]

        if req.auto_outro_cta:
            outro_sc = await _create_auto_outro_scene_dict(
                target_dir=job_temp_dir,
                watermark_text=req.watermark_text,
            )
            if scenes_to_tts and scenes_to_tts[-1].get("transition_sfx") in (None, "", "none"):
                scenes_to_tts[-1]["transition_sfx"] = "trans-pop-bubble.wav"
            scenes_to_tts.append(outro_sc)

    log_fn(
        f"[3/4] Đang tạo giọng đọc TTS ({req.tts_provider}, tốc độ {req.gtts_tempo:.2f}x) & đối chiếu Cache đĩa...",
        55,
    )
    tts = TTSGenerator(
        temp_dir=job_temp_dir,
        provider=req.tts_provider,
        cache_dir=TTS_PREVIEW_DIR,
    )
    tts.gtts_tempo = req.gtts_tempo
    enriched_scenes = await tts.generate_all(scenes=scenes_to_tts, force_mock=req.mock)

    log_fn(f"[4/4] Đang trộn Nhạc nền ({req.bgm_choice}), Hình Meme Phản Ứng & xuất MP4 1080x1920...", 78)
    mixer = VideoMixer(
        bg_video_path=BG_VIDEO_PATH,
        sfx_dir=SFX_DIR,
        bgm_dir=BGM_DIR,
        memes_dir=MEMES_DIR,
        temp_dir=job_temp_dir,
        enable_motion_fx=req.enable_motion_fx,
        enable_subtitles=req.enable_subtitles,
        subtitle_style=req.subtitle_style,
        watermark_text=req.watermark_text,
        bg_choice=req.bg_choice,
        bgm_choice=req.bgm_choice,
        bgm_volume=req.bgm_volume,
        card_scale=req.card_scale,
        card_y_offset=req.card_y_offset,
        sub_y_offset=req.sub_y_offset,
        sub_font_size=req.sub_font_size,
        meme_gain_db=req.meme_gain_db,
    )
    mixer.BG_VOLUME = req.bg_volume

    ts_name = f"brainrot_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}.mp4"
    out_mp4 = OUTPUTS_DIR / ts_name

    await mixer.mix_and_export(
        scenes=enriched_scenes,
        output_path=out_mp4,
        allow_mock_assets=req.mock,
        progress_cb=lambda step_msg: log_fn(step_msg, 88),
    )

    proj_sess_id = f"_proj_{out_mp4.stem}"
    proj_dir = PREVIEW_CACHE_DIR / proj_sess_id
    proj_dir.mkdir(parents=True, exist_ok=True)

    persisted_scenes = [
        _persist_project_scene_dict(sc, proj_dir, proj_sess_id, f"sc{idx}")
        for idx, sc in enumerate(scenes_to_tts)
    ]
    persisted_reserves = [
        _persist_project_scene_dict(sc, proj_dir, proj_sess_id, f"res{idx}")
        for idx, sc in enumerate(reserve_for_project)
    ]
    _prune_orphan_project_dirs(keep_max=30)

    report = mixer.last_render_report or {}
    sb_file = OUTPUTS_DIR / f"{out_mp4.stem}_storyboard.jpg"
    storyboard_url = f"/media/storyboard/{sb_file.name}?t={int(time.time())}" if sb_file.exists() else ""

    project_meta: dict[str, Any] = {
        "filename": out_mp4.name,
        "video_url": f"/media/video/{out_mp4.name}",
        "storyboard_url": storyboard_url,
        "caption": caption_full,
        "source_url": req.url,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "session_id": proj_sess_id,
        "duration_sec": report.get("duration_sec", 0.0),
        "used_bg_video": report.get("used_bg_video", ""),
        "used_bgm": report.get("used_bgm", req.bgm_choice),
        "diagnostics": report.get("diagnostics", []),
        "suggested_calibration": report.get("suggested_calibration", {}),
        "scenes_metrics": report.get("scenes_metrics", []),
        "settings": {
            "tts_provider": req.tts_provider,
            "gtts_tempo": req.gtts_tempo,
            "scrape_depth": req.scrape_depth,
            "auto_meme_count": req.auto_meme_count,
            "bg_choice": req.bg_choice,
            "bg_volume": req.bg_volume,
            "bgm_choice": req.bgm_choice,
            "bgm_volume": req.bgm_volume,
            "enable_motion_fx": req.enable_motion_fx,
            "enable_subtitles": req.enable_subtitles,
            "subtitle_style": req.subtitle_style,
            "watermark_text": req.watermark_text,
            "read_ocr_aloud": req.read_ocr_aloud,
            "tiktok_safe": req.tiktok_safe,
            "auto_outro_cta": req.auto_outro_cta,
            "card_scale": req.card_scale,
            "card_y_offset": req.card_y_offset,
            "sub_y_offset": req.sub_y_offset,
            "sub_font_size": req.sub_font_size,
            "meme_gain_db": req.meme_gain_db,
        },
        "scenes": persisted_scenes,
        "reserve_scenes": persisted_reserves,
    }

    meta_json = out_mp4.with_suffix(".json")
    meta_json.write_text(
        json.dumps(project_meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    try:
        shutil.copy2(out_mp4, BASE_DIR / "final_output.mp4")
    except OSError:
        pass

    return out_mp4, caption_full, project_meta


async def _execute_render_pipeline(job_id: str, req: RenderRequest) -> None:
    job = JOBS[job_id]
    start_t = time.perf_counter()
    job_temp_dir = TEMP_DIR / f"job_{job_id}"
    job_temp_dir.mkdir(parents=True, exist_ok=True)

    def _log(msg: str, pct: int | None = None) -> None:
        stamp = time.strftime("%H:%M:%S")
        job["logs"].append(f"[{stamp}] {msg}")
        job["step_label"] = msg
        if pct is not None:
            job["progress_pct"] = pct

    try:
        out_mp4, caption_full, proj_meta = await _render_single_item(req, job_temp_dir, _log)
        hashtags = " ".join(re.findall(r"#[\wÀ-ỹ]+", caption_full))
        elapsed = round(time.perf_counter() - start_t, 1)
        _log(f"Hoàn tất xuất video & Storyboard QA trong {elapsed}s!", 100)

        job["status"] = "completed"
        job["video_url"] = f"/media/video/{out_mp4.name}?t={int(time.time())}"
        job["output_path"] = str(out_mp4.resolve())
        job["project_filename"] = out_mp4.name
        job["storyboard_url"] = proj_meta.get("storyboard_url", "")
        job["used_bgm"] = proj_meta.get("used_bgm", "")
        job["duration_sec"] = proj_meta.get("duration_sec", 0.0)
        job["diagnostics"] = proj_meta.get("diagnostics", [])
        job["suggested_calibration"] = proj_meta.get("suggested_calibration", {})
        job["scenes_metrics"] = proj_meta.get("scenes_metrics", [])
        job["caption"] = caption_full
        job["hashtags"] = hashtags or "#threads #brainrot #xuhuong #CapCut"
        job["elapsed_sec"] = elapsed
    except Exception as exc:
        logger.exception("Render job %s thất bại:", job_id)
        job["status"] = "error"
        job["error"] = str(exc)
        _log(f"LỖI: {exc}", 100)
    finally:
        shutil.rmtree(job_temp_dir, ignore_errors=True)


async def _execute_batch_pipeline(
    job_id: str,
    urls: list[str],
    batch_req: BatchRenderRequest,
) -> None:
    job = JOBS[job_id]
    start_t = time.perf_counter()
    total = len(urls)
    last_mp4: Path | None = None
    last_caption = ""
    last_meta: dict[str, Any] = {}
    success_count = 0

    for idx, url in enumerate(urls, start=1):
        sub_temp = TEMP_DIR / f"batch_{job_id}_{idx}"
        sub_temp.mkdir(parents=True, exist_ok=True)

        def _sub_log(msg: str, sub_pct: int | None = None) -> None:
            stamp = time.strftime("%H:%M:%S")
            prefix = f"[Video {idx}/{total}] {msg}"
            job["logs"].append(f"[{stamp}] {prefix}")
            job["step_label"] = prefix
            if sub_pct is not None:
                overall = int(((idx - 1) + (sub_pct / 100.0)) / total * 100)
                job["progress_pct"] = min(99, max(3, overall))

        try:
            single_req = RenderRequest(
                mode="one_click",
                url=url,
                max_comments=batch_req.max_comments,
                scrape_depth=batch_req.scrape_depth,
                auto_meme_count=batch_req.auto_meme_count,
                director_mode=batch_req.director_mode,
                read_ocr_aloud=batch_req.read_ocr_aloud,
                tiktok_safe=batch_req.tiktok_safe,
                auto_outro_cta=batch_req.auto_outro_cta,
                tts_provider=batch_req.tts_provider,
                gtts_tempo=batch_req.gtts_tempo,
                bg_volume=batch_req.bg_volume,
                bg_choice=batch_req.bg_choice,
                bgm_choice=batch_req.bgm_choice,
                bgm_volume=batch_req.bgm_volume,
                enable_motion_fx=batch_req.enable_motion_fx,
                enable_subtitles=batch_req.enable_subtitles,
                subtitle_style=batch_req.subtitle_style,
                watermark_text=batch_req.watermark_text,
                card_scale=batch_req.card_scale,
                card_y_offset=batch_req.card_y_offset,
                sub_y_offset=batch_req.sub_y_offset,
                sub_font_size=batch_req.sub_font_size,
                meme_gain_db=batch_req.meme_gain_db,
            )
            out_mp4, cap, p_meta = await _render_single_item(single_req, sub_temp, _sub_log)
            last_mp4 = out_mp4
            last_caption = cap
            last_meta = p_meta
            success_count += 1
        except Exception as exc:
            stamp = time.strftime("%H:%M:%S")
            job["logs"].append(f"[{stamp}] [Video {idx}/{total}] BỎ QUA DO LỖI: {exc}")
        finally:
            shutil.rmtree(sub_temp, ignore_errors=True)

    elapsed = round(time.perf_counter() - start_t, 1)
    if success_count == 0 or last_mp4 is None:
        job["status"] = "error"
        job["error"] = "Không xuất thành công video nào trong danh sách Batch."
        job["progress_pct"] = 100
        return

    job["status"] = "completed"
    job["progress_pct"] = 100
    job["step_label"] = f"✅ Hoàn tất Batch {success_count}/{total} video trong {elapsed}s!"
    job["video_url"] = f"/media/video/{last_mp4.name}?t={int(time.time())}"
    job["output_path"] = str(last_mp4.resolve())
    job["project_filename"] = last_mp4.name
    job["storyboard_url"] = last_meta.get("storyboard_url", "")
    job["used_bgm"] = last_meta.get("used_bgm", "")
    job["duration_sec"] = last_meta.get("duration_sec", 0.0)
    job["diagnostics"] = last_meta.get("diagnostics", [])
    job["suggested_calibration"] = last_meta.get("suggested_calibration", {})
    job["scenes_metrics"] = last_meta.get("scenes_metrics", [])
    job["caption"] = last_caption
    job["elapsed_sec"] = elapsed


def _detect_tailscale_ip() -> str | None:
    tailscale_bins = [
        shutil.which("tailscale"),
        r"C:\Program Files\Tailscale\tailscale.exe",
        r"C:\Program Files (x86)\Tailscale\tailscale.exe",
    ]
    for bin_path in tailscale_bins:
        if not bin_path or not Path(bin_path).exists():
            continue
        try:
            res = subprocess.run(
                [bin_path, "ip", "-4"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    ip_str = line.strip()
                    if ip_str:
                        ip_obj = ipaddress.IPv4Address(ip_str)
                        if ip_obj in ipaddress.IPv4Network("100.64.0.0/10"):
                            return ip_str
        except Exception:
            pass

    cgnat = ipaddress.IPv4Network("100.64.0.0/10")
    try:
        import psutil

        for iface_name, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == socket.AF_INET:
                    try:
                        ip_obj = ipaddress.IPv4Address(addr.address)
                        if ip_obj in cgnat:
                            if "tailscale" in iface_name.lower():
                                return addr.address
                    except ValueError:
                        continue
        for _, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == socket.AF_INET:
                    try:
                        if ipaddress.IPv4Address(addr.address) in cgnat:
                            return addr.address
                    except ValueError:
                        continue
    except ImportError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip_str = info[4][0]
            if ipaddress.IPv4Address(ip_str) in cgnat:
                return ip_str
    except Exception:
        pass
    return None


def _detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip_str = s.getsockname()[0]
            if ip_str and not ip_str.startswith("127."):
                return ip_str
    except Exception:
        pass
    return None


def _ensure_port_available(port: int) -> None:
    if sys.platform != "win32":
        return
    my_pid = os.getpid()
    try:
        res = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        killed = False
        for line in res.stdout.splitlines():
            if f":{port} " in line and "LISTENING" in line.upper():
                parts = line.split()
                if parts:
                    try:
                        pid = int(parts[-1])
                        if pid > 0 and pid != my_pid:
                            logger.info("Đang đóng tiến trình Server cũ trên cổng %d (PID=%d)...", port, pid)
                            subprocess.run(
                                ["taskkill", "/F", "/PID", str(pid)],
                                capture_output=True,
                                timeout=3.0,
                                check=False,
                            )
                            killed = True
                    except ValueError:
                        pass
        if killed:
            time.sleep(0.8)
    except Exception:
        pass


if __name__ == "__main__":
    import uvicorn

    HOST = os.getenv("GUI_HOST", "0.0.0.0")
    PORT = int(os.getenv("GUI_PORT", "8000"))

    _ensure_port_available(PORT)
    tailscale_ip = _detect_tailscale_ip()
    lan_ip = _detect_lan_ip()

    logger.info("========================================================================")
    logger.info(" Khởi động Brainrot Studio V8 Multi-Cast (Host=%s, Port=%d)", HOST, PORT)
    logger.info("   • Truy cập cục bộ (Chrome): http://127.0.0.1:%d", PORT)
    if tailscale_ip:
        logger.info("   • Truy cập qua Tailscale  : http://%s:%d", tailscale_ip, PORT)
    else:
        logger.info("   • Tailscale IP            : Chưa phát hiện (Tailscale chưa bật/chưa đăng nhập)")
    if lan_ip:
        logger.info("   • Truy cập mạng LAN       : http://%s:%d", lan_ip, PORT)
    logger.info("========================================================================")

    uvicorn.run(app, host=HOST, port=PORT, log_level="info")

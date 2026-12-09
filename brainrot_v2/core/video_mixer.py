"""Studio V5 Video/Audio Mixer: BGM Replacement Engine + Calibration + Muse AI Storyboard QA."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pydub import AudioSegment, effects
from pydub.silence import detect_leading_silence

from core.bgm_generator import BGM_PACK_FILES, ensure_default_bgm_pack, pick_mood_bgm
from core.sfx_generator import ensure_transition_sfx_pack
from core.tts_generator import _configure_ffmpeg_for_pydub

try:
    from moviepy import (
        AudioFileClip,
        CompositeAudioClip,
        CompositeVideoClip,
        ImageClip,
        VideoFileClip,
        afx,
        concatenate_videoclips,
    )

    MOVIEPY_V2 = True
except ImportError:
    from moviepy.editor import (  # type: ignore[no-redef]
        AudioFileClip,
        CompositeAudioClip,
        CompositeVideoClip,
        ImageClip,
        VideoFileClip,
        concatenate_videoclips,
    )
    import moviepy.audio.fx.all as afx  # type: ignore[no-redef]

    MOVIEPY_V2 = False

from .post_video import probe_attachment
from .card_layout import card_font, wrap_card_text

logger = logging.getLogger(__name__)


class VideoMixerError(RuntimeError):
    """Raised when timeline assembly or MP4 rendering fails."""


@dataclass
class SceneTimelineNode:
    """Millisecond-accurate timing & layout record shared between Audio bus, Video & Muse AI QA."""

    index: int
    spoken_text: str
    image_path: Path
    tts_path: Path
    meme_name: str
    trans_name: str
    reading_hold_ms: int
    post_video: Path | None = None
    post_duration_ms: int = 0
    meme_delay_ms: int = 0
    crop_top_px: int = 0
    crop_bottom_px: int = 0
    scene_scale: float = 1.0
    scene_y_offset: int = 0

    voice_start_ms: int = 0
    voice_end_ms: int = 0
    hold_end_ms: int = 0

    meme_start_ms: int = 0
    meme_end_ms: int = 0

    trans_start_ms: int = 0
    trans_end_ms: int = 0

    image_start_sec: float = 0.0
    image_duration_sec: float = 0.0

    # Geometry metrics recorded during render for Muse AI layout QA
    rendered_card_w: int = 0
    rendered_card_h: int = 0
    card_top_y: int = 0
    card_bottom_y: int = 0
    subtitle_top_y: int = 0

    # Reaction Meme Image Cutaway (V6: 1-2 viral meme reaction cutaways per video)
    meme_image_name: str = "none"
    meme_image_path: Path | None = None
    meme_cutaway_start_sec: float = 0.0
    meme_cutaway_dur_sec: float = 0.0


class _MPYCompat:
    """Compatibility adapter bridging MoviePy 2.x and 1.x APIs."""

    @staticmethod
    def subclip(clip: Any, t_start: float, t_end: float) -> Any:
        if MOVIEPY_V2 and hasattr(clip, "subclipped"):
            return clip.subclipped(t_start, t_end)
        return clip.subclip(t_start, t_end)

    @staticmethod
    def with_start(clip: Any, t_start: float) -> Any:
        if MOVIEPY_V2 and hasattr(clip, "with_start"):
            return clip.with_start(t_start)
        return clip.set_start(t_start)

    @staticmethod
    def with_duration(clip: Any, duration: float) -> Any:
        if MOVIEPY_V2 and hasattr(clip, "with_duration"):
            return clip.with_duration(duration)
        return clip.set_duration(duration)

    @staticmethod
    def with_position(clip: Any, pos: Any) -> Any:
        if MOVIEPY_V2 and hasattr(clip, "with_position"):
            return clip.with_position(pos)
        return clip.set_position(pos)

    @staticmethod
    def with_audio(video_clip: Any, audio_clip: Any) -> Any:
        if MOVIEPY_V2 and hasattr(video_clip, "with_audio"):
            return video_clip.with_audio(audio_clip)
        return video_clip.set_audio(audio_clip)

    @staticmethod
    def scale_volume(audio_clip: Any, factor: float) -> Any:
        if MOVIEPY_V2 and hasattr(audio_clip, "with_volume_scaled"):
            return audio_clip.with_volume_scaled(factor)
        return audio_clip.volumex(factor)

    @staticmethod
    def audio_fadeout(audio_clip: Any, duration: float) -> Any:
        if duration <= 0:
            return audio_clip
        safe_fade = min(duration, max(0.01, audio_clip.duration * 0.45))
        if MOVIEPY_V2 and hasattr(audio_clip, "with_effects"):
            return audio_clip.with_effects([afx.AudioFadeOut(safe_fade)])
        return afx.audio_fadeout(audio_clip, safe_fade)

    @staticmethod
    def resize(clip: Any, new_size: tuple[int, int]) -> Any:
        if MOVIEPY_V2 and hasattr(clip, "resized"):
            return clip.resized(new_size)
        return clip.resize(new_size)

    @staticmethod
    def crop(clip: Any, x1: int, y1: int, x2: int, y2: int) -> Any:
        if MOVIEPY_V2 and hasattr(clip, "cropped"):
            return clip.cropped(x1=x1, y1=y1, x2=x2, y2=y2)
        return clip.crop(x1=x1, y1=y1, x2=x2, y2=y2)


def _load_vietnamese_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a crisp Vietnamese-compatible bold font using direct Windows paths."""
    candidates = (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/tahomabd.ttf",
        "C:/Windows/Fonts/calibrib.ttf",
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


class VideoMixer:
    """Composes 9:16 BG, Custom BGM Replacement, Calibrated Cards/Subs & Muse AI QA Storyboard."""

    TARGET_WIDTH: int = 1080
    TARGET_HEIGHT: int = 1920
    CARD_TARGET_WIDTH: int = 900
    BG_RANDOM_SLICE_SEC: float = 60.0
    BG_VOLUME: float = 0.18
    SAMPLE_RATE: int = 44_100

    INTRO_LEAD_MS: int = 140
    MEME_SOLO_WINDOW_MS: int = 680
    CLEAN_PAUSE_NO_MEME_MS: int = 220
    MAX_MEME_MID_SCENE_MS: int = 1900
    MAX_MEME_FINAL_MS: int = 2600
    OUTRO_TAIL_MS: int = 1000

    SHAKE_MEME_KEYWORDS: tuple[str, ...] = (
        "boom",
        "get-out",
        "pipe",
        "thud",
        "bruh",
        "fahh",
        "emotional",
        "what-da-hell",
        "bong",
        "undertaker",
    )

    SUPPORTED_AUDIO_EXTS: tuple[str, ...] = (".mp3", ".wav", ".ogg", ".m4a")
    SUPPORTED_IMAGE_EXTS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".webp")

    def __init__(
        self,
        bg_video_path: str | Path = "assets/bg/minecraft_bg.mp4",
        sfx_dir: str | Path = "assets/sfx",
        bgm_dir: str | Path = "assets/bgm",
        memes_dir: str | Path = "assets/memes",
        temp_dir: str | Path = "temp",
        fps: int = 30,
        enable_motion_fx: bool = True,
        enable_subtitles: bool = True,
        subtitle_style: str = "capcut_yellow",
        watermark_text: str = "",
        bg_choice: str = "auto",
        bgm_choice: str = "auto_bgm",
        bgm_volume: float = 0.16,
        card_scale: float = 1.0,
        card_y_offset: int = 0,
        sub_y_offset: int = 0,
        sub_font_size: int = 40,
        meme_gain_db: float = 0.0,
    ) -> None:
        _configure_ffmpeg_for_pydub()
        self.bg_video_path = Path(bg_video_path)
        self.sfx_dir = Path(sfx_dir)
        self.bgm_dir = Path(bgm_dir)
        self.memes_dir = Path(memes_dir)
        self.temp_dir = Path(temp_dir)
        self.fps = fps
        self.enable_motion_fx = enable_motion_fx
        self.enable_subtitles = enable_subtitles and (subtitle_style != "off")
        self.subtitle_style = subtitle_style
        self.watermark_text = watermark_text.strip()
        self.bg_choice = bg_choice.strip()

        # Cấu hình Nhạc nền BGM thay thế âm thanh Video Background
        self.bgm_choice = (bgm_choice or "auto_bgm").strip()
        self.bgm_volume = max(0.0, min(0.8, float(bgm_volume)))

        # Thông số căn chỉnh bố cục & âm lượng cho Muse AI tinh chỉnh (Calibration)
        self.card_scale = max(0.60, min(1.20, float(card_scale)))
        self.card_y_offset = max(-380, min(380, int(card_y_offset)))
        self.sub_y_offset = max(-350, min(220, int(sub_y_offset)))
        self.sub_font_size = max(26, min(62, int(sub_font_size)))
        self.meme_gain_db = max(-15.0, min(8.0, float(meme_gain_db)))

        self._sfx_cache: dict[str, AudioSegment] = {}
        self.last_render_report: dict[str, Any] = {}

        try:
            ensure_transition_sfx_pack(self.sfx_dir, overwrite=False)
            ensure_default_bgm_pack(self.bgm_dir, overwrite=False)
        except Exception:
            pass

    def discover_bgm_files(self) -> list[str]:
        if not self.bgm_dir.exists():
            return []
        return sorted(
            (
                f.name
                for f in self.bgm_dir.iterdir()
                if f.is_file() and f.suffix.lower() in self.SUPPORTED_AUDIO_EXTS
            ),
            key=lambda name: (1 if name in BGM_PACK_FILES else 0, name.lower()),
        )

    @staticmethod
    def create_custom_outro_card(
        text: str,
        handle: str,
        output_png: Path,
    ) -> Path:
        """Render a sleek Threads-style dark card PNG for custom CTA / Outro scenes."""
        font_handle = _load_vietnamese_bold_font(30)
        font_body = card_font(48)
        lines = wrap_card_text(text, font_body, 814)
        card_h = max(230, 144 + len(lines) * 65)
        img = Image.new("RGB", (980, card_h), color=(20, 20, 24))
        draw = ImageDraw.Draw(img)

        draw.ellipse((38, 38, 102, 102), fill=(139, 92, 246))
        draw.text((60, 52), "★", fill=(255, 255, 255), font=font_handle)
        draw.text((124, 46), handle or "@threads.brainrot", fill=(244, 244, 245), font=font_handle)

        y = 104
        for ln in lines:
            draw.text((124, y), ln, fill=(250, 204, 21), font=font_body)
            y += 65

        output_png.parent.mkdir(parents=True, exist_ok=True)
        img.save(output_png, format="PNG")
        return output_png

    async def mix_and_export(
        self,
        scenes: list[dict[str, Any]],
        output_path: str | Path = "final_output.mp4",
        allow_mock_assets: bool = False,
        progress_cb: Callable[[str], None] | None = None,
    ) -> Path:
        """Asynchronously execute audio bus mixing & MoviePy video rendering in a worker thread."""
        return await asyncio.to_thread(
            self._mix_and_export_sync,
            scenes,
            Path(output_path),
            allow_mock_assets,
            progress_cb,
        )

    def _mix_and_export_sync(
        self,
        scenes: list[dict[str, Any]],
        output_path: Path,
        allow_mock_assets: bool,
        progress_cb: Callable[[str], None] | None = None,
    ) -> Path:
        if not scenes:
            raise VideoMixerError("Không có scene nào để dựng video.")

        self.temp_dir.mkdir(parents=True, exist_ok=True)
        opened_clips: list[Any] = []

        try:
            if progress_cb:
                progress_cb("Đang trộn Master Audio Bus (Giọng đọc + Meme + Nhạc nền BGM)...")

            bg_source_path = self._resolve_background_video(
                allow_mock_assets=allow_mock_assets,
                scenes=scenes,
            )

            # ------------------------------------------------------------------
            # BƯỚC 1: Trộn Master Audio Bus 44.1kHz PCM (bao gồm cả Nhạc nền BGM nếu chọn!)
            # ------------------------------------------------------------------
            master_wav_path = self.temp_dir / "_master_foreground_bus.wav"
            nodes, final_duration_sec, used_bgm_label = self._build_pcm_master_audio_and_nodes(
                scenes=scenes,
                master_wav_out=master_wav_path,
            )

            logger.info(
                "Tổng thời lượng video: %.3fs | Chế độ nhạc nền: %s",
                final_duration_sec,
                used_bgm_label,
            )
            self._log_timeline_table(nodes, final_duration_sec)

            # ------------------------------------------------------------------
            # BƯỚC 2: Xử lý Video nền 9:16 & Quyết định giữ/tắt tiếng gốc của Video nền
            # ------------------------------------------------------------------
            if progress_cb:
                progress_cb(f"Đang cắt ngẫu nhiên đoạn 60s từ '{bg_source_path.name}' & căn khung 9:16...")

            bg_clip = self._prepare_background_clip(
                bg_path=bg_source_path,
                required_duration=final_duration_sec,
                opened_clips=opened_clips,
            )

            fg_audio_clip = AudioFileClip(str(master_wav_path))
            opened_clips.append(fg_audio_clip)
            fg_audio_clip = _MPYCompat.subclip(
                fg_audio_clip, 0.0, min(float(fg_audio_clip.duration), final_duration_sec)
            )
            fg_audio_clip = _MPYCompat.with_start(fg_audio_clip, 0.0)

            audio_tracks: list[Any] = [fg_audio_clip]
            # Chỉ lấy âm thanh gốc của video nền nếu chọn "video_original" hoặc "mix_both"
            use_video_native_audio = self.bgm_choice in ("video_original", "mix_both")
            if use_video_native_audio and bg_clip.audio is not None and self.BG_VOLUME > 0.005:
                vid_vol = self.BG_VOLUME * (0.45 if self.bgm_choice == "mix_both" else 1.0)
                bg_audio = _MPYCompat.subclip(bg_clip.audio, 0.0, final_duration_sec)
                bg_audio = _MPYCompat.scale_volume(bg_audio, vid_vol)
                bg_audio = _MPYCompat.audio_fadeout(bg_audio, 0.55)
                bg_audio = _MPYCompat.with_start(bg_audio, 0.0)
                audio_tracks.insert(0, bg_audio)

            combined_audio = CompositeAudioClip(audio_tracks)
            combined_audio = _MPYCompat.with_duration(combined_audio, final_duration_sec)
            opened_clips.append(combined_audio)

            # ------------------------------------------------------------------
            # BƯỚC 3: Tạo lớp Vignette + Watermark + Cards (Calibrated) + Subtitles
            # ------------------------------------------------------------------
            if progress_cb:
                progress_cb("Đang căn chỉnh bố cục thẻ bài đăng, Pop-in Shake & Phụ đề CapCut...")

            video_layers: list[Any] = [bg_clip]

            vignette_png = self._render_vignette_and_watermark()
            vig_clip = ImageClip(str(vignette_png))
            vig_clip = _MPYCompat.with_start(vig_clip, 0.0)
            vig_clip = _MPYCompat.with_duration(vig_clip, final_duration_sec)
            vig_clip = _MPYCompat.with_position(vig_clip, (0, 0))
            opened_clips.append(vig_clip)
            video_layers.append(vig_clip)

            total_nodes = len(nodes)
            for node in nodes:
                styled_png, card_w, card_h = self._stylize_card_with_pillow(
                    src_img_path=node.image_path,
                    scene_index=node.index,
                    total_scenes=total_nodes,
                    crop_top_px=node.crop_top_px,
                    crop_bottom_px=node.crop_bottom_px,
                    scene_scale=node.scene_scale,
                )

                total_y_offset = self.card_y_offset + node.scene_y_offset
                base_x = (self.TARGET_WIDTH - card_w) // 2
                base_y = max(50, min(self.TARGET_HEIGHT - card_h - 40, (self.TARGET_HEIGHT - card_h) // 2 + total_y_offset))

                node.rendered_card_w = card_w
                node.rendered_card_h = card_h
                node.card_top_y = base_y
                node.card_bottom_y = base_y + card_h

                img_clip = ImageClip(str(styled_png))
                img_clip = _MPYCompat.with_start(img_clip, node.image_start_sec)
                img_clip = _MPYCompat.with_duration(img_clip, node.image_duration_sec)

                if self.enable_motion_fx:
                    pos_fn = self._make_card_motion_fn(
                        node=node,
                        base_x=base_x,
                        base_y=base_y,
                    )
                    img_clip = _MPYCompat.with_position(img_clip, pos_fn)
                else:
                    img_clip = _MPYCompat.with_position(img_clip, (base_x, base_y))

                opened_clips.append(img_clip)
                video_layers.append(img_clip)

                # Lớp Hình Meme Phản Ứng (Cutaway giống hệt video mẫu: bật ra giữa khung 9:16 đúng nhịp nổ Meme SFX!)
                if node.meme_image_path is not None and node.meme_cutaway_dur_sec > 0.15:
                    meme_png, mw, mh = self._stylize_meme_reaction_png(
                        src_img_path=node.meme_image_path,
                        scene_index=node.index,
                    )
                    mx = (self.TARGET_WIDTH - mw) // 2
                    my = max(120, min(self.TARGET_HEIGHT - mh - 120, (self.TARGET_HEIGHT - mh) // 2 + self.card_y_offset))
                    m_clip = ImageClip(str(meme_png))
                    m_clip = _MPYCompat.with_start(m_clip, node.meme_cutaway_start_sec)
                    m_clip = _MPYCompat.with_duration(m_clip, node.meme_cutaway_dur_sec)
                    if self.enable_motion_fx:
                        m_clip = _MPYCompat.with_position(m_clip, self._make_meme_cutaway_motion_fn(mx, my))
                    else:
                        m_clip = _MPYCompat.with_position(m_clip, (mx, my))
                    opened_clips.append(m_clip)
                    video_layers.append(m_clip)

                if node.post_video:
                    source = VideoFileClip(str(node.post_video), audio=False)
                    opened_clips.append(source)
                    scale = min(self.TARGET_WIDTH / source.w, self.TARGET_HEIGHT / source.h)
                    size = (max(1, round(source.w * scale)), max(1, round(source.h * scale)))
                    layer = _MPYCompat.resize(source, size)
                    layer = _MPYCompat.with_duration(layer, node.post_duration_ms / 1000)
                    layer = _MPYCompat.with_start(layer, node.voice_end_ms / 1000)
                    video_layers.append(_MPYCompat.with_position(layer, ("center", "center")))

                if self.enable_subtitles and node.spoken_text:
                    sub_clips = self._build_karaoke_subtitle_clips(
                        node=node,
                        card_bottom_y=node.card_bottom_y,
                        opened_clips=opened_clips,
                    )
                    video_layers.extend(sub_clips)

            # ------------------------------------------------------------------
            # BƯỚC 4: Render MP4 H.264 / AAC + Xuất Storyboard & Diagnostics cho Muse AI
            # ------------------------------------------------------------------
            final_video = CompositeVideoClip(
                video_layers,
                size=(self.TARGET_WIDTH, self.TARGET_HEIGHT),
            )
            final_video = _MPYCompat.with_duration(final_video, final_duration_sec)
            final_video = _MPYCompat.with_audio(final_video, combined_audio)
            opened_clips.append(final_video)

            output_path.parent.mkdir(parents=True, exist_ok=True)

            # Trích xuất ảnh Storyboard tổng quan các cảnh trước khi ghi file để Muse AI nhìn kiểm tra ngay!
            storyboard_path = output_path.with_name(f"{output_path.stem}_storyboard.jpg")
            diagnostics, suggested_calib = self._generate_storyboard_and_qa(
                comp_video=final_video,
                nodes=nodes,
                final_duration_sec=final_duration_sec,
                storyboard_out=storyboard_path,
            )

            if progress_cb:
                progress_cb(f"Đang xuất file MP4 1080x1920 ({final_duration_sec:.1f}s)...")

            temp_audiofile = self.temp_dir / "_temp_master_aac.m4a"
            logger.info("Đang xuất video MP4 -> %s (1080x1920 @ %dfps)...", output_path, self.fps)
            write_kwargs: dict[str, Any] = {
                "fps": self.fps,
                "codec": "libx264",
                "audio_codec": "aac",
                "audio_bitrate": "192k",
                "preset": "veryfast",
                "threads": max(2, (os.cpu_count() or 4)),
                "temp_audiofile": str(temp_audiofile),
                "remove_temp": True,
                "ffmpeg_params": ["-crf", "21", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
                "logger": "bar" if (progress_cb is None and hasattr(sys.stderr, "isatty") and sys.stderr.isatty()) else None,
            }
            if not MOVIEPY_V2:
                write_kwargs["verbose"] = False

            final_video.write_videofile(str(output_path), **write_kwargs)

            self.last_render_report = {
                "duration_sec": final_duration_sec,
                "used_bg_video": bg_source_path.name,
                "used_bgm": used_bgm_label,
                "storyboard_path": str(storyboard_path) if storyboard_path.exists() else "",
                "diagnostics": diagnostics,
                "suggested_calibration": suggested_calib,
                "scenes_metrics": [
                    {
                        "scene": n.index,
                        "voice_sec": [round(n.voice_start_ms / 1000.0, 2), round(n.voice_end_ms / 1000.0, 2)],
                        "image_sec": [round(n.image_start_sec, 2), round(n.image_start_sec + n.image_duration_sec, 2)],
                        "card_size": [n.rendered_card_w, n.rendered_card_h],
                        "card_y": [n.card_top_y, n.card_bottom_y],
                        "subtitle_top_y": n.subtitle_top_y,
                        "meme_sfx": n.meme_name,
                        "meme_image": n.meme_image_name,
                    }
                    for n in nodes
                ],
            }

            logger.info("Xuất video thành công: %s", output_path.resolve())
            return output_path

        except Exception as exc:
            if isinstance(exc, VideoMixerError):
                raise
            logger.exception("Lỗi nghiêm trọng trong VideoMixer:")
            raise VideoMixerError(f"Dựng và xuất video thất bại: {exc}") from exc
        finally:
            for clip in reversed(opened_clips):
                try:
                    clip.close()
                except Exception:
                    pass

    def _generate_storyboard_and_qa(
        self,
        comp_video: Any,
        nodes: list[SceneTimelineNode],
        final_duration_sec: float,
        storyboard_out: Path,
    ) -> tuple[list[str], dict[str, Any]]:
        """Render a horizontal QA Storyboard JPG + compute smart layout/pacing diagnostics for Muse AI."""
        diagnostics: list[str] = []
        suggested_calib: dict[str, Any] = {
            "card_scale": self.card_scale,
            "card_y_offset": self.card_y_offset,
            "sub_y_offset": self.sub_y_offset,
            "sub_font_size": self.sub_font_size,
        }

        if final_duration_sec < 9.0:
            diagnostics.append(
                f"⏱️ Video hơi ngắn ({final_duration_sec:.1f}s < 9s). Gợi ý: bấm '📥 Thêm Cmt Dự Phòng' hoặc '➕ Thêm Cảnh Kết CTA' để tối ưu đề xuất TikTok."
            )
        elif final_duration_sec > 58.0:
            diagnostics.append(
                f"⏱️ Video khá dài ({final_duration_sec:.1f}s). Có thể tăng tốc độ đọc lên 1.25x hoặc lược bớt 1 bình luận dài."
            )
        else:
            diagnostics.append(
                f"✅ Thời lượng {final_duration_sec:.1f}s nằm đúng khung vàng giữ chân người xem TikTok (10s – 45s)."
            )

        overlap_scenes: list[int] = []
        for n in nodes:
            if self.enable_subtitles and n.subtitle_top_y > 0:
                gap = n.subtitle_top_y - n.card_bottom_y
                if gap < -10:
                    overlap_scenes.append(n.index)
                    diagnostics.append(
                        f"⚠️ Cảnh #{n.index}: Thẻ ảnh cao ({n.rendered_card_h}px, đáy y={n.card_bottom_y}) đang chạm vùng phụ đề (y={n.subtitle_top_y}). "
                        "Gợi ý: đẩy Thẻ lên (card_y_offset = -65) hoặc thu nhỏ Tỷ lệ thẻ (card_scale = 0.88)."
                    )

        if overlap_scenes:
            suggested_calib["card_y_offset"] = max(-220, self.card_y_offset - 65)
            suggested_calib["card_scale"] = round(max(0.78, self.card_scale * 0.90), 2)
            suggested_calib["sub_y_offset"] = min(140, self.sub_y_offset + 35)
        else:
            diagnostics.append("✅ Bố cục Khung hình & Phụ đề CapCut thông thoáng, không bị chồng lấn.")

        # Vẽ ảnh Storyboard ngang (mỗi scene 1 khung hình thực tế ở giữa câu nói)
        try:
            thumb_w, thumb_h = 270, 480
            header_h = 44
            pad = 12
            total_w = len(nodes) * (thumb_w + pad) + pad
            total_h = thumb_h + header_h + pad * 2

            sheet = Image.new("RGB", (total_w, total_h), color=(14, 14, 20))
            draw = ImageDraw.Draw(sheet)
            label_font = _load_vietnamese_bold_font(16)

            for i, n in enumerate(nodes):
                sample_t = min(
                    max(0.05, final_duration_sec - 0.15),
                    (n.voice_start_ms + max(180, (n.voice_end_ms - n.voice_start_ms) * 0.42)) / 1000.0,
                )
                frame_np = comp_video.get_frame(sample_t)
                frame_pil = Image.fromarray(frame_np.astype(np.uint8)).resize(
                    (thumb_w, thumb_h), Image.Resampling.LANCZOS
                )
                x0 = pad + i * (thumb_w + pad)
                y0 = header_h + pad
                sheet.paste(frame_pil, (x0, y0))
                if n.meme_image_path is not None and n.meme_image_path.exists():
                    try:
                        with Image.open(n.meme_image_path) as m_im:
                            m_thumb = m_im.convert("RGB").resize((84, 84), Image.Resampling.LANCZOS)
                        mx0, my0 = x0 + thumb_w - 92, y0 + thumb_h - 92
                        sheet.paste(m_thumb, (mx0, my0))
                        draw.rounded_rectangle(
                            (mx0 - 2, my0 - 2, mx0 + 84, my0 + 84),
                            radius=6,
                            outline=(245, 158, 11),
                            width=3,
                        )
                    except Exception:
                        pass
                draw.rounded_rectangle(
                    (x0 - 1, y0 - 1, x0 + thumb_w, y0 + thumb_h),
                    radius=6,
                    outline=(139, 92, 246) if i == 0 else (63, 63, 78),
                    width=2,
                )
                m_tag = " +🖼️Meme" if n.meme_image_path is not None else ""
                lbl = f"#{n.index} ({sample_t:.1f}s) • {n.meme_name[:9]}{m_tag}"
                draw.text((x0 + 4, 14), lbl, fill=(244, 244, 245), font=label_font)

            sheet.save(storyboard_out, format="JPEG", quality=88)
        except Exception as exc:
            logger.warning("Bỏ qua xuất ảnh Storyboard QA: %s", exc)

        return diagnostics, suggested_calib

    def _make_card_motion_fn(
        self,
        node: SceneTimelineNode,
        base_x: int,
        base_y: int,
    ) -> Callable[[float], tuple[int, int]]:
        """Zero-cost 60fps coordinate animation: Smooth Pop-Up entrance + Meme Impact Shake."""
        has_heavy_meme = (
            node.meme_end_ms > node.meme_start_ms
            and any(k in node.meme_name.lower() for k in self.SHAKE_MEME_KEYWORDS)
        )
        meme_rel_sec = (node.meme_start_ms / 1000.0) - node.image_start_sec

        def _pos(t: float) -> tuple[int, int]:
            dx = 0
            dy = 0
            if 0.0 <= t < 0.135:
                ease = (1.0 - (t / 0.135)) ** 3
                dy += int(round(34.0 * ease))
            else:
                # Nhịp thở lơ lửng cực mịn (±3px) giúp các cảnh kể chuyện dài luôn sinh động như edit tay
                dy += int(round(3.0 * math.sin(2.1 * (t - 0.135))))

            if has_heavy_meme:
                dt = t - meme_rel_sec
                if 0.0 <= dt < 0.24:
                    amp = 13.0 * math.exp(-15.5 * dt)
                    dx += int(round(amp * math.sin(64.0 * dt)))
                    dy += int(round(amp * 0.55 * math.cos(50.0 * dt)))

            return (base_x + dx, base_y + dy)

        return _pos

    def _build_karaoke_subtitle_clips(
        self,
        node: SceneTimelineNode,
        card_bottom_y: int,
        opened_clips: list[Any],
    ) -> list[Any]:
        """Split scene text into snappy 4-6 word CapCut subtitle pills synced to voice duration."""
        words = node.spoken_text.strip().split()
        if not words:
            return []

        chunks: list[str] = []
        chunk_size = 5
        for i in range(0, len(words), chunk_size):
            chunks.append(" ".join(words[i : i + chunk_size]))

        voice_dur_ms = max(200, node.voice_end_ms - node.voice_start_ms)
        total_chars = max(1, sum(len(c) for c in chunks))

        auto_sub_y = min(1620, max(1300, card_bottom_y + 18))
        sub_y = max(200, min(1740, auto_sub_y + self.sub_y_offset))
        node.subtitle_top_y = sub_y

        font = _load_vietnamese_bold_font(self.sub_font_size)
        sub_clips: list[Any] = []
        cur_ms = node.voice_start_ms

        for c_idx, phrase in enumerate(chunks):
            if c_idx == len(chunks) - 1:
                dur_ms = max(120, node.voice_end_ms - cur_ms)
            else:
                dur_ms = max(120, int(round(voice_dur_ms * (len(phrase) / total_chars))))

            pill_png = self._render_subtitle_pill_png(
                text=phrase,
                font=font,
                out_path=self.temp_dir / f"sub_s{node.index}_{c_idx}.png",
                style=self.subtitle_style,
            )
            sc = ImageClip(str(pill_png))
            sc = _MPYCompat.with_start(sc, cur_ms / 1000.0)
            sc = _MPYCompat.with_duration(sc, dur_ms / 1000.0)
            sc = _MPYCompat.with_position(sc, ("center", sub_y))
            opened_clips.append(sc)
            sub_clips.append(sc)
            cur_ms += dur_ms

        return sub_clips

    @staticmethod
    def _render_subtitle_pill_png(
        text: str,
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
        out_path: Path,
        style: str = "capcut_yellow",
    ) -> Path:
        palettes = {
            "capcut_yellow": ((255, 230, 66, 255), (10, 10, 15, 195), (255, 255, 255, 45)),
            "clean_white": ((255, 255, 255, 255), (24, 24, 34, 205), (139, 92, 246, 110)),
            "neon_cyan": ((64, 242, 255, 255), (8, 16, 26, 205), (64, 242, 255, 90)),
            "pink_pop": ((255, 138, 216, 255), (22, 10, 24, 205), (255, 138, 216, 95)),
        }
        text_color, bg_color, border_color = palettes.get(style, palettes["capcut_yellow"])

        dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
        d_draw = ImageDraw.Draw(dummy)
        bbox = d_draw.textbbox((0, 0), text, font=font, stroke_width=5)
        tw = max(40, bbox[2] - bbox[0])
        th = max(30, bbox[3] - bbox[1])

        pad_x, pad_y = 28, 16
        w = min(1020, tw + pad_x * 2)
        h = th + pad_y * 2

        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle(
            (0, 0, w - 1, h - 1),
            radius=20,
            fill=bg_color,
            outline=border_color,
            width=2,
        )
        tx = max(12, (w - tw) // 2 - bbox[0])
        ty = (h - th) // 2 - bbox[1]
        draw.text(
            (tx, ty),
            text,
            font=font,
            fill=text_color,
            stroke_width=5,
            stroke_fill=(0, 0, 0, 255),
        )
        img.save(out_path, format="PNG")
        return out_path

    def _render_vignette_and_watermark(self) -> Path:
        w, h = self.TARGET_WIDTH, self.TARGET_HEIGHT
        alpha = np.zeros((h, w), dtype=np.float32)

        top_zone = 260
        alpha[:top_zone, :] = np.linspace(115.0, 0.0, top_zone, dtype=np.float32)[:, None]
        bot_zone = 340
        alpha[h - bot_zone :, :] = np.linspace(0.0, 135.0, bot_zone, dtype=np.float32)[:, None]

        rgba = np.zeros((h, w, 4), dtype=np.uint8)
        rgba[..., 3] = np.clip(alpha, 0, 255).astype(np.uint8)
        overlay = Image.fromarray(rgba, mode="RGBA")

        if self.watermark_text:
            draw = ImageDraw.Draw(overlay)
            wm_font = _load_vietnamese_bold_font(28)
            bbox = draw.textbbox((0, 0), self.watermark_text, font=wm_font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            pw, ph = tw + 40, th + 20
            px = (w - pw) // 2
            py = 104
            draw.rounded_rectangle(
                (px, py, px + pw, py + ph),
                radius=999,
                fill=(15, 15, 20, 165),
                outline=(255, 255, 255, 70),
                width=2,
            )
            draw.text(
                (px + 20 - bbox[0], py + 10 - bbox[1]),
                self.watermark_text,
                font=wm_font,
                fill=(244, 244, 245, 235),
            )

        out_path = self.temp_dir / "_vignette_watermark.png"
        overlay.save(out_path, format="PNG")
        return out_path

    def _load_trimmed_sfx_segment(
        self,
        sfx_name: str | None,
        target_headroom_db: float = 3.0,
        gain_offset_db: float = 0.0,
        max_ms: int | None = None,
    ) -> AudioSegment | None:
        if not sfx_name or sfx_name.strip().lower() in ("none", "null", ""):
            return None

        clean_name = Path(sfx_name).name
        cache_key = f"{clean_name}:{target_headroom_db}:{gain_offset_db}:{max_ms}"
        if cache_key in self._sfx_cache:
            return self._sfx_cache[cache_key]

        sfx_path = self._find_sfx_file(clean_name)
        if sfx_path is None:
            return None

        try:
            raw = AudioSegment.from_file(str(sfx_path))
            raw = raw.set_frame_rate(self.SAMPLE_RATE).set_channels(2)
            norm = effects.normalize(raw, headroom=target_headroom_db)

            lead_ms = detect_leading_silence(norm, silence_threshold=-38.0, chunk_size=5)
            trail_ms = detect_leading_silence(norm.reverse(), silence_threshold=-42.0, chunk_size=5)
            end_ms = max(lead_ms + 40, len(norm) - trail_ms)
            seg = norm[lead_ms:end_ms]

            if max_ms is not None and len(seg) > max_ms:
                seg = seg[:max_ms].fade_out(min(220, max_ms // 4))
            else:
                seg = seg.fade_out(min(60, max(10, len(seg) // 5)))

            if abs(gain_offset_db) > 0.05:
                seg = seg + gain_offset_db

            self._sfx_cache[cache_key] = seg
            return seg
        except Exception as exc:
            logger.warning("Không thể đọc file SFX %s: %s", sfx_path, exc)
            return None

    def _resolve_bgm_track_path(self, scenes: list[dict[str, Any]]) -> Path | None:
        """Select BGM audio file from `assets/bgm/` when BGM mode is active."""
        if self.bgm_choice in ("video_original", "mute", "none", ""):
            return None

        available = self.discover_bgm_files()
        if not available:
            return None

        if self.bgm_choice == "random_bgm":
            real_pool = [f for f in available if f not in BGM_PACK_FILES]
            chosen_name = random.choice(real_pool or available)
        elif self.bgm_choice in ("auto_bgm", "mix_both"):
            joined_txt = " ".join(str(s.get("text_to_read") or "") for s in scenes)
            chosen_name = pick_mood_bgm(joined_txt, available) or available[0]
        else:
            clean = Path(self.bgm_choice).name
            if (self.bgm_dir / clean).exists():
                chosen_name = clean
            else:
                stem = Path(clean).stem.lower()
                chosen_name = next((f for f in available if Path(f).stem.lower() == stem), available[0])

        target = self.bgm_dir / chosen_name
        return target if target.exists() else None

    def _build_bgm_bed_segment(
        self,
        bgm_path: Path,
        final_duration_ms: int,
        nodes: list[SceneTimelineNode],
    ) -> AudioSegment:
        """Build a seamless looped & voice-ducked BGM bed matching exact video length."""
        raw_bgm = AudioSegment.from_file(str(bgm_path)).set_frame_rate(self.SAMPLE_RATE).set_channels(2)
        norm_bgm = effects.normalize(raw_bgm, headroom=2.0)

        # Khử khoảng lặng đầu nếu bài nhạc MP3 tải lên có intro trống
        lead_sil = detect_leading_silence(norm_bgm, silence_threshold=-40.0, chunk_size=10)
        if 0 < lead_sil < len(norm_bgm) - 2000:
            norm_bgm = norm_bgm[lead_sil:]

        # Phát ngay từ nhịp mở đầu đặc trưng (0ms sau khi cắt khoảng lặng) để bắt tai ngay giây đầu TikTok
        if len(norm_bgm) >= final_duration_ms:
            bed = norm_bgm[:final_duration_ms]
        else:
            # Lặp nối liền mạch bằng crossfade 180ms nếu video dài hơn bài nhạc
            bed = norm_bgm
            cf = min(180, max(20, len(norm_bgm) // 12))
            while len(bed) < final_duration_ms + 300:
                bed = bed.append(norm_bgm, crossfade=cf)
            bed = bed[:final_duration_ms]

        # Quy đổi bgm_volume (0.0 -> 0.8) sang dB chuẩn (ví dụ 0.16 ~ -15.9 dB)
        vol_ratio = max(0.01, self.bgm_volume)
        base_atten_db = 20.0 * math.log10(vol_ratio)
        # Khi người đọc đang nói, ghìm nhẹ thêm -2.2dB để lời đọc trong vắt; lúc dừng đọc ảnh nhạc dâng nhẹ tự nhiên
        bed_ducked = bed + (base_atten_db - 2.0)

        for n in nodes:
            if n.reading_hold_ms >= 900:
                h_start = min(final_duration_ms, n.voice_end_ms + 120)
                h_end = min(final_duration_ms, n.hold_end_ms - 80)
                if h_end - h_start >= 450:
                    swell_slice = (bed[h_start:h_end] + (base_atten_db + 1.2)).fade_in(140).fade_out(140)
                    bed_ducked = bed_ducked.overlay(swell_slice, position=h_start)

        return bed_ducked.fade_in(280).fade_out(min(700, max(150, final_duration_ms // 5)))

    def _build_pcm_master_audio_and_nodes(
        self,
        scenes: list[dict[str, Any]],
        master_wav_out: Path,
    ) -> tuple[list[SceneTimelineNode], float, str]:
        nodes: list[SceneTimelineNode] = []
        scheduled_overlays: list[tuple[int, AudioSegment]] = []

        cursor_ms: int = self.INTRO_LEAD_MS
        total_scenes = len(scenes)
        latest_sound_end_ms: int = 0

        opening_pop = self._load_trimmed_sfx_segment("trans-pop-bubble.wav", gain_offset_db=-6.5)
        if opening_pop is not None:
            scheduled_overlays.append((max(0, self.INTRO_LEAD_MS - 45), opening_pop))

        pending_meme: tuple[int, AudioSegment, SceneTimelineNode] | None = None

        for idx, scene in enumerate(scenes):
            if scene.get("pause_before_ms") is not None:
                previous_end = nodes[-1].voice_end_ms + nodes[-1].post_duration_ms if nodes else 0
                cursor_ms = previous_end + int(scene["pause_before_ms"])
            is_last = idx == (total_scenes - 1)
            img_path = Path(scene["image_to_show"])
            tts_path = Path(scene["tts_audio_path"])

            if not img_path.exists():
                raise VideoMixerError(f"Không tìm thấy ảnh chụp scene #{idx + 1}: {img_path}")
            if not tts_path.exists():
                raise VideoMixerError(f"Không tìm thấy audio TTS scene #{idx + 1}: {tts_path}")

            meme_name = str(scene.get("meme_sfx") or "none").strip()
            trans_name = "none" if is_last else str(scene.get("transition_sfx") or "trans-whoosh-fast.wav").strip()
            hold_sec = float(scene.get("reading_hold_sec") or 0.0)
            hold_ms = max(0, int(round(hold_sec * 1000.0)))
            meme_delay_ms = max(-300, min(1500, int(scene.get("meme_delay_ms") or 0)))

            # Sidechain Ducking -15dB cho đuôi meme của cảnh trước
            if pending_meme is not None:
                p_start_ms, p_seg, _ = pending_meme
                p_end_ms = p_start_ms + len(p_seg)
                duck_boundary_ms = cursor_ms - 50
                if p_end_ms > duck_boundary_ms and duck_boundary_ms > p_start_ms + 80:
                    split_pt = duck_boundary_ms - p_start_ms
                    head_seg = p_seg[:split_pt]
                    tail_seg = (p_seg[split_pt:] - 15.0).fade_out(min(380, len(p_seg) - split_pt))
                    ducked_meme = head_seg.append(tail_seg, crossfade=min(35, len(head_seg), len(tail_seg)))
                    scheduled_overlays.append((p_start_ms, ducked_meme))
                else:
                    scheduled_overlays.append((p_start_ms, p_seg))
                pending_meme = None

            tts_seg = AudioSegment.from_file(str(tts_path)).set_frame_rate(self.SAMPLE_RATE).set_channels(2)
            tts_seg = effects.normalize(tts_seg, headroom=1.2)
            voice_dur_ms = len(tts_seg)

            meme_img_raw = str(scene.get("meme_image") or "none").strip()
            meme_img_path = self._find_meme_image(meme_img_raw)
            meme_img_dur_sec = max(0.8, min(3.0, float(scene.get("meme_image_duration_sec") or 1.45)))

            node = SceneTimelineNode(
                index=idx + 1,
                spoken_text=str(scene.get("text_to_read") or ""),
                image_path=img_path,
                tts_path=tts_path,
                meme_name=meme_name,
                trans_name=trans_name,
                reading_hold_ms=hold_ms,
                meme_delay_ms=meme_delay_ms,
                crop_top_px=max(0, int(scene.get("crop_top_px") or 0)),
                crop_bottom_px=max(0, int(scene.get("crop_bottom_px") or 0)),
                scene_scale=max(0.60, min(1.25, float(scene.get("scene_scale") or 1.0))),
                scene_y_offset=max(-320, min(320, int(scene.get("scene_y_offset") or 0))),
                voice_start_ms=cursor_ms,
                voice_end_ms=cursor_ms + voice_dur_ms,
                hold_end_ms=cursor_ms + voice_dur_ms + hold_ms,
                meme_image_name=meme_img_path.name if meme_img_path else "none",
                meme_image_path=meme_img_path,
            )
            scheduled_overlays.append((node.voice_start_ms, tts_seg))

            max_meme_len = self.MAX_MEME_FINAL_MS if is_last else self.MAX_MEME_MID_SCENE_MS
            meme_seg = self._load_trimmed_sfx_segment(
                meme_name,
                target_headroom_db=2.8,
                gain_offset_db=-2.2 + self.meme_gain_db,
                max_ms=max_meme_len,
            )

            if scene.get("post_video"):
                node.post_video = Path(scene["post_video"])
                node.post_duration_ms, has_audio = probe_attachment(node.post_video)
                node.meme_image_path = None
                node.hold_end_ms = node.voice_end_ms + node.post_duration_ms
                if has_audio:
                    original = AudioSegment.from_file(str(node.post_video))[:node.post_duration_ms]
                    scheduled_overlays.append((node.voice_end_ms, original.set_frame_rate(self.SAMPLE_RATE).set_channels(2)))
                latest_sound_end_ms = max(latest_sound_end_ms, node.hold_end_ms)
            elif meme_img_path is not None:
                # Nếu cảnh có ảnh chưa đọc OCR (hold_ms > 900), giữ thẻ bài viết đủ nhịp đọc trước rồi mới bật Hình Meme + SFX cùng lúc!
                pre_cutaway_ms = hold_ms if hold_ms > 900 else min(hold_ms, 150)
                cutaway_start_ms = node.voice_end_ms + pre_cutaway_ms
                req_cutaway_ms = int(round(meme_img_dur_sec * 1000.0))
                if meme_seg is not None:
                    node.meme_start_ms = max(0, cutaway_start_ms + meme_delay_ms)
                    node.meme_end_ms = node.meme_start_ms + len(meme_seg)
                    latest_sound_end_ms = max(latest_sound_end_ms, node.meme_end_ms)
                    if is_last:
                        scheduled_overlays.append((node.meme_start_ms, meme_seg))
                    else:
                        pending_meme = (node.meme_start_ms, meme_seg, node)
                    cutaway_dur_ms = max(req_cutaway_ms, min(len(meme_seg), 1850))
                else:
                    node.meme_start_ms = cutaway_start_ms
                    node.meme_end_ms = cutaway_start_ms
                    cutaway_dur_ms = req_cutaway_ms

                node.meme_cutaway_start_sec = cutaway_start_ms / 1000.0
                node.meme_cutaway_dur_sec = cutaway_dur_ms / 1000.0
                node.hold_end_ms = cutaway_start_ms + cutaway_dur_ms
                latest_sound_end_ms = max(latest_sound_end_ms, node.hold_end_ms)
            else:
                if meme_seg is not None:
                    node.meme_start_ms = max(0, node.voice_end_ms - 15 + meme_delay_ms)
                    node.meme_end_ms = node.meme_start_ms + len(meme_seg)
                    latest_sound_end_ms = max(latest_sound_end_ms, node.meme_end_ms)
                    if is_last:
                        scheduled_overlays.append((node.meme_start_ms, meme_seg))
                    else:
                        pending_meme = (node.meme_start_ms, meme_seg, node)
                else:
                    node.meme_start_ms = node.voice_end_ms
                    node.meme_end_ms = node.voice_end_ms

                min_audio_beat_ms = (
                    min(len(meme_seg), self.MEME_SOLO_WINDOW_MS) + max(0, meme_delay_ms)
                    if meme_seg is not None
                    else self.CLEAN_PAUSE_NO_MEME_MS
                )
                effective_wait_after_voice_ms = max(hold_ms, min_audio_beat_ms)
                node.hold_end_ms = node.voice_end_ms + effective_wait_after_voice_ms
                latest_sound_end_ms = max(latest_sound_end_ms, node.hold_end_ms)

            if not is_last:
                trans_anchor_ms = node.hold_end_ms
                trans_seg = self._load_trimmed_sfx_segment(
                    trans_name,
                    target_headroom_db=3.5,
                    gain_offset_db=-4.5,
                    max_ms=550,
                )
                if trans_seg is not None:
                    node.trans_start_ms = max(0, trans_anchor_ms - 35)
                    node.trans_end_ms = node.trans_start_ms + len(trans_seg)
                    scheduled_overlays.append((node.trans_start_ms, trans_seg))
                    cursor_ms = node.trans_start_ms + int(round(len(trans_seg) * 0.72))
                else:
                    node.trans_start_ms = trans_anchor_ms
                    node.trans_end_ms = trans_anchor_ms
                    cursor_ms = trans_anchor_ms

            nodes.append(node)

        if pending_meme is not None:
            scheduled_overlays.append((pending_meme[0], pending_meme[1]))

        final_duration_ms = latest_sound_end_ms + self.OUTRO_TAIL_MS
        final_duration_sec = round(final_duration_ms / 1000.0, 3)

        for idx, node in enumerate(nodes):
            start_ms = max(0, node.voice_start_ms - 60) if idx == 0 else node.voice_start_ms
            if node.post_video:
                end_ms = node.voice_end_ms
            elif node.meme_image_path is not None and node.meme_cutaway_dur_sec > 0.15:
                # Nhường khung giữa màn hình cho Hình Meme phản ứng ngay khoảnh khắc nổ punchline!
                end_ms = int(round(node.meme_cutaway_start_sec * 1000.0))
                if idx < len(nodes) - 1:
                    next_start_sec = nodes[idx + 1].voice_start_ms / 1000.0
                    node.meme_cutaway_dur_sec = max(0.35, next_start_sec - node.meme_cutaway_start_sec)
            elif idx < len(nodes) - 1:
                end_ms = nodes[idx + 1].voice_start_ms
            else:
                end_ms = final_duration_ms - 80

            node.image_start_sec = start_ms / 1000.0
            node.image_duration_sec = max(0.2, (end_ms - start_ms) / 1000.0)

        # Khởi tạo nền âm thanh từ BGM (nếu bật BGM thay thế tiếng video nền) hoặc im lặng
        bgm_track_path = self._resolve_bgm_track_path(scenes)
        if bgm_track_path is not None and self.bgm_volume > 0.005:
            try:
                master_bus = self._build_bgm_bed_segment(bgm_track_path, final_duration_ms, nodes)
                used_bgm_label = f"BGM: {bgm_track_path.name}"
            except Exception as exc:
                logger.warning("Không trộn được BGM %s (%s) -> dùng nền im lặng.", bgm_track_path, exc)
                master_bus = AudioSegment.silent(duration=final_duration_ms, frame_rate=self.SAMPLE_RATE).set_channels(2)
                used_bgm_label = "mute"
        else:
            master_bus = AudioSegment.silent(duration=final_duration_ms, frame_rate=self.SAMPLE_RATE).set_channels(2)
            used_bgm_label = self.bgm_choice

        for pos_ms, seg in scheduled_overlays:
            master_bus = master_bus.overlay(seg, position=max(0, pos_ms))

        # Mastering chuẩn âm lượng loa điện thoại TikTok (-1.0 dBFS True-Peak Headroom, không bao giờ rè tiếng)
        master_bus = effects.normalize(master_bus, headroom=1.0)
        master_bus.export(str(master_wav_out), format="wav")
        return nodes, final_duration_sec, used_bgm_label

    def _prepare_background_clip(
        self,
        bg_path: Path,
        required_duration: float,
        opened_clips: list[Any],
    ) -> Any:
        src_bg = VideoFileClip(str(bg_path))
        opened_clips.append(src_bg)

        total_bg_dur = float(src_bg.duration)
        if total_bg_dur <= 0.5:
            raise VideoMixerError(f"Video nền quá ngắn hoặc bị hỏng: {bg_path}")

        slice_window = max(self.BG_RANDOM_SLICE_SEC, required_duration + 0.5)
        if total_bg_dur >= slice_window + 0.2:
            max_offset = total_bg_dur - slice_window - 0.1
            random_start = random.uniform(0.0, max_offset)
            working_bg = _MPYCompat.subclip(src_bg, random_start, random_start + slice_window)
        else:
            if total_bg_dur > self.BG_RANDOM_SLICE_SEC:
                random_start = random.uniform(0.0, total_bg_dur - self.BG_RANDOM_SLICE_SEC)
                base_seg = _MPYCompat.subclip(src_bg, random_start, random_start + self.BG_RANDOM_SLICE_SEC)
            else:
                base_seg = _MPYCompat.subclip(src_bg, 0.0, max(0.2, total_bg_dur - 0.05))

            repeats = int(math.ceil((required_duration + 1.0) / float(base_seg.duration)))
            working_bg = concatenate_videoclips([base_seg] * max(1, repeats))
            opened_clips.append(working_bg)

        src_w, src_h = working_bg.size
        scale = max(self.TARGET_WIDTH / src_w, self.TARGET_HEIGHT / src_h)
        scaled_w = int(round(src_w * scale))
        scaled_h = int(round(src_h * scale))
        scaled_w += scaled_w % 2
        scaled_h += scaled_h % 2

        if (scaled_w, scaled_h) != (src_w, src_h):
            working_bg = _MPYCompat.resize(working_bg, (scaled_w, scaled_h))

        if (scaled_w, scaled_h) != (self.TARGET_WIDTH, self.TARGET_HEIGHT):
            x1 = max(0, (scaled_w - self.TARGET_WIDTH) // 2)
            y1 = max(0, (scaled_h - self.TARGET_HEIGHT) // 2)
            working_bg = _MPYCompat.crop(
                working_bg,
                x1=x1,
                y1=y1,
                x2=x1 + self.TARGET_WIDTH,
                y2=y1 + self.TARGET_HEIGHT,
            )

        trimmed_bg = _MPYCompat.subclip(working_bg, 0.0, required_duration)
        trimmed_bg = _MPYCompat.with_duration(trimmed_bg, required_duration)
        return trimmed_bg

    def _stylize_card_with_pillow(
        self,
        src_img_path: Path,
        scene_index: int,
        total_scenes: int,
        crop_top_px: int = 0,
        crop_bottom_px: int = 0,
        scene_scale: float = 1.0,
    ) -> tuple[Path, int, int]:
        """Crop unwanted edges, scale card by (card_scale * scene_scale), add rounded glass shadow."""
        with Image.open(src_img_path) as raw_img:
            card = raw_img.convert("RGBA")

        orig_w, orig_h = card.size
        # Cho phép Muse AI hoặc người dùng gọt bớt viền thừa trên/dưới của ảnh chụp ngay trong Studio
        if crop_top_px > 0 or crop_bottom_px > 0:
            safe_top = min(orig_h - 60, max(0, crop_top_px))
            safe_bot = max(safe_top + 60, orig_h - max(0, crop_bottom_px))
            card = card.crop((0, safe_top, orig_w, safe_bot))
            orig_w, orig_h = card.size

        effective_target_w = int(round(self.CARD_TARGET_WIDTH * self.card_scale * scene_scale))
        effective_target_w = max(480, min(1000, effective_target_w))

        scale = effective_target_w / float(orig_w)
        new_w = effective_target_w
        new_h = max(60, int(round(orig_h * scale)))

        max_card_h = int(round(1380 * self.card_scale))
        if new_h > max_card_h:
            clamp_scale = max_card_h / float(new_h)
            new_w = int(round(new_w * clamp_scale))
            new_h = max_card_h

        card = card.resize((new_w, new_h), Image.Resampling.LANCZOS)

        corner_radius = 28
        ss = 2
        mask_hi = Image.new("L", (new_w * ss, new_h * ss), 0)
        mask_draw = ImageDraw.Draw(mask_hi)
        mask_draw.rounded_rectangle(
            (0, 0, new_w * ss - 1, new_h * ss - 1),
            radius=corner_radius * ss,
            fill=255,
        )
        mask = mask_hi.resize((new_w, new_h), Image.Resampling.LANCZOS)
        card.putalpha(mask)

        pad = 32
        canvas_w = new_w + pad * 2
        canvas_h = new_h + pad * 2
        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))

        shadow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow)
        shadow_draw.rounded_rectangle(
            (pad, pad + 14, pad + new_w - 1, pad + new_h + 14 - 1),
            radius=corner_radius,
            fill=(0, 0, 0, 175),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=16))
        canvas = Image.alpha_composite(canvas, shadow)
        canvas.alpha_composite(card, dest=(pad, pad))

        border_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        border_draw = ImageDraw.Draw(border_layer)
        border_draw.rounded_rectangle(
            (pad, pad, pad + new_w - 1, pad + new_h - 1),
            radius=corner_radius,
            outline=(255, 255, 255, 68),
            width=2,
        )

        if total_scenes > 1:
            badge_font = _load_vietnamese_bold_font(20)
            badge_txt = f"{scene_index}/{total_scenes}"
            bb = border_draw.textbbox((0, 0), badge_txt, font=badge_font)
            bw, bh = (bb[2] - bb[0]) + 22, (bb[3] - bb[1]) + 10
            bx = pad + new_w - bw - 16
            by = pad + 14
            border_draw.rounded_rectangle(
                (bx, by, bx + bw, by + bh),
                radius=999,
                fill=(24, 24, 30, 210),
                outline=(139, 92, 246, 160),
                width=1,
            )
            border_draw.text(
                (bx + 11 - bb[0], by + 5 - bb[1]),
                badge_txt,
                font=badge_font,
                fill=(216, 180, 254, 245),
            )

        canvas = Image.alpha_composite(canvas, border_layer)

        out_path = self.temp_dir / f"styled_card_{scene_index}.png"
        canvas.save(out_path, format="PNG")
        return out_path, canvas_w, canvas_h

    def discover_meme_images(self) -> list[str]:
        if not self.memes_dir.exists():
            return []
        return sorted(
            f.name
            for f in self.memes_dir.iterdir()
            if f.is_file() and f.suffix.lower() in self.SUPPORTED_IMAGE_EXTS
        )

    def _find_meme_image(self, meme_img_name: str | None) -> Path | None:
        if not meme_img_name or meme_img_name.strip().lower() in ("none", "null", ""):
            return None
        clean_name = Path(meme_img_name).name
        cand = self.memes_dir / clean_name
        if cand.exists() and cand.is_file():
            return cand
        stem = Path(clean_name).stem.lower()
        if self.memes_dir.exists():
            for f in self.memes_dir.iterdir():
                if f.is_file() and f.stem.lower() == stem and f.suffix.lower() in self.SUPPORTED_IMAGE_EXTS:
                    return f
        return None

    def _stylize_meme_reaction_png(self, src_img_path: Path, scene_index: int) -> tuple[Path, int, int]:
        """Style a Reaction Meme Image (~760px wide, crisp rounded corners + shadow) like viral TikTok cutaways."""
        with Image.open(src_img_path) as raw_im:
            im = raw_im.convert("RGBA")

        orig_w, orig_h = im.size
        target_w = int(round(780 * self.card_scale))
        target_w = max(480, min(920, target_w))
        scale = target_w / float(max(1, orig_w))
        new_w = target_w
        new_h = max(120, int(round(orig_h * scale)))

        max_h = int(round(880 * self.card_scale))
        if new_h > max_h:
            clamp = max_h / float(new_h)
            new_w = int(round(new_w * clamp))
            new_h = max_h

        im = im.resize((new_w, new_h), Image.Resampling.LANCZOS)

        radius = 22
        ss = 2
        mask_hi = Image.new("L", (new_w * ss, new_h * ss), 0)
        ImageDraw.Draw(mask_hi).rounded_rectangle(
            (0, 0, new_w * ss - 1, new_h * ss - 1),
            radius=radius * ss,
            fill=255,
        )
        im.putalpha(mask_hi.resize((new_w, new_h), Image.Resampling.LANCZOS))

        pad = 28
        cw, ch = new_w + pad * 2, new_h + pad * 2
        canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        shadow = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            (pad, pad + 12, pad + new_w - 1, pad + new_h + 12 - 1),
            radius=radius,
            fill=(0, 0, 0, 185),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=14))
        canvas = Image.alpha_composite(canvas, shadow)
        canvas.alpha_composite(im, dest=(pad, pad))

        out_path = self.temp_dir / f"styled_meme_img_{scene_index}.png"
        canvas.save(out_path, format="PNG")
        return out_path, cw, ch

    @staticmethod
    def _make_meme_cutaway_motion_fn(base_x: int, base_y: int) -> Callable[[float], tuple[int, int]]:
        """Snappy comedic punch-in & impact micro-shake when a Reaction Meme Image pops onto screen."""
        def _pos(t: float) -> tuple[int, int]:
            dx = 0
            dy = 0
            if 0.0 <= t < 0.22:
                amp = 15.0 * math.exp(-14.0 * t)
                dx += int(round(amp * math.sin(68.0 * t)))
                dy += int(round(amp * 0.65 * math.cos(52.0 * t)))
            return (base_x + dx, base_y + dy)

        return _pos

    def _find_sfx_file(self, sfx_name: str | None) -> Path | None:
        if not sfx_name or sfx_name.lower() == "none":
            return None
        clean_name = Path(sfx_name).name
        primary = self.sfx_dir / clean_name
        if primary.exists():
            return primary

        stem = Path(clean_name).stem.lower()
        if self.sfx_dir.exists():
            for f in self.sfx_dir.iterdir():
                if f.is_file() and f.stem.lower() == stem:
                    return f
        return None

    def _resolve_background_video(
        self,
        allow_mock_assets: bool,
        scenes: list[dict[str, Any]] | None = None,
    ) -> Path:
        bg_parent = self.bg_video_path.parent
        all_mp4s = [
            f for f in (sorted(bg_parent.glob("*.mp4")) if bg_parent.exists() else [])
            if f.stat().st_size >= 400_000
        ]
        by_name = {f.name: f for f in all_mp4s}

        if self.bg_choice and self.bg_choice not in (
            "auto",
            "random",
            "auto_mood_bg",
            "random_parkour",
            "random_satisfying",
        ):
            specific = bg_parent / Path(self.bg_choice).name
            if specific.exists() and specific.stat().st_size > 120_000:
                return specific

        if self.bg_choice == "random_parkour" and all_mp4s:
            parkour_pool = [
                f for f in all_mp4s if any(k in f.name.lower() for k in ("minecraft", "sufway", "subway", "parkour"))
            ]
            return random.choice(parkour_pool or all_mp4s)

        if self.bg_choice == "random_satisfying" and all_mp4s:
            sat_pool = [
                f
                for f in all_mp4s
                if any(
                    k in f.name.lower()
                    for k in ("satisfying", "neon", "cyberpunk", "ocean", "clouds", "bokeh", "pendulum")
                )
            ]
            return random.choice(sat_pool or all_mp4s)

        if self.bg_choice in ("auto_mood_bg", "auto") and all_mp4s:
            joined = " ".join(str(s.get("text_to_read") or "") for s in (scenes or [])).lower()
            chill_cues = ("tâm sự", "buồn", "khóc", "cô đơn", "người yêu cũ", "kỷ niệm", "mưa", "thương", "suy")
            hype_drama_cues = ("phốt", "sốc", "triệu", "tỷ", "ngoại tình", "căng", "chấn động", "cà khịa")
            if any(w in joined for w in chill_cues):
                chill_cands = [by_name[n] for n in ("chill_night_bokeh.mp4", "clouds_sunset_sky.mp4", "ocean_waves_aerial.mp4") if n in by_name]
                if chill_cands:
                    return random.choice(chill_cands)
            elif any(w in joined for w in hype_drama_cues):
                drama_cands = [
                    by_name[n]
                    for n in ("satisfying_balls_neon.mp4", "sufway.mp4", "minecraft_bg.mp4", "cyberpunk_highway.mp4", "neon_tunnel_loop.mp4")
                    if n in by_name
                ]
                if drama_cands:
                    return random.choice(drama_cands)
            return random.choice(all_mp4s)

        if self.bg_choice == "random" and all_mp4s:
            return random.choice(all_mp4s)

        if self.bg_video_path.exists():
            return self.bg_video_path

        if all_mp4s:
            return all_mp4s[0]

        if allow_mock_assets:
            mock_bg = self.temp_dir / "_mock_minecraft_bg.mp4"
            if not mock_bg.exists():
                self._generate_mock_background_video(mock_bg)
            return mock_bg

        raise VideoMixerError(f"Không tìm thấy video nền tại '{bg_parent}'.")

    def _generate_mock_background_video(self, target_path: Path) -> None:
        try:
            from moviepy import AudioClip, VideoClip
        except ImportError:
            from moviepy.editor import AudioClip, VideoClip  # type: ignore[no-redef]

        dur = 62.0

        def make_frame(t: float) -> np.ndarray:
            y = np.linspace(0, 1, 240, dtype=np.float32)[:, None]
            x = np.linspace(0, 1, 135, dtype=np.float32)[None, :]
            wave_p = 0.5 + 0.5 * np.sin(2 * np.pi * (y * 3.0 - t * 0.6) + x * 2.0)
            r = (28 + 35 * wave_p).astype(np.uint8)
            g = (55 + 75 * wave_p).astype(np.uint8)
            b = (42 + 50 * (1.0 - wave_p)).astype(np.uint8)
            small_rgb = np.stack([r, g, b], axis=-1)
            return np.repeat(np.repeat(small_rgb, 8, axis=0), 8, axis=1)

        def make_audio(t: Any) -> Any:
            t_arr = np.asarray(t, dtype=np.float32)
            tone = 0.12 * np.sin(2.0 * np.pi * 110.0 * t_arr)
            if t_arr.ndim == 0:
                return np.array([tone, tone], dtype=np.float32)
            return np.column_stack([tone, tone])

        v_clip = VideoClip(make_frame, duration=dur)
        a_clip = AudioClip(make_audio, duration=dur, fps=44_100)
        v_clip = _MPYCompat.with_audio(v_clip, a_clip)
        try:
            v_clip.write_videofile(
                str(target_path),
                fps=15,
                codec="libx264",
                audio_codec="aac",
                preset="ultrafast",
                logger=None,
            )
        finally:
            v_clip.close()
            a_clip.close()

    @staticmethod
    def _log_timeline_table(nodes: list[SceneTimelineNode], final_duration: float) -> None:
        lines = [
            "==================== BẢNG ĐỒNG BỘ TIMELINE STUDIO V5 (1ms PCM) ====================",
            "Scene | Giọng đọc       | Chờ đọc ảnh  | Meme SFX        | Chuyển cảnh | Hiển thị Ảnh",
            "------+-----------------+--------------+-----------------+-------------+-----------------",
        ]
        for n in nodes:
            v_str = f"{n.voice_start_ms/1000:5.2f}->{n.voice_end_ms/1000:5.2f}s"
            h_str = f"+{n.reading_hold_ms/1000:4.2f}s" if n.reading_hold_ms > 0 else "  0.0s"
            m_str = (
                f"{n.meme_name[:12]:<12s}"
                if n.meme_end_ms > n.meme_start_ms
                else "none        "
            )
            t_str = n.trans_name[:11] if n.trans_end_ms > n.trans_start_ms else "---"
            img_end = n.image_start_sec + n.image_duration_sec
            i_str = f"{n.image_start_sec:5.2f}->{img_end:5.2f}s"
            lines.append(f"  #{n.index:<2d} | {v_str} |   {h_str}   | {m_str:<15s} | {t_str:<11s} | {i_str}")
        lines.append(f"======================= TỔNG THỜI LƯỢNG VIDEO: {final_duration:6.3f}s =======================")
        logger.info("\n%s", "\n".join(lines))

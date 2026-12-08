"""Async TTS Generator V8: 8-Persona Multi-Cast Engine, Anti-Monotone Emotion Prosody & Disk Cache."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import re
import shutil
import struct
import unicodedata
import wave
from pathlib import Path
from typing import Any

import httpx
from pydub import AudioSegment, effects
from pydub.silence import detect_leading_silence

logger = logging.getLogger(__name__)


class TTSGeneratorError(RuntimeError):
    """Raised when TTS synthesis or pydub audio trimming fails."""


# ------------------------------------------------------------------------------
# BẢNG 8 NHÂN VẬT LỒNG TIẾNG VIỆT BẢN XỨ (100% CHUẨN DẤU + ĐA SẮC THÁI CẢM XÚC)
# ------------------------------------------------------------------------------
VOICE_PERSONAS: dict[str, dict[str, Any]] = {
    "hoaimy": {
        "label": "👧 Hoài My (Nữ Trẻ Tự Nhiên • Dẫn Chuyện)",
        "short": "👧 Hoài My",
        "engine": "edge",
        "edge_voice": "vi-VN-HoaiMyNeural",
        "gender": "F",
        "pitch_ratio": 1.00,
        "speed_mul": 1.00,
        "eq": "treble=g=1",
    },
    "namminh": {
        "label": "👦 Nam Minh (Nam Điềm Đạm • Kể Chuyện Mặn)",
        "short": "👦 Nam Minh",
        "engine": "edge",
        "edge_voice": "vi-VN-NamMinhNeural",
        "gender": "M",
        "pitch_ratio": 1.00,
        "speed_mul": 1.00,
        "eq": "bass=g=1.5",
    },
    "linh_genz": {
        "label": "💃 Thảo Linh GenZ (Nữ Nhí Nhảnh • Hóng Biến / Flex)",
        "short": "💃 Thảo Linh",
        "engine": "edge",
        "edge_voice": "vi-VN-HoaiMyNeural",
        "gender": "F",
        "pitch_ratio": 1.085,
        "speed_mul": 1.05,
        "eq": "treble=g=2.5",
    },
    "hoang_savage": {
        "label": "😎 Minh Hoàng (Nam Trẻ Nhây • Cà Khịa Lanh Lẹ)",
        "short": "😎 Minh Hoàng",
        "engine": "edge",
        "edge_voice": "vi-VN-NamMinhNeural",
        "gender": "M",
        "pitch_ratio": 1.09,
        "speed_mul": 1.06,
        "eq": "treble=g=2",
    },
    "chu_tu_tram": {
        "label": "🧔 Chú Tư Trầm Đời (Nam Trầm Ấm • Phán Chí Mạng)",
        "short": "🧔 Chú Tư",
        "engine": "edge",
        "edge_voice": "vi-VN-NamMinhNeural",
        "gender": "M",
        "pitch_ratio": 0.905,
        "speed_mul": 0.95,
        "eq": "bass=g=3.5",
    },
    "chi_tu_drama": {
        "label": "👩‍💼 Chị Tư Xéo Xắt (Nữ Đanh Đá • Bóc Phốt Căng)",
        "short": "👩‍💼 Chị Tư",
        "engine": "edge",
        "edge_voice": "vi-VN-HoaiMyNeural",
        "gender": "F",
        "pitch_ratio": 0.925,
        "speed_mul": 1.04,
        "eq": "bass=g=2,treble=g=1.5",
    },
    "be_bong": {
        "label": "🐣 Bé Bông Vô Tri (Nữ Cute Ngơ Ngác • Ủa Gì Vậy)",
        "short": "🐣 Bé Bông",
        "engine": "edge",
        "edge_voice": "vi-VN-HoaiMyNeural",
        "gender": "F",
        "pitch_ratio": 1.14,
        "speed_mul": 1.04,
        "eq": "treble=g=3",
    },
    "gtts": {
        "label": "🤖 Chị Google (Giọng Meme Kinh Điển)",
        "short": "🤖 Chị Google",
        "engine": "gtts",
        "edge_voice": "",
        "gender": "F",
        "pitch_ratio": 1.00,
        "speed_mul": 1.03,
        "eq": "",
    },
}

LEGACY_VOICE_ALIASES: dict[str, str] = {
    "edge": "hoaimy",
    "edge_female": "hoaimy",
    "edge_male": "namminh",
}

EMOTION_PROFILES: dict[str, dict[str, Any]] = {
    "auto": {"label": "✨ Tự động theo ngữ cảnh", "speed_mul": 1.00, "pitch_mul": 1.00},
    "narrator": {"label": "🎙️ Dẫn chuyện tự nhiên", "speed_mul": 1.00, "pitch_mul": 1.00},
    "shock": {"label": "😱 Sốc / Chấn động", "speed_mul": 1.06, "pitch_mul": 1.02},
    "savage": {"label": "🔥 Cà khịa / Mặn mòi", "speed_mul": 1.05, "pitch_mul": 1.00},
    "hype": {"label": "🤩 Hào hứng / Khoe Peak", "speed_mul": 1.07, "pitch_mul": 1.025},
    "confused": {"label": "🤔 Ngơ ngác / Ủa là sao", "speed_mul": 0.99, "pitch_mul": 1.02},
    "sad": {"label": "😢 Tâm sự / Tủi thân", "speed_mul": 0.93, "pitch_mul": 0.985},
    "deadpan": {"label": "🗿 Tỉnh bơ / Phán vô tri", "speed_mul": 0.95, "pitch_mul": 0.985},
}

FEMALE_AUTHOR_HINTS = (
    "linh", "trang", "vy", "vi", "thu", "thư", "thơ", "nhi", "my", "mi", "ngoc", "anh",
    "thao", "mai", "huong", "ha", "lan", "phuong", "quynh", "truc", "nhung", "yen",
    "tieu", "girl", "princess", "baby", "chip", "bong", "meo", "ciu", "nang", "co_",
)
MALE_AUTHOR_HINTS = (
    "minh", "hoang", "huy", "duc", "nam", "tu", "tuan", "khiem", "kien", "dat", "son",
    "long", "khanh", "hung", "cuong", "dung", "phong", "quan", "thinh", "tai", "vinh",
    "boy", "man", "anh_", "chu_", " mr", "king", "bro",
)


def _configure_ffmpeg_for_pydub() -> None:
    """Bind pydub to system ffmpeg or MoviePy's bundled imageio-ffmpeg binary on Windows."""
    if shutil.which("ffmpeg"):
        return
    try:
        import imageio_ffmpeg

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        if ffmpeg_exe and Path(ffmpeg_exe).exists():
            AudioSegment.converter = ffmpeg_exe
            ffmpeg_dir = str(Path(ffmpeg_exe).parent)
            os.environ["PATH"] = f"{ffmpeg_dir}{os.pathsep}{os.environ.get('PATH', '')}"
    except Exception as exc:
        logger.warning("Không tìm thấy ffmpeg tự động cho pydub: %s", exc)


class TTSGenerator:
    """Synthesizes multi-character expressive voiceovers with anti-monotone prosody & disk caching."""

    VBEE_TTS_ENDPOINT = "https://vbee.vn/api/v1/tts"
    EDGE_VOICE_MAP: dict[str, str] = {
        "edge": "vi-VN-HoaiMyNeural",
        "edge_female": "vi-VN-HoaiMyNeural",
        "edge_male": "vi-VN-NamMinhNeural",
        "hoaimy": "vi-VN-HoaiMyNeural",
        "namminh": "vi-VN-NamMinhNeural",
    }

    def __init__(
        self,
        temp_dir: str | Path = "temp",
        provider: str | None = None,
        silence_thresh_db: float = -40.0,
        chunk_size_ms: int = 5,
        max_concurrency: int = 2,
        cache_dir: str | Path = "preview_cache/_tts_previews",
    ) -> None:
        _configure_ffmpeg_for_pydub()
        self.temp_dir = Path(temp_dir)
        self.cache_dir = Path(cache_dir)
        raw_prov = (provider or os.getenv("TTS_PROVIDER", "multi_cast")).strip().lower()
        self.provider = LEGACY_VOICE_ALIASES.get(raw_prov, raw_prov)
        self.silence_thresh_db = silence_thresh_db
        self.chunk_size_ms = chunk_size_ms
        self.semaphore = asyncio.Semaphore(max_concurrency)
        self._edge_semaphore = asyncio.Semaphore(1)
        self._edge_unavailable = False

        # Vbee Studio config
        self.vbee_app_id = os.getenv("VBEE_APP_ID", "")
        self.vbee_token = os.getenv("VBEE_ACCESS_TOKEN", "")
        self.vbee_voice = os.getenv("VBEE_VOICE_CODE", "hn_female_ngochuyen_full_48k-fhg")

        persona = VOICE_PERSONAS.get(self.provider)
        self.edge_voice = (
            str(persona["edge_voice"])
            if persona and persona.get("edge_voice")
            else os.getenv("EDGE_TTS_VOICE", "vi-VN-HoaiMyNeural")
        )
        self.gtts_tempo = float(os.getenv("GTTS_TEMPO", "1.28"))

    @staticmethod
    def get_voice_catalog() -> list[dict[str, str]]:
        return [
            {"id": vid, "label": info["label"], "short": info["short"], "gender": info["gender"]}
            for vid, info in VOICE_PERSONAS.items()
        ]

    @staticmethod
    def get_emotion_catalog() -> list[dict[str, str]]:
        return [{"id": eid, "label": info["label"]} for eid, info in EMOTION_PROFILES.items()]

    @staticmethod
    def detect_scene_emotion(raw_text: str, scene_idx: int = 0, is_outro: bool = False) -> str:
        """Detect comment emotional tone so TTS modulates speed, pitch & punctuation instead of sounding flat."""
        if is_outro:
            return "hype"
        t = raw_text.lower()
        if any(w in t for w in ("ủa", "là sao", "hả", "ý là", "sao lại", "chưa hiểu", "gần giống", "?")):
            return "confused"
        if any(w in t for w in ("sốc", "chấn động", "triệu", "tỷ", "bồi thường", "nhập viện", "trời ơi", "cứu", "gấp đôi")):
            return "shock"
        if any(w in t for w in ("khóc", "buồn", "thương", "tủi", "cô đơn", "trầm cảm", "áp lực", "😭", ":((")):
            return "sad"
        if any(w in t for w in ("ế", "gêm 1 mạng", "để ý mạng", "cà khịa", "nết", "cọc", "xéo", "phốt", "sát thương", "=))", ":))")):
            return "savage"
        if any(w in t for w in ("peak", "đỉnh", "píc", "khoe", "xinh", "đẹp", "mê", "miễn chê", "tôn nữ", "tiểu thư", "10 điểm")):
            return "hype"
        if any(w in t for w in ("cụ về", "nguyễn bỉnh khiêm", "quê", "vô tri", "tính sau", "cạn lời", "bất lực")):
            return "deadpan"
        return "narrator" if scene_idx == 0 else "savage"

    @staticmethod
    def _guess_author_gender(author: str, text: str) -> str | None:
        a_low = (author or "").lower()
        t_low = (text or "").lower()
        if any(w in t_low for w in ("em gái", "vợ tôi", "bạn gái tôi", "anh nghĩ", "ông ơi")):
            return "M"
        if any(w in t_low for w in ("chồng tôi", "chồng em", "bạn trai em", "bầu bí", "tiểu thư", "tôn nữ")):
            return "F"
        if any(h in a_low for h in FEMALE_AUTHOR_HINTS):
            return "F"
        if any(h in a_low for h in MALE_AUTHOR_HINTS):
            return "M"
        return None

    @classmethod
    def cast_voices_for_scenes(
        cls,
        scenes: list[dict[str, Any]],
        force_reassign: bool = False,
    ) -> list[dict[str, Any]]:
        """Assign a distinct, context-matched Vietnamese persona + emotion to every comment!

        Guarantees:
        - Main post (#1) gets a natural lead narrator (`hoaimy` or `namminh`).
        - Every comment gets a different persona from its neighbor (zero monotone repetition!).
        - Matches author gender hints + comment emotion (`chu_tu_tram` for deadpan/wise one-liners,
          `hoang_savage` / `chi_tu_drama` for savage roasts, `linh_genz` / `be_bong` for hype/cute/confused, etc.).
        """
        used_recently: list[str] = []
        casted: list[dict[str, Any]] = []

        for idx, sc in enumerate(scenes):
            cp = dict(sc)
            txt_src = f"{cp.get('raw_original_text') or ''} {cp.get('text_to_read') or ''} {cp.get('ocr_text') or ''}".strip()
            author = str(cp.get("author") or "")
            is_outro = "theo dõi kênh" in txt_src.lower() or "follow kênh" in txt_src.lower()

            cur_emotion = str(cp.get("voice_emotion") or "auto").strip().lower()
            if force_reassign or cur_emotion in ("", "auto"):
                cur_emotion = cls.detect_scene_emotion(txt_src, scene_idx=idx, is_outro=is_outro)
            cp["voice_emotion"] = cur_emotion

            cur_vid = LEGACY_VOICE_ALIASES.get(str(cp.get("voice_id") or "").strip().lower(), str(cp.get("voice_id") or "").strip().lower())
            if not force_reassign and cur_vid in VOICE_PERSONAS:
                cp["voice_id"] = cur_vid
                used_recently.append(cur_vid)
                casted.append(cp)
                continue

            gender_hint = cls._guess_author_gender(author, txt_src)
            prev_vid = used_recently[-1] if used_recently else ""

            if idx == 0 or cp.get("scene_type") == "main":
                candidates = ["namminh", "hoaimy"] if gender_hint == "M" else ["hoaimy", "namminh"]
            elif is_outro:
                lead = used_recently[0] if used_recently and used_recently[0] in ("hoaimy", "namminh") else "hoaimy"
                candidates = [lead, "linh_genz", "namminh"]
            else:
                if cur_emotion == "deadpan":
                    candidates = ["chu_tu_tram", "gtts", "chi_tu_drama", "namminh"]
                elif cur_emotion == "confused":
                    candidates = ["be_bong", "hoang_savage", "linh_genz", "namminh"]
                elif cur_emotion == "shock":
                    candidates = ["hoang_savage", "chi_tu_drama", "linh_genz", "chu_tu_tram", "namminh"]
                elif cur_emotion == "hype":
                    candidates = ["linh_genz", "hoang_savage", "hoaimy", "namminh", "be_bong"]
                elif cur_emotion == "sad":
                    candidates = ["namminh", "hoaimy", "chu_tu_tram", "be_bong"]
                else:  # savage / roast
                    candidates = ["chi_tu_drama", "hoang_savage", "chu_tu_tram", "gtts", "linh_genz", "namminh"]

                if gender_hint == "M":
                    m_first = [c for c in candidates if VOICE_PERSONAS[c]["gender"] == "M"]
                    others = [c for c in candidates if c not in m_first]
                    candidates = m_first + others
                elif gender_hint == "F":
                    f_first = [c for c in candidates if VOICE_PERSONAS[c]["gender"] == "F"]
                    others = [c for c in candidates if c not in f_first]
                    candidates = f_first + others

            # Fallback pool gồm đầy đủ 8 giọng để không bao giờ kẹt
            full_order = candidates + [v for v in VOICE_PERSONAS if v not in candidates]

            # Ưu tiên số 1: Chưa dùng trong cả video & khác cảnh liền trước
            picked = next((v for v in full_order if v not in used_recently and v != prev_vid), None)
            # Ưu tiên số 2: Khác 2 cảnh liền trước
            if picked is None:
                recent_two = set(used_recently[-2:])
                picked = next((v for v in full_order if v not in recent_two), None)
            if picked is None:
                picked = next((v for v in full_order if v != prev_vid), "hoaimy")

            cp["voice_id"] = picked
            used_recently.append(picked)
            casted.append(cp)

        return casted

    @staticmethod
    def enhance_text_prosody(raw_text: str, emotion: str) -> str:
        """Transform flat punctuation into natural Vietnamese expressive prosody so TTS sounds alive."""
        s = unicodedata.normalize("NFC", raw_text)
        s = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", s)
        s = re.sub(r"\s+", " ", s).strip()
        if not s:
            return ""

        low = s.lower()
        is_question = bool(
            re.search(r"\b(chưa ạ|chưa vậy|không ạ|không vậy|sao vậy|là sao|gì vậy|ai vậy|thiệt hả|thật hả)\b", low)
            or low.startswith(("ủa ", "sao ", "ý là "))
        )

        # Tạo nhịp ngắt tự nhiên trước các từ chuyển ý để giọng Neural lấy hơi giống người thật
        s = re.sub(r"\s+(nhưng mà|mà sao|thế mà|hóa ra|xong rồi)\s+", r", \1 ", s, flags=re.IGNORECASE)

        if emotion == "confused" or is_question:
            s = re.sub(r"[.!]+$", "?", s)
            if not s.endswith(("?", "!")):
                s += "?"
        elif emotion in ("shock", "hype", "savage"):
            s = re.sub(r"\.+$", "!", s)
            if not s.endswith(("!", "?")):
                s += "!"
        elif emotion in ("sad", "deadpan"):
            s = re.sub(r"[!]+$", "...", s)
            if not s.endswith((".", "?", "!")):
                s += "..."

        return s

    def _prune_disk_cache(self, max_files: int = 340) -> None:
        if not self.cache_dir.exists():
            return
        try:
            mp3s = sorted(self.cache_dir.glob("tts_*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old_f in mp3s[max_files:]:
                old_f.unlink(missing_ok=True)
        except Exception:
            pass

    async def generate_all(
        self,
        scenes: list[dict[str, Any]],
        force_mock: bool = False,
        scene_slice: slice = slice(None),
    ) -> list[dict[str, Any]]:
        """Generate trimmed `temp/scene_{i}.mp3` files supporting Multi-Cast & Per-Scene Character Personas."""
        if not scenes:
            raise TTSGeneratorError("Danh sách scenes rỗng, không có thoại để tạo TTS.")

        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._prune_disk_cache()

        active_provider = "mock" if force_mock else self._resolve_provider()

        # Nếu chọn chế độ Đa Giọng (multi_cast), tự động phân vai cho các cảnh chưa khóa cứng voice_id
        working_scenes = (
            self.cast_voices_for_scenes(scenes, force_reassign=False)
            if active_provider == "multi_cast"
            else [dict(s) for s in scenes]
        )

        logger.info(
            "Bắt đầu tạo giọng đọc V8 cho %d phân cảnh (mode=%s, tốc độ nền=%.2fx)...",
            len(working_scenes),
            active_provider,
            self.gtts_tempo,
        )

        async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as http_client:
            results: list[dict[str, Any]] = []
            for idx in range(len(working_scenes))[scene_slice]:
                scene = working_scenes[idx]
                res = await self._process_single_scene(
                    scene_idx=idx + 1,
                    scene=scene,
                    global_provider=active_provider,
                    http_client=http_client,
                )
                results.append(res)

        return results

    def _resolve_provider(self) -> str:
        if self.provider == "vbee":
            has_real_keys = (
                bool(self.vbee_app_id)
                and bool(self.vbee_token)
                and "your-vbee" not in self.vbee_app_id
                and "your-vbee" not in self.vbee_token
            )
            if has_real_keys:
                return "vbee"
            logger.warning("Chưa cấu hình khóa Vbee thật -> Chuyển sang chế độ Đa Giọng Cảm Xúc (multi_cast)!")
            return "multi_cast"
        if self.provider in ("multi_cast", "mock") or self.provider in VOICE_PERSONAS:
            return self.provider
        return "multi_cast"

    def _resolve_scene_persona_and_emotion(
        self,
        scene: dict[str, Any],
        scene_idx: int,
        global_provider: str,
    ) -> tuple[str, dict[str, Any], str]:
        raw_scene_vid = LEGACY_VOICE_ALIASES.get(
            str(scene.get("voice_id") or "").strip().lower(),
            str(scene.get("voice_id") or "").strip().lower(),
        )
        if global_provider in ("mock", "vbee"):
            persona_id = global_provider
            persona = VOICE_PERSONAS["hoaimy"]
        elif raw_scene_vid in VOICE_PERSONAS and (global_provider == "multi_cast" or raw_scene_vid != "auto"):
            # Nếu người dùng chọn đích danh giọng riêng cho cảnh đó, hoặc đang ở chế độ multi_cast
            persona_id = raw_scene_vid
            persona = VOICE_PERSONAS[persona_id]
        elif global_provider in VOICE_PERSONAS:
            persona_id = global_provider
            persona = VOICE_PERSONAS[persona_id]
        else:
            persona_id = "hoaimy"
            persona = VOICE_PERSONAS["hoaimy"]

        raw_emo = str(scene.get("voice_emotion") or "auto").strip().lower()
        if raw_emo in ("", "auto") or raw_emo not in EMOTION_PROFILES:
            txt_src = f"{scene.get('raw_original_text') or ''} {scene.get('text_to_read') or ''}"
            is_outro = "theo dõi kênh" in txt_src.lower()
            emotion = self.detect_scene_emotion(txt_src, scene_idx=scene_idx - 1, is_outro=is_outro)
        else:
            emotion = raw_emo

        return persona_id, persona, emotion

    def _build_cache_path(self, persona_id: str, emotion: str, text: str, take: str = "") -> Path:
        clamped_t = round(max(0.80, min(1.80, float(self.gtts_tempo))), 2)
        sig = f"v8|{persona_id}|{emotion}|{clamped_t:.2f}|{self.silence_thresh_db:.1f}|{text}"
        if take:
            sig += f"|take={take}"
        digest = hashlib.md5(sig.encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"tts_{digest}.mp3"

    async def _process_single_scene(
        self,
        scene_idx: int,
        scene: dict[str, Any],
        global_provider: str,
        http_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        raw_text = str(scene.get("text_to_read", "")).strip()
        if not raw_text:
            raise TTSGeneratorError(f"Scene #{scene_idx} có `text_to_read` rỗng.")

        persona_id, persona, emotion = self._resolve_scene_persona_and_emotion(scene, scene_idx, global_provider)
        expressive_text = self.enhance_text_prosody(raw_text, emotion)

        final_mp3_path = self.temp_dir / f"scene_{scene_idx}.mp3"
        base_tempo = max(0.85, min(1.75, float(self.gtts_tempo)))

        emo_cfg = EMOTION_PROFILES.get(emotion, EMOTION_PROFILES["narrator"])
        eff_pitch_ratio = float(persona.get("pitch_ratio", 1.0)) * float(emo_cfg.get("pitch_mul", 1.0))
        persona_spd_mul = float(persona.get("speed_mul", 1.0)) * float(emo_cfg.get("speed_mul", 1.0))
        eq_chain = str(persona.get("eq") or "")

        cache_file = (
            self._build_cache_path(persona_id, emotion, expressive_text, scene.get("tts_take", ""))
            if global_provider != "mock"
            else None
        )

        # 1. Nạp tức thì từ Disk Cache nếu đã từng tổng hợp câu + nhân vật + cảm xúc + tốc độ này
        if cache_file is not None and cache_file.exists() and cache_file.stat().st_size > 350:
            try:
                shutil.copy2(cache_file, final_mp3_path)
                dur_sec = await asyncio.to_thread(lambda: len(AudioSegment.from_file(str(final_mp3_path))) / 1000.0)
                updated = dict(scene)
                updated["voice_id"] = persona_id
                updated["voice_emotion"] = emotion
                updated["tts_audio_path"] = final_mp3_path.as_posix()
                updated["trimmed_duration_sec"] = dur_sec
                logger.info(
                    "⚡ Cache Hit TTS Scene #%d [%s • %s] -> %.3fs",
                    scene_idx,
                    persona_id,
                    emotion,
                    dur_sec,
                )
                return updated
            except Exception:
                pass

        raw_path: Path | None = None
        post_speed_target = 1.0

        async with self.semaphore:
            try:
                if global_provider == "mock":
                    raw_path = self.temp_dir / f"_raw_scene_{scene_idx}.wav"
                    await self._synthesize_mock_vbee(expressive_text, raw_path)
                    eff_pitch_ratio = 1.0
                    post_speed_target = 1.0
                    eq_chain = ""
                elif global_provider == "vbee":
                    raw_path = self.temp_dir / f"_raw_scene_{scene_idx}.mp3"
                    await self._synthesize_vbee(
                        expressive_text,
                        raw_path,
                        http_client,
                        speed=base_tempo * persona_spd_mul,
                    )
                    eff_pitch_ratio = 1.0
                    post_speed_target = 1.0
                elif persona.get("engine") == "edge" and not self._edge_unavailable:
                    raw_path = self.temp_dir / f"_raw_scene_{scene_idx}.mp3"
                    edge_v = str(persona["edge_voice"])
                    async with self._edge_semaphore:
                        fell_back_gtts, applied_native_rate = await self._synthesize_edge_with_fallback(
                            text=expressive_text,
                            output_path=raw_path,
                            scene_idx=scene_idx,
                            voice=edge_v,
                            target_tempo=base_tempo,
                        )
                    if fell_back_gtts:
                        post_speed_target = base_tempo * persona_spd_mul
                    else:
                        post_speed_target = persona_spd_mul if applied_native_rate else (base_tempo * persona_spd_mul)
                else:
                    raw_path = self.temp_dir / f"_raw_scene_{scene_idx}.mp3"
                    await self._synthesize_gtts(expressive_text, raw_path)
                    post_speed_target = base_tempo * persona_spd_mul

                trimmed_dur_sec = await asyncio.to_thread(
                    self._trim_and_export_mp3,
                    raw_path,
                    final_mp3_path,
                    post_speed_target,
                    eff_pitch_ratio,
                    eq_chain,
                )

                if cache_file is not None and final_mp3_path.exists():
                    try:
                        shutil.copy2(final_mp3_path, cache_file)
                    except OSError:
                        pass

                updated = dict(scene)
                updated["voice_id"] = persona_id
                updated["voice_emotion"] = emotion
                updated["tts_audio_path"] = final_mp3_path.as_posix()
                updated["trimmed_duration_sec"] = trimmed_dur_sec
                logger.info(
                    "Hoàn tất TTS Scene #%d [%s (%s) @ %.2fx] -> %.3fs",
                    scene_idx,
                    persona.get("short", persona_id),
                    emotion,
                    base_tempo * persona_spd_mul,
                    trimmed_dur_sec,
                )
                return updated

            except Exception as exc:
                if isinstance(exc, TTSGeneratorError):
                    raise
                logger.exception("Lỗi tạo TTS tại Scene #%d:", scene_idx)
                raise TTSGeneratorError(f"Tạo giọng đọc Scene #{scene_idx} thất bại: {exc}") from exc
            finally:
                if raw_path is not None and raw_path.exists():
                    try:
                        raw_path.unlink()
                    except OSError:
                        pass

    async def _synthesize_edge_with_fallback(
        self,
        text: str,
        output_path: Path,
        scene_idx: int,
        voice: str,
        target_tempo: float,
    ) -> tuple[bool, bool]:
        """Synthesize Edge-TTS with 4 resilient retries (auto-healing clock skew & transient WS resets)."""
        import edge_tts

        pct = int(round((target_tempo - 1.0) * 100))
        rate_str = f"{pct:+d}%"
        attempts = [
            (voice, rate_str, True),
            (voice, rate_str, True),
            (voice, "+0%", False),
            (voice, "+10%", False),
        ]

        last_err: Exception | None = None
        for attempt_no, (v_code, r_str, is_native_rate) in enumerate(attempts, start=1):
            try:
                if output_path.exists():
                    output_path.unlink()
                communicate = edge_tts.Communicate(text=text, voice=v_code, rate=r_str)
                await communicate.save(str(output_path))
                if output_path.exists() and output_path.stat().st_size > 256:
                    if r_str == "+10%" and not is_native_rate:
                        # Đã cộng sẵn 1.10x ở Edge -> đánh dấu để post_speed bù chính xác
                        return False, True
                    return False, is_native_rate
            except Exception as exc:
                last_err = exc
                await asyncio.sleep(0.42 * attempt_no)

        logger.warning(
            "Edge-TTS (%s) không phản hồi sau 4 lần thử ở Scene #%d (%s) -> Dùng gTTS + DSP nhân vật.",
            voice,
            scene_idx,
            last_err,
        )
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        await self._synthesize_gtts(text, output_path)
        return True, False

    async def _synthesize_gtts(self, text: str, output_path: Path) -> None:
        from gtts import gTTS

        def _save_gtts() -> None:
            tts = gTTS(text=text, lang="vi", slow=False)
            tts.save(str(output_path))

        await asyncio.to_thread(_save_gtts)

    async def _synthesize_vbee(
        self,
        text: str,
        output_path: Path,
        http_client: httpx.AsyncClient,
        speed: float = 1.2,
    ) -> None:
        headers = {
            "Authorization": f"Bearer {self.vbee_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "app_id": self.vbee_app_id,
            "response_type": "indirect",
            "callback_url": "https://httpbin.org/post",
            "input_text": text,
            "voice_code": self.vbee_voice,
            "audio_type": "mp3",
            "bitrate": 192,
            "speed_rate": f"{max(0.8, min(1.8, speed)):.2f}",
        }

        resp = await http_client.post(self.VBEE_TTS_ENDPOINT, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()

        result = body.get("result") or {}
        request_id = result.get("request_id")
        if not request_id:
            raise TTSGeneratorError(f"Vbee API không trả về request_id: {body}")

        poll_url = f"{self.VBEE_TTS_ENDPOINT}/{request_id}"
        audio_url: str | None = None
        for _ in range(30):
            await asyncio.sleep(0.8)
            poll_resp = await http_client.get(poll_url, headers=headers)
            poll_resp.raise_for_status()
            poll_data = poll_resp.json().get("result") or {}
            status = str(poll_data.get("status", "")).upper()

            if status == "SUCCESS":
                audio_url = poll_data.get("audio_link")
                break
            if status in ("FAILURE", "ERROR"):
                raise TTSGeneratorError(f"Vbee TTS báo lỗi xử lý: {poll_data}")

        if not audio_url:
            raise TTSGeneratorError(f"Timeout chờ file audio từ Vbee (request_id={request_id}).")

        audio_resp = await http_client.get(audio_url)
        audio_resp.raise_for_status()
        output_path.write_bytes(audio_resp.content)

    async def _synthesize_mock_vbee(self, text: str, output_path: Path) -> None:
        await asyncio.sleep(0.05)

        def _write_synthetic_speech() -> None:
            sample_rate = 44_100
            words = max(3, len(text.split()))
            speech_sec = max(1.1, min(6.5, words / 4.2))
            lead_silence_sec = 0.20
            trail_silence_sec = 0.25
            total_sec = lead_silence_sec + speech_sec + trail_silence_sec
            total_samples = int(total_sec * sample_rate)
            lead_samples = int(lead_silence_sec * sample_rate)
            speech_end_sample = lead_samples + int(speech_sec * sample_rate)

            buf = bytearray()
            for i in range(total_samples):
                if lead_samples <= i < speech_end_sample:
                    t = (i - lead_samples) / sample_rate
                    syllable_env = 0.45 + 0.55 * abs(math.sin(2.0 * math.pi * 4.2 * t))
                    fundamental = (
                        0.65 * math.sin(2.0 * math.pi * 195.0 * t)
                        + 0.25 * math.sin(2.0 * math.pi * 390.0 * t)
                        + 0.10 * math.sin(2.0 * math.pi * 585.0 * t)
                    )
                    sample_val = int(14_000 * syllable_env * fundamental)
                else:
                    sample_val = 0
                buf.extend(struct.pack("<h", max(-32767, min(32767, sample_val))))

            with wave.open(str(output_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(bytes(buf))

        await asyncio.to_thread(_write_synthetic_speech)

    def _trim_and_export_mp3(
        self,
        raw_audio_path: Path,
        final_mp3_path: Path,
        tempo_multiplier: float = 1.0,
        pitch_ratio: float = 1.0,
        eq_chain: str = "",
    ) -> float:
        """Trim <-40dB silence & apply studio vocal character formant/pitch/tempo/EQ chain."""
        audio = AudioSegment.from_file(str(raw_audio_path))
        src_sr = audio.frame_rate or 24_000
        normalized = effects.normalize(audio, headroom=1.2)

        start_trim_ms = detect_leading_silence(
            normalized,
            silence_threshold=self.silence_thresh_db,
            chunk_size=self.chunk_size_ms,
        )
        end_trim_ms = detect_leading_silence(
            normalized.reverse(),
            silence_threshold=self.silence_thresh_db,
            chunk_size=self.chunk_size_ms,
        )

        total_ms = len(normalized)
        end_idx_ms = max(start_trim_ms, total_ms - end_trim_ms)
        trimmed = normalized[start_trim_ms:end_idx_ms]

        if len(trimmed) < 60:
            trimmed = normalized

        trimmed = trimmed.fade_in(8).fade_out(8)

        filters: list[str] = []
        safe_pitch = max(0.82, min(1.22, float(pitch_ratio)))
        safe_speed = max(0.65, min(2.20, float(tempo_multiplier)))

        if abs(safe_pitch - 1.0) > 0.008:
            shifted_sr = int(round(src_sr * safe_pitch))
            filters.append(f"asetrate={shifted_sr}")
            filters.append("aresample=44100")
            atempo_comp = safe_speed / safe_pitch
        else:
            filters.append("aresample=44100")
            atempo_comp = safe_speed

        if abs(atempo_comp - 1.0) > 0.01:
            if atempo_comp > 2.0:
                filters.append("atempo=1.60")
                filters.append(f"atempo={min(2.0, atempo_comp / 1.60):.3f}")
            elif atempo_comp < 0.5:
                filters.append("atempo=0.65")
                filters.append(f"atempo={max(0.5, atempo_comp / 0.65):.3f}")
            else:
                filters.append(f"atempo={atempo_comp:.3f}")

        if eq_chain:
            filters.append(eq_chain)

        ffmpeg_params = ["-ar", "44100"]
        if filters:
            ffmpeg_params.extend(["-filter:a", ",".join(filters)])

        trimmed.export(
            str(final_mp3_path),
            format="mp3",
            bitrate="192k",
            parameters=ffmpeg_params,
        )

        exported = AudioSegment.from_file(str(final_mp3_path))
        return len(exported) / 1000.0

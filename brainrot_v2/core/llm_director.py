"""Async LLM & Smart Emotion-Aware Director with 1-2 Viral Reaction Meme Image Cutaways per Video."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from core.sfx_generator import ensure_transition_sfx_pack
from core.text_normalizer import VietnameseTextNormalizer
from core.tts_generator import TTSGenerator

logger = logging.getLogger(__name__)


class LLMDirectorError(RuntimeError):
    """Raised when the LLM Director fails to build a valid timeline JSON."""


class SceneSpec(BaseModel):
    """Strict schema for a single Brainrot video scene."""

    text_to_read: str = Field(
        ...,
        description="Câu thoại tiếng Việt tự nhiên để đọc TTS (đã đổi số/viết tắt sang chữ, xóa emoji).",
    )
    image_to_show: str = Field(
        ...,
        description="Đường dẫn ảnh chụp element tương ứng.",
    )
    meme_sfx: str = Field(
        default="none",
        description="Tên file meme SFX trong kho assets/sfx/ hoặc 'none'.",
    )
    meme_image: str = Field(
        default="none",
        description="Tên file hình meme phản ứng trong assets/memes/ (chỉ chèn 1-2 cảnh đắt giá nhất mỗi video) hoặc 'none'.",
    )
    transition_sfx: str = Field(
        default="trans-whoosh-fast.wav",
        description="Tên file âm thanh chuyển cảnh trong kho assets/sfx/.",
    )
    reading_hold_sec: float = Field(
        default=0.0,
        ge=0.0,
        le=10.0,
        description="Số giây dừng thêm sau khi đọc xong caption để người xem đọc chữ trong ảnh đính kèm.",
    )


class DirectorScript(BaseModel):
    """Top-level structured output returned by LLMDirector."""

    scenes: list[SceneSpec] = Field(..., min_length=1)
    tiktok_caption: str = Field(...)


class LLMDirector:
    """Directs script normalization, expanded meme SFX, and 1-2 viral Reaction Meme Image cutaways."""

    SUPPORTED_AUDIO_EXTS: tuple[str, ...] = (".mp3", ".wav", ".ogg", ".m4a")
    SUPPORTED_IMAGE_EXTS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".webp")
    TRANSITION_STEM_HINTS: tuple[str, ...] = (
        "trans-",
        "swoosh",
        "whoosh",
        "whip",
        "pop",
        "popl",
        "page-flip",
        "glitch-tap",
    )

    def __init__(
        self,
        sfx_dir: str | Path = "assets/sfx",
        memes_dir: str | Path = "assets/memes",
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        store: bool | None = None,
        max_retries: int = 2,
    ) -> None:
        self.sfx_dir = Path(sfx_dir)
        self.memes_dir = Path(memes_dir)
        try:
            ensure_transition_sfx_pack(self.sfx_dir, overwrite=False)
        except Exception as exc:
            logger.debug("Bỏ qua khởi tạo sfx pack tự động: %s", exc)

        self.provider = os.getenv("LLM_PROVIDER", "api").strip().lower()
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = base_url or os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
        self.model = model or os.getenv("LLM_MODEL", "gpt-4o-mini")

        if store is None:
            env_store = os.getenv("LLM_STORE", "false").strip().lower()
            self.store = env_store in ("1", "true", "yes")
        else:
            self.store = store

        self.max_retries = max_retries

    @property
    def _is_reasoning_or_nextgen_model(self) -> bool:
        m = self.model.lower()
        return m.startswith(("gpt-5", "gpt-6", "codex", "o1", "o3", "o4"))

    def discover_meme_images(self) -> list[str]:
        """Return sorted list of reaction meme image filenames in `assets/memes/`."""
        if not self.memes_dir.exists():
            return []
        return sorted(
            f.name
            for f in self.memes_dir.iterdir()
            if f.is_file() and f.suffix.lower() in self.SUPPORTED_IMAGE_EXTS
        )

    def discover_sfx_catalog(self) -> dict[str, list[str]]:
        """Return categorized SFX files: `{'transitions': [...], 'memes': [...], 'all': [...]}`."""
        if not self.sfx_dir.exists():
            return {
                "transitions": ["trans-whoosh-fast.wav", "trans-swoosh-deep.wav"],
                "memes": ["vine-boom.mp3", "bruh.mp3", "huh.mp3"],
                "all": ["trans-whoosh-fast.wav", "trans-swoosh-deep.wav", "vine-boom.mp3", "bruh.mp3", "huh.mp3"],
            }

        all_files = sorted(
            f.name
            for f in self.sfx_dir.iterdir()
            if f.is_file() and f.suffix.lower() in self.SUPPORTED_AUDIO_EXTS
        )
        transitions: list[str] = []
        memes: list[str] = []
        for name in all_files:
            low = name.lower()
            if low.startswith("cue-"):
                continue
            if any(h in low for h in self.TRANSITION_STEM_HINTS):
                transitions.append(name)
            else:
                memes.append(name)

        if not transitions and all_files:
            transitions = [all_files[0]]
        return {"transitions": transitions, "memes": memes, "all": all_files}

    async def build_script(
        self,
        scraped_items: list[dict[str, Any]],
        use_local_rules: bool = False,
        read_ocr_aloud: bool = True,
        auto_meme_count: int = 2,
        active_scene_count: int | None = None,
        tiktok_safe: bool = True,
    ) -> dict[str, Any]:
        """Build timeline JSON via LLM API or smart context-aware Vietnamese rule engine."""
        if not scraped_items:
            raise LLMDirectorError("Danh sách dữ liệu cào từ Threads trống, không thể tạo kịch bản.")

        if use_local_rules or self.provider in ("rule", "local_rule", "offline", "local") or not self.api_key:
            return await self.build_smart_local_script(
                scraped_items,
                read_ocr_aloud=read_ocr_aloud,
                auto_meme_count=auto_meme_count,
                active_scene_count=active_scene_count,
                tiktok_safe=tiktok_safe,
            )

        from openai import (
            APIConnectionError,
            APIError,
            AsyncOpenAI,
            AuthenticationError,
            PermissionDeniedError,
            RateLimitError,
        )

        catalog = self.discover_sfx_catalog()
        meme_images = self.discover_meme_images()
        system_prompt = self._build_system_prompt(catalog, meme_images, auto_meme_count)
        user_payload = json.dumps(scraped_items, ensure_ascii=False, indent=2)

        client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            max_retries=self.max_retries,
            timeout=90.0,
        )

        try:
            parsed_script = await self._request_structured_script(
                client=client,
                system_prompt=system_prompt,
                user_payload=user_payload,
            )
            validated = self._post_validate_and_align(
                script=parsed_script,
                scraped_items=scraped_items,
                catalog=catalog,
                meme_images=meme_images,
            )
            return validated

        except (PermissionDeniedError, AuthenticationError) as auth_exc:
            raise LLMDirectorError(
                f"Endpoint từ chối quyền truy cập ({auth_exc.status_code}): {auth_exc.message}"
            ) from auth_exc
        except (APIConnectionError, RateLimitError, APIError) as exc:
            raise LLMDirectorError(f"Gọi LLM API thất bại: {exc}") from exc
        except ValidationError as exc:
            raise LLMDirectorError(f"LLM trả về JSON không hợp lệ: {exc}") from exc
        finally:
            await client.close()

    async def _request_structured_script(
        self,
        client: Any,
        system_prompt: str,
        user_payload: str,
    ) -> DirectorScript:
        user_content = f"Dữ liệu bài đăng và bình luận Threads:\n{user_payload}"
        errors: list[str] = []

        if self._is_reasoning_or_nextgen_model:
            resp_result = await self._try_responses_api(client, system_prompt, user_content, errors)
            if resp_result is not None:
                return resp_result

        chat_result = await self._try_chat_completions_api(client, system_prompt, user_content, errors)
        if chat_result is not None:
            return chat_result

        if not self._is_reasoning_or_nextgen_model:
            resp_result = await self._try_responses_api(client, system_prompt, user_content, errors)
            if resp_result is not None:
                return resp_result

        detail = f" Chi tiết lỗi cuối: {errors[-1]}" if errors else ""
        raise LLMDirectorError(
            f"Không thể nhận phản hồi hợp lệ từ endpoint {self.base_url} với model '{self.model}'.{detail}"
        )

    async def _try_responses_api(
        self,
        client: Any,
        system_prompt: str,
        user_content: str,
        errors: list[str],
    ) -> DirectorScript | None:
        from openai import AuthenticationError, PermissionDeniedError

        if not hasattr(client, "responses"):
            return None

        try:
            resp = await client.responses.create(
                model=self.model,
                instructions=system_prompt,
                input=user_content,
                store=self.store,
            )
            raw_text = (getattr(resp, "output_text", "") or "").strip()
            if raw_text:
                return DirectorScript.model_validate_json(self._extract_json_object(raw_text))
        except (PermissionDeniedError, AuthenticationError):
            raise
        except Exception as exc:
            errors.append(str(exc))
        return None

    async def _try_chat_completions_api(
        self,
        client: Any,
        system_prompt: str,
        user_content: str,
        errors: list[str],
    ) -> DirectorScript | None:
        from openai import AuthenticationError, PermissionDeniedError

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        temp_kwargs: dict[str, Any] = {} if self._is_reasoning_or_nextgen_model else {"temperature": 0.3}

        try:
            completion = await client.beta.chat.completions.parse(
                model=self.model,
                messages=messages,  # type: ignore[arg-type]
                response_format=DirectorScript,
                **temp_kwargs,
            )
            parsed = completion.choices[0].message.parsed
            if parsed is not None:
                return parsed
        except (PermissionDeniedError, AuthenticationError):
            raise
        except Exception as exc:
            errors.append(str(exc))

        try:
            raw_completion = await client.chat.completions.create(
                model=self.model,
                messages=messages,  # type: ignore[arg-type]
                response_format={"type": "json_object"},
                **temp_kwargs,
            )
            content = (raw_completion.choices[0].message.content or "").strip()
            if content:
                return DirectorScript.model_validate_json(self._extract_json_object(content))
        except (PermissionDeniedError, AuthenticationError):
            raise
        except Exception as exc:
            errors.append(str(exc))
        return None

    @staticmethod
    def _extract_json_object(raw_text: str) -> str:
        cleaned = raw_text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return cleaned[start : end + 1]
        return cleaned

    def _build_system_prompt(
        self,
        catalog: dict[str, list[str]],
        meme_images: list[str],
        auto_meme_count: int,
    ) -> str:
        memes_str = ", ".join(f'"{m}"' for m in catalog["memes"])
        trans_str = ", ".join(f'"{t}"' for t in catalog["transitions"])
        imgs_str = ", ".join(f'"{im}"' for im in meme_images)
        return (
            "Bạn là Đạo diễn Âm thanh & Kịch bản TikTok 'Brainrot' chuyên nghiệp.\n"
            "Nhiệm vụ: Chuyển bài đăng gốc và bình luận Threads thành kịch bản JSON bắt nhịp hài chuẩn triệu view.\n\n"
            "QUY TẮC VÀNG:\n"
            f"1. Kho Meme SFX: [\"none\", {memes_str}]. KHÔNG lặp cùng 1 tiếng meme 2 cảnh liên tiếp.\n"
            f"2. Kho Hình Meme Phản Ứng (`meme_image`): [\"none\", {imgs_str}]. "
            f"Chỉ chọn đúng {auto_meme_count} cảnh đắt giá nhất trong video để chèn `meme_image` (ví dụ 'meme-shocked-guy.jpg' khi sốc/tiền khủng, "
            "'meme-cat-huh.jpg' khi ngơ ngác, 'meme-laughing-leo.jpg' khi cà khịa, 'meme-absolute-cinema.png' khi quá đỉnh); các cảnh còn lại để 'none'.\n"
            f"3. Kho Transition SFX: [{trans_str}].\n"
            "4. `text_to_read`: Đổi mọi con số, tiền tệ, viết tắt sang chữ tiếng Việt trôi chảy; xóa sạch emoji.\n"
            "5. Trả về JSON hợp lệ chứa `scenes` và `tiktok_caption`."
        )

    def _post_validate_and_align(
        self,
        script: DirectorScript,
        scraped_items: list[dict[str, Any]],
        catalog: dict[str, list[str]],
        meme_images: list[str],
    ) -> dict[str, Any]:
        valid_all = set(catalog["all"])
        valid_imgs = set(meme_images)
        transitions = catalog["transitions"] or ["trans-whoosh-fast.wav"]
        aligned_scenes: list[dict[str, Any]] = []
        prev_meme = ""

        for idx, item in enumerate(scraped_items):
            has_media = bool(item.get("has_media", False))
            auto_hold = float(item.get("reading_hold_sec", 0.0))

            if idx < len(script.scenes):
                sc = script.scenes[idx]
                meme = Path(sc.meme_sfx).name if sc.meme_sfx and sc.meme_sfx.lower() != "none" else "none"
                if meme != "none" and meme not in valid_all:
                    meme = "none"
                if meme != "none" and meme == prev_meme:
                    meme = "none" if idx < len(scraped_items) - 1 else meme

                m_img = Path(sc.meme_image).name if sc.meme_image and sc.meme_image.lower() != "none" else "none"
                if m_img != "none" and m_img not in valid_imgs:
                    m_img = "none"

                trans = Path(sc.transition_sfx).name if sc.transition_sfx else transitions[idx % len(transitions)]
                if trans not in valid_all:
                    trans = transitions[idx % len(transitions)]

                hold_sec = max(auto_hold, float(sc.reading_hold_sec)) if has_media else float(sc.reading_hold_sec)
                clean_text = sc.text_to_read.strip() or self.normalize_vietnamese_for_tts(item["text"])
            else:
                clean_text = self.normalize_vietnamese_for_tts(item["text"])
                meme = "none"
                m_img = "none"
                trans = transitions[idx % len(transitions)]
                hold_sec = auto_hold

            if meme != "none":
                prev_meme = meme

            aligned_scenes.append(
                {
                    "text_to_read": clean_text,
                    "image_to_show": item["img_path"],
                    "post_video": item.get("post_video", ""),
                    "meme_sfx": meme,
                    "meme_image": m_img,
                    "meme_image_duration_sec": 1.45,
                    "transition_sfx": trans,
                    "has_media": has_media,
                    "reading_hold_sec": round(hold_sec, 2),
                    "like_count": int(item.get("like_count", 0)),
                    "quality_score": float(item.get("quality_score", 0.0)),
                    "author": str(item.get("author", "")),
                }
            )

        return {
            "scenes": aligned_scenes,
            "tiktok_caption": script.tiktok_caption.strip(),
        }

    @staticmethod
    def normalize_vietnamese_for_tts(text: str, tiktok_safe: bool = True) -> str:
        """Convert Vietnamese GenZ abbreviations, typos, misspellings & numbers into clean TTS text."""
        return VietnameseTextNormalizer.normalize(text, tiktok_safe=tiktok_safe)

    def _select_contextual_meme(
        self,
        raw_text: str,
        scene_idx: int,
        total_scenes: int,
        has_media: bool,
        memes_pool: list[str],
        used_memes: set[str],
    ) -> str:
        """Select varied comedic meme SFX leveraging expanded 23-track library without repetition."""
        if not memes_pool:
            return "none"

        def _find_best(candidates: tuple[str, ...]) -> str | None:
            for stem in candidates:
                for m in memes_pool:
                    if stem in m.lower() and m not in used_memes:
                        return m
            if scene_idx == total_scenes - 1:
                for stem in candidates:
                    for m in memes_pool:
                        if stem in m.lower():
                            return m
            return None

        t_low = raw_text.lower()
        is_first = scene_idx == 0
        is_last = scene_idx == (total_scenes - 1)

        if is_first:
            if has_media:
                if any(w in t_low for w in ("peak", "khoe", "đỉnh", "xịn")):
                    return _find_best(("anime-wow", "huh", "ding-sound")) or "none"
                if "?" in t_low or any(w in t_low for w in ("ủa", "sao", "hả", "chưa")):
                    return _find_best(("huh", "record-scratch", "ding-sound")) or "none"
                if any(w in t_low for w in ("kh chịu", "không chịu", "ế", "trung bình", "bất lực", "nhập viện")):
                    return _find_best(("vine-boom", "taco-bell-bong", "bruh")) or "none"
                return _find_best(("ding-sound", "huh", "vine-boom")) or "none"
            if "?" in t_low or any(w in t_low for w in ("ủa", "sốc", "ảo")):
                return _find_best(("huh", "record-scratch")) or "none"
            return "none"

        roast_savage = (
            "đ ai yêu", "đếch ai", "tệ hơn", "ảo tưởng", "tỉnh lại", "cút",
            "sát thương", "mạng", "gêm 1 mạng", "nhập viện", "đền", "💀",
        )
        shock_money_name = (
            "triệu", "tỷ", "bồi thường", "cụ về", "nguyễn bỉnh khiêm", "tôn nữ",
            "tiểu thư", "sốc", "chấn động", "hả", "gấp đôi", "double",
        )
        awkward_fail = (
            "quê", "vô tri", "tính sau", "trầm cảm", "bất lực", "chán", "khổ", "áp lực", "hề", "tự hủy",
        )
        sad_cry = ("khóc", "buồn", "thương", "tủi", "cô đơn", "😭", ":((")
        flirt_flex = ("thích trai", "đẹp trai", "xinh", "mê", "cưới", "peak", "đỉnh", "mượt")
        confused_cues = ("hóa ra", "ủa", "là sao", "ý là", "sao lại", "gần giống", "?")
        agree_cues = ("chuẩn", "đúng", "chính xác", "hợp lý", "10 điểm", "miễn chê")

        chosen: str | None = None
        if any(w in t_low for w in roast_savage):
            chosen = _find_best(("emotional-damage", "taco-bell-bong", "vine-boom", "undertaker-bell", "get-out"))
        elif any(w in t_low for w in shock_money_name):
            chosen = _find_best(("what-da-hell", "vine-boom", "taco-bell-bong", "anime-wow", "boom"))
        elif any(w in t_low for w in confused_cues):
            chosen = _find_best(("huh", "what-da-hell", "record-scratch"))
        elif any(w in t_low for w in awkward_fail):
            chosen = _find_best(("spongebob-fail", "bruh", "cricket-awkward", "fahh"))
        elif any(w in t_low for w in sad_cry):
            chosen = _find_best(("sad-violin", "spongebob-fail", "bruh"))
        elif any(w in t_low for w in flirt_flex):
            chosen = _find_best(("anime-wow", "rizz", "ding-sound"))
        elif any(w in t_low for w in agree_cues):
            chosen = _find_best(("correct", "ding-sound", "popl"))

        if is_last and chosen is None:
            if "=))" in t_low or ":))" in t_low or "haha" in t_low or "cười" in t_low:
                chosen = _find_best(("laugh-wheeze", "cat-laughing", "taco-bell-bong", "vine-boom"))
            else:
                chosen = _find_best(("undertaker-bell", "taco-bell-bong", "vine-boom", "emotional-damage", "bruh"))

        return chosen or "none"

    def _assign_reaction_meme_cutaways(
        self,
        scenes: list[dict[str, Any]],
        raw_items: list[dict[str, Any]],
        meme_images: list[str],
        auto_meme_count: int,
        active_count: int,
    ) -> None:
        """Automatically attach 1-2 fitting Reaction Meme Images to the punchiest active scenes!"""
        if auto_meme_count <= 0 or not meme_images or active_count <= 0:
            return

        # Với video ngắn (<= 3 cảnh) chỉ chèn 1 hình meme; video 4+ cảnh chèn tối đa auto_meme_count (mặc định 2)
        target_memes = min(auto_meme_count, 1 if active_count <= 3 else auto_meme_count, max(1, active_count - 1))

        def _pick_img(preferred: tuple[str, ...], used: set[str]) -> str | None:
            for name in preferred:
                if name in meme_images and name not in used:
                    return name
            for name in meme_images:
                if name not in used:
                    return name
            return meme_images[0] if meme_images else None

        # Chấm điểm độ "đắt" để chèn hình Meme phản ứng cho các cảnh từ Cảnh #2..active_count
        cand_indices: list[tuple[float, int]] = []
        for idx in range(1, min(active_count, len(scenes))):
            sc = scenes[idx]
            raw = raw_items[idx] if idx < len(raw_items) else {}
            q_score = float(raw.get("quality_score") or 100.0)
            has_sfx = sc.get("meme_sfx", "none") != "none"
            # Ưu tiên cảnh giữa cao trào (idx >= 1) và cảnh chốt hạ cuối
            pos_bonus = 55.0 if idx == active_count - 1 else (40.0 if idx == max(1, active_count // 2) else 15.0)
            sfx_bonus = 45.0 if has_sfx else 0.0
            cand_indices.append((q_score + pos_bonus + sfx_bonus, idx))

        cand_indices.sort(key=lambda pair: pair[0], reverse=True)

        chosen_indices: list[int] = []
        for _, idx in cand_indices:
            if len(chosen_indices) >= target_memes:
                break
            # Nếu video đủ dài (>= 5 cảnh), tránh đặt 2 hình meme sát vách nhau để nhịp thở tự nhiên như vid mẫu!
            if active_count >= 5 and any(abs(idx - prev_i) == 1 for prev_i in chosen_indices):
                continue
            chosen_indices.append(idx)

        if len(chosen_indices) < target_memes:
            for _, idx in cand_indices:
                if len(chosen_indices) >= target_memes:
                    break
                if idx not in chosen_indices:
                    chosen_indices.append(idx)

        used_imgs: set[str] = set()
        memes_sfx_pool = self.discover_sfx_catalog()["memes"]

        for idx in sorted(chosen_indices):
            sc = scenes[idx]
            raw_txt = f"{raw_items[idx].get('text', '')} {raw_items[idx].get('ocr_text', '')}".lower()
            cur_sfx = str(sc.get("meme_sfx") or "none").lower()

            if any(k in raw_txt for k in ("triệu", "tỷ", "bồi thường", "nhập viện", "sốc", "chấn động", "cụ ", "350", "500")) or "what-da-hell" in cur_sfx:
                img_pick = _pick_img(("meme-shocked-guy.jpg", "meme-surprised-pikachu.jpg"), used_imgs)
                sfx_fallback = ("what-da-hell.mp3", "vine-boom.mp3", "taco-bell-bong.mp3")
            elif any(k in raw_txt for k in ("peak", "đỉnh", "tôn nữ", "tiểu thư", "miễn chê", "xịn")) or "anime-wow" in cur_sfx:
                img_pick = _pick_img(("meme-absolute-cinema.png", "meme-shocked-guy.jpg", "meme-laughing-leo.jpg"), used_imgs)
                sfx_fallback = ("anime-wow.mp3", "vine-boom.mp3", "boom.mp3")
            elif any(k in raw_txt for k in ("ủa", "gần giống", "hóa ra", "là sao", "?")) or "huh" in cur_sfx:
                img_pick = _pick_img(("meme-cat-huh.jpg", "meme-cat-confused.jpg", "meme-side-eye.jpg"), used_imgs)
                sfx_fallback = ("huh.mp3", "what-da-hell.mp3")
            elif any(k in raw_txt for k in ("đ ai yêu", "ế", "gêm 1 mạng", "để ý mạng", "cà khịa", "=))", ":))")) or "emotional" in cur_sfx or "laugh" in cur_sfx:
                img_pick = _pick_img(("meme-laughing-leo.jpg", "meme-evil-smile.jpg", "meme-waiting-skeleton.jpg"), used_imgs)
                sfx_fallback = ("emotional-damage.mp3", "laugh-wheeze.mp3", "cat-laughing.mp3")
            elif any(k in raw_txt for k in ("quê", "vô tri", "tự hủy", "hề", "tính sau")) or "spongebob" in cur_sfx:
                img_pick = _pick_img(("meme-monkey-awkward.jpg", "meme-clown-makeup.jpg", "meme-pain-smile.jpg"), used_imgs)
                sfx_fallback = ("spongebob-fail.mp3", "bruh.mp3")
            elif any(k in raw_txt for k in ("khóc", "buồn", "trầm cảm", "😭")) or "violin" in cur_sfx:
                img_pick = _pick_img(("meme-crying-cat.jpg", "meme-sad-lonely.jpg"), used_imgs)
                sfx_fallback = ("sad-violin.mp3", "spongebob-fail.mp3")
            elif any(k in raw_txt for k in ("bác sĩ", "gấp đôi", "double", "tính toán")):
                img_pick = _pick_img(("meme-roll-safe-iq.jpg", "meme-shocked-guy.jpg"), used_imgs)
                sfx_fallback = ("taco-bell-bong.mp3", "rizz.mp3")
            else:
                img_pick = _pick_img(("meme-shocked-guy.jpg", "meme-side-eye.jpg", "meme-cat-huh.jpg", "meme-laughing-leo.jpg"), used_imgs)
                sfx_fallback = ("vine-boom.mp3", "what-da-hell.mp3", "taco-bell-bong.mp3")

            if img_pick:
                sc["meme_image"] = img_pick
                sc["meme_image_duration_sec"] = 1.50
                used_imgs.add(img_pick)
                # Đảm bảo cảnh có Hình Meme luôn đi kèm 1 tiếng Meme SFX ăn khớp 100%!
                if sc.get("meme_sfx", "none") == "none":
                    for cand_s in sfx_fallback:
                        if cand_s in memes_sfx_pool:
                            sc["meme_sfx"] = cand_s
                            break

    async def build_smart_local_script(
        self,
        scraped_items: list[dict[str, Any]],
        read_ocr_aloud: bool = True,
        auto_meme_count: int = 2,
        active_scene_count: int | None = None,
        tiktok_safe: bool = True,
    ) -> dict[str, Any]:
        """Context-aware Vietnamese script, OCR reader, SFX & 1-2 Meme Cutaway Director."""
        catalog = self.discover_sfx_catalog()
        transitions = catalog["transitions"]
        memes_pool = catalog["memes"]
        meme_images = self.discover_meme_images()

        preferred_trans_order = [
            "trans-swoosh-deep.wav",
            "trans-whoosh-fast.wav",
            "trans-whip-snap.wav",
            "trans-pop-bubble.wav",
            "trans-page-flip.wav",
        ]
        ordered_trans = [t for t in preferred_trans_order if t in transitions] or transitions

        scenes: list[dict[str, Any]] = []
        used_memes: set[str] = set()
        total = len(scraped_items)
        effective_active = min(total, active_scene_count) if active_scene_count else total

        for idx, item in enumerate(scraped_items):
            has_media = bool(item.get("has_media", False))
            raw_caption = str(item.get("text") or "")
            raw_ocr = str(item.get("ocr_text") or "").strip()

            norm_caption = self.normalize_vietnamese_for_tts(raw_caption, tiktok_safe=tiktok_safe)
            norm_ocr = self.normalize_vietnamese_for_tts(raw_ocr, tiktok_safe=tiktok_safe) if raw_ocr else ""

            if read_ocr_aloud and norm_ocr:
                if norm_caption and norm_caption.lower() not in (
                    "xem ảnh này đi mọi người ơi",
                    "nhìn quả ảnh này đi mọi người",
                ):
                    combined_tts = f"{norm_caption}. {norm_ocr}"
                else:
                    combined_tts = norm_ocr
                hold_sec = 0.85
            else:
                combined_tts = norm_caption
                hold_sec = float(item.get("reading_hold_sec", 0.0))

            combined_emotion_source = f"{raw_caption} {raw_ocr}".strip()
            meme_choice = self._select_contextual_meme(
                raw_text=combined_emotion_source,
                scene_idx=idx if idx < effective_active else 1,
                total_scenes=effective_active,
                has_media=has_media,
                memes_pool=memes_pool,
                used_memes=used_memes if idx < effective_active else set(),
            )
            if idx < effective_active and meme_choice != "none":
                used_memes.add(meme_choice)

            if idx == effective_active - 2 and "trans-riser-mini.wav" in transitions:
                trans_choice = "trans-riser-mini.wav"
            else:
                trans_choice = ordered_trans[idx % len(ordered_trans)] if ordered_trans else "trans-whoosh-fast.wav"

            scenes.append(
                {
                    "text_to_read": combined_tts,
                    "caption_tts": norm_caption,
                    "ocr_text": norm_ocr,
                    "raw_ocr_text": raw_ocr,
                    "image_to_show": item["img_path"],
                    "post_video": item.get("post_video", ""),
                    "meme_sfx": meme_choice,
                    "meme_image": "none",
                    "meme_image_duration_sec": 1.45,
                    "transition_sfx": trans_choice,
                    "has_media": has_media,
                    "reading_hold_sec": hold_sec,
                    "like_count": int(item.get("like_count", 0)),
                    "quality_score": float(item.get("quality_score", 0.0)),
                    "author": str(item.get("author", "")),
                    "is_author_reply": bool(item.get("is_author_reply", False)),
                    "scene_type": str(item.get("type") or ("main" if idx == 0 else "comment")),
                    "raw_original_text": raw_caption,
                }
            )

        # Tự động phân vai 8 giọng nhân vật Việt + cảm xúc riêng cho từng bình luận (không trùng giọng liền kề!)
        cast_active = TTSGenerator.cast_voices_for_scenes(scenes[:effective_active], force_reassign=True)
        cast_reserve = TTSGenerator.cast_voices_for_scenes(scenes[effective_active:], force_reassign=True) if effective_active < len(scenes) else []
        scenes = cast_active + cast_reserve

        # Gắn tự động 1-2 Hình Meme phản ứng (như Shocked Guy / Huh Cat / Absolute Cinema) vào đúng cảnh cao trào!
        self._assign_reaction_meme_cutaways(
            scenes=scenes,
            raw_items=scraped_items,
            meme_images=meme_images,
            auto_meme_count=auto_meme_count,
            active_count=effective_active,
        )

        lead_preview = re.sub(r"\s+", " ", scraped_items[0]["text"]).strip()[:75]
        variants = [
            f"{lead_preview} 😭💀 #threads #brainrot #xuhuong #CapCut #haihuoc",
            f"Đọc tới bình luận cuối mà xỉu ngang luôn á trời 💀😂 ({lead_preview[:45]}...) #threads #drama #xuhuong #fyp",
            f"Cư dân Threads không bao giờ làm tôi thất vọng 😭🔥 #threadsvietnam #xuhuong #tramhongchuyen #haihuoc",
        ]
        return {
            "scenes": scenes,
            "tiktok_caption": variants[0],
            "caption_variants": variants,
        }

    def remix_existing_scenes(
        self,
        scenes: list[dict[str, Any]],
        auto_meme_count: int = 2,
    ) -> list[dict[str, Any]]:
        """Re-direct `meme_sfx`, `meme_image` & `transition_sfx` on edited Studio scenes without touching text!"""
        if not scenes:
            return []
        catalog = self.discover_sfx_catalog()
        transitions = catalog["transitions"]
        memes_pool = catalog["memes"]
        meme_images = self.discover_meme_images()

        preferred_trans_order = [
            "trans-swoosh-deep.wav",
            "trans-whoosh-fast.wav",
            "trans-whip-snap.wav",
            "trans-pop-bubble.wav",
            "trans-page-flip.wav",
        ]
        ordered_trans = [t for t in preferred_trans_order if t in transitions] or transitions
        used_memes: set[str] = set()
        total = len(scenes)

        remixed: list[dict[str, Any]] = []
        raw_proxies: list[dict[str, Any]] = []

        for idx, sc in enumerate(scenes):
            cp = dict(sc)
            is_outro = "theo dõi kênh" in str(cp.get("text_to_read") or "").lower() or "follow kênh" in str(cp.get("text_to_read") or "").lower()
            src_txt = f"{cp.get('raw_original_text') or ''} {cp.get('text_to_read') or ''} {cp.get('ocr_text') or ''}".strip()

            if is_outro:
                cp["meme_sfx"] = "ding-sound.mp3" if "ding-sound.mp3" in memes_pool else "none"
                cp["meme_image"] = "none"
            else:
                m_sfx = self._select_contextual_meme(
                    raw_text=src_txt,
                    scene_idx=idx,
                    total_scenes=total,
                    has_media=bool(cp.get("has_media")),
                    memes_pool=memes_pool,
                    used_memes=used_memes,
                )
                if m_sfx != "none":
                    used_memes.add(m_sfx)
                cp["meme_sfx"] = m_sfx
                cp["meme_image"] = "none"

            if idx == total - 2 and "trans-riser-mini.wav" in transitions:
                cp["transition_sfx"] = "trans-riser-mini.wav"
            else:
                cp["transition_sfx"] = ordered_trans[idx % len(ordered_trans)] if ordered_trans else "trans-whoosh-fast.wav"

            remixed.append(cp)
            raw_proxies.append(
                {
                    "text": src_txt,
                    "ocr_text": cp.get("ocr_text", ""),
                    "quality_score": 0.0 if is_outro else float(cp.get("quality_score") or (180.0 + idx * 10)),
                }
            )

        non_outro_count = total - 1 if (total > 1 and raw_proxies[-1]["quality_score"] == 0.0) else total
        self._assign_reaction_meme_cutaways(
            scenes=remixed,
            raw_items=raw_proxies,
            meme_images=meme_images,
            auto_meme_count=auto_meme_count,
            active_count=non_outro_count,
        )
        remixed = TTSGenerator.cast_voices_for_scenes(remixed, force_reassign=True)
        return remixed

    async def build_mock_script(self, scraped_items: list[dict[str, Any]]) -> dict[str, Any]:
        """Alias used by --mock mode."""
        return await self.build_smart_local_script(scraped_items)

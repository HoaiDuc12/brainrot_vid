"""Vietnamese & English Image Content OCR Engine (OpenCV + Tesseract) for Threads Media."""

from __future__ import annotations

import logging
import os
import re
import shutil
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)


def _resolve_tesseract_binary() -> str | None:
    """Locate tesseract executable across PATH and standard Windows install locations."""
    found = shutil.which("tesseract")
    if found:
        return found

    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path("C:/Program Files/Tesseract-OCR/tesseract.exe"),
        Path("C:/Program Files (x86)/Tesseract-OCR/tesseract.exe"),
    ]
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "Tesseract-OCR" / "tesseract.exe")

    for c in candidates:
        if c.exists():
            return str(c)
    return None


class ImageContentOCR:
    """Extracts clean dialogue/names from attached screenshots (chat, CCCD/VNeID, notes) while ignoring noise."""

    # Các dòng rác thanh trạng thái điện thoại, giao diện Messenger/Zalo & nhãn mẫu thẻ CCCD/VNeID cần lọc bỏ
    CHAT_UI_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
        re.compile(r"^[\d:\s./%+-]+$"),
        re.compile(r"^(4G|5G|LTE|Wi-?Fi|Viettel|Mobifone|Vinaphone)\b", re.IGNORECASE),
        re.compile(
            r"^(Đang hoạt động|Hoạt động .* trước|Đã xem.*|Đã gửi|Đã nhận|"
            r"Nhắn tin\.{0,3}|Nhập tin nhắn\.{0,3}|Aa|Gửi|Trả lời|Thu hồi|"
            r"Hôm nay.*|Hôm qua.*|Thứ [2-7].*|Chủ nhật.*)$",
            re.IGNORECASE,
        ),
        re.compile(
            r"^(CỘNG HÒA XÃ HỘI.*|Độc lập.*Hạnh phúc.*|CĂN CƯỚC CÔNG DÂN|"
            r"CITIZEN IDENTITY CARD|SOCIALIST REPUBLIC.*|Định danh mức \d.*|"
            r"Có giá trị đến.*|Date of expiry.*|Đặc điểm nhận dạng.*)$",
            re.IGNORECASE,
        ),
    )

    # Nhãn tiêu đề trường thông tin trên CCCD/VNeID nằm cùng dòng hoặc trước tên thật
    INLINE_FORM_LABEL_PATTERNS: tuple[re.Pattern[str], ...] = (
        re.compile(
            r"(H[oọp],?\s*ch[ữư]\s*đ[ệe]m.*?t[êe]n(\s*khai\s*sinh)?|chit\s*d.*?khai\s*sinh|"
            r"H[oọp]\s*v[aà]\s*t[êe]n|Full\s*name|"
            r"Ng[aà]y,?\s*th[aá]ng,?\s*n[aă]m(\s*s[iỉ]nh?)?.*|th[aá]ng,?\s*n[aă]m(\s*sinh)?|"
            r"Date\s*of\s*\w*|(Nam\s+|Nữ\s+)?Qu[oốé]c\s*t[iị]ch[^.]*|Natior\w*|"
            r"Gi[oớ]i\s*(t[ií]nh\s*)?(Nam|Nữ)?[^.]*|Sex\s*(Nam|Nữ)?|"
            r"Qu[êe]\s*qu[aá]n|Place\s*of\s*\w*|N[ơo]i\s*thư[ờo]ng\s*tr[úu]|"
            r"Số\s*/?\s*No\.?|Đ[ịi]nh\s*danh\s*m[ứư]c\s*\d)\s*[:/.\-“\"'!]*",
            re.IGNORECASE,
        ),
        re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b"),
    )

    def __init__(self, min_word_conf: float = 46.0) -> None:
        self.min_word_conf = min_word_conf
        self.tesseract_exe = _resolve_tesseract_binary()
        self._available = False

        if self.tesseract_exe:
            try:
                import pytesseract

                pytesseract.pytesseract.tesseract_cmd = self.tesseract_exe
                self._available = True
            except ImportError:
                logger.warning("Chưa cài thư viện pytesseract -> tắt tính năng OCR ảnh.")
        else:
            logger.warning("Không tìm thấy bộ nhận diện chữ Tesseract-OCR trên máy.")

    @property
    def is_available(self) -> bool:
        return self._available

    def extract_from_media_images(
        self,
        media_image_paths: list[Path],
        caption_text: str = "",
    ) -> str:
        """Extract clean text from direct screenshots of attached `<img>` elements."""
        if not self._available or not media_image_paths:
            return ""

        collected_blocks: list[str] = []
        for img_path in media_image_paths:
            if not img_path.exists():
                continue
            txt = self._ocr_single_image(img_path, caption_text=caption_text, crop_card_header=False)
            if txt:
                collected_blocks.append(txt)

        return ". ".join(collected_blocks).strip()

    def extract_from_full_card_screenshot(
        self,
        card_img_path: Path,
        caption_text: str = "",
    ) -> str:
        """Fallback/Rescan OCR directly from a full Threads card PNG (cropping header & footer)."""
        if not self._available or not card_img_path.exists():
            return ""
        return self._ocr_single_image(card_img_path, caption_text=caption_text, crop_card_header=True)

    def _ocr_single_image(
        self,
        img_path: Path,
        caption_text: str = "",
        crop_card_header: bool = False,
    ) -> str:
        import pytesseract
        from pytesseract import Output

        try:
            with Image.open(img_path) as pil_im:
                rgb = np.asarray(pil_im.convert("RGB"))
        except Exception as exc:
            logger.debug("Không mở được ảnh để OCR (%s): %s", img_path, exc)
            return ""

        h, w, _ = rgb.shape
        if h < 55 or w < 90:
            return ""

        if crop_card_header and h > 260:
            rgb = rgb[int(h * 0.16) : int(h * 0.93), int(w * 0.04) : int(w * 0.96)]
            h, w, _ = rgb.shape

        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

        if w < 1400:
            scale = min(2.4, 1500.0 / float(w))
            gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

        clahe = cv2.createCLAHE(clipLimit=1.4, tileGridSize=(8, 8))
        light_variant = gray if np.mean(gray) > 165 else clahe.apply(gray)
        dark_inverted_variant = 255 - gray

        mean_lum = float(np.mean(gray))
        ordered_variants = (
            [dark_inverted_variant, light_variant]
            if mean_lum < 125.0
            else [light_variant, dark_inverted_variant]
        )

        best_lines: list[str] = []
        best_score: float = 0.0

        for idx, proc_img in enumerate(ordered_variants):
            try:
                data = pytesseract.image_to_data(
                    proc_img,
                    lang="vie+eng",
                    config="--oem 3 --psm 6",
                    output_type=Output.DICT,
                )
                lines, score = self._reconstruct_clean_lines(data, caption_text)
                if score > best_score:
                    best_score = score
                    best_lines = lines
                if idx == 0 and best_score >= 360.0 and len(best_lines) >= 2:
                    break
            except Exception as exc:
                logger.debug("Lỗi lượt quét Tesseract: %s", exc)

        if not best_lines:
            return ""

        joined = ". ".join(best_lines)
        joined = re.sub(r"\.\.+", ".", joined).strip(" .,-:/")
        # Chặn ảo giác OCR trên ảnh chụp đồ vật/đá quý/mèo (chứa ký tự lạ ñ, ß, § hoặc điểm trung bình thấp)
        if re.search(r"[ñÑß§¤¢£¥©®™]", joined):
            return ""
        words = re.findall(r"[A-Za-zÀ-ỹ]{2,}", joined)
        avg_conf = best_score / float(max(1, len(words)))
        if len(words) < 1 or avg_conf < 58.0 or (len(words) == 1 and best_score < 82.0) or (len(words) == 2 and best_score < 125.0):
            return ""

        logger.info("OCR phát hiện chữ trong ảnh (%s): %.80s...", img_path.name, joined)
        return joined

    def _reconstruct_clean_lines(
        self,
        ocr_data: dict[str, list[Any]],
        caption_text: str,
    ) -> tuple[list[str], float]:
        """Filter OCR tokens by confidence >= min_word_conf and group into clean dialogue/name lines."""
        n = len(ocr_data.get("text", []))
        line_buckets: dict[tuple[int, int, int], list[str]] = {}
        conf_sum = 0.0

        for i in range(n):
            raw_word = str(ocr_data["text"][i] or "").strip()
            if not raw_word:
                continue
            try:
                conf = float(ocr_data["conf"][i])
            except (ValueError, TypeError):
                conf = -1.0

            if conf < self.min_word_conf:
                continue

            cleaned_tok = re.sub(r"^[|~_<>«»•·\-=+*:/]+|[|~_<>«»•·\-=+*:/]+$", "", raw_word).strip()
            if not cleaned_tok:
                continue
            if len(cleaned_tok) == 1 and not re.match(r"[0-9aAeEiIoOuUyYà-ỹÀ-Ỹ]", cleaned_tok):
                continue

            key = (
                int(ocr_data["block_num"][i]),
                int(ocr_data["par_num"][i]),
                int(ocr_data["line_num"][i]),
            )
            line_buckets.setdefault(key, []).append(cleaned_tok)
            conf_sum += conf

        norm_caption = re.sub(r"\s+", " ", caption_text.lower()).strip()
        final_lines: list[str] = []

        for tokens in line_buckets.values():
            line_str = " ".join(tokens).strip()
            for form_pat in self.INLINE_FORM_LABEL_PATTERNS:
                line_str = form_pat.sub("", line_str).strip(" :/-.,|")

            # Bỏ từ lẻ "Nam" / "Nữ" sót lại từ trường Giới tính CCCD
            if re.match(r"^(Nam|Nữ|NỮ|NAM)$", line_str):
                continue
            if len(line_str) < 3:
                continue
            if not re.search(r"[A-Za-zÀ-ỹ]{2,}", line_str):
                continue
            if any(pat.match(line_str) for pat in self.CHAT_UI_NOISE_PATTERNS):
                continue

            if norm_caption and len(norm_caption) >= 6:
                line_low = line_str.lower()
                if line_low in norm_caption:
                    continue
                if SequenceMatcher(None, line_low, norm_caption).ratio() > 0.80:
                    continue

            final_lines.append(line_str)

        return final_lines, conf_sum

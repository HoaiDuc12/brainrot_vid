"""Deep Async Playwright Threads Scraper with Exact Like Extraction, Sub-Reply Isolation & Likes-First Ranking."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
from PIL import Image
from playwright.async_api import (
    Browser,
    BrowserContext,
    ElementHandle,
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from core.post_video import download_attachment
from core.image_ocr import ImageContentOCR

from .card_layout import card_font, wrap_card_text

logger = logging.getLogger(__name__)


class ThreadScraperError(RuntimeError):
    """Raised when scraping a Threads URL fails."""


class ThreadScraper:
    """Smoothly harvests virtualized Threads comments, stops at 'Related threads', and ranks high-like gems first."""

    CANDIDATE_SELECTORS: tuple[str, ...] = (
        'div[data-pressable-container="true"]',
        '[role="article"]',
        "article",
    )

    UI_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
        re.compile(r"^\d+\s*(s|m|h|d|w|giây|phút|giờ|ngày|tuần)$", re.IGNORECASE),
        re.compile(r"^\d{1,2}[/-]\d{1,2}([/-]\d{2,4})?$"),
        re.compile(r"^[\d.,]+\s*(K|M|B|N|Tr|tr|nghìn|triệu)?$", re.IGNORECASE),
        re.compile(r"^[·•|]+$"),
        re.compile(
            r"^(Translate|See translation|Dịch|Xem bản dịch|Reply|Trả lời|"
            r"Verified|Đã xác minh|Author|Tác giả|Follow|Theo dõi|"
            r"Pinned|Đã ghim|View activity|Xem hoạt động|More|Xem thêm|"
            r"Đã chỉnh sửa|Edited|Hiển thị phản hồi|View replies|View \d+ repl.*)$",
            re.IGNORECASE,
        ),
    )

    SPAM_COMMENT_PATTERNS: tuple[re.Pattern[str], ...] = (
        re.compile(
            r"(xin\s*(phép\s*|được\s*)?ké\s+(shop|link|pass|bán)\b|"
            r"cho\s*(em|mình|shop|bé)\s*(xin\s*)?(phép\s*)?ké\s+(shop|link|bán|pass)|"
            r"góc\s*pass|cần\s*pass|thanh\s*lý|xả\s*kho|"
            r"hàng\s*có\s*sẵn|sẵn\s*hàng|nhận\s*order|tuyển\s*(sỉ|ctv|cộng\s*tác\s*viên)|"
            r"kiếm\s*thêm\s*thu\s*nhập|link\s*(mua\s*|sp\s*|sản\s*phẩm\s*)?(ở\s*|dưới\s*|trên\s*)?(bio|tiểu\s*sử|cmt|bình\s*luận)|"
            r"ghé\s*(bio|trang\s*cá\s*nhân|shop\s*em)|giỏ\s*hàng|mã\s*giảm\s*giá|freeship|"
            r"ib\s*(em\s*|mình\s*|shop\s*)?tư\s*vấn|inbox\s*tư\s*vấn|"
            r"shopee\.vn|s\.shopee|lazada|vt\.tiktok|beacons\.ai|linktr\.ee|zalo\.me)",
            re.IGNORECASE,
        ),
        re.compile(
            r"^(dạ\s+)?(bên\s+)?(em|mình|shop)\s+(có\s+bán|đang\s+có|chuyên\s+cung\s+cấp|vừa\s+về)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(hộp\s*đèn\s*ngủ|hoa\s*tulip|nước\s*hoa\s*chiết|quà\s*tặng\s*sinh\s*nhật|"
            r"chỉ\s*từ\s*\d+\s*[kc]|giá\s*hạt\s*dẻ|\b0[35789]\d{8}\b)",
            re.IGNORECASE,
        ),
    )

    PROMO_EMOJIS: frozenset[str] = frozenset("🌷🌸💐🛍️🛒📦💰💸🏷️🎀🧸🕯️💎💄👗👚👠")

    # Bước cuộn nhỏ 720px (<50% viewport 1500px) để React Virtualization KHÔNG BAO GIỜ nhảy cóc làm mất comment giữa chừng!
    DEPTH_PRESETS: dict[str, tuple[int, int]] = {
        "standard": (10, 24),
        "deep": (18, 42),
        "ultra": (28, 65),
    }

    def __init__(
        self,
        temp_dir: str | Path = "temp",
        max_comments: int = 5,
        headless: bool = True,
        timeout_ms: int = 38_000,
        color_scheme: str = "dark",
        scrape_depth: str = "deep",
    ) -> None:
        self.temp_dir = Path(temp_dir)
        self.max_comments = max_comments
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.color_scheme = color_scheme
        self.scrape_depth = scrape_depth if scrape_depth in self.DEPTH_PRESETS else "deep"
        self.ocr = ImageContentOCR()

    @staticmethod
    def validate_url(url: str) -> str:
        """Validate and strip tracking query parameters for cleaner Threads load."""
        cleaned = url.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"URL không hợp lệ (thiếu http/https): {url}")
        valid_hosts = ("threads.net", "www.threads.net", "threads.com", "www.threads.com")
        if not any(parsed.netloc.lower().endswith(h) for h in valid_hosts):
            raise ValueError(
                f"URL phải thuộc tên miền threads.net hoặc threads.com, nhận được: {parsed.netloc}"
            )
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"

    async def scrape(
        self,
        url: str,
        extra_reserve: int = 0,
        scrape_depth: str | None = None,
    ) -> list[dict[str, Any]]:
        """Smoothly harvest all real comments above 'Thread liên quan', rank by true Likes + Media, and OCR top picks."""
        target_url = self.validate_url(url)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        depth_key = (scrape_depth or self.scrape_depth or "deep").strip().lower()
        max_scroll_passes, harvest_comment_cap = self.DEPTH_PRESETS.get(depth_key, self.DEPTH_PRESETS["deep"])
        harvest_comment_cap = max(harvest_comment_cap, self.max_comments + max(0, extra_reserve))

        browser: Browser | None = None
        context: BrowserContext | None = None
        all_temp_crops: list[Path] = []

        try:
            async with async_playwright() as pw:
                logger.info(
                    "Khởi tạo Chromium cào chuẩn (chế độ=%s, tối đa %d ứng viên)...",
                    depth_key,
                    harvest_comment_cap,
                )
                browser = await pw.chromium.launch(
                    headless=self.headless,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                    ],
                )

                context = await browser.new_context(
                    viewport={"width": 660, "height": 1520},
                    device_scale_factor=2,
                    locale="vi-VN",
                    color_scheme=self.color_scheme,  # type: ignore[arg-type]
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/134.0.0.0 Safari/537.36"
                    ),
                )

                page = await context.new_page()
                logger.info("Đang truy cập bài đăng Threads: %s", target_url)
                await page.goto(
                    target_url,
                    wait_until="domcontentloaded",
                    timeout=self.timeout_ms,
                )

                matched_selector = await self._wait_for_post_containers(page)
                await self._remove_intrusive_overlays(page)

                main_item: dict[str, Any] | None = None
                comment_candidates: list[dict[str, Any]] = []
                seen_keys: set[str] = set()
                main_author_handle = ""
                stagnant_passes = 0
                reached_related_divider = False

                # GIAI ĐOẠN 1: Cuộn mịn từng nửa trang (720px) để bắt trọn 100% comment mà không bị React Virtualization xóa mất!
                for scroll_pass in range(max_scroll_passes):
                    await self._remove_intrusive_overlays(page)
                    cutoff_y = await self._find_related_threads_cutoff_y(page)
                    elements = await page.query_selector_all(matched_selector)
                    added_this_pass = 0

                    for handle in elements:
                        if len(comment_candidates) >= harvest_comment_cap and main_item is not None:
                            break

                        is_capturing_main = main_item is None
                        cand_idx = 0 if is_capturing_main else (len(comment_candidates) + 1)
                        extracted, hit_cutoff = await self._harvest_single_candidate(
                            handle=handle,
                            item_index=cand_idx,
                            is_main=is_capturing_main,
                            seen_keys=seen_keys,
                            main_author_handle=main_author_handle,
                            cutoff_abs_y=cutoff_y,
                            allow_sub_replies=False,
                            all_temp_crops=all_temp_crops,
                        )
                        if hit_cutoff and main_item is not None:
                            reached_related_divider = True
                            continue

                        if extracted is not None:
                            if is_capturing_main:
                                main_item = extracted
                                main_author_handle = str(extracted.get("author") or "")
                            else:
                                comment_candidates.append(extracted)
                                added_this_pass += 1

                    if (len(comment_candidates) >= harvest_comment_cap and main_item is not None) or (
                        reached_related_divider and added_this_pass == 0
                    ):
                        logger.info(
                            "Hoàn tất quét vùng bình luận chính thức (thu được %d ứng viên sạch).",
                            len(comment_candidates),
                        )
                        break

                    if scroll_pass >= 2 and added_this_pass == 0:
                        stagnant_passes += 1
                        if stagnant_passes >= 3:
                            break
                    else:
                        stagnant_passes = 0

                    if scroll_pass < max_scroll_passes - 1:
                        await self._unlock_and_scroll_down(page, dy=720)
                        await asyncio.sleep(0.52)

                if main_item is None:
                    raise ThreadScraperError(
                        "Đã tải trang nhưng không trích xuất được nội dung bài viết gốc."
                    )

                # GIAI ĐOẠN 2: Xếp hạng ưu tiên Lượt Tim Thật (Likes-First) + Khớp Ảnh + Sắp nhịp cao trào!
                selected_comments, reserve_comments = self._rank_and_sequence_comments(
                    main_item=main_item,
                    candidates=comment_candidates,
                    max_comments=self.max_comments,
                    max_reserve=max(extra_reserve, 22) if extra_reserve > 0 else 0,
                )

                final_list = [main_item, *selected_comments, *reserve_comments]

                # GIAI ĐOẠN 3: Quét OCR chữ Tiếng Việt cho bài gốc + cmt chính + tối đa 3 cmt ảnh dự phòng đầu (nhanh & mượt)
                ocr_media_budget = 3
                for idx, item in enumerate(final_list):
                    crop_files: list[Path] = item.pop("_crop_paths", [])
                    is_active = idx <= len(selected_comments)
                    should_run_ocr = bool(crop_files) and self.ocr.is_available and (is_active or ocr_media_budget > 0)

                    ocr_text = ""
                    if should_run_ocr:
                        if not is_active:
                            ocr_media_budget -= 1
                        ocr_text = await asyncio.to_thread(
                            self.ocr.extract_from_media_images,
                            crop_files,
                            item["text"],
                        )

                    has_text_img, hold_sec = await asyncio.to_thread(
                        self._estimate_reading_hold_sec,
                        Path(item["img_path"]),
                        item["text"],
                        int(item.get("media_count", 0)),
                        int(item.get("_max_media_h", 0)),
                    )
                    item.pop("_max_media_h", None)
                    item["ocr_text"] = ocr_text
                    item["has_text_in_image"] = bool(ocr_text) or has_text_img
                    item["reading_hold_sec"] = hold_sec

                logger.info(
                    "Đã thu hoạch %d bình luận thật -> Tuyển chọn Top %d bình luận nhiều tim & đắt giá nhất (+ %d dự phòng).",
                    len(comment_candidates),
                    len(selected_comments),
                    len(reserve_comments),
                )
                return final_list

        except PlaywrightTimeoutError as exc:
            logger.error("Quá thời gian chờ khi tải trang Threads: %s", exc)
            raise ThreadScraperError(
                f"Timeout ({self.timeout_ms}ms) khi truy cập {target_url}."
            ) from exc
        except PlaywrightError as exc:
            logger.error("Lỗi trình duyệt Playwright: %s", exc)
            raise ThreadScraperError(f"Lỗi Playwright khi cào dữ liệu: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, (ThreadScraperError, ValueError)):
                raise
            logger.exception("Lỗi không xác định trong ThreadScraper:")
            raise ThreadScraperError(f"Cào dữ liệu thất bại: {exc}") from exc
        finally:
            for cp in all_temp_crops:
                try:
                    if cp.exists():
                        cp.unlink()
                except OSError:
                    pass
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass

    async def _wait_for_post_containers(self, page: Any) -> str:
        combined = ", ".join(self.CANDIDATE_SELECTORS)
        await page.wait_for_selector(combined, state="visible", timeout=self.timeout_ms)
        await asyncio.sleep(1.3)

        for selector in self.CANDIDATE_SELECTORS:
            found = await page.query_selector_all(selector)
            if found:
                return selector
        return self.CANDIDATE_SELECTORS[0]

    async def _find_related_threads_cutoff_y(self, page: Any) -> float | None:
        """Detect the exact Y-coordinate of 'Thread liên quan' / 'Related threads' so unrelated posts are NEVER scraped!"""
        cutoff_js = """
        () => {
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let node;
            let minY = null;
            const re = /^(Thread liên quan|Bài viết liên quan|Related threads|More posts|Các thread khác|Hãy đăng nhập để xem thêm thread trả lời)/i;
            while ((node = walker.nextNode())) {
                const t = (node.nodeValue || '').trim();
                if (t && t.length <= 65 && re.test(t)) {
                    const p = node.parentElement;
                    if (p) {
                        const r = p.getBoundingClientRect();
                        if (r.height > 0) {
                            const absY = r.top + window.scrollY;
                            if (absY > 250 && (minY === null || absY < minY)) {
                                minY = absY;
                            }
                        }
                    }
                }
            }
            return minY;
        }
        """
        try:
            res = await page.evaluate(cutoff_js)
            return float(res) if res is not None else None
        except Exception:
            return None

    async def _unlock_and_scroll_down(self, page: Any, dy: int = 720) -> None:
        """Scroll smoothly by a single `dy` step (<50% viewport) without double-jumping."""
        scroll_js = f"""
        () => {{
            if (document.documentElement) document.documentElement.style.overflow = 'auto';
            if (document.body) document.body.style.overflow = 'auto';
            window.scrollBy(0, {dy});
        }}
        """
        try:
            await page.evaluate(scroll_js)
        except Exception:
            pass

    async def _remove_intrusive_overlays(self, page: Any) -> None:
        """Hide sticky headers, login dialogs, and unlock body scroll before screenshot."""
        cleanup_js = """
        () => {
            if (document.documentElement) document.documentElement.style.overflow = 'auto';
            if (document.body) document.body.style.overflow = 'auto';

            const dialogs = document.querySelectorAll('[role="dialog"], [role="banner"]');
            dialogs.forEach(el => { el.style.display = 'none'; });

            const allElements = document.querySelectorAll('header, nav, footer, div');
            for (const el of allElements) {
                const style = window.getComputedStyle(el);
                if (style.position === 'fixed' || style.position === 'sticky') {
                    if (el.offsetHeight < 340) {
                        el.style.visibility = 'hidden';
                        el.style.pointerEvents = 'none';
                    }
                }
            }
        }
        """
        try:
            await page.evaluate(cleanup_js)
        except Exception as exc:
            logger.debug("Bỏ qua lỗi nhỏ khi ẩn overlay DOM: %s", exc)

    async def _inspect_card_dom_and_wait_images(self, handle: ElementHandle, is_main: bool) -> dict[str, Any]:
        """Inspect DOM card: accurately detect local sub-replies (d<=3), exact Heart `<title>Thích</title>` likes & media."""
        inspect_js = """
        async (el, isMainCard) => {
            const rect = el.getBoundingClientRect();
            const absY = rect.top + window.scrollY;

            const nestedPressables = el.querySelectorAll('div[data-pressable-container="true"]');
            if (nestedPressables.length > 0) {
                return { skipWrapper: true, absY };
            }

            // 1. Nhận diện chính xác "cmt trả lời cmt" (CHỈ xét cụm hội thoại cục bộ d1..d3 có 2..6 phần tử,
            //    TUYỆT ĐỐI không quét lên d4/d5 là container tổng của toàn trang khiến mất oan cmt nhiều tim!)
            let isSubReply = false;
            if (!isMainCard) {
                let cur = el.parentElement;
                for (let depth = 1; depth <= 3 && cur && cur !== document.body; depth++) {
                    const cluster = Array.from(
                        cur.querySelectorAll('div[data-pressable-container="true"]')
                    ).filter(node => node.querySelectorAll('div[data-pressable-container="true"]').length === 0);

                    if (cluster.length >= 2 && cluster.length <= 6) {
                        if (cluster.indexOf(el) > 0) {
                            isSubReply = true;
                        }
                        break;
                    }
                    cur = cur.parentElement;
                }
            }

            const rawTxt = (el.innerText || '');
            if (!isMainCard && /\\b(Replying to|Đang trả lời)\\b/i.test(rawTxt)) {
                isSubReply = true;
            }

            const isAuthorBadge = /\\b(Tác giả|Author)\\b/i.test(rawTxt);

            function parseCompactNumber(str) {
                if (!str) return 0;
                const cleaned = str
                    .replace(/\\b(Thích|Bỏ thích|Like|Unlike)\\b/gi, '')
                    .trim()
                    .replace(/\\s+/g, '');
                const m = cleaned.match(/^([\\d.,]+)(K|N|M|Tr|B)?$/i);
                if (!m) return 0;
                let numStr = m[1];
                const suf = (m[2] || '').toUpperCase();
                if (suf) {
                    numStr = numStr.replace(',', '.');
                } else {
                    numStr = numStr.replace(/[.,]/g, '');
                }
                const val = parseFloat(numStr);
                if (isNaN(val)) return 0;
                if (suf === 'K' || suf === 'N') return Math.round(val * 1000);
                if (suf === 'M' || suf === 'TR') return Math.round(val * 1000000);
                if (suf === 'B') return Math.round(val * 1000000000);
                return Math.round(val);
            }

            // 2. Đọc chính xác 100% số lượt Tim từ nút có <svg><title>Thích</title></svg> (hoặc aria-label="Thích")!
            let likeCount = 0;
            let foundLikeBtn = false;
            const btns = Array.from(el.querySelectorAll('[role="button"], button'));
            for (const b of btns) {
                const aria = (b.getAttribute('aria-label') || '').trim();
                const titles = Array.from(b.querySelectorAll('svg title')).map(t => (t.textContent || '').trim());
                const svgAria = Array.from(b.querySelectorAll('svg')).map(s => (s.getAttribute('aria-label') || '').trim());
                const allLabels = [aria, ...titles, ...svgAria];
                if (allLabels.some(lbl => /^(Thích|Bỏ thích|Like|Unlike)$/i.test(lbl))) {
                    foundLikeBtn = true;
                    likeCount = parseCompactNumber(b.innerText || '');
                    break;
                }
            }
            if (!foundLikeBtn) {
                const lines = rawTxt.split(/\\n+/).map(x => x.trim()).filter(Boolean);
                for (let i = Math.max(1, lines.length - 4); i < lines.length; i++) {
                    const nVal = parseCompactNumber(lines[i]);
                    if (nVal > 0) {
                        likeCount = nVal;
                        break;
                    }
                }
            }

            // 3. Ẩn vạch kẻ dọc nối xuống sub-reply bên dưới để khung ảnh chụp gọn sạch
            const subDivs = el.querySelectorAll('div');
            for (const d of subDivs) {
                const r = d.getBoundingClientRect();
                if (r.width >= 1 && r.width <= 4 && r.height >= 16 && d.children.length === 0) {
                    d.style.visibility = 'hidden';
                }
            }

            // 4. Chờ ảnh đính kèm tải nét 100%
            const imgs = Array.from(el.querySelectorAll('img'));
            await Promise.all(imgs.map(img => {
                if (img.complete && img.naturalWidth > 0) return Promise.resolve();
                return new Promise(res => {
                    const timer = setTimeout(res, 2200);
                    img.addEventListener('load', () => { clearTimeout(timer); res(); }, { once: true });
                    img.addEventListener('error', () => { clearTimeout(timer); res(); }, { once: true });
                });
            }));

            let contentMediaCount = 0;
            let maxMediaHeight = 0;
            for (const img of imgs) {
                const r = img.getBoundingClientRect();
                if (r.width >= 105 && r.height >= 85) {
                    contentMediaCount += 1;
                    if (r.height > maxMediaHeight) maxMediaHeight = r.height;
                }
            }

            const videos = Array.from(el.querySelectorAll('video'));
            for (const v of videos) {
                const r = v.getBoundingClientRect();
                if (r.width >= 105 && r.height >= 85) {
                    contentMediaCount += 1;
                    if (r.height > maxMediaHeight) maxMediaHeight = r.height;
                }
            }

            const anchors = Array.from(el.querySelectorAll('a[href]'));
            let hasExternalPromoLink = false;
            for (const a of anchors) {
                const href = (a.getAttribute('href') || '').toLowerCase();
                if (!href || href.startsWith('/')) continue;
                const isInternal = (
                    href.includes('threads.net') ||
                    href.includes('threads.com') ||
                    href.includes('instagram.com')
                ) && !href.includes('l.threads') && !href.includes('l.instagram');
                if (!isInternal) {
                    hasExternalPromoLink = true;
                    break;
                }
            }

            return {
                skipWrapper: false,
                absY: Math.round(absY),
                isSubReply: isSubReply,
                isAuthorBadge: isAuthorBadge,
                likeCount: likeCount,
                mediaCount: contentMediaCount,
                maxMediaHeight: Math.round(maxMediaHeight),
                hasExternalLink: hasExternalPromoLink,
            };
        }
        """
        try:
            return await handle.evaluate(inspect_js, is_main)
        except Exception:
            return {
                "skipWrapper": True,
                "absY": 0,
            }

    def _is_advertisement_comment(self, text: str, has_external_link: bool) -> bool:
        """Return True if a reply comment looks like shop seeding, affiliate link, or sales spam."""
        if has_external_link:
            return True
        for pat in self.SPAM_COMMENT_PATTERNS:
            if pat.search(text):
                return True
        promo_emoji_count = sum(1 for ch in text if ch in self.PROMO_EMOJIS)
        if promo_emoji_count >= 2 and re.search(
            r"(siêu\s*xinh|xinh\s*xỉu|dễ\s*thương|em\s*có|bên\s*em|ạa|nhé\s*ạ|nha\s*mn)",
            text,
            re.IGNORECASE,
        ):
            return True
        return False

    @classmethod
    def _rank_and_sequence_comments(
        cls,
        main_item: dict[str, Any],
        candidates: list[dict[str, Any]],
        max_comments: int,
        max_reserve: int = 22,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Likes-First Virality Ranking + Visual-Thread Synergy + Climax Sequencing."""
        if not candidates:
            return [], []

        media_comments = sum(1 for c in candidates if c.get("has_media"))
        media_ratio = media_comments / float(max(1, len(candidates)))
        main_low = str(main_item.get("text") or "").lower()
        max_likes_on_post = max((int(c.get("like_count") or 0) for c in candidates), default=0)

        visual_showcase_cues = (
            "khoe", "đủ peak", "peak chưa", "cho xem", "thả ảnh", "ảnh", "màn hình",
            "tên này", "căn cước", "định danh", "nền đt", "meme", "bằng chứng",
        )
        is_visual_showcase = bool(main_item.get("has_media")) and (
            media_ratio >= 0.22 or any(k in main_low for k in visual_showcase_cues)
        )

        scored: list[dict[str, Any]] = []
        for idx, cand in enumerate(candidates):
            score = cls._compute_comment_score(
                cand=cand,
                dom_order_idx=idx,
                is_visual_showcase=is_visual_showcase,
                max_likes_on_post=max_likes_on_post,
            )
            cand["quality_score"] = round(score, 1)
            scored.append(cand)

        scored.sort(key=lambda x: float(x.get("quality_score", 0.0)), reverse=True)

        selected = scored[:max_comments]
        reserve = scored[max_comments : max_comments + max(0, max_reserve)]

        # Sắp xếp nhịp cao trào TikTok:
        # - Cảnh #2 (ngay sau bài gốc): Bình luận Top #1 (nhiều tim & chất nhất) để giữ chân ngay giây thứ 4!
        # - Cảnh Cuối: Bình luận Top #2 để chốt hạ cực mạnh cuối video!
        if len(selected) >= 3:
            hook_first = selected[0]
            climax_last = selected[1]
            middle = selected[2:]
            selected = [hook_first, *middle, climax_last]

        return selected, reserve

    @staticmethod
    def _compute_comment_score(
        cand: dict[str, Any],
        dom_order_idx: int,
        is_visual_showcase: bool,
        max_likes_on_post: int = 0,
    ) -> float:
        """Score a comment with TRUE Crowd Likes (`tim nhiều`) as the #1 driver, plus Media & Humor synergy."""
        text = str(cand.get("text") or "").strip()
        t_low = text.lower()
        words = re.findall(r"[0-9A-Za-zÀ-ỹ]+", text)
        w_count = len(words)
        has_media = bool(cand.get("has_media"))
        like_count = max(0, int(cand.get("like_count") or 0))
        is_author = bool(cand.get("is_author_reply"))

        score = 100.0

        # 1. TRỌNG SỐ SỐ 1 — LƯỢT TIM THẬT (`like_count` không bị giới hạn trần giả tạo!)
        if like_count > 0:
            # Kết hợp logarit + căn bậc hai để 14.2K > 3K > 1.8K > 1K > 300 > 80 phân hóa cực rõ ràng!
            abs_like_pts = math.log1p(like_count) * 52.0 + min(380.0, math.sqrt(like_count) * 3.0)
            rel_ratio = like_count / float(max(20, max_likes_on_post))
            rel_like_pts = 130.0 * (min(1.0, rel_ratio) ** 0.5)
            score += abs_like_pts + rel_like_pts
        else:
            if max_likes_on_post >= 80:
                score -= 160.0

        # Phạt mạnh các bình luận lẹt đẹt ít tim khi bài đăng có hàng loạt bình luận trăm/nghìn tim!
        if max_likes_on_post >= 500 and like_count < 35:
            score -= 170.0
        elif max_likes_on_post >= 150 and like_count < 12:
            score -= 120.0

        # 2. Điểm Cộng Hưởng Ảnh Đính Kèm (Ưu tiên mạnh khi có tim thật, không để ảnh 2 tim thắng cmt 2000 tim!)
        if has_media:
            if is_visual_showcase:
                score += 210.0 if like_count >= 40 else (120.0 if max_likes_on_post < 50 else 45.0)
            else:
                score += 75.0 if like_count >= 20 else 25.0
        else:
            if is_visual_showcase:
                # Chỉ trừ nhẹ để câu chữ siêu nhiều tim (>1500 tim) vẫn có cơ hội, nhưng câu chữ ít tim (80-200 tim) sẽ nhường chỗ cho câu có ảnh!
                score -= 95.0 if like_count < 800 else 25.0

        # 3. Chất lượng câu thoại & Chống câu rác cụt ngủn (nhưng KHÔNG phạt câu ngắn nếu có >= 150 tim viral!)
        filler_only = re.match(
            r"^(hóng|chấm|real|chuẩn|đúng rồi|đúng v|y chang|giống tui|tui cũng vậy|xin vía)[.!?\s=):]*$",
            t_low,
        )
        if filler_only and not has_media and like_count < 300:
            score -= 240.0
        elif w_count <= 2 and not has_media and like_count < 250:
            score -= 180.0
        elif w_count <= 5 and not has_media and like_count < 150:
            score -= 65.0
        elif 6 <= w_count <= 42:
            score += 45.0
        elif w_count > 70:
            score -= 55.0

        # 4. Tín hiệu hài hước / bẻ lái / tác giả cập nhật
        if any(sym in text for sym in ("=))", ":))", "-))", "😂", "🤣", "💀", "😭", "🗿", "?!")):
            score += 25.0

        punchline_cues = (
            "nhưng mà", "nhma", "hóa ra", "tưởng", "ai ngờ", "ai dè", "cái kết",
            "cung đấu", "peak", "cụ ", "tiểu thư", "vô tri", "quê", "chấn động",
            "bồi thường", "triệu", "nghìn", "mạng", "double",
        )
        if any(p in t_low for p in punchline_cues):
            score += 32.0

        if is_author and like_count >= 30:
            score += 55.0

        score -= min(15.0, dom_order_idx * 0.4)
        return score

    @staticmethod
    def _estimate_reading_hold_sec(
        screenshot_path: Path,
        caption_text: str,
        media_count: int,
        max_media_height: int,
    ) -> tuple[bool, float]:
        if media_count <= 0:
            return False, 0.0

        try:
            with Image.open(screenshot_path) as im:
                gray = np.asarray(im.convert("L"), dtype=np.float32)

            h, w = gray.shape
            roi = gray[int(h * 0.28) : int(h * 0.92), int(w * 0.06) : int(w * 0.94)]
            if roi.size > 0:
                gx = np.abs(np.diff(roi, axis=1))
                sharp_edge_ratio = float(np.mean(gx > 26.0))
            else:
                sharp_edge_ratio = 0.0
        except Exception:
            sharp_edge_ratio = 0.0

        is_text_heavy_image = sharp_edge_ratio >= 0.042 or max_media_height >= 300 or media_count >= 2
        caption_words = len(caption_text.split())
        if is_text_heavy_image:
            base_hold = 2.1 if caption_words <= 10 else 1.8
            if media_count >= 2 or max_media_height >= 420:
                base_hold += 0.3
            return True, round(min(2.5, base_hold), 2)

        return False, 1.2

    @staticmethod
    async def _capture_readable_card(handle: ElementHandle, body: str, path: Path) -> None:
        # Mark body text only. Playwright applies the layout for one screenshot,
        # then restores page geometry before OCR and virtualized scrolling.
        await handle.evaluate(r"""(root, body) => {
            const normalize = s => s.normalize('NFC').replace(/\s+/g, ' ').trim();
            const content = normalize(body);
            const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
            while (walker.nextNode()) {
                const node = walker.currentNode;
                const value = normalize(node.textContent);
                const el = node.parentElement;
                if (value && content.includes(value) && !el.closest('button,time,svg,[role="button"]')) {
                    el.setAttribute('data-brainrot-body', '');
                }
            }
        }""", body)
        try:
            width = (await handle.bounding_box())["width"]
            size = max(20, min(38, round(width * 0.051)))
            await handle.screenshot(path=str(path), animations="disabled", style=f"""
                [data-brainrot-body] {{
                    font-size: {size}px !important;
                    line-height: 1.32 !important;
                    white-space: pre-wrap !important;
                    overflow-wrap: anywhere !important;
                    -webkit-line-clamp: unset !important;
                    max-height: none !important;
                }}
            """)
        finally:
            await handle.evaluate("""root => {
                root.removeAttribute('data-brainrot-body');
                root.querySelectorAll('[data-brainrot-body]').forEach(
                    el => el.removeAttribute('data-brainrot-body'));
            }""")

    async def _harvest_single_candidate(
        self,
        handle: ElementHandle,
        item_index: int,
        is_main: bool,
        seen_keys: set[str],
        main_author_handle: str,
        cutoff_abs_y: float | None,
        allow_sub_replies: bool,
        all_temp_crops: list[Path],
    ) -> tuple[dict[str, Any] | None, bool]:
        """Extract one card if it is above 'Thread liên quan'. Returns `(candidate_or_None, hit_related_cutoff)`."""
        try:
            box = await handle.bounding_box()
            if not box or box["width"] < 200 or box["height"] < 45:
                return None, False

            raw_text = unicodedata.normalize("NFC", (await handle.inner_text()).strip())
            if not raw_text:
                return None, False

            author_handle, cleaned_text = self._extract_author_and_clean_text(raw_text)
            dedup_key = re.sub(r"\s+", " ", f"{author_handle}:{cleaned_text}".lower()).strip()
            if dedup_key in seen_keys:
                return None, False

            dom_meta = await self._inspect_card_dom_and_wait_images(handle, is_main=is_main)
            if dom_meta.get("skipWrapper"):
                return None, False

            abs_y = float(dom_meta.get("absY") or 0.0)
            if not is_main and cutoff_abs_y is not None and abs_y >= (cutoff_abs_y - 12.0):
                # Thẻ này nằm bên dưới vạch "Thread liên quan" -> bài đăng khác không phải comment!
                seen_keys.add(dedup_key)
                return None, True

            if not is_main and not allow_sub_replies and dom_meta.get("isSubReply"):
                seen_keys.add(dedup_key)
                return None, False

            media_count = int(dom_meta.get("mediaCount", 0))
            max_media_h = int(dom_meta.get("maxMediaHeight", 0))
            has_ext_link = bool(dom_meta.get("hasExternalLink", False))
            like_count = int(dom_meta.get("likeCount", 0))
            is_author_reply = bool(dom_meta.get("isAuthorBadge")) or (
                not is_main and bool(main_author_handle) and author_handle == main_author_handle
            )

            has_readable_words = bool(re.search(r"[0-9A-Za-zÀ-ỹ]", cleaned_text))
            if not has_readable_words:
                if is_main and media_count > 0:
                    cleaned_text = "Xem ảnh này đi mọi người ơi"
                elif media_count > 0:
                    cleaned_text = "Nhìn quả ảnh này đi mọi người"
                else:
                    seen_keys.add(dedup_key)
                    return None, False

            if not is_main and self._is_advertisement_comment(cleaned_text, has_ext_link):
                seen_keys.add(dedup_key)
                logger.info("Đã lọc bỏ comment quảng cáo/seeding: %.60s...", cleaned_text)
                return None, False

            # Đưa nhẹ thẻ vào vùng nhìn thấy nếu bị cắt mép dưới viewport trước khi chụp PNG
            await handle.scroll_into_view_if_needed()
            await asyncio.sleep(0.08)

            item_type = "main" if is_main else "comment"
            filename = "post.png" if is_main else f"comment_{item_index:02d}.png"
            img_path = self.temp_dir / filename

            attachment = ""
            if is_main:
                media = await handle.evaluate(r"""root => {
                    const videos = [...root.querySelectorAll('video')];
                    const urls = videos.flatMap(v => [v.currentSrc, v.src,
                        ...[...v.querySelectorAll('source')].map(s => s.src)]);
                    const code = location.pathname.match(/\/post\/([^/]+)/)?.[1];
                    const versions = [];
                    function visit(obj) {
                        if (!obj || typeof obj !== 'object') return;
                        if (code && obj.code === code && Array.isArray(obj.video_versions))
                            versions.push(...obj.video_versions);
                        for (const value of Object.values(obj)) visit(value);
                    }
                    for (const script of document.querySelectorAll('script[type="application/json"]')) {
                        if (!script.textContent.includes('video_versions')) continue;
                        try { visit(JSON.parse(script.textContent)); } catch {}
                    }
                    const og = [...document.querySelectorAll('meta[property="og:video"],meta[property="og:video:url"],meta[property="og:video:secure_url"]')].map(m => m.content);
                    return {found: !!(videos.length || versions.length || og.length),
                        urls: [...versions.sort((a,b) => b.width-a.width).map(v => v.url), ...urls, ...og].filter(Boolean)};
                }""")
                if media["found"]:
                    video_path = img_path.with_suffix(".mp4")
                    try:
                        page = await handle.owner_frame()
                        await download_attachment(media["urls"], video_path, page.url)
                    except Exception as exc:
                        raise ThreadScraperError(f"Không lấy được video đính kèm: {exc}") from exc
                    attachment = video_path.as_posix()
            if attachment:
                from core.video_mixer import VideoMixer
                await asyncio.to_thread(VideoMixer.create_custom_outro_card, cleaned_text,
                                        f"@{author_handle.lstrip('@')}", img_path)
            else:
                await self._capture_readable_card(handle, cleaned_text, img_path)
            seen_keys.add(dedup_key)

            crop_paths: list[Path] = []
            if not attachment and media_count > 0 and self.ocr.is_available:
                try:
                    img_handles = await handle.query_selector_all("img")
                    for m_idx, img_h in enumerate(img_handles):
                        if len(crop_paths) >= 2:
                            break
                        b = await img_h.bounding_box()
                        if not b or b["width"] < 105 or b["height"] < 85:
                            continue
                        crop_file = self.temp_dir / f"_ocr_media_{item_index}_{m_idx}.png"
                        await img_h.screenshot(path=str(crop_file), animations="disabled")
                        crop_paths.append(crop_file)
                        all_temp_crops.append(crop_file)
                except Exception:
                    pass

            return (
                {
                    "type": item_type,
                    "author": author_handle,
                    "is_author_reply": is_author_reply,
                    "like_count": like_count,
                    "quality_score": 100.0,
                    "text": cleaned_text,
                    "ocr_text": "",
                    "img_path": img_path.as_posix(),
                    "post_video": attachment,
                    "has_media": media_count > 0,
                    "media_count": media_count,
                    "_max_media_h": max_media_h,
                    "_crop_paths": crop_paths,
                },
                False,
            )
        except ThreadScraperError:
            raise
        except Exception as exc:
            logger.debug("Bỏ qua một DOM element khi thu hoạch: %s", exc)
            return None, False

    def _extract_author_and_clean_text(self, raw_text: str) -> tuple[str, str]:
        """Return `(author_handle, cleaned_body_text)` stripped of timestamps and reaction counters."""
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        if not lines:
            return "", ""

        while lines and re.match(r"^(Pinned|Đã ghim)$", lines[0], re.IGNORECASE):
            lines.pop(0)

        if not lines:
            return "", ""

        author = ""
        start_idx = 0
        if len(lines) > 1 and re.match(r"^[\w._]{2,35}$", lines[0]):
            author = lines[0]
            start_idx = 1

        meaningful_lines: list[str] = []
        for line in lines[start_idx:]:
            if any(pattern.match(line) for pattern in self.UI_NOISE_PATTERNS):
                continue
            meaningful_lines.append(line)

        result = " ".join(meaningful_lines).strip()
        if not result and len(lines) > start_idx:
            result = " ".join(lines[start_idx:]).strip()
        return author, (result or raw_text.strip())

    async def generate_mock_data(self, include_reserve: bool = False) -> list[dict[str, Any]]:
        """Generate realistic mock Threads screenshots (including scored reserve pool & media cards)."""
        from PIL import ImageDraw

        self.temp_dir.mkdir(parents=True, exist_ok=True)
        mock_posts = [
            ("main", "post.png", "dlinh.org69", "trung bình có cgai kh chịu lấy ck", True, 2.1, 10700, 520.0),
            ("comment", "comment_01.png", "minh_tuan", "tình hình tệ hơn bố nghĩ, ý là con mình hóa ra k phải les mà là đ ai yêu 💀", False, 0.0, 2400, 580.0),
            ("comment", "comment_02.png", "hmyy.xy", "Thích trai thì cứ thích thôi =))) còn lấy chồng thì tính sau.", False, 0.0, 920, 440.0),
            ("comment", "comment_03.png", "linh_dan", "Bố đọc xong tin nhắn chắc trầm cảm 3 ngày chưa hết sốc luôn á trời", False, 0.0, 1540, 510.0),
        ]
        if include_reserve:
            mock_posts.extend(
                [
                    ("comment", "comment_04.png", "hoang_nam", "Bảo bố yên tâm con không kén đâu, tại người ta kén con thôi bố ạ 😭", False, 0.0, 640, 390.0),
                    ("comment", "comment_05.png", "thao_vy", "Lấy chồng sớm làm gì để lời ru thêm buồn hả bố ơi cứ chill đi", False, 0.0, 410, 350.0),
                    ("comment", "comment_06.png", "anh_khoa", "Cái kết đắng lòng cho phụ huynh tưởng con gái mình đắt giá lắm =)))", False, 0.0, 380, 340.0),
                ]
            )

        def _render_cards() -> list[dict[str, Any]]:
            items: list[dict[str, Any]] = []
            font_body = card_font(48)
            font_meta = card_font(30)
            for item_type, fname, handle, body, has_media, hold_sec, likes, q_score in mock_posts:
                lines = wrap_card_text(body, font_body, 834)
                media_y = 126 + 65 * len(lines)
                card_h = media_y + (390 if has_media else 10)
                img = Image.new("RGB", (1000, card_h), color=(24, 24, 27))
                draw = ImageDraw.Draw(img)
                draw.ellipse((36, 36, 96, 96), fill=(82, 82, 91))
                draw.text((118, 42), f"@{handle}", fill=(244, 244, 245), font=font_meta)
                for i, line in enumerate(lines):
                    draw.text((118, 98 + 65 * i), line, fill=(228, 228, 231), font=font_body)
                if has_media:
                    draw.rounded_rectangle((118, media_y, 952, card_h - 26), radius=18, fill=(39, 39, 42))
                    chat = "Bố: Mày tính ở giá nuôi mèo tới già hả con?\nCon: Không phải con kén cá chọn canh mà là ế thật bố ơi!"
                    for i, line in enumerate(wrap_card_text(chat, font_meta, 748)):
                        draw.text((150, media_y + 28 + 45 * i), line, fill=(244, 244, 245), font=font_meta)

                out_path = self.temp_dir / fname
                img.save(out_path, format="PNG")
                items.append(
                    {
                        "type": item_type,
                        "author": handle,
                        "is_author_reply": False,
                        "like_count": likes,
                        "quality_score": q_score,
                        "text": body,
                        "ocr_text": (
                            "Bố: Mày tính ở giá nuôi mèo tới già hả con? "
                            "Con: Không phải con kén cá chọn canh mà là ế thật bố ơi!"
                            if has_media
                            else ""
                        ),
                        "img_path": out_path.as_posix(),
                        "has_media": has_media,
                        "media_count": 1 if has_media else 0,
                        "has_text_in_image": has_media,
                        "reading_hold_sec": hold_sec,
                    }
                )
            return items

        return await asyncio.to_thread(_render_cards)

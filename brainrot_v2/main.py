"""1-Click TikTok Brainrot Video Automation Entrypoint (OOP + Asyncio)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from core.llm_director import LLMDirector, LLMDirectorError
from core.thread_scraper import ThreadScraper, ThreadScraperError
from core.tts_generator import TTSGenerator, TTSGeneratorError
from core.video_mixer import VideoMixer, VideoMixerError


def _configure_utf8_console() -> None:
    """Prevent UnicodeEncodeError when printing Vietnamese text & emojis on Windows terminals."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)


class BrainrotAutomationApp:
    """End-to-end 1-Click Orchestrator: Threads URL -> Script -> Trimmed TTS -> 9:16 MP4."""

    def __init__(
        self,
        base_dir: Path,
        output_path: Path,
        max_comments: int = 3,
        headless: bool = True,
        keep_temp: bool = False,
        mock_mode: bool = False,
        local_director: bool = False,
    ) -> None:
        self.base_dir = base_dir
        self.output_path = output_path
        self.temp_dir = Path("temp")
        self.sfx_dir = Path("assets/sfx")
        self.bg_video_path = Path("assets/bg/minecraft_bg.mp4")
        self.keep_temp = keep_temp
        self.mock_mode = mock_mode
        self.local_director = local_director

        self.scraper = ThreadScraper(
            temp_dir=self.temp_dir,
            max_comments=max_comments,
            headless=headless,
        )
        self.director = LLMDirector(sfx_dir=self.sfx_dir)
        self.tts = TTSGenerator(temp_dir=self.temp_dir)
        self.mixer = VideoMixer(
            bg_video_path=self.bg_video_path,
            sfx_dir=self.sfx_dir,
            temp_dir=self.temp_dir,
        )

    async def run(self, url: str) -> int:
        """Execute the complete asynchronous pipeline and guarantee temp/ cleanup."""
        logger = logging.getLogger("BrainrotApp")
        start_wall = time.perf_counter()

        # Đảm bảo working directory luôn trỏ về gốc dự án brainrot_v2 để khớp đường dẫn "temp/post.png"
        prev_cwd = Path.cwd()
        os.chdir(self.base_dir)

        try:
            self._prepare_clean_temp_dir()

            # 1. Cào dữ liệu & chụp ảnh Element từ Threads
            logger.info("[1/4] Đang thu thập bài đăng & bình luận từ Threads...")
            if self.mock_mode:
                scraped_items = await self.scraper.generate_mock_data()
            else:
                scraped_items = await self.scraper.scrape(url)

            # 2. Đạo diễn kịch bản JSON bằng LLM
            logger.info("[2/4] Đang phân tích ngữ cảnh & chọn Meme SFX qua LLM Director...")
            if self.mock_mode:
                script_data = await self.director.build_mock_script(scraped_items)
            else:
                script_data = await self.director.build_script(
                    scraped_items,
                    use_local_rules=self.local_director,
                )

            # 3. Sinh giọng đọc TTS & cắt khoảng lặng <-40dB bằng pydub
            logger.info("[3/4] Đang tạo giọng đọc TTS & khử khoảng lặng <-40dB...")
            enriched_scenes = await self.tts.generate_all(
                scenes=script_data["scenes"],
                force_mock=self.mock_mode,
            )

            # 4. Mix Audio/Video bằng MoviePy & xuất file MP4
            logger.info("[4/4] Đang ghép nền Minecraft 9:16, đồng bộ hình-tiếng & render MP4...")
            rendered_mp4 = await self.mixer.mix_and_export(
                scenes=enriched_scenes,
                output_path=self.output_path,
                allow_mock_assets=self.mock_mode,
            )

            elapsed = time.perf_counter() - start_wall
            self._print_copyable_result(
                caption_full=script_data.get("tiktok_caption", ""),
                output_mp4=rendered_mp4.resolve(),
                elapsed_sec=elapsed,
            )
            return 0

        except (
            ValueError,
            ThreadScraperError,
            LLMDirectorError,
            TTSGeneratorError,
            VideoMixerError,
        ) as known_err:
            logger.error("QUY TRÌNH DỪNG DO LỖI: %s", known_err)
            return 1
        except KeyboardInterrupt:
            logger.warning("Người dùng đã hủy tiến trình (Ctrl+C).")
            return 130
        except Exception as unexpected_err:
            logger.exception("Lỗi hệ thống không mong muốn: %s", unexpected_err)
            return 1
        finally:
            if not self.keep_temp:
                self._cleanup_temp_dir()
            else:
                logger.info("Giữ lại thư mục tạm để kiểm tra (--keep-temp): %s", self.temp_dir.resolve())
            os.chdir(prev_cwd)

    def _prepare_clean_temp_dir(self) -> None:
        """Ensure temp/, assets/sfx/, and assets/bg/ exist and clear stale temp files."""
        self.sfx_dir.mkdir(parents=True, exist_ok=True)
        self.bg_video_path.parent.mkdir(parents=True, exist_ok=True)
        self._cleanup_temp_dir()
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def _cleanup_temp_dir(self) -> None:
        """Delete temporary screenshots and audio files inside temp/ safely (Windows-safe)."""
        logger = logging.getLogger("BrainrotApp")
        if not self.temp_dir.exists():
            return

        for attempt in range(3):
            failed_items: list[Path] = []
            for item in self.temp_dir.iterdir():
                if item.name == ".gitkeep":
                    continue
                try:
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                except OSError:
                    failed_items.append(item)

            if not failed_items:
                logger.info("Đã dọn dẹp sạch thư mục tạm: %s/", self.temp_dir.as_posix())
                return
            if attempt < 2:
                time.sleep(0.25)

        logger.warning("Một số file tạm vẫn đang bị khóa bởi hệ điều hành, sẽ tự xóa ở lần chạy sau.")

    @staticmethod
    def _print_copyable_result(caption_full: str, output_mp4: Path, elapsed_sec: float) -> None:
        """Display formatted TikTok Caption & Hashtags ready to copy-paste."""
        hashtags = re.findall(r"#[\wÀ-ỹ]+", caption_full)
        caption_body = re.sub(r"#[\wÀ-ỹ]+", "", caption_full).strip()
        caption_body = re.sub(r"\s{2,}", " ", caption_body)

        divider = "=" * 74
        print(f"\n{divider}")
        print(f" HOÀN TẤT RENDER VIDEO BRAINROT TRONG {elapsed_sec:.1f} GIÂY!")
        print(f" File xuất ra : {output_mp4}")
        print(divider)
        print(" [CAPTION + HASHTAG GỘP SẴN ĐỂ COPY LÊN TIKTOK]:\n")
        print(f"{caption_full.strip()}\n")
        print("-" * 74)
        print(f" Caption  : {caption_body}")
        print(f" Hashtags : {' '.join(hashtags) if hashtags else '#threads #brainrot #xuhuong #CapCut'}")
        print(f"{divider}\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="brainrot_v2",
        description="Hệ thống 1-Click tạo video TikTok Brainrot tự động từ URL bài đăng Threads.",
    )
    parser.add_argument(
        "url",
        nargs="?",
        default="https://www.threads.net/@example/post/mock",
        help="Đường dẫn URL bài đăng Threads (ví dụ: https://www.threads.net/@user/post/xyz)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="final_output.mp4",
        help="Đường dẫn file video MP4 đầu ra (mặc định: final_output.mp4)",
    )
    parser.add_argument(
        "--max-comments",
        type=int,
        default=3,
        help="Số lượng bình luận top đầu cần lấy (mặc định: 3)",
    )
    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Hiển thị cửa sổ trình duyệt Chromium khi cào dữ liệu để debug",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="Không xóa thư mục temp/ sau khi render xong",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Chạy chế độ giả lập offline toàn trình (không cần API key / tài nguyên có sẵn)",
    )
    parser.add_argument(
        "--local-director",
        action="store_true",
        help="Dùng bộ chuẩn hóa kịch bản Tiếng Việt & chọn SFX nội bộ (vẫn cào Threads thật + TTS thật + ghép video thật)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Bật log chi tiết (DEBUG)",
    )
    args = parser.parse_args(argv)

    # Bắt buộc truyền URL thật nếu không bật cờ --mock
    if not args.mock and (len(sys.argv) < 2 or args.url.endswith("/post/mock")):
        parser.error("Vui lòng cung cấp URL bài đăng Threads hợp lệ (hoặc thêm cờ --mock để chạy thử).")

    return args


def main() -> None:
    _configure_utf8_console()
    base_dir = Path(__file__).resolve().parent
    load_dotenv(base_dir / ".env")

    args = parse_args()
    _setup_logging(verbose=args.verbose)

    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = (base_dir / out_path).resolve()

    app = BrainrotAutomationApp(
        base_dir=base_dir,
        output_path=out_path,
        max_comments=args.max_comments,
        headless=not args.no_headless,
        keep_temp=args.keep_temp,
        mock_mode=args.mock,
        local_director=args.local_director,
    )

    exit_code = asyncio.run(app.run(args.url))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()

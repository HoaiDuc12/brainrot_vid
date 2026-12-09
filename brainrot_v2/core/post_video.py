import asyncio
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def probe_attachment(path: Path) -> tuple[int, bool]:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_streams",
         "-show_format", "-of", "json", str(path.resolve())],
        check=True, capture_output=True, timeout=20,
    )
    data = json.loads(result.stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if not video or not video.get("width"):
        raise ValueError("Tệp tải về thiếu hình video.")
    duration = float(video.get("duration") or data["format"]["duration"])
    if duration <= 0:
        raise ValueError("Video thiếu thời lượng.")
    return round(duration * 1000), any(s["codec_type"] == "audio" for s in data["streams"])


def allowed_media_url(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and any(
        host == domain or host.endswith("." + domain)
        for domain in ("fbcdn.net", "cdninstagram.com", "threads.net", "threads.com", "instagram.com")
    )


async def download_attachment(urls, target: Path, referer: str) -> None:
    partial = target.with_suffix(".part")
    async with httpx.AsyncClient(headers={"Referer": referer}, timeout=45) as client:
        for url in dict.fromkeys(urls):
            try:
                for _ in range(5):
                    if not allowed_media_url(url):
                        break
                    async with client.stream("GET", url) as response:
                        if response.is_redirect and response.next_request:
                            url = str(response.next_request.url)
                            continue
                        response.raise_for_status()
                        with partial.open("wb") as out:
                            async for chunk in response.aiter_bytes(65536):
                                out.write(chunk)
                        await asyncio.to_thread(probe_attachment, partial)
                        partial.replace(target)
                        return
            except (httpx.HTTPError, subprocess.SubprocessError, ValueError, KeyError):
                continue
            finally:
                partial.unlink(missing_ok=True)
    raise ValueError("Threads có video nhưng chưa tải được clip gốc từ bài đăng.")

"""Fetch and embed Headspace item artwork in downloaded MP3 files."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import requests


def _has_attached_cover(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return False
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v",
         "-show_entries", "stream_disposition=attached_pic",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    return result.returncode == 0 and "1" in result.stdout.split()


def apply_cover(image_media_id, media_path, headers):
    """Embed an item's cover in MP3 or MP4 without re-encoding media streams."""
    media_path = Path(media_path)
    media_type = media_path.suffix.casefold()
    if not image_media_id or media_type not in {".mp3", ".mp4"}:
        return False
    try:
        if not media_path.is_file() or media_path.stat().st_size == 0:
            return False
        if _has_attached_cover(media_path):
            return True
    except OSError:
        return False

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print(f"[warn] Cannot embed cover for {media_path.name}: ffmpeg not found")
        return False

    image_url = (
        "https://api.prod.headspace.com/content-aggregation/v1/content/"
        f"media-items/{image_media_id}/download"
    )
    temp_output = None
    try:
        with tempfile.TemporaryDirectory(prefix="headripper-cover-") as temp_dir:
            image_path = Path(temp_dir) / "cover.img"
            with requests.get(image_url, headers=headers, stream=True, timeout=45) as response:
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()
                with image_path.open("wb") as image_file:
                    for chunk in response.iter_content(chunk_size=65536):
                        if chunk:
                            image_file.write(chunk)

            if content_type == "application/pdf":
                try:
                    import pymupdf
                except ImportError as exc:
                    raise RuntimeError("PDF cover requires PyMuPDF; install requirements.txt") from exc
                pdf_path = image_path
                image_path = Path(temp_dir) / "cover.png"
                with pymupdf.open(pdf_path) as document:
                    if not document.page_count:
                        raise RuntimeError("Headspace returned an empty PDF cover")
                    page = document[0]
                    page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False).save(image_path)
            elif not content_type.startswith("image/"):
                raise RuntimeError(f"Headspace returned unsupported cover type: {content_type or 'unknown'}")

            fd, temp_name = tempfile.mkstemp(
                prefix=f"{media_path.stem}-cover-", suffix=media_type, dir=media_path.parent
            )
            os.close(fd)
            temp_output = Path(temp_name)
            if media_type == ".mp3":
                command = [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(media_path), "-i", str(image_path),
                    "-map", "0:a:0", "-map", "1:v:0", "-map_metadata", "0",
                    "-c:a", "copy", "-c:v", "copy", "-id3v2_version", "3",
                    "-metadata:s:v", "title=Album cover",
                    "-metadata:s:v", "comment=Cover (front)",
                    "-disposition:v", "attached_pic", str(temp_output),
                ]
            else:
                command = [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(media_path), "-i", str(image_path),
                    "-map", "0", "-map", "1:v:0", "-map_metadata", "0",
                    "-c", "copy", "-c:v:1", "png",
                    "-disposition:v:1", "attached_pic", "-movflags", "+faststart",
                    str(temp_output),
                ]
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode != 0 or not temp_output.is_file() or temp_output.stat().st_size == 0:
                raise RuntimeError(result.stderr.strip() or "ffmpeg failed to embed the cover")
            os.replace(temp_output, media_path)
            temp_output = None
        print(f"[cover] Added artwork: {media_path.name}")
        return True
    except Exception as exc:
        print(f"[warn] Could not add cover to {media_path.name}: {exc}")
        return False
    finally:
        if temp_output is not None:
            temp_output.unlink(missing_ok=True)

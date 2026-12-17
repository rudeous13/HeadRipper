"""Embed cached Headspace topic cover art in the matching downloaded MP3 files."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import requests

from Download_Audio import AUDIO_DIR, SAVE_DIR, build_headers, load_bearer


LOCATION = "SLEEP"
TOPIC_ID = "41"


def load_covers():
    viewmodel = SAVE_DIR / f"viewmodel_{LOCATION}_{TOPIC_ID}.json"
    data = json.loads(viewmodel.read_text(encoding="utf-8"))
    covers = {}
    for entry in data.get("included", []):
        if entry.get("type") != "library-content-tile":
            continue
        attrs = entry.get("attributes", {})
        content_id = attrs.get("contentId")
        image_id = attrs.get("imageMediaId") or attrs.get("headerImageMediaId")
        if content_id is not None and image_id is not None:
            covers[str(content_id)] = (str(image_id), attrs.get("title") or "")
    return covers


def main():
    audio_dir = AUDIO_DIR / LOCATION / "6. Sleepcasts" / "audio"
    if not audio_dir.is_dir():
        raise SystemExit(f"Sleepcast audio folder not found: {audio_dir}")

    ffmpeg = "ffmpeg"
    token = load_bearer()
    if not token:
        raise SystemExit("Missing bearer token in Saved/BearerID.env")
    headers = build_headers(client="Android")
    headers["Authorization"] = f"Bearer {token}"
    covers = load_covers()
    image_cache = {}
    files = sorted(audio_dir.glob("*.mp3"))
    applied = skipped = failed = 0

    with tempfile.TemporaryDirectory(prefix="headripper-covers-") as temp_name:
        temp_dir = Path(temp_name)
        for audio_path in files:
            match = re.search(r"-SC-(\d+)-", audio_path.stem)
            if not match:
                print(f"[skip] Cannot identify Sleepcast from filename: {audio_path.name}")
                skipped += 1
                continue
            record = covers.get(match.group(1))
            if not record:
                print(f"[skip] No catalog cover for: {audio_path.name}")
                skipped += 1
                continue

            image_id, title = record
            image_path = image_cache.get(image_id)
            if image_path is None:
                image_path = temp_dir / f"{image_id}.img"
                url = f"https://api.prod.headspace.com/content-aggregation/v1/content/media-items/{image_id}/download"
                try:
                    with requests.get(url, headers=headers, stream=True, timeout=45) as response:
                        response.raise_for_status()
                        content_type = response.headers.get("content-type", "").lower()
                        if not content_type.startswith("image/"):
                            raise RuntimeError(f"Expected image, received {content_type or 'unknown content type'}")
                        with image_path.open("wb") as image_file:
                            for chunk in response.iter_content(chunk_size=65536):
                                if chunk:
                                    image_file.write(chunk)
                    image_cache[image_id] = image_path
                except Exception as exc:
                    print(f"[error] Cover for {title}: {exc}")
                    failed += 1
                    continue

            fd, temp_output_name = tempfile.mkstemp(prefix="cover-", suffix=".mp3", dir=audio_dir)
            os.close(fd)
            temp_output = Path(temp_output_name)
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(audio_path), "-i", str(image_path),
                "-map", "0:a:0", "-map", "1:v:0", "-map_metadata", "0",
                "-c:a", "copy", "-c:v", "copy", "-id3v2_version", "3",
                "-metadata:s:v", "title=Album cover",
                "-metadata:s:v", "comment=Cover (front)",
                "-disposition:v", "attached_pic", str(temp_output),
            ]
            try:
                result = subprocess.run(command, capture_output=True, text=True)
                if result.returncode != 0 or not temp_output.exists() or temp_output.stat().st_size == 0:
                    detail = result.stderr.strip() or "ffmpeg produced no output"
                    raise RuntimeError(detail)
                os.replace(temp_output, audio_path)
                applied += 1
                print(f"[ok] {title}")
            except Exception as exc:
                temp_output.unlink(missing_ok=True)
                print(f"[error] {audio_path.name}: {exc}")
                failed += 1

    print(f"Cover art applied: {applied}; skipped: {skipped}; failed: {failed}")


if __name__ == "__main__":
    main()

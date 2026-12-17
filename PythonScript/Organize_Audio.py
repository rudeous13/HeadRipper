"""Preview or move existing downloads into topic/audio and topic/video folders."""

import argparse
import json
import re
import shutil
import unicodedata
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
SAVED_DIR = SCRIPT_DIR / "Saved"
AUDIO_DIR = SAVED_DIR / "Audio"
LOCATIONS = {"SLEEP", "MEDITATE", "FOCUS"}


def clean_name(value):
    value = unicodedata.normalize("NFKD", str(value or "untitled"))
    value = value.replace("\u2019", "'").replace("\u2018", "'")
    value = value.replace("\u201c", '"').replace("\u201d", '"')
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value)
    return re.sub(r"\s+", " ", value).strip().rstrip(" .") or "untitled"


def name_key(value):
    return clean_name(value).casefold()


def load_topic_names():
    names = {}
    for location in LOCATIONS:
        catalog_path = SAVED_DIR / f"categories_{location}.json"
        try:
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(catalog, list):
            for topic in catalog:
                if isinstance(topic, dict) and topic.get("id") is not None and topic.get("name"):
                    names[(location, str(topic["id"]))] = topic["name"]
    return names


def load_item_topics():
    topic_names = load_topic_names()
    matches = {}
    for vm_path in SAVED_DIR.glob("viewmodel_*.json"):
        parts = vm_path.stem.split("_")
        if len(parts) < 3:
            continue
        location = parts[1].upper()
        topic_id = "_".join(parts[2:])
        if location not in LOCATIONS:
            continue
        topic_name = topic_names.get((location, topic_id), f"id={topic_id}")
        try:
            viewmodel = json.loads(vm_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for entry in viewmodel.get("included", []):
            if not isinstance(entry, dict) or entry.get("type") != "library-content-tile":
                continue
            attrs = entry.get("attributes", {})
            title = attrs.get("title")
            if not title:
                continue
            media_type = "video" if str(attrs.get("contentType", "")).upper() in {"ANIMATION", "VIDEO"} else "audio"
            record = (location, topic_id, topic_name, media_type)
            matches.setdefault(name_key(title), set()).add(record)
    return matches


def unique_destination(destination, reserved):
    candidate = destination
    number = 2
    while str(candidate).casefold() in reserved or (candidate.exists() and str(candidate).casefold() not in reserved):
        candidate = destination.with_name(f"{destination.stem} ({number}){destination.suffix}")
        number += 1
    reserved.add(str(candidate).casefold())
    return candidate


def existing_named_folder(parent, name, *, underscore_alias=False):
    names = [name]
    if underscore_alias:
        names.append(f"_{name}")
    for candidate_name in names:
        candidate = parent / candidate_name
        if candidate.is_dir():
            return candidate
    return parent / name


def existing_media_folder(topic_dir, media_type):
    for child in topic_dir.iterdir() if topic_dir.is_dir() else []:
        if child.is_dir() and child.name.casefold() == media_type.casefold():
            return child
    return topic_dir / media_type


def main():
    parser = argparse.ArgumentParser(description="Organize existing audio/video downloads by topic and media type.")
    parser.add_argument("--location", choices=sorted(LOCATIONS), help="Only organize one location")
    parser.add_argument("--topic-id", help="Only organize items belonging to this topic ID")
    parser.add_argument("--flatten", help="Flatten item subfolders under a Saved\\Audio-relative folder, e.g. MEDITATE\\_Techniques and Support\\Audio")
    parser.add_argument("--apply", action="store_true", help="Perform the moves (default is preview only)")
    args = parser.parse_args()

    if not AUDIO_DIR.exists():
        print(f"No audio folder found: {AUDIO_DIR}")
        return

    if args.flatten:
        relative = Path(args.flatten)
        target_dir = (AUDIO_DIR / relative).resolve()
        try:
            target_dir.relative_to(AUDIO_DIR.resolve())
        except ValueError:
            parser.error("--flatten must point inside Saved\\Audio")
        if not target_dir.is_dir():
            parser.error(f"Flatten target folder does not exist: {target_dir}")

        reserved = set()
        planned = []
        for source in sorted(target_dir.rglob("*")):
            if source.is_file() and source.parent != target_dir:
                destination = unique_destination(target_dir / source.name, reserved)
                planned.append((source, destination))
        print(f"Files to move directly into {target_dir}: {len(planned)}")
        for source, destination in planned:
            print(f"{source.relative_to(SCRIPT_DIR)} -> {destination.relative_to(SCRIPT_DIR)}")
        if not args.apply:
            print("Preview only. Re-run with --apply to move these files.")
            return
        for source, destination in planned:
            shutil.move(str(source), str(destination))
        # Remove only directories that became empty; never remove files.
        for directory in sorted((p for p in target_dir.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
        print(f"Moved {len(planned)} files and removed empty item folders.")
        return

    item_topics = load_item_topics()
    reserved = set()
    planned = []
    unresolved = []

    for location_dir in AUDIO_DIR.iterdir():
        if not location_dir.is_dir():
            continue
        location = location_dir.name.upper()
        if location not in LOCATIONS or (args.location and location != args.location):
            continue

        for item_dir in location_dir.iterdir():
            if not item_dir.is_dir():
                continue
            # Already organized topic folders have media-type subfolders.
            if any(child.is_dir() and child.name.casefold() in {"audio", "video"}
                   for child in item_dir.iterdir()):
                continue

            destinations = item_topics.get(name_key(item_dir.name), set())
            if args.topic_id:
                destinations = {row for row in destinations if row[1] == str(args.topic_id)}
            if not destinations:
                unresolved.append((item_dir, "no topic match in saved viewmodels"))
                continue
            candidates = sorted(destinations, key=lambda row: (row[0], row[2], row[1]))
            if len(candidates) > 1:
                if not args.apply:
                    topic_list = ", ".join(f"{row[2]} (id={row[1]})" for row in candidates)
                    unresolved.append((item_dir, f"choose destination with --apply; matches: {topic_list}"))
                    continue
                print(f"\nMore than one saved topic contains {item_dir.name}:")
                for index, row in enumerate(candidates, 1):
                    print(f"  {index}) {row[2]} (id={row[1]})")
                print("  0) Skip this folder")
                while True:
                    choice = input(f"Choose destination [0-{len(candidates)}]: ").strip()
                    if choice == "0":
                        candidates = []
                        break
                    if choice.isdigit() and 1 <= int(choice) <= len(candidates):
                        candidates = [candidates[int(choice) - 1]]
                        break
                    print("Enter a listed number or 0 to skip.")
                if not candidates:
                    unresolved.append((item_dir, "skipped by user"))
                    continue
            dest_location, topic_id, topic_name, media_type = candidates[0]
            if dest_location != location:
                unresolved.append((item_dir, f"viewmodel location is {dest_location}"))
                continue

            for source in item_dir.rglob("*"):
                if not source.is_file():
                    continue
                file_type = "video" if source.suffix.casefold() == ".mp4" else media_type
                topic_dir = existing_named_folder(location_dir, clean_name(topic_name), underscore_alias=True)
                target_dir = existing_media_folder(topic_dir, file_type)
                destination = unique_destination(target_dir / source.name, reserved)
                planned.append((source, destination))

    print(f"Planned file moves: {len(planned)}")
    for source, destination in planned:
        print(f"{source.relative_to(SCRIPT_DIR)} -> {destination.relative_to(SCRIPT_DIR)}")
    for path, reason in unresolved:
        print(f"Skipped {path.relative_to(SCRIPT_DIR)}: {reason}")

    if not args.apply:
        print("Preview only. Re-run with --apply to move these files.")
        return

    for source, destination in planned:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
    print(f"Moved {len(planned)} files.")


if __name__ == "__main__":
    main()

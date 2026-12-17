import json
import subprocess
import sys
import time
from pathlib import Path

INPUT_FILE = Path("Sleep.txt")
SCRIPT_FILE = Path("Headripper.py")
STATE_FILE = Path("fetched_ids.json")
FAILED_FILE = Path("failed_ids.json")

DELAY_SECONDS = 2       # Pause between topic runs
TIMEOUT_SECONDS = 90    # Max seconds allowed per single topic run
# Sends "2" (MEDITATE) if an interactive category prompt appears
MENU_CHOICE = "2\n"


def get_search_dirs() -> list[Path]:
    """Check current directory and parent directory for Saved/ output folders."""
    dirs = [Path.cwd()]
    if Path.cwd().parent != Path.cwd():
        dirs.append(Path.cwd().parent)
    return dirs


def resolve_input_file(filename: Path) -> Path | None:
    """Find Meditation.txt in current directory or parent directory."""
    if filename.exists():
        return filename
    parent_candidate = Path.cwd().parent / filename.name
    if parent_candidate.exists():
        return parent_candidate
    return None


def load_entries(path: Path) -> list[tuple[str, str]]:
    """Return unique (location, topic_id) pairs from a topic export."""
    raw_text = path.read_text(encoding="utf-8").strip()
    data = json.loads(raw_text)

    if isinstance(data, dict):
        items = data.get("topics")
        if not isinstance(items, list):
            page_data = data.get("pageProps", {}).get("pageData", {})
            items = page_data.get("categoryData", {}).get("topics", [])
        if not isinstance(items, list):
            items = next((data[key] for key in ("items", "data", "results")
                          if isinstance(data.get(key), list)), [data])
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("Unsupported JSON structure in Meditation.txt")

    entries: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for item in items:
        if not isinstance(item, dict) or "id" not in item:
            continue
        topic_id = str(item["id"]).strip()
        location = str(item.get("location") or "MEDITATE").strip().upper()
        pair = (location, topic_id)
        if topic_id and pair not in seen:
            seen.add(pair)
            entries.append(pair)

    return entries


def merge_topic_names(path: Path) -> None:
    """Add named topics from the source export without removing catalog entries."""
    try:
        source = json.loads(path.read_text(encoding="utf-8"))
        topics = source.get("topics") if isinstance(source, dict) else source
        if not isinstance(topics, list) and isinstance(source, dict):
            topics = source.get("pageProps", {}).get(
                "pageData", {}).get("categoryData", {}).get("topics", [])
        if not isinstance(topics, list):
            return
        default_location = {"meditation": "MEDITATE", "focus": "FOCUS",
                            "sleep": "SLEEP"}.get(path.stem.casefold(), "MEDITATE")
        locations = {str(t.get("location") or default_location).split(":")[0].upper()
                     for t in topics if isinstance(t, dict)}
        if len(locations) != 1:
            return
        location = locations.pop()
        source_order = []
        by_id = {}
        for topic in topics:
            if not isinstance(topic, dict) or topic.get("id") is None:
                continue
            topic_id = str(topic["id"])
            if str(topic.get("location") or default_location).split(":")[0].upper() == location:
                source_order.append(topic_id)
                by_id[topic_id] = topic
        catalog_path = path.parent / "Saved" / f"categories_{location}.json"
        catalog = json.loads(catalog_path.read_text(
            encoding="utf-8")) if catalog_path.exists() else []
        if not isinstance(catalog, list):
            catalog = []
        existing = {str(t.get("id")): t for t in catalog if isinstance(
            t, dict) and t.get("id") is not None}
        for topic_id, topic in by_id.items():
            if not topic.get("name"):
                continue
            if topic_id in existing:
                existing[topic_id]["name"] = topic["name"]
            else:
                existing[topic_id] = {"id": int(topic_id) if topic_id.isdigit() else topic_id,
                                      "name": topic["name"], "order": topic.get("ordinalNumber")}
        ordered_ids = [
            topic_id for topic_id in source_order if topic_id in existing]
        ordered_ids.extend(
            topic_id for topic_id in existing if topic_id not in set(source_order))
        merged = [existing[topic_id] for topic_id in ordered_ids]
        catalog_path.parent.mkdir(parents=True, exist_ok=True)
        catalog_path.write_text(json.dumps(
            merged, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Updated topic names in {catalog_path}")
    except (json.JSONDecodeError, OSError, TypeError):
        print(f"Warning: could not merge topic names from {path.name}")


def parse_saved_filename(stem: str) -> tuple[str, str] | None:
    """Extract (location, topic_id) from viewmodel_<LOC>_<ID> or variants_<LOC>_<ID>."""
    parts = stem.split("_")
    if len(parts) >= 3 and parts[0].lower() in ("viewmodel", "variants"):
        loc = parts[1].strip().upper()
        tid = "_".join(parts[2:]).strip()
        if loc and tid:
            return (loc, tid)
    return None


def load_completed() -> set[tuple[str, str]]:
    """Load completed (location, topic_id) pairs from state file and Saved/ JSON files."""
    completed: set[tuple[str, str]] = set()

    for base_dir in get_search_dirs():
        saved_dir = base_dir / "Saved"
        if not saved_dir.exists() or not saved_dir.is_dir():
            continue
        for file_path in saved_dir.glob("viewmodel_*.json"):
            parsed = parse_saved_filename(file_path.stem)
            if not parsed:
                continue
            try:
                data = json.loads(file_path.read_text(encoding="utf-8"))
                # Empty catalogs are retried; successful nonempty catalogs are authoritative.
                included = data.get("included", []) if isinstance(
                    data, dict) else []
                if any(x.get("type") == "library-content-tile" for x in included if isinstance(x, dict)):
                    completed.add(parsed)
            except (json.JSONDecodeError, OSError):
                continue

    return completed


def save_pairs(path: Path, pairs: set[tuple[str, str]]) -> None:
    ordered = sorted(pairs)
    path.write_text(json.dumps(ordered, indent=2), encoding="utf-8")


def main() -> None:
    input_path = resolve_input_file(INPUT_FILE)
    if input_path is None:
        print(
            f"Error: {INPUT_FILE} not found in {Path.cwd()} or its parent directory.")
        sys.exit(1)

    if not SCRIPT_FILE.exists():
        print(f"Error: {SCRIPT_FILE} not found in {Path.cwd()}")
        sys.exit(1)

    all_entries = load_entries(input_path)
    merge_topic_names(input_path)
    completed = load_completed()
    remaining = [entry for entry in all_entries if entry not in completed]
    failed: set[tuple[str, str]] = set()

    print(f"Using input file: {input_path.resolve()}")
    print(f"Total IDs found: {len(all_entries)}")
    print(f"Already fetched/present: {len(all_entries) - len(remaining)}")
    print(f"Remaining to fetch: {len(remaining)}")

    if not remaining:
        print("Nothing left to fetch.")
        return

    for idx, (location, topic_id) in enumerate(remaining, start=1):
        cmd = [
            sys.executable,
            str(SCRIPT_FILE),
            "--location",
            location,
            "--topic-id",
            topic_id,
            "--no-download",
        ]
        print(f"\n[{idx}/{len(remaining)}] Running: {' '.join(cmd)}")

        try:
            result = subprocess.run(
                cmd,
                input=MENU_CHOICE,
                text=True,
                timeout=TIMEOUT_SECONDS,
            )
            success = result.returncode == 0
            if not success:
                print(
                    f"Warning: {location} ID {topic_id} exited with code {result.returncode}."
                )
        except subprocess.TimeoutExpired:
            print(
                f"Timeout: {location} ID {topic_id} exceeded {TIMEOUT_SECONDS}s."
            )
            success = False

        if success:
            completed.add((location, topic_id))
            failed.discard((location, topic_id))
            save_pairs(STATE_FILE, completed)
            print(f"Completed: {location} ID {topic_id}")
        else:
            failed.add((location, topic_id))
            save_pairs(FAILED_FILE, failed)

        if idx < len(remaining) and DELAY_SECONDS > 0:
            time.sleep(DELAY_SECONDS)

    print("\n=== Batch Summary ===")
    print(f"Total completed now: {len(completed)} / {len(all_entries)}")
    if failed:
        print(
            f"Failed/timed out ({len(failed)}): {sorted(failed)} (saved to {FAILED_FILE})")
    else:
        print("All remaining items completed with no failures.")


if __name__ == "__main__":
    main()

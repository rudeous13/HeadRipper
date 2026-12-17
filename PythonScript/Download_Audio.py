import argparse
import json
import requests
from tqdm import tqdm
from pathlib import Path
import re
import unicodedata
from headspace_headers import build_headers
from headspace_variants import fetch_sleepcast_variants_v3
from headspace_covers import apply_cover

SAVE_DIR = Path("Saved")
AUDIO_DIR = SAVE_DIR / "Audio"


def sanitize_filename(s: str) -> str:
    if not s:
        return "untitled"
    s = str(s)
    s = unicodedata.normalize('NFKD', s)
    s = s.replace('\u2019', "'").replace('\u2018', "'").replace('\u201c', '"').replace('\u201d', '"')
    # remove reserved and control characters
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '', s)
    # collapse whitespace
    s = re.sub(r'\s+', ' ', s).strip()
    # strip trailing dots and spaces (Windows incompatibility)
    s = s.rstrip(' .')
    return s

SEED_TOPICS = {
    "SLEEP": [
        {"id": 41, "name": "Sleepcasts", "slug": "sleepcasts"},
        {"id": 89, "name": "Kids and parents", "slug": "kids-and-parents"},
        {"id": 48, "name": "Sleep radio", "slug": "sleep-radio"},
        {"id": 43, "name": "Wind downs", "slug": "wind-downs"},
        {"id": 42, "name": "Sleep music", "slug": "sleep-music"},
        {"id": 86, "name": "Eve's guide to sleep", "slug": "guide-to-sleep"},
        {"id": 44, "name": "Soundscapes", "slug": "soundscapes"},
    ],
    "MEDITATE": [
        {"id": 60, "name": "Timers", "slug": "timers"},
        {"id": 61, "name": "Techniques and support", "slug": "techniques-and-support"},
        {"id": 58, "name": "Courses and singles", "slug": "courses-and-singles"},
    ],
    "FOCUS": [
        {"id": 211, "name": "Binaural Beats Focus", "slug": "binaural-beats-focus"},
        {"id": 176, "name": "White Noise and Sleep Sounds Explore", "slug": "white-noise-and-sleep-sounds-explore"},
        {"id": 62, "name": "Focus Music", "slug": "focus-music"},
        {"id": 65, "name": "Soundscapes", "slug": "soundscapes"},
        {"id": 175, "name": "Sleep Music Focus", "slug": "sleep-music-focus"},
        {"id": 177, "name": "Sleep Radio Focus", "slug": "sleep-radio-focus"},
    ],
}


def load_bearer():
    env_file = SAVE_DIR / "BearerID.env"
    if env_file.exists():
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                if line.startswith("HSNGJWT="):
                    return line.strip().split("=", 1)[1]
    print("[err] Missing or invalid BearerID.env")
    return None


def normalize_location(value):
    return value.strip().upper()


def select_item(items, selector):
    if not selector:
        return items
    if selector.isdigit():
        index = int(selector) - 1
        return items[index:index + 1] if 0 <= index < len(items) else []
    requested_title = selector.casefold()
    return [item for item in items if (item.get("title") or "").casefold() == requested_title]


def parse_number_selection(selection, item_count):
    """Parse comma-separated item numbers and ranges; return None for Back."""
    selection = selection.strip()
    if selection == "0":
        return None
    selected = []
    try:
        for part in selection.split(","):
            part = part.strip()
            if not part:
                raise ValueError
            if "-" in part:
                start_text, end_text = part.split("-", 1)
                start, end = int(start_text), int(end_text)
                if start < 1 or end < start or end > item_count:
                    raise ValueError
                selected.extend(range(start, end + 1))
            else:
                number = int(part)
                if number < 1 or number > item_count:
                    raise ValueError
                selected.append(number)
    except ValueError:
        return []
    return [index - 1 for index in dict.fromkeys(selected)]


def list_locations():
    found = set()
    for f in SAVE_DIR.glob("viewmodel_*.json"):
        parts = f.stem.split("_")
        if len(parts) >= 2:
            found.add(parts[1])
    return sorted(found)


def pick_location():
    locs = list_locations()
    if not locs:
        print("No viewmodels found in Saved/. Run Headripper.py first.")
        return None
    print("\n== Pick Category ==")
    for i, loc in enumerate(locs, 1):
        print(f"  {i}) {loc}")
    print("  0) Exit")
    while True:
        choice = input(f"Choose [0-{len(locs)}] default 1: ").strip()
        if not choice:
            return locs[0]
        if choice == "0":
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(locs):
            return locs[int(choice) - 1]
        print("Invalid choice. Enter a listed number or 0 to exit.")


def load_viewmodels(location):
    # Keep topic numbering stable and identical to the displayed menu order.
    return sorted(SAVE_DIR.glob(f"viewmodel_{location}_*.json"), key=lambda path: path.name.casefold())


def topic_number_for(location, topic_id):
    for number, path in enumerate(load_viewmodels(location), 1):
        if path.stem.split("_")[-1] == str(topic_id):
            return number
    return None


def topic_folder_name(location, topic_id, topic_name):
    number = topic_number_for(location, topic_id)
    prefix = f"{number}. " if number is not None else ""
    return sanitize_filename(prefix + topic_name)


def topic_name_for(location, topic_id):
    for topic in SEED_TOPICS.get(location, []):
        if str(topic.get("id")) == str(topic_id):
            return topic.get("name") or f"id={topic_id}"
    catalog_path = SAVE_DIR / f"categories_{location}.json"
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        if isinstance(catalog, list):
            for topic in catalog:
                if isinstance(topic, dict) and str(topic.get("id")) == str(topic_id):
                    return topic.get("name") or f"id={topic_id}"
    except (json.JSONDecodeError, OSError):
        pass
    return f"id={topic_id}"


def show_breadcrumb(location, topic_name, topic_id, *steps):
    parts = [location, f"{topic_name} (id={topic_id})", *steps]
    print(f"\nYou are here: {' > '.join(parts)}")


def pick_viewmodel(location):
    files = load_viewmodels(location)
    if not files:
        print(f"No viewmodels found for {location}. Run Headripper.py first.")
        return None, None

    print(f"\n== {location} Topic ==")
    names = {str(t.get("id")): t.get("name") for t in SEED_TOPICS.get(location, [])}
    catalog_path = SAVE_DIR / f"categories_{location}.json"
    if catalog_path.exists():
        try:
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            if isinstance(catalog, list):
                names.update({str(t.get("id")): t.get("name") for t in catalog if isinstance(t, dict) and t.get("id") is not None and t.get("name")})
        except (json.JSONDecodeError, OSError):
            pass
    if location == "MEDITATE":
        # The source export often has richer names than the menu cache.
        try:
            source = json.loads(Path("Meditation.txt").read_text(encoding="utf-8"))
            topics = source.get("topics", []) if isinstance(source, dict) else source
            names.update({str(t.get("id")): t.get("name") for t in topics if isinstance(t, dict) and t.get("id") is not None and t.get("name")})
        except (json.JSONDecodeError, OSError, TypeError):
            pass
    topic_map = []
    for i, f in enumerate(files, 1):
        topic_id = f.stem.split("_")[-1]
        name = names.get(topic_id, f"id={topic_id}")
        topic_map.append((f, topic_id, name))
        print(f"  {i}) {name} (id={topic_id})")

    print("  0) Back to locations")
    while True:
        choice = input(f"Choose [0-{len(files)}]: ").strip()
        if choice == "0":
            return None, None, None
        if choice.isdigit() and 1 <= int(choice) <= len(topic_map):
            return topic_map[int(choice) - 1]
        print("Invalid choice. Enter a listed number or 0 to go back.")


def parse_items_from_viewmodel(data):
    items = []
    tiles = {c["id"]: c["attributes"] for c in data.get("included", []) if c.get("type") == "library-content-tile"}
    categories = [c for c in data.get("included", []) if c.get("type") == "library-topic-category"]

    for cat in categories:
        cat_name = cat.get("attributes", {}).get("title")
        rels = cat.get("relationships", {}).get("contentTiles", {}).get("data", [])
        for ref in rels:
            tid = ref.get("id")
            if tid in tiles:
                attrs = tiles[tid]
                items.append({
                    "category": cat_name,
                    "title": attrs.get("title"),
                    "contentId": attrs.get("contentId"),
                    "entityId": attrs.get("entityId"),  # ✅ now captured properly
                    "subtext": attrs.get("subtext"),
                })
    return items

def parse_items_from_viewmodel(data):
    items = []
    # just grab every library-content-tile and pull attributes directly
    for entry in data.get("included", []):
        if entry.get("type") == "library-content-tile":
            attrs = entry.get("attributes", {})
            items.append({
                "category": attrs.get("contentTypeDisplayValue") or "Uncategorized",
                "contentType": attrs.get("contentType"),
                "title": attrs.get("title"),
                "contentId": attrs.get("contentId"),
                "entityId": attrs.get("entityId"),  # ✅ will now be set properly
                "imageMediaId": attrs.get("imageMediaId") or attrs.get("headerImageMediaId"),
                "subtext": attrs.get("subtext"),
                "subtextSecondary": attrs.get("subtextSecondary"),
                "bodyText": attrs.get("bodyText"),
            })
    return items

def fetch_variants(entity_id, headers,  content_type=None, args=None):
    if content_type and content_type.upper() == "SLEEPCAST":
        print("Using v3 API for Sleepcast")
        return fetch_sleepcast_variants_v3(entity_id, headers,
                                           date_override=args.sleep_date if args else None,
                                           include_split=args.include_split if args else False)
    else:
        is_animation = str(content_type or "").upper() == "ANIMATION"
        media_prefix = "video/" if is_animation else "audio/"
        media_container = "mp4" if is_animation else "mp3"
        print("Using v1 API for animation video variants" if is_animation else "Using v1 API for audio variants")
        url = f"https://api.prod.headspace.com/content/activities?activityGroupIds={entity_id}&limit=100&page=0"
        resp = requests.get(url, headers=headers)
        if not resp.ok:
            print(f"[warn] Failed to fetch variants for entity {entity_id}: {resp.status_code}")
            return []

        data = resp.json()
        included = data.get("included", [])

        # Build mediaItem lookup
        media_lookup = {
            m["id"]: m["attributes"]
            for m in included
            if m.get("type") == "mediaItems"
        }

        variants = []
        for entry in included:
            if entry.get("type") == "activityVariations":
                rel = entry.get("relationships", {}).get("mediaItem", {}).get("data")
                if not rel:
                    continue
                mid = rel.get("id")
                attrs = media_lookup.get(mid)
                if not attrs:
                    continue
                # Keep video variants for ANIMATION tiles and audio variants otherwise.
                mime_type = str(attrs.get("mimeType") or "").lower()
                if not attrs.get("filename") or not mime_type.startswith(media_prefix):
                    continue
                variants.append({
                    "id": mid,
                    "filename": attrs.get("filename"),
                    "mimeType": attrs.get("mimeType"),
                    "extension": "mp4" if is_animation else "mp3",
                    "url": f"https://api.prod.headspace.com/content-aggregation/v1/content/media-items/{mid}/download?container={media_container}",
                    "duration": attrs.get("durationInMs"),
                    "sizeBytes": attrs.get("fileSizeBytes") or attrs.get("sizeInBytes") or attrs.get("fileSize"),
                    "width": attrs.get("width") or attrs.get("videoWidth"),
                    "height": attrs.get("height") or attrs.get("videoHeight"),
                    "bitrate": attrs.get("videoBitrateInKbps") or attrs.get("audioBitrateInKbps") or attrs.get("bitrate"),
                    "codec": attrs.get("videoCodec") or attrs.get("audioCodec"),
                })

        return variants


def fetch_item_variants(item, headers, args):
    if is_sleepcast(item) or args.sleepcast:
        return fetch_variants(item.get("contentId"), headers,
                              content_type="SLEEPCAST", args=args)
    content_type = "ANIMATION" if is_video(item) else item.get("contentType") or item.get("category")
    return fetch_variants(item.get("entityId"), headers,
                          content_type=content_type, args=args)


def choose_batch_variants(items, headers, args):
    """Fetch item variants, then collect every variant choice with one prompt."""
    available = {}
    selectable = []
    print("\n== Available Versions ==")
    for item in items:
        variants = fetch_item_variants(item, headers, args)
        available[id(item)] = variants
        if len(variants) <= 1:
            if variants:
                print(f"{item.get('title', 'Untitled')}: one version available")
            else:
                print(f"{item.get('title', 'Untitled')}: no variants; direct download will be tried")
            continue

        print(f"\n{item.get('title', 'Untitled')}:")
        is_video_item = is_video(item)
        for number, variant in enumerate(variants, 1):
            details = [Path(variant.get("filename") or "version").name]
            try:
                duration = float(variant.get("duration") or 0)
            except (TypeError, ValueError):
                duration = 0
            if duration:
                details.append(f"{duration / 60_000:.1f} min")
            if is_video_item and variant.get("width") and variant.get("height"):
                details.append(f"{variant['width']}x{variant['height']}")
            print(f"  {number}) {' | '.join(details)}")
        selectable.append((item, variants))

    if not selectable:
        return available

    print("\nChoose a version number for each item listed above, in order, or A to download all its versions.")
    print("Example: 3,A,A. Enter 0 to go back.")
    while True:
        raw = input(f"Choose for {len(selectable)} item(s): ").strip()
        if raw == "0":
            return None
        choices = [value.strip().casefold() for value in raw.split(",")]
        valid = len(choices) == len(selectable)
        if valid:
            for choice, (_, variants) in zip(choices, selectable):
                if choice not in {"a", "all"} and not (
                        choice.isdigit() and 1 <= int(choice) <= len(variants)):
                    valid = False
                    break
        if valid:
            for choice, (item, variants) in zip(choices, selectable):
                if choice not in {"a", "all"}:
                    available[id(item)] = [variants[int(choice) - 1]]
            return available
        print("Enter one listed number or A for all versions per item, separated by commas, or 0 to go back.")


def download_audio(cid, out_path, headers, container="mp3", url = ""):
    # Leave completed downloads intact when a user reruns a topic or batch.
    # Empty files are treated as interrupted downloads and fetched again.
    try:
        if out_path.is_file() and out_path.stat().st_size > 0:
            print(f"[skip] Already exists: {out_path.name}")
            return False
    except OSError:
        pass

    if url == "":
        url = f"https://api.prod.headspace.com/content-aggregation/v1/content/media-items/{cid}/download?container={container}"
    else:
        print(f"Using URL Override - {url}")
    
    with requests.get(url, headers=headers, stream=True) as resp:
        resp.raise_for_status()
        if resp.status_code == 401:
            print(f"[err] Unauthorized for {cid}, token expired?")
            return
        total = int(resp.headers.get("content-length", 0))
        if out_path.suffix.lower() == ".mp4" and total:
            print(f"[video] Server download size: {total / 1_000_000:.1f} MB")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "wb") as f, tqdm(total=total, unit="B", unit_scale=True, desc=out_path.name) as bar:
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
                    bar.update(len(chunk))
    return True
def is_animation(item):
    return str(item.get("contentType") or "").upper() == "ANIMATION"


def is_video(item):
    return is_animation(item) or str(item.get("contentType") or "").upper() == "VIDEO"


def filter_media_items(items, media_type):
    if media_type == "all":
        return items
    want_video = media_type == "video"
    return [item for item in items if is_video(item) == want_video]


def is_sleepcast(item):
    return (str(item.get("contentType") or "").upper() == "SLEEPCAST"
            or str(item.get("category") or "").upper() == "SLEEPCAST")


def get_variant_size_bytes(variant, headers):
    size = variant.get("sizeBytes")
    try:
        if size is not None and float(size) > 0:
            return int(float(size))
    except (TypeError, ValueError):
        pass

    url = variant.get("url")
    if not url:
        return None
    try:
        response = requests.head(url, headers=headers, allow_redirects=True, timeout=15)
        response.raise_for_status()
        size = int(response.headers.get("content-length", 0))
        return size if size > 0 else None
    except (requests.RequestException, ValueError):
        return None


def estimate_variant_size_bytes(variant):
    try:
        bitrate = float(variant.get("bitrate"))
        duration_ms = float(variant.get("duration"))
        if bitrate > 0 and duration_ms > 0:
            return bitrate * duration_ms / 8
    except (TypeError, ValueError):
        pass
    return None


def video_variant_score(variant):
    """Rank server renditions from smallest to largest using available metadata."""
    def positive_number(value):
        try:
            number = float(value)
            return number if number > 0 else None
        except (TypeError, ValueError):
            return None

    size = positive_number(variant.get("sizeBytes"))
    if size is not None:
        return (0, size)

    bitrate = positive_number(variant.get("bitrate"))
    duration = positive_number(variant.get("duration"))
    if bitrate is not None and duration is not None:
        # kbps * milliseconds / 8 estimates bytes.
        return (0, bitrate * duration / 8)

    width = positive_number(variant.get("width"))
    height = positive_number(variant.get("height"))
    if width is not None and height is not None:
        return (1, width * height)
    return (2, 0)


def download_item(item, out_dir, headers, args, *, interactive=False, breadcrumb=None,
                  confirm_download=True, prepared_variants=None, variants_preselected=False):
    title = sanitize_filename(item.get("title", "audio"))
    animation = is_video(item)

    variants = (prepared_variants if prepared_variants is not None
                else fetch_item_variants(item, headers, args))

    if not variants:
        extension = "mp4" if animation else args.container
        out_path = out_dir / f"{title}.{extension}"
        print(f"No {'video' if animation else 'audio'} variants found; trying direct media download.")
        if animation:
            direct_url = f"https://api.prod.headspace.com/content-aggregation/v1/content/media-items/{item.get('contentId')}/download?container=mp4"
            size = get_variant_size_bytes({"url": direct_url}, headers)
            print(f"[video] Direct download size: {size / 1_000_000:.1f} MB" if size else "[video] Direct download size: unknown")
            if interactive and confirm_download:
                print("  0) Back")
                confirm = input("Download this video? [y/N/0]: ").strip().casefold()
                if confirm not in {"y", "yes"}:
                    print("Returning to the previous menu.")
                    return False
            download_audio(item.get("contentId"), out_path, headers, url=direct_url)
            apply_cover(item.get("imageMediaId"), out_path, headers)
        else:
            download_audio(item.get("contentId"), out_path, headers, container=args.container)
            apply_cover(item.get("imageMediaId"), out_path, headers)
        return True

    server_variant_count = len(variants)
    if animation and args.variant != "manual":
        for variant in variants:
            variant["sizeBytes"] = get_variant_size_bytes(variant, headers)
        if server_variant_count > 1:
            ordered_variants = sorted(variants, key=video_variant_score)
            variants = [ordered_variants[-1]]
            print(f"[video] Server offers {server_variant_count} renditions; selecting the highest-quality one: {variants[0].get('filename')}")
        else:
            print("[video] Server returned one video rendition; downloading it as provided.")
        selected_size = variants[0].get("sizeBytes")
        estimated_size = estimate_variant_size_bytes(variants[0])
        if selected_size:
            print(f"[video] Selected size: {selected_size / 1_000_000:.1f} MB")
        elif estimated_size:
            print(f"[video] Estimated selected size: ~{estimated_size / 1_000_000:.1f} MB")
        else:
            print("[video] Selected size: unknown")
        if interactive and confirm_download and server_variant_count == 1:
            if breadcrumb:
                show_breadcrumb(*breadcrumb, "Video/animation", "Confirm download")
            print("  0) Back")
            confirm = input("Download this rendition? [y/N/0]: ").strip().casefold()
            if confirm not in {"y", "yes"}:
                print("Returning to the previous menu.")
                return False
    if interactive and args.variant == "manual" and not variants_preselected:
        if animation:
            for variant in variants:
                if not variant.get("sizeBytes"):
                    variant["sizeBytes"] = get_variant_size_bytes(variant, headers)
        if breadcrumb:
            show_breadcrumb(*breadcrumb, "Video/animation" if animation else "Audio", "Choose rendition")
        print("\n== Variants ==")
        for i, variant in enumerate(variants, 1):
            size = variant.get("sizeBytes")
            estimate = estimate_variant_size_bytes(variant)
            size_label = (f"{float(size) / 1_000_000:.1f} MB" if size
                          else f"~{estimate / 1_000_000:.1f} MB estimated" if estimate
                          else "size unknown")
            resolution = f"{variant.get('width')}x{variant.get('height')}" if variant.get("width") and variant.get("height") else ""
            print(f"  {i}) {variant.get('filename', '')} {resolution} {size_label}")
        print("  0) Back")
        choice = input(f"Choose [0-{len(variants)}]: ").strip()
        if choice == "0":
            return False
        try:
            index = int(choice) - 1
            variants = [variants[index]] if 0 <= index < len(variants) else [variants[0]]
        except (ValueError, IndexError):
            variants = [variants[0]]
        if animation:
            selected_size = variants[0].get("sizeBytes")
            estimate = estimate_variant_size_bytes(variants[0])
            if selected_size:
                print(f"[video] Selected size: {selected_size / 1_000_000:.1f} MB")
            elif estimate:
                print(f"[video] Estimated selected size: ~{estimate / 1_000_000:.1f} MB")
            else:
                print("[video] Selected size: unknown")
    elif not interactive and args.variant == "manual":
        if animation:
            ordered_variants = sorted(variants, key=video_variant_score)
            variants = [ordered_variants[-1]]
        else:
            variants = [variants[0]]

    for variant in variants:
        media_id = variant.get("id")
        extension = variant.get("extension") or ("mp4" if animation else args.container)
        if animation:
            out_name = f"{title}.mp4"
        elif is_sleepcast(item) or args.sleepcast:
            if args.include_split:
                role = str(variant.get("role") or "mixed").title()
                out_name = f"{title} ({role}).{extension}"
            else:
                out_name = f"{title}.{extension}"
        else:
            filename = Path(variant.get("filename") or "").name
            if filename and Path(filename).suffix.lower() == f".{extension}":
                out_name = filename
            else:
                out_name = f"{title}-{media_id}.{extension}"
        out_path = out_dir / out_name
        download_audio(media_id, out_path, headers, url=variant.get("url"))
        apply_cover(item.get("imageMediaId"), out_path, headers)
    return True


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", type=normalize_location, choices=["SLEEP", "MEDITATE", "FOCUS"])
    ap.add_argument("--topic-id")
    ap.add_argument("--item", "--title", dest="item",
                    help="Download one cached item by its 1-based number or exact title")
    ap.add_argument("--media-type", choices=["all", "audio", "video"], default="all",
                    help="Choose which cached item types to download")
    ap.add_argument("--sleepcast", action="store_true",
                    help="Use the v3 Sleepcast playable-assets API")
    ap.add_argument("--container", choices=["mp3", "aac"], default="mp3")
    ap.add_argument("--variant", choices=["auto", "manual"], default="auto")
    ap.add_argument("--sleep-date", "--date", dest="sleep_date",
                    help="SLEEPCASTS ONLY - Override date for sleepcast version (YYYY-MM-DD)")
    tracks = ap.add_mutually_exclusive_group()
    tracks.add_argument("--all-tracks", "--include-split", dest="include_split",
                        action="store_true",
                        help="SLEEPCASTS ONLY - Download voice+ambience+mixed")
    tracks.add_argument("--mixed-only", dest="include_split", action="store_false",
                        help="SLEEPCASTS ONLY - Download only the mixed track (default)")
    ap.set_defaults(include_split=False)
    return ap.parse_args()

def interactive_flow(args):
    while True:
        location = pick_location()
        if not location:
            return

        while True:
            vm_file, topic_id, topic_name = pick_viewmodel(location)
            if not vm_file:
                break
            with open(vm_file, encoding="utf-8") as f:
                data = json.load(f)
            topic_items = parse_items_from_viewmodel(data)

            while True:
                back_to_topic = False
                if args.media_type == "all":
                    show_breadcrumb(location, topic_name, topic_id, "Media type")
                    print("\n== Pick Media Type ==")
                    print("  1) All items")
                    print("  2) Audio only")
                    print("  3) Video/animation only")
                    print("  0) Back to topics")
                    choice = input("Choose [0-3] default 1: ").strip()
                    if choice == "0":
                        break
                    media_type = {"2": "audio", "3": "video"}.get(choice, "all")
                else:
                    media_type = args.media_type

                items = filter_media_items(topic_items, media_type)
                if args.item:
                    items = select_item(items, args.item)
                if not items:
                    print(f"No matching {media_type} items found in this topic.")
                    if args.media_type == "all":
                        continue
                    break

                while True:
                    if args.item:
                        items_to_download = items
                    else:
                        media_label = {"all": "All items", "audio": "Audio", "video": "Video/animation"}[media_type]
                        show_breadcrumb(location, topic_name, topic_id, media_label, "Download scope")
                        print("\n== Items in this topic ==")
                        for i, it in enumerate(items, 1):
                            kind = "VIDEO" if is_video(it) else "AUDIO"
                            print(f"  {i}) [{kind}] {it['title']} ({it['category']}) {it.get('subtext','')}")
                        print("\n== Download Scope ==")
                        print(f"  1) Download all {len(items)} matching items in this topic")
                        print("  2) Select multiple items by number")
                        print("  0) Back to media type / topics")
                        while True:
                            choice = input("Choose [0-2] default 1: ").strip() or "1"
                            if choice in {"0", "1", "2"}:
                                break
                            print("Invalid choice. Enter 1 to download all, 2 to select items, or 0 to go back.")
                        if choice == "0":
                            if args.media_type == "all":
                                break
                            back_to_topic = True
                            break
                        if choice == "2":
                            show_breadcrumb(location, topic_name, topic_id, media_label, "Select items")
                            print("\nEnter item numbers separated by commas; ranges are supported (for example: 2,4-6). Enter 0 to go back.")
                            while True:
                                selection = input(f"Select [1-{len(items)}]: ").strip()
                                indices = parse_number_selection(selection, len(items))
                                if indices is None:
                                    break
                                if indices:
                                    items_to_download = [items[index] for index in indices]
                                    break
                                print("Invalid selection. Use item numbers or ranges from the list.")
                            if indices is None:
                                continue
                        else:
                            items_to_download = items

                    token = load_bearer()
                    headers = build_headers(client="Android")
                    headers["Authorization"] = f"Bearer {token}"

                    batch_confirmed = False
                    if len(items_to_download) > 1 and any(is_video(item) for item in items_to_download):
                        current_media_label = {"all": "All items", "audio": "Audio", "video": "Video/animation"}[media_type]
                        show_breadcrumb(location, topic_name, topic_id, current_media_label, "Confirm batch")
                        print(f"This will download {len(items_to_download)} selected items.")
                        confirm = input("Continue with the whole selection? [y/N/0]: ").strip().casefold()
                        if confirm not in {"y", "yes"}:
                            print("Returning to the previous menu.")
                            continue
                        batch_confirmed = True

                    prepared_variants = choose_batch_variants(items_to_download, headers, args)
                    if prepared_variants is None:
                        print("Returning to the previous menu.")
                        continue

                    cancelled = False
                    for item in items_to_download:
                        title = sanitize_filename(item.get("title", "audio"))
                        topic_dir = topic_folder_name(location, topic_id, topic_name)
                        media_dir = "video" if is_video(item) else "audio"
                        out_dir = AUDIO_DIR / location / topic_dir / media_dir
                        out_dir.mkdir(parents=True, exist_ok=True)
                        show_breadcrumb(location, topic_name, topic_id,
                                        "Video/animation" if is_video(item) else "Audio",
                                        f"Downloading {title}")
                        print(f"\nDownloading {'video' if is_video(item) else 'audio'}: {title}")
                        if download_item(item, out_dir, headers, args, interactive=True,
                                         breadcrumb=(location, topic_name, topic_id),
                                         confirm_download=not batch_confirmed,
                                         prepared_variants=prepared_variants[id(item)],
                                         variants_preselected=True) is False:
                            cancelled = True
                            break
                    if cancelled:
                        if args.item:
                            break
                        continue
                    show_breadcrumb(location, topic_name, topic_id, "Download complete")
                    print("\nDownload complete. Choose another item or go back to the previous menu.")
                    if args.item:
                        return
                if back_to_topic:
                    break


def main():
    args = parse_args()
    if not args.location or not args.topic_id:
        interactive_flow(args)
        return

    # Non-interactive: download all items for the given location + topic-id
    vm_file = SAVE_DIR / f"viewmodel_{args.location}_{args.topic_id}.json"
    if not vm_file.exists():
        print(f"No viewmodel found for {args.location} topic {args.topic_id}. Run Headripper.py first.")
        return

    with open(vm_file, encoding="utf-8") as f:
        data = json.load(f)

    items = parse_items_from_viewmodel(data)
    items = filter_media_items(items, args.media_type)
    if args.item:
        items = select_item(items, args.item)
        if not items:
            print(f"No item matching {args.item!r} found in this topic.")
            return
    if not items:
        print("No items found in this topic.")
        return

    token = load_bearer()
    headers = build_headers(client="Android")
    headers["Authorization"] = f"Bearer {token}"
    topic_name = topic_name_for(args.location, args.topic_id)
    topic_dir = topic_folder_name(args.location, args.topic_id, topic_name)

    prepared_variants = choose_batch_variants(items, headers, args)
    if prepared_variants is None:
        print("Download cancelled.")
        return

    for item in items:
        title = sanitize_filename(item.get("title", "audio"))
        media_dir = "video" if is_video(item) else "audio"
        out_dir = AUDIO_DIR / args.location / topic_dir / media_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        download_item(item, out_dir, headers, args,
                      prepared_variants=prepared_variants[id(item)],
                      variants_preselected=True)


if __name__ == "__main__":
    main()

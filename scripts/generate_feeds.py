#!/usr/bin/env python3
"""Generate static-image and animated-video URL feeds from the manifest.

The manifest is the single source of truth. Image feed paths and behavior are
kept stable; animated feeds are written below feeds/animated/.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from sync_wallpapers import (  # noqa: E402
    load_manifest,
    manifest_media,
    normalize_media_key,
    numeric_order,
    orientation_for,
)

ROOT = SCRIPT_DIR.parent
FEEDS_DIR = ROOT / "feeds"
SITE_URL = "https://speyll.github.io/moire/"
FEED_NAMES = ("all", "landscape", "portrait", "square")
ORIENTATIONS = {"portrait", "landscape", "square"}


def positive_dimension(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def entry_orientation(entry: dict[str, object]) -> str:
    width = positive_dimension(entry.get("width"))
    height = positive_dimension(entry.get("height"))
    if width and height:
        return orientation_for(width, height)

    stored = entry.get("orientation")
    if isinstance(stored, str):
        stored = stored.strip().lower()
        if stored in ORIENTATIONS:
            return stored
    return ""


def manual_order(entries: list[dict[str, object]]) -> list[dict[str, object]]:
    """Sort like the gallery: numeric order first, manifest order for ties."""

    def sort_key(indexed: tuple[int, dict[str, object]]):
        index, entry = indexed
        order = numeric_order(entry.get("order"))
        if order is None:
            return (1, 0.0, index)
        return (0, float(order), index)

    return [entry for _, entry in sorted(enumerate(entries), key=sort_key)]


def feed_url(value: object, expected_root: str) -> str | None:
    """Turn a manifest path into an absolute same-site media URL."""
    if not isinstance(value, str):
        return None

    raw = value.strip()
    if not raw:
        return None

    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        if not raw.lower().startswith(SITE_URL.lower()):
            return None

    key = normalize_media_key(raw)
    if not key or key == "." or key.startswith("../"):
        return None
    if not key.startswith(expected_root + "/"):
        return None

    return f"{SITE_URL}{quote(key, safe='/')}"


def build_feeds(entries: list[object]):
    """Build the original image-only feeds, preserving their exact behavior."""
    image_entries = [
        entry for entry in entries
        if isinstance(entry, dict) and manifest_media(entry) and manifest_media(entry)[0] == "image"
    ]
    feeds: dict[str, list[str]] = {name: [] for name in FEED_NAMES}
    seen: set[str] = set()
    duplicates = 0
    skipped = 0

    for entry in manual_order(image_entries):
        url = feed_url(entry.get("image"), "images/wallpapers")
        if url is None:
            skipped += 1
            continue
        if url in seen:
            duplicates += 1
            continue

        seen.add(url)
        feeds["all"].append(url)
        orientation = entry_orientation(entry)
        if orientation:
            feeds[orientation].append(url)

    return feeds, skipped, duplicates


def build_animated_feeds(entries: list[object]):
    """Build separate video-only feeds so existing image clients stay safe."""
    video_entries = [
        entry for entry in entries
        if isinstance(entry, dict) and manifest_media(entry) and manifest_media(entry)[0] == "video"
    ]
    feeds: dict[str, list[str]] = {name: [] for name in FEED_NAMES}
    seen: set[str] = set()
    duplicates = 0
    skipped = 0

    for entry in manual_order(video_entries):
        url = feed_url(entry.get("video"), "videos/wallpapers")
        if url is None:
            skipped += 1
            continue
        if url in seen:
            duplicates += 1
            continue

        seen.add(url)
        feeds["all"].append(url)
        orientation = entry_orientation(entry)
        if orientation:
            feeds[orientation].append(url)

    return feeds, skipped, duplicates


def write_feed_group(directory: Path, feeds: dict[str, list[str]], relative_label: str) -> None:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        for name in FEED_NAMES:
            urls = feeds[name]
            content = "".join(f"{url}\n" for url in urls)
            path = directory / f"{name}.txt"
            temporary_path = path.with_name(f".{path.name}.tmp")

            with temporary_path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            os.replace(temporary_path, path)

            count = len(urls)
            print(
                f"{(path.relative_to(ROOT)).as_posix()}: {count} "
                f"URL{'s' if count != 1 else ''}."
            )
    except OSError as error:
        raise SystemExit(f"error: could not write {relative_label} feeds: {error}") from error


def main() -> int:
    entries = load_manifest()
    image_feeds, image_skipped, image_duplicates = build_feeds(entries)
    video_feeds, video_skipped, video_duplicates = build_animated_feeds(entries)

    # Keep the existing static paths byte-compatible; animated feeds are new.
    write_feed_group(FEEDS_DIR, image_feeds, "image")
    write_feed_group(FEEDS_DIR / "animated", video_feeds, "animated")

    skipped = image_skipped + video_skipped
    duplicates = image_duplicates + video_duplicates
    if duplicates:
        print(
            f"warning: ignored {duplicates} duplicate media URL"
            f"{'s' if duplicates != 1 else ''}.",
            file=sys.stderr,
        )
    if skipped:
        print(
            f"warning: skipped {skipped} manifest entr"
            f"{'ies' if skipped != 1 else 'y'} without a usable media path.",
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Synchronize still and animated wallpapers with data/wallpapers.json.

The script uses the Python standard library for images and delegates video
metadata inspection to ffprobe when video files are present. It adds new media,
refreshes technical dimensions/orientation, and removes manifest entries whose
managed files have been deleted from an available media directory. All other
metadata and manual ordering are preserved.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
IMAGES_DIR = ROOT / "images" / "wallpapers"
VIDEOS_DIR = ROOT / "videos" / "wallpapers"
MANIFEST_PATH = ROOT / "data" / "wallpapers.json"
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".m4v", ".webm", ".ogv"}
ORIENTATIONS = {"portrait", "landscape", "square"}

RESOLUTION_RE = re.compile(r"\b\d{3,5}\s*[x\u00d7]\s*\d{3,5}\b", re.IGNORECASE)
FORMAT_TOKEN_RE = re.compile(r"\b(?:jpe?g|png|webp|avif|mp4|m4v|webm|ogv)\b", re.IGNORECASE)
FORMAT_DUPLICATE_RE = re.compile(
    r"[-_](?:jpe?g|png|webp|avif|mp4|m4v|webm|ogv)[-_]\d{1,3}$", re.IGNORECASE
)

SOF_MARKERS = {
    0xC0,
    0xC1,
    0xC2,
    0xC3,
    0xC5,
    0xC6,
    0xC7,
    0xC9,
    0xCA,
    0xCB,
    0xCD,
    0xCE,
    0xCF,
}


class ImageReadError(Exception):
    """Raised when dimensions cannot be read from an image."""


class VideoReadError(Exception):
    """Raised when video metadata cannot be read."""


def _uint_be(data: bytes, start: int, length: int) -> int:
    end = start + length
    if start < 0 or end > len(data):
        raise ImageReadError("unexpected end of file")
    return int.from_bytes(data[start:end], "big")


def _uint_le(data: bytes, start: int, length: int) -> int:
    end = start + length
    if start < 0 or end > len(data):
        raise ImageReadError("unexpected end of file")
    return int.from_bytes(data[start:end], "little")


def _jpeg_size(data: bytes) -> tuple[int, int]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ImageReadError("not a JPEG file")

    offset = 2
    while offset < len(data):
        while offset < len(data) and data[offset] != 0xFF:
            offset += 1
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            break

        marker = data[offset]
        offset += 1

        if marker in (0x01, 0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if offset + 2 > len(data):
            break

        segment_length = _uint_be(data, offset, 2)
        if segment_length < 2:
            raise ImageReadError("invalid JPEG segment")
        payload = offset + 2
        segment_end = offset + segment_length
        if segment_end > len(data):
            raise ImageReadError("truncated JPEG segment")

        if marker in SOF_MARKERS:
            if payload + 5 > segment_end:
                raise ImageReadError("truncated JPEG frame header")
            height = _uint_be(data, payload + 1, 2)
            width = _uint_be(data, payload + 3, 2)
            if width and height:
                return width, height
            raise ImageReadError("JPEG has zero dimensions")

        offset = segment_end

    raise ImageReadError("JPEG dimensions not found")


def _png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ImageReadError("not a PNG file")
    if data[12:16] != b"IHDR":
        raise ImageReadError("PNG IHDR chunk not found")
    width = _uint_be(data, 16, 4)
    height = _uint_be(data, 20, 4)
    if width and height:
        return width, height
    raise ImageReadError("PNG has zero dimensions")


def _webp_size(data: bytes) -> tuple[int, int]:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ImageReadError("not a WebP file")

    offset = 12
    while offset + 8 <= len(data):
        chunk_type = data[offset : offset + 4]
        chunk_size = _uint_le(data, offset + 4, 4)
        payload = offset + 8
        chunk_end = payload + chunk_size
        if chunk_end > len(data):
            raise ImageReadError("truncated WebP chunk")

        if chunk_type == b"VP8X" and chunk_size >= 10:
            width = _uint_le(data, payload + 4, 3) + 1
            height = _uint_le(data, payload + 7, 3) + 1
            if width and height:
                return width, height

        if chunk_type == b"VP8 " and chunk_size >= 10:
            if data[payload + 3 : payload + 6] != b"\x9d\x01\x2a":
                raise ImageReadError("invalid WebP frame header")
            width = _uint_le(data, payload + 6, 2) & 0x3FFF
            height = _uint_le(data, payload + 8, 2) & 0x3FFF
            if width and height:
                return width, height

        if chunk_type == b"VP8L" and chunk_size >= 5:
            if data[payload] != 0x2F:
                raise ImageReadError("invalid WebP lossless header")
            bits = int.from_bytes(data[payload + 1 : payload + 5], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            if width and height:
                return width, height

        offset = chunk_end + (chunk_size & 1)

    raise ImageReadError("WebP dimensions not found")


def _iso_boxes(data: bytes, start: int, end: int):
    """Yield (type, payload_start, box_end) for ISO base media boxes."""
    offset = start
    while offset + 8 <= end:
        size = _uint_be(data, offset, 4)
        box_type = data[offset + 4 : offset + 8]
        header_size = 8

        if size == 1:
            if offset + 16 > end:
                return
            size = _uint_be(data, offset + 8, 8)
            header_size = 16
        elif size == 0:
            size = end - offset

        if size < header_size or offset + size > end:
            return

        yield box_type, offset + header_size, offset + size
        offset += size


def _avif_size(data: bytes) -> tuple[int, int]:
    if len(data) < 16 or data[4:8] != b"ftyp":
        raise ImageReadError("not an AVIF file")

    dimensions: list[tuple[int, int]] = []

    def walk(start: int, end: int) -> None:
        for box_type, payload, box_end in _iso_boxes(data, start, end):
            if box_type == b"ispe":
                if payload + 12 <= box_end:
                    width = _uint_be(data, payload + 4, 4)
                    height = _uint_be(data, payload + 8, 4)
                    if width and height:
                        dimensions.append((width, height))
            elif box_type == b"meta":
                # The meta box is a FullBox, so its children start after a
                # four-byte version/flags field.
                walk(payload + 4, box_end)
            elif box_type in {b"iprp", b"ipco"}:
                walk(payload, box_end)

    walk(0, len(data))
    if not dimensions:
        raise ImageReadError("AVIF dimensions not found")

    # Grid images and thumbnails can contain several ispe boxes. The primary
    # wallpaper is the largest one.
    return max(dimensions, key=lambda size: size[0] * size[1])


def image_dimensions(path: Path) -> tuple[int, int]:
    """Read the encoded pixel dimensions of a supported image."""
    data = path.read_bytes()
    suffix = path.suffix.lower()

    if suffix in {".jpg", ".jpeg"}:
        return _jpeg_size(data)
    if suffix == ".png":
        return _png_size(data)
    if suffix == ".webp":
        return _webp_size(data)
    if suffix == ".avif":
        return _avif_size(data)

    raise ImageReadError(f"unsupported image format: {suffix}")


def orientation_for(width: int, height: int) -> str:
    if width > height:
        return "landscape"
    if width < height:
        return "portrait"
    return "square"


def title_from_filename(filename: str) -> str:
    """Create a readable default title without storing filename noise."""
    stem = Path(filename).stem
    stem = FORMAT_DUPLICATE_RE.sub("", stem)
    title = stem.replace("_", " ").replace("-", " ")
    title = RESOLUTION_RE.sub(" ", title)
    title = FORMAT_TOKEN_RE.sub(" ", title)
    title = re.sub(r"\s+", " ", title).strip(" ._")
    if not title:
        title = stem
    return title[:1].upper() + title[1:]


def stable_id(media_path: str) -> str:
    """Create a stable ID from a repository-relative media path."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://speyll.github.io/moire/{media_path}"))


def video_dimensions(path: Path) -> tuple[int, int]:
    """Read display dimensions from the first non-attached video stream."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise VideoReadError(
            "ffprobe is required to import videos. Install FFmpeg (which provides "
            "ffprobe), or let the GitHub Actions workflow install it automatically."
        )

    command = [
        ffprobe,
        "-v", "error",
        "-show_entries",
        "stream=codec_type,width,height:stream_disposition=attached_pic:stream_tags=rotate:stream_side_data=rotation",
        "-of", "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        payload = json.loads(result.stdout)
    except FileNotFoundError as error:
        raise VideoReadError("ffprobe could not be executed") from error
    except subprocess.TimeoutExpired as error:
        raise VideoReadError("ffprobe timed out while reading video metadata") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or "").strip().splitlines()
        raise VideoReadError(detail[-1] if detail else "ffprobe could not read the video") from error
    except (json.JSONDecodeError, UnicodeError) as error:
        raise VideoReadError("ffprobe returned invalid metadata") from error

    streams = payload.get("streams") if isinstance(payload, dict) else None
    if not isinstance(streams, list):
        raise VideoReadError("no video stream was found")

    selected = None
    for stream in streams:
        if not isinstance(stream, dict) or stream.get("codec_type") != "video":
            continue
        disposition = stream.get("disposition")
        if isinstance(disposition, dict) and disposition.get("attached_pic") == 1:
            continue
        width = stream.get("width")
        height = stream.get("height")
        if isinstance(width, int) and width > 0 and isinstance(height, int) and height > 0:
            selected = stream
            break

    if selected is None:
        raise VideoReadError("no usable video stream with dimensions was found")

    width = int(selected["width"])
    height = int(selected["height"])
    rotations: list[object] = []
    side_data = selected.get("side_data_list")
    if isinstance(side_data, list):
        for item in side_data:
            if isinstance(item, dict) and item.get("rotation") is not None:
                rotations.append(item["rotation"])
    tags = selected.get("tags")
    if isinstance(tags, dict) and tags.get("rotate") is not None:
        rotations.append(tags["rotate"])

    # FFmpeg reports display-matrix rotations using signed degrees. A quarter
    # turn changes the displayed width/height; 180 degrees does not.
    for raw_rotation in rotations:
        try:
            rotation = float(raw_rotation) % 360
        except (TypeError, ValueError):
            continue
        if abs(rotation - 90) < 1 or abs(rotation - 270) < 1:
            width, height = height, width
            break

    return width, height


def normalize_media_key(value: object) -> str | None:
    """Normalize a repository-relative image or video path for matching."""
    if not isinstance(value, str):
        return None

    path = value.strip().replace("\\", "/")
    if not path:
        return None

    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc:
        path = parsed.path

    path = path.split("#", 1)[0].split("?", 1)[0]
    path = posixpath.normpath(path.lstrip("/"))
    if path.startswith("moire/"):
        path = path[len("moire/") :]

    return path


def manifest_media(entry: dict[str, object]) -> tuple[str, str] | None:
    """Return (kind, normalized path) for a manifest entry."""
    kind = "video" if entry.get("type") == "video" or isinstance(entry.get("video"), str) else "image"
    value = entry.get("video") if kind == "video" else entry.get("image")
    key = normalize_media_key(value)
    return (kind, key) if key else None


def normalize_image_key(value: object) -> str | None:
    """Backward-compatible name for normalizing repository-relative paths."""
    return normalize_media_key(value)


def numeric_order(value: object) -> int | float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not number == number or number in (float("inf"), float("-inf")):
        return None
    return int(number) if number.is_integer() else number


def format_order(value: int | float) -> int | float:
    return int(value) if float(value).is_integer() else value


def load_manifest() -> list[object]:
    if not MANIFEST_PATH.exists():
        return []

    try:
        with MANIFEST_PATH.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as error:
        raise SystemExit(
            f"error: {MANIFEST_PATH.relative_to(ROOT)} is not valid JSON "
            f"(line {error.lineno}, column {error.colno})."
        ) from error
    except OSError as error:
        raise SystemExit(f"error: could not read the manifest: {error}") from error

    if not isinstance(data, list):
        raise SystemExit(
            f"error: {MANIFEST_PATH.relative_to(ROOT)} must contain a top-level array."
        )
    return data


def write_manifest(entries: list[object]) -> None:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = MANIFEST_PATH.with_name(f".{MANIFEST_PATH.name}.tmp")

    try:
        with temporary_path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(entries, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary_path, MANIFEST_PATH)
    except OSError as error:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise SystemExit(f"error: could not write the manifest: {error}") from error


def discover_images() -> tuple[dict[str, tuple[int, int]], list[str]]:
    images: dict[str, tuple[int, int]] = {}
    warnings: list[str] = []

    if not IMAGES_DIR.exists():
        warnings.append(f"{IMAGES_DIR.relative_to(ROOT)} does not exist.")
        return images, warnings

    for path in sorted(IMAGES_DIR.iterdir(), key=lambda item: item.name.casefold()):
        if path.name.startswith(".") or path.name == ".gitkeep":
            continue
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        try:
            images[f"images/wallpapers/{path.name}"] = image_dimensions(path)
        except (ImageReadError, OSError) as error:
            warnings.append(f"skipped image {path.name}: {error}")

    return images, warnings


def discover_videos() -> tuple[dict[str, tuple[int, int]], list[str]]:
    videos: dict[str, tuple[int, int]] = {}
    warnings: list[str] = []

    if not VIDEOS_DIR.exists():
        return videos, warnings

    paths = [
        path for path in sorted(VIDEOS_DIR.iterdir(), key=lambda item: item.name.casefold())
        if not path.name.startswith(".")
        and path.name != ".gitkeep"
        and path.is_file()
        and path.suffix.lower() in SUPPORTED_VIDEO_EXTENSIONS
    ]
    if paths and not shutil.which("ffprobe"):
        raise SystemExit(
            "error: video files were found in videos/wallpapers/, but ffprobe is not installed. "
            "Install FFmpeg locally (ffprobe is included), or push the files and let the "
            "GitHub Actions workflow install FFmpeg on its runner."
        )

    for path in paths:
        try:
            videos[f"videos/wallpapers/{path.name}"] = video_dimensions(path)
        except (VideoReadError, OSError) as error:
            warnings.append(f"skipped video {path.name}: {error}")

    return videos, warnings


def managed_media_file(kind: str, key: str) -> Path | None:
    """Resolve a manifest path only when it belongs to a managed media folder."""
    if kind == "image":
        media_dir = IMAGES_DIR
        prefix = "images/wallpapers/"
    elif kind == "video":
        media_dir = VIDEOS_DIR
        prefix = "videos/wallpapers/"
    else:
        return None

    if not key.startswith(prefix) or not media_dir.is_dir():
        return None

    relative = key[len(prefix):]
    if not relative:
        return None

    base = media_dir.resolve()
    candidate = (media_dir / relative).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        # Never let a malformed manifest path escape the media directory.
        return None
    return candidate


def synchronise(
    entries: list[object],
    images: dict[str, tuple[int, int]],
    videos: dict[str, tuple[int, int]] | None = None,
):
    """Synchronize media, pruning missing managed files without losing metadata."""
    videos = videos or {}
    ordered_entries: list[object] = []
    existing_by_key: dict[tuple[str, str], list[dict[str, object]]] = {}
    warnings: list[str] = []
    additions: list[str] = []
    metadata_updates: list[str] = []
    removals: list[str] = []

    if not isinstance(entries, list):
        raise SystemExit("error: the manifest must be an array.")

    for entry in entries:
        if not isinstance(entry, dict):
            warnings.append("ignored a non-object manifest entry")
            ordered_entries.append(entry)
            continue

        media = manifest_media(entry)
        if media:
            kind, key = media
            managed_file = managed_media_file(kind, key)
            # Prune only when the relevant directory exists. A missing whole
            # directory can mean an incomplete checkout, so preserve entries.
            # Existing but unreadable/corrupt files are also retained for review.
            if managed_file is not None and not managed_file.is_file():
                label = managed_file.relative_to(ROOT).as_posix()
                removals.append(f"{kind}: {label}")
                continue
            existing_by_key.setdefault(media, []).append(entry)

        ordered_entries.append(entry)

    valid_orders = [
        order
        for entry in ordered_entries
        if isinstance(entry, dict)
        if (order := numeric_order(entry.get("order"))) is not None
    ]
    next_order = (max(valid_orders) if valid_orders else 0) + 10

    discovered: list[tuple[str, str, tuple[int, int]]] = [
        ("image", key, dimensions) for key, dimensions in images.items()
    ] + [("video", key, dimensions) for key, dimensions in videos.items()]

    for kind, key, dimensions in discovered:
        found_entries = existing_by_key.get((kind, key), [])
        width, height = dimensions
        orientation = orientation_for(width, height)

        if found_entries:
            for entry in found_entries:
                changed = False
                if entry.get("width") != width:
                    entry["width"] = width
                    changed = True
                if entry.get("height") != height:
                    entry["height"] = height
                    changed = True
                if entry.get("orientation") != orientation:
                    entry["orientation"] = orientation
                    changed = True
                if changed:
                    metadata_updates.append(str(entry.get("video" if kind == "video" else "image") or key))
            continue

        filename = key.rsplit("/", 1)[-1]
        entry: dict[str, object] = {
            "id": stable_id(key),
            "title": title_from_filename(filename),
            "width": width,
            "height": height,
            "orientation": orientation,
            "order": format_order(next_order),
        }
        if kind == "video":
            entry["type"] = "video"
            entry["video"] = key
        else:
            entry["image"] = key
        next_order += 10
        ordered_entries.append(entry)
        existing_by_key[(kind, key)] = [entry]
        additions.append(f"{kind}: {filename}")

    return ordered_entries, additions, metadata_updates, removals, warnings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Synchronize images and animated wallpapers with the manifest."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would change without writing data/wallpapers.json",
    )
    args = parser.parse_args()

    entries = load_manifest()
    images, image_warnings = discover_images()
    videos, video_warnings = discover_videos()
    entries, additions, metadata_updates, removals, sync_warnings = synchronise(entries, images, videos)
    warnings = image_warnings + video_warnings + sync_warnings

    total = sum(1 for entry in entries if isinstance(entry, dict))
    print(
        f"Scanned {len(images)} image{'s' if len(images) != 1 else ''} in "
        f"{IMAGES_DIR.relative_to(ROOT)} and {len(videos)} video"
        f"{'s' if len(videos) != 1 else ''} in {VIDEOS_DIR.relative_to(ROOT)}."
    )

    for media in additions:
        print(f"  add  {media}")
    for media in metadata_updates:
        print(f"  sync {media}")
    for media in removals:
        print(f"  remove {media} (file no longer exists)")
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)

    changed = bool(additions or metadata_updates or removals)
    if args.dry_run:
        if changed:
            print(
                f"Dry run: would add {len(additions)}, update {len(metadata_updates)}, "
                f"and remove {len(removals)} missing entr{'y' if len(removals) == 1 else 'ies'}; "
                f"manifest would contain {total} wallpapers."
            )
        else:
            print(f"Dry run: manifest is already up to date ({total} wallpapers).")
        return 0

    if changed:
        write_manifest(entries)
        print(
            f"Updated data/wallpapers.json: added {len(additions)}, "
            f"refreshed {len(metadata_updates)}, removed {len(removals)} missing media. "
            f"{total} wallpapers total."
        )
    else:
        print(f"data/wallpapers.json is up to date ({total} wallpapers).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

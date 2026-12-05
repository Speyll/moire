#!/usr/bin/env python3
"""Generate lightweight WebP gallery previews from the wallpaper manifest.

Original media remains untouched and is still used by feeds, direct links and
full-resolution previews. This script only writes derived files under the
ignored `thumbnails/` directory for the GitHub Pages deployment artifact.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
THUMBNAILS_DIR = ROOT / "thumbnails"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from sync_wallpapers import load_manifest, manifest_media, normalize_media_key  # noqa: E402

VIDEO_EXTENSIONS = {".mp4", ".m4v", ".webm", ".ogv"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}


def output_for_key(key: str) -> Path | None:
    """Map an approved repository media path to its generated WebP preview."""
    path = PurePosixPath(key)
    if path.is_absolute() or ".." in path.parts:
        return None
    if not (key.startswith("images/wallpapers/") or key.startswith("videos/wallpapers/")):
        return None

    output = (THUMBNAILS_DIR / Path(*path.parts)).with_name(path.name + ".webp")
    try:
        output.resolve().relative_to(THUMBNAILS_DIR.resolve())
    except ValueError:
        return None
    return output


def run_ffmpeg(
    ffmpeg: str,
    source: Path,
    output: Path,
    *,
    video: bool,
    max_dimension: int,
    quality: int,
    seek_seconds: float,
) -> tuple[bool, str]:
    """Write one aspect-correct WebP frame, allowing ffmpeg autorotation."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.stem}.tmp.webp")
    temporary.unlink(missing_ok=True)

    scale_filter = (
        f"scale=w='min({max_dimension},iw)':h='min({max_dimension},ih)':"
        "force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
    )

    def command(seek: float | None) -> list[str]:
        args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        if video and seek is not None:
            args.extend(["-ss", f"{seek:.3f}"])
        args.extend(["-i", str(source)])
        # Uppercase V excludes attached cover-art streams in video containers.
        args.extend(["-map", "0:V:0" if video else "0:v:0"])
        args.extend(
            [
                "-frames:v", "1",
                "-vf", scale_filter,
                "-an", "-sn", "-dn",
                "-c:v", "libwebp",
                "-quality", str(quality),
                "-compression_level", "6",
                "-preset", "picture",
                "-f", "webp",
                str(temporary),
            ]
        )
        return args

    attempts = [seek_seconds, 0.0] if video and seek_seconds > 0 else [None]
    last_error = "ffmpeg did not produce a thumbnail"

    for seek in attempts:
        result = subprocess.run(command(seek), capture_output=True, text=True, check=False)
        if result.returncode == 0 and temporary.is_file() and temporary.stat().st_size > 0:
            temporary.replace(output)
            return True, ""
        detail = (result.stderr or "").strip()
        if detail:
            last_error = detail.splitlines()[-1]
        temporary.unlink(missing_ok=True)

    return False, last_error


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate small WebP previews for the Moiré gallery."
    )
    parser.add_argument("--max-dimension", type=int, default=640)
    parser.add_argument("--quality", type=int, default=84)
    parser.add_argument("--seek", type=float, default=0.7,
                        help="video preview frame timestamp in seconds (default: 0.7)")
    parser.add_argument("--force", action="store_true", help="regenerate even when previews are newer")
    args = parser.parse_args()

    if args.max_dimension < 64 or args.max_dimension > 2048:
        parser.error("--max-dimension must be between 64 and 2048")
    if args.quality < 1 or args.quality > 100:
        parser.error("--quality must be between 1 and 100")
    if args.seek < 0:
        parser.error("--seek cannot be negative")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit(
            "error: ffmpeg is required to generate gallery thumbnails. "
            "Install FFmpeg locally or let the GitHub Actions runner install it."
        )

    entries = load_manifest()
    expected: set[Path] = set()
    generated = skipped = failed = 0
    original_bytes = thumbnail_bytes = 0

    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        media = manifest_media(entry)
        if not media:
            continue
        kind, key = media
        suffix = Path(key).suffix.lower()
        if kind == "image" and suffix not in IMAGE_EXTENSIONS:
            continue
        if kind == "video" and suffix not in VIDEO_EXTENSIONS:
            continue

        output = output_for_key(key)
        if output is None:
            print(f"warning: skipped unsafe or unsupported manifest path: {key}", file=sys.stderr)
            skipped += 1
            continue
        expected.add(output)

        source = (ROOT / Path(*PurePosixPath(key).parts)).resolve()
        try:
            source.relative_to(ROOT.resolve())
        except ValueError:
            print(f"warning: skipped path outside repository: {key}", file=sys.stderr)
            skipped += 1
            continue

        if not source.is_file():
            print(f"warning: source media is missing; no thumbnail generated: {key}", file=sys.stderr)
            skipped += 1
            continue

        try:
            source_size = source.stat().st_size
            if (
                not args.force
                and output.is_file()
                and output.stat().st_mtime_ns >= source.stat().st_mtime_ns
            ):
                thumbnail_size = output.stat().st_size
                original_bytes += source_size
                thumbnail_bytes += thumbnail_size
                skipped += 1
                continue
        except OSError:
            pass

        ok, error = run_ffmpeg(
            ffmpeg,
            source,
            output,
            video=kind == "video",
            max_dimension=args.max_dimension,
            quality=args.quality,
            seek_seconds=args.seek,
        )
        if not ok:
            print(f"warning: could not generate thumbnail for {key}: {error}", file=sys.stderr)
            failed += 1
            continue

        source_size = source.stat().st_size
        thumbnail_size = output.stat().st_size
        original_bytes += source_size
        thumbnail_bytes += thumbnail_size
        generated += 1
        print(
            f"generated {output.relative_to(ROOT).as_posix()} "
            f"({thumbnail_size / 1024:.1f} KiB from {source_size / 1024:.1f} KiB)"
        )

    # Remove only stale files from our generated thumbnail directory.
    if THUMBNAILS_DIR.is_dir():
        for existing in THUMBNAILS_DIR.rglob("*.webp"):
            if existing not in expected:
                existing.unlink(missing_ok=True)

    total = generated + skipped + failed
    if total == 0:
        print("No supported media entries found; no thumbnails generated.")
    else:
        ratio = (thumbnail_bytes / original_bytes * 100) if original_bytes else 0
        print(
            f"Thumbnail generation complete: {generated} generated, {skipped} skipped, "
            f"{failed} failed. Approximate combined size: {thumbnail_bytes / 1024 / 1024:.2f} MiB "
            f"({ratio:.1f}% of original media bytes processed)."
        )

    # Thumbnail failures should not block a deployment: the gallery keeps the
    # original URL for opening/copying, and still images can fall back to it.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

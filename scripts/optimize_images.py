#!/usr/bin/env python3
"""Convert plant and gallery images to 1400px-max WebP and generate 400px WebP thumbnails."""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_photos import slugify  # noqa: E402

ROOT = SCRIPTS_DIR.parent
PHOTOS_JSON = ROOT / "data" / "photos.json"
GALLERY_JSON = ROOT / "data" / "gallery.json"
IMAGES_DIR = ROOT / "images"
THUMBS_DIR = IMAGES_DIR / "thumbs"

MAX_DISPLAY_EDGE = 1400
MAX_THUMB_EDGE = 400
DISPLAY_QUALITY = 80
THUMB_QUALITY = 75


def verify_webp(path: Path) -> tuple[int, int] | None:
    """Verify a WebP file on disk using Pillow verify() + load() and return (width, height)."""
    if not path.exists():
        return None
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im2:
            im2.load()
            return im2.size
    except Exception:
        return None


def to_rgb(im: Image.Image) -> Image.Image:
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        alpha = im.convert("RGBA")
        bg.paste(alpha, mask=alpha.split()[3])
        return bg
    if im.mode != "RGB":
        return im.convert("RGB")
    return im


def convert_to_webp(src_rel: str, force: bool = False) -> tuple[str, str, int, int]:
    """Convert a single source image path to WebP (max edge 1400px). Returns (src_rel, dst_rel, w, h)."""
    src_path = ROOT / src_rel
    dst_rel = str(Path(src_rel).with_suffix(".webp"))
    dst_path = ROOT / dst_rel
    dst_path.parent.mkdir(parents=True, exist_ok=True)

    if not force and dst_path.exists():
        dims = verify_webp(dst_path)
        if dims is not None and max(dims) <= MAX_DISPLAY_EDGE:
            return src_rel, dst_rel, dims[0], dims[1]

    if not src_path.exists():
        raise FileNotFoundError(f"Missing source image: {src_rel}")

    with Image.open(src_path) as im:
        rgb = to_rgb(im)
        if max(rgb.size) > MAX_DISPLAY_EDGE:
            rgb.thumbnail((MAX_DISPLAY_EDGE, MAX_DISPLAY_EDGE), Image.Resampling.LANCZOS)
        rgb.save(dst_path, format="WEBP", quality=DISPLAY_QUALITY, method=4)

    dims = verify_webp(dst_path)
    if dims is None:
        raise RuntimeError(f"WebP verification failed for {dst_rel}")
    return src_rel, dst_rel, dims[0], dims[1]


def build_thumb(botanical: str, src_rel: str, force: bool = False) -> tuple[str, str]:
    """Generate a 400px-max WebP thumbnail for `botanical` from `src_rel`."""
    slug = slugify(botanical)
    thumb_rel = f"images/thumbs/{slug}.webp"
    thumb_path = ROOT / thumb_rel
    thumb_path.parent.mkdir(parents=True, exist_ok=True)

    if not force and thumb_path.exists():
        dims = verify_webp(thumb_path)
        if dims is not None and max(dims) <= MAX_THUMB_EDGE:
            return botanical, thumb_rel

    src_path = ROOT / src_rel
    if not src_path.exists():
        raise FileNotFoundError(f"Missing image for thumbnail ({botanical}): {src_rel}")

    with Image.open(src_path) as im:
        rgb = to_rgb(im)
        if max(rgb.size) > MAX_THUMB_EDGE:
            rgb.thumbnail((MAX_THUMB_EDGE, MAX_THUMB_EDGE), Image.Resampling.LANCZOS)
        rgb.save(thumb_path, format="WEBP", quality=THUMB_QUALITY, method=4)

    dims = verify_webp(thumb_path)
    if dims is None:
        raise RuntimeError(f"Thumbnail verification failed for {thumb_rel}")
    return botanical, thumb_rel


def main() -> int:
    parser = argparse.ArgumentParser(description="Optimize plant images to WebP + 400px thumbnails.")
    parser.add_argument("--workers", type=int, default=8, help="Concurrent worker count (default: 8)")
    parser.add_argument("--force", action="store_true", help="Re-encode existing WebP files")
    args = parser.parse_args()

    photos: dict[str, dict[str, Any]] = json.loads(PHOTOS_JSON.read_text(encoding="utf-8"))
    gallery: dict[str, list[dict[str, Any]]] = json.loads(GALLERY_JSON.read_text(encoding="utf-8"))

    # Collect unique display image paths
    unique_paths: set[str] = set()
    for ph in photos.values():
        if ph.get("path"):
            unique_paths.add(ph["path"])
    for items in gallery.values():
        for it in items:
            if it.get("path"):
                unique_paths.add(it["path"])

    before_bytes = sum((ROOT / p).stat().st_size for p in unique_paths if (ROOT / p).exists())
    print(f"Unique display images: {len(unique_paths)} ({before_bytes / 1e6:.1f} MB)")

    converted: dict[str, tuple[str, int, int]] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(convert_to_webp, rel, args.force): rel for rel in sorted(unique_paths)}
        done = 0
        for fut in as_completed(futs):
            src_rel, dst_rel, w, h = fut.result()
            converted[src_rel] = (dst_rel, w, h)
            done += 1
            if done % 250 == 0 or done == len(futs):
                print(f"  Converted {done}/{len(futs)} display images")

    # Update photos.json & gallery.json with WebP paths and dimensions
    for ph in photos.values():
        old = ph["path"]
        dst_rel, w, h = converted[old]
        ph["path"] = dst_rel
        ph["width"] = w
        ph["height"] = h

    for items in gallery.values():
        for it in items:
            old = it["path"]
            dst_rel, w, h = converted[old]
            it["path"] = dst_rel
            it["width"] = w
            it["height"] = h

    # Generate 400px thumbnails per unique taxon
    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(build_thumb, bot, ph["path"], args.force): bot
            for bot, ph in photos.items()
        }
        done = 0
        for fut in as_completed(futs):
            bot, thumb_rel = fut.result()
            photos[bot]["thumb"] = thumb_rel
            done += 1
            if done % 100 == 0 or done == len(futs):
                print(f"  Generated {done}/{len(futs)} thumbnails")

    # Verify all target WebPs before removing old JPEGs
    referenced_webp: set[str] = set()
    for ph in photos.values():
        referenced_webp.add(ph["path"])
        referenced_webp.add(ph["thumb"])
    for items in gallery.values():
        for it in items:
            referenced_webp.add(it["path"])

    for rel in sorted(referenced_webp):
        if verify_webp(ROOT / rel) is None:
            raise RuntimeError(f"Post-conversion verification failed for {rel}")

    # Persist updated JSON metadata
    PHOTOS_JSON.write_text(
        json.dumps({k: photos[k] for k in sorted(photos)}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    GALLERY_JSON.write_text(
        json.dumps({k: gallery[k] for k in sorted(gallery)}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # Remove old non-WebP files that were converted
    removed = 0
    for old_rel in unique_paths:
        dst_rel, _, _ = converted[old_rel]
        if old_rel != dst_rel:
            old_path = ROOT / old_rel
            if old_path.exists():
                old_path.unlink()
                removed += 1

    after_bytes = sum((ROOT / p).stat().st_size for p in referenced_webp)
    thumb_bytes = sum((ROOT / ph["thumb"]).stat().st_size for ph in photos.values())
    print(f"\nRemoved {removed} superseded source images.")
    print(f"After: {len(referenced_webp)} WebP files = {after_bytes / 1e6:.1f} MB (thumbs: {thumb_bytes / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

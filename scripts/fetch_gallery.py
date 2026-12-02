#!/usr/bin/env python3
"""Fetch, verify, deduplicate, and store 2-3 additional gallery photos per taxon."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

# Allow importing shared helpers from scripts/fetch_photos.py
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_photos import (  # noqa: E402
    PHOTOS_JSON,
    PLANTS_JSON,
    ROOT,
    _download_and_validate,
    _is_bad_image_url,
    _request_with_retry,
    build_candidates,
    slugify,
    verify_saved_image,
)

GALLERY_DIR = ROOT / "images" / "gallery"
GALLERY_JSON = ROOT / "data" / "gallery.json"

TARGET_ADDITIONAL = 3  # Aim for 3 additional photos (4 total including primary)
MIN_ADDITIONAL = 2     # Minimum 2 additional photos (3 total including primary)
COMMONS_MIN_WIDTH = 600

HERBARIUM_TOKENS = (
    "herbarium",
    "specimen",
    "exsiccat",
    "syntype",
    "holotype",
    "isotype",
    "lectotype",
    "paratype",
    "mnhn-",
    "nybg",
    "kew-",
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_herbarium_url(url: str) -> bool:
    lower = url.lower()
    filename = lower.rsplit("/", 1)[-1]
    return any(tok in filename for tok in HERBARIUM_TOKENS)


def _upgrade_inat_url(url: str) -> str:
    if "/medium." in url:
        return url.replace("/medium.", "/large.")
    if "/square." in url:
        return url.replace("/square.", "/large.")
    if "/small." in url:
        return url.replace("/small.", "/large.")
    return url


def _clean_html(text: str | None) -> str:
    if not text:
        return ""
    import re
    return " ".join(re.sub(r"<[^>]+>", " ", text).split()).strip()


def lookup_inaturalist_gallery(name: str) -> list[dict[str, str]]:
    """Query iNaturalist Taxa API and return candidate photo metadata dicts."""
    api = "https://api.inaturalist.org/v1/taxa"
    params = {
        "q": name,
        "rank": "species,genus,subspecies,variety,hybrid",
        "per_page": 3,
    }
    resp = _request_with_retry(api, params=params)
    if resp is None:
        return []
    try:
        data = resp.json()
    except ValueError:
        return []

    items: list[dict[str, str]] = []
    seen: set[str] = set()
    queried_genus = name.split()[0].lower() if name.split() else ""
    for taxon in data.get("results", []):
        if taxon.get("iconic_taxon_name") != "Plantae":
            continue
        matched = taxon.get("name", "")
        matched_genus = matched.split()[0].lower() if matched.split() else ""
        if not queried_genus or matched_genus != queried_genus:
            continue
        taxon_id = taxon.get("id")
        taxon_url = f"https://www.inaturalist.org/taxa/{taxon_id}" if taxon_id else "https://www.inaturalist.org"
        taxon_photos = taxon.get("taxon_photos") or []
        for tp in taxon_photos:
            photo = tp.get("photo") if isinstance(tp, dict) else None
            if not isinstance(photo, dict):
                continue
            url = photo.get("original_url") or photo.get("medium_url") or photo.get("url")
            if not url:
                continue
            url = _upgrade_inat_url(url)
            if url not in seen and not _is_bad_image_url(url):
                seen.add(url)
                items.append({
                    "url": url,
                    "sourceUrl": taxon_url,
                    "attribution": photo.get("attribution") or "",
                    "license": photo.get("license_code") or "",
                })
        default_photo = taxon.get("default_photo")
        if isinstance(default_photo, dict):
            url = default_photo.get("original_url") or default_photo.get("medium_url") or default_photo.get("url")
            if url:
                url = _upgrade_inat_url(url)
                if url not in seen and not _is_bad_image_url(url):
                    seen.add(url)
                    items.append({
                        "url": url,
                        "sourceUrl": taxon_url,
                        "attribution": default_photo.get("attribution") or "",
                        "license": default_photo.get("license_code") or "",
                    })
    return items


def lookup_wikimedia_gallery(name: str) -> list[dict[str, str]]:
    """Query Wikimedia Commons API and return candidate photo metadata dicts, prioritizing live photos."""
    api = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": 6,
        "gsrsearch": name,
        "gsrlimit": 8,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": 1400,
        "format": "json",
    }
    resp = _request_with_retry(api, params=params)
    if resp is None:
        return []
    try:
        data = resp.json()
    except ValueError:
        return []

    pages = data.get("query", {}).get("pages", {})
    live_items: list[dict[str, str]] = []
    herbarium_items: list[dict[str, str]] = []
    seen: set[str] = set()

    for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
        infos = page.get("imageinfo", [])
        if not infos:
            continue
        info = infos[0]
        mime = info.get("mime", "")
        if mime not in ("image/jpeg", "image/png"):
            continue
        if info.get("width", 0) < COMMONS_MIN_WIDTH:
            continue
        url = info.get("thumburl") or info.get("url")
        if not url or _is_bad_image_url(url) or url in seen:
            continue
        seen.add(url)
        em = info.get("extmetadata") or {}
        artist = _clean_html((em.get("Artist") or {}).get("value"))
        license_name = _clean_html((em.get("LicenseShortName") or {}).get("value"))
        attribution = f"{artist} ({license_name})" if artist and license_name else (artist or license_name)
        meta = {
            "url": url,
            "sourceUrl": info.get("descriptionurl") or url,
            "attribution": attribution,
            "license": license_name,
        }
        if _is_herbarium_url(url) or _is_herbarium_url(page.get("title", "")):
            herbarium_items.append(meta)
        else:
            live_items.append(meta)

    return live_items + herbarium_items


def fetch_gallery_for_taxon(
    botanical: str,
    genus: str | None,
    primary_entry: dict[str, Any],
    existing_gallery: list[dict[str, Any]] | None = None,
    force: bool = False,
) -> tuple[str, list[dict[str, Any]]]:
    """Fetch 2-3 additional distinct gallery photos for a single botanical taxon."""
    slug = slugify(botanical)
    primary_item = {
        "path": primary_entry["path"],
        "width": primary_entry["width"],
        "height": primary_entry["height"],
        "source": primary_entry["source"],
    }
    for meta_key in ("sourceUrl", "attribution", "license"):
        if primary_entry.get(meta_key):
            primary_item[meta_key] = primary_entry[meta_key]

    seen_hashes: set[str] = set()
    primary_path = ROOT / primary_entry["path"]
    if primary_path.exists():
        seen_hashes.add(_sha256(primary_path.read_bytes()))

    additional: list[dict[str, Any]] = []
    if not force and existing_gallery:
        for item in existing_gallery[1:]:
            p = ROOT / item.get("path", "")
            dims = verify_saved_image(p)
            if dims is None:
                continue
            h = _sha256(p.read_bytes())
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            preserved = {
                "path": item["path"],
                "width": dims[0],
                "height": dims[1],
                "source": item.get("source", "Unknown"),
            }
            for meta_key in ("sourceUrl", "attribution", "license"):
                if item.get(meta_key):
                    preserved[meta_key] = item[meta_key]
            additional.append(preserved)
            if len(additional) >= TARGET_ADDITIONAL:
                break

    if len(additional) >= TARGET_ADDITIONAL:
        return botanical, [primary_item] + additional[:TARGET_ADDITIONAL]

    candidates = build_candidates(botanical, genus)
    matched_taxon = primary_entry.get("matchedTaxon")
    if matched_taxon and matched_taxon not in candidates:
        candidates.append(matched_taxon)
    seen_urls: set[str] = set()

    def try_add_from_source(cand_items: list[dict[str, str]], source_name: str) -> None:
        for cand_meta in cand_items:
            if len(additional) >= TARGET_ADDITIONAL:
                return
            url = cand_meta["url"]
            if url in seen_urls:
                continue
            seen_urls.add(url)
            res = _download_and_validate(url)
            if not res:
                continue
            jpeg_bytes, w, h = res
            img_hash = _sha256(jpeg_bytes)
            if img_hash in seen_hashes:
                continue
            seen_hashes.add(img_hash)
            idx = len(additional) + 2  # -2.jpg, -3.jpg, -4.jpg
            rel_path = f"images/gallery/{slug}-{idx}.jpg"
            out_path = ROOT / rel_path
            out_path.write_bytes(jpeg_bytes)
            item_out: dict[str, Any] = {
                "path": rel_path,
                "width": w,
                "height": h,
                "source": source_name,
            }
            for meta_key in ("sourceUrl", "attribution", "license"):
                if cand_meta.get(meta_key):
                    item_out[meta_key] = cand_meta[meta_key]
            additional.append(item_out)

    # Pass 1: iNaturalist taxon_photos across candidate names
    for cand in candidates:
        if len(additional) >= TARGET_ADDITIONAL:
            break
        inat_urls = lookup_inaturalist_gallery(cand)
        try_add_from_source(inat_urls, "iNaturalist")

    # Pass 2: Wikimedia Commons across candidate names if we still need more
    if len(additional) < TARGET_ADDITIONAL:
        for cand in candidates:
            if len(additional) >= TARGET_ADDITIONAL:
                break
            commons_urls = lookup_wikimedia_gallery(cand)
            try_add_from_source(commons_urls, "Wikimedia Commons")

    return botanical, [primary_item] + additional


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch 2-3 additional gallery photos per taxon")
    parser.add_argument("--workers", type=int, default=6, help="Number of concurrent workers (default: 6)")
    parser.add_argument("--force", action="store_true", help="Re-download even if already present in gallery.json")
    args = parser.parse_args()

    if not PHOTOS_JSON.exists():
        print(f"ERROR: {PHOTOS_JSON} not found. Run scripts/fetch_photos.py first.", file=sys.stderr)
        return 1

    GALLERY_DIR.mkdir(parents=True, exist_ok=True)

    plants_data = json.loads(PLANTS_JSON.read_text(encoding="utf-8"))
    photos_data: dict[str, dict[str, Any]] = json.loads(PHOTOS_JSON.read_text(encoding="utf-8"))

    taxa: dict[str, str | None] = {}
    for p in plants_data["plants"]:
        bot = p["botanical"]
        if bot not in taxa:
            taxa[bot] = p.get("genus")

    existing_gallery: dict[str, list[dict[str, Any]]] = {}
    if GALLERY_JSON.exists() and not args.force:
        try:
            existing_gallery = json.loads(GALLERY_JSON.read_text(encoding="utf-8"))
        except Exception:
            existing_gallery = {}

    results: dict[str, list[dict[str, Any]]] = {}
    todo: list[tuple[str, str | None]] = []

    for bot, genus in taxa.items():
        if bot not in photos_data:
            print(f"ERROR: {bot} missing from {PHOTOS_JSON}", file=sys.stderr)
            return 1
        if not args.force and bot in existing_gallery:
            items = existing_gallery[bot]
            if len(items) >= 1 + MIN_ADDITIONAL:
                all_valid = all(verify_saved_image(ROOT / it["path"]) is not None for it in items)
                if all_valid:
                    results[bot] = items
                    continue
        todo.append((bot, genus))

    print(f"Total unique taxa: {len(taxa)}")
    print(f"Already complete (>= 3 photos): {len(results)}, To fetch: {len(todo)}")

    if todo:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            future_map = {
                pool.submit(
                    fetch_gallery_for_taxon,
                    bot,
                    genus,
                    photos_data[bot],
                    existing_gallery.get(bot),
                    args.force,
                ): bot
                for bot, genus in todo
            }
            completed = 0
            for fut in as_completed(future_map):
                bot = future_map[fut]
                completed += 1
                try:
                    _, gallery_list = fut.result()
                    results[bot] = gallery_list
                except Exception as exc:
                    print(f"[{completed}/{len(todo)}] ERROR {bot}: {exc}")
                    primary_entry = photos_data[bot]
                    results[bot] = [{
                        "path": primary_entry["path"],
                        "width": primary_entry["width"],
                        "height": primary_entry["height"],
                        "source": primary_entry["source"],
                    }]
                if completed % 25 == 0 or completed == len(todo):
                    print(f"[{completed}/{len(todo)}] {bot}: {len(results[bot])} total photos")

    ordered_results = {k: results[k] for k in sorted(results)}
    GALLERY_JSON.write_text(json.dumps(ordered_results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Verification pass over all gallery images
    corrupt_count = 0
    total_gallery_downloaded = 0
    under_three: list[tuple[str, int]] = []
    at_least_three = 0

    for bot, items in ordered_results.items():
        if len(items) >= 3:
            at_least_three += 1
        else:
            under_three.append((bot, len(items)))
        total_gallery_downloaded += max(0, len(items) - 1)
        for it in items:
            if verify_saved_image(ROOT / it["path"]) is None:
                corrupt_count += 1

    print("\n=== GALLERY SUMMARY ===")
    print(f"Total unique taxa: {len(ordered_results)}")
    print(f"Taxa with >= 3 photos: {at_least_three}/{len(ordered_results)}")
    print(f"Total additional gallery images downloaded: {total_gallery_downloaded}")
    print(f"Taxa with < 3 photos: {len(under_three)}")
    for bot, cnt in under_three:
        print(f"  - {bot}: {cnt} photos")
    print(f"Corrupt or undersized images: {corrupt_count}")

    return 0 if corrupt_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())

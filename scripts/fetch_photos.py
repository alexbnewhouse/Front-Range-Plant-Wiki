#!/usr/bin/env python3
"""Fetch, verify, and store high-resolution plant photos for all unique botanical names in data/plants.json."""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
PLANTS_JSON = ROOT / "data" / "plants.json"
PHOTOS_JSON = ROOT / "data" / "photos.json"
IMAGES_DIR = ROOT / "images" / "plants"

USER_AGENT = "FrontRangePlantWiki/1.0 (https://github.com/alexbnewhouse/Front-Range-Plant-Wiki; plant-database)"
MIN_WIDTH = 500
MIN_HEIGHT = 350
REQUEST_TIMEOUT = 20

# Known typo and synonym fixes
KNOWN_FIXES: dict[str, list[str]] = {
    "Euonymus europaeus": ["Euonymus europaeus"],
    "Salvia aethiopis": ["Salvia aethiopis"],
    "Erianthus ravennae": ["Saccharum ravennae", "Tripidium ravennae"],
    "Euphorbia epithymoides (aka E. polychroma)": ["Euphorbia epithymoides", "Euphorbia polychroma"],
    "Manfreda virginica (aka Agave virginica)": ["Manfreda virginica", "Agave virginica"],
    "Petrorhagia saxifraga (aka Tunica saxifraga)": ["Petrorhagia saxifraga", "Tunica saxifraga"],
    "Aster linariifolius": ["Ionactis linariifolia"],
    "Pardanthopsis dichotoma": ["Iris dichotoma"],
    "Cowania neomexicana": ["Purshia stansburiana", "Purshia mexicana"],
    "Aster kumleinii": ["Symphyotrichum oblongifolium"],
    "Nemastylis acuta": ["Nemastylis geminiflora"],
    "Calamintha": ["Clinopodium nepeta", "Calamintha"],
    "Cheiranthus allionii": ["Erysimum × marshallii", "Erysimum"],
    "Jurinella": ["Jurinea moschus", "Jurinea"],
    "Aeoniopsis cabulica": ["Bukiniczia cabulica"],
    "Aster porteri": ["Symphyotrichum porteri"],
    "Spraguea umbellata": ["Calyptridium umbellatum"],
    "Lesquerella": ["Lesquerella", "Physaria"],
}

BAD_FILENAME_TOKENS = (
    ".svg",
    "map",
    "range",
    "diagram",
    "flag",
    "logo",
    "icon",
    "distribution",
    "locator",
    "coat_of_arms",
    "symbol",
)

_thread_local = threading.local()


def get_session() -> requests.Session:
    """Return a thread-local requests.Session with polite headers."""
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        _thread_local.session = session
    return session


def slugify(name: str) -> str:
    """Create a deterministic lowercase alphanumeric + hyphen slug from a botanical name."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        clean = " ".join(item.split()).strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def _strip_cultivars(name: str) -> str:
    return re.sub(r"'[^']*'", "", name).strip()


def build_candidates(botanical: str, genus: str | None = None) -> list[str]:
    """Generate candidate search names in priority order for a botanical name."""
    candidates: list[str] = []

    if botanical in KNOWN_FIXES:
        candidates.extend(KNOWN_FIXES[botanical])

    # Handle slash-separated genera like Gilia/Ipomopsis
    if "/" in botanical:
        for part in botanical.split("/"):
            part = part.strip()
            if part:
                candidates.append(part)

    # Handle (aka ...)
    aka_match = re.search(r"\(aka\s+([^)]+)\)", botanical, flags=re.IGNORECASE)
    base = re.sub(r"\([^)]*\)", "", botanical).strip()
    if aka_match:
        aka_text = aka_match.group(1).strip()
        candidates.append(base)
        # Expand abbreviated genus like "E. polychroma"
        first_word = base.split()[0] if base.split() else ""
        if re.match(r"^[A-Z]\.\s+", aka_text) and first_word:
            candidates.append(f"{first_word} {aka_text.split(None, 1)[1]}")
        else:
            candidates.append(aka_text)

    # Handle comma-separated grouped entries (e.g. "Rhus aromatica, R. glabra, R. trilobata")
    if "," in base:
        parts = [p.strip() for p in base.split(",") if p.strip()]
        first_clean = _strip_cultivars(parts[0])
        if first_clean:
            candidates.append(first_clean)
        first_genus = first_clean.split()[0] if first_clean.split() else ""
        for p in parts[1:]:
            p_clean = _strip_cultivars(p)
            if not p_clean:
                continue
            if re.match(r"^[A-Z]\.\s+", p_clean) and first_genus:
                rest = p_clean.split(None, 1)[1]
                if rest and rest != "x":
                    candidates.append(f"{first_genus} {rest}")
            elif not p_clean.startswith("'"):
                candidates.append(p_clean)
    else:
        candidates.append(base)

    # Expand cultivar stripping, hybrid symbol variations, and var./ssp. fallbacks
    expanded: list[str] = []
    for c in candidates:
        expanded.append(c)
        no_cultivar = _strip_cultivars(c)
        if no_cultivar and no_cultivar != c:
            expanded.append(no_cultivar)
        for v in (c, no_cultivar):
            if not v:
                continue
            if " x " in v:
                expanded.append(v.replace(" x ", " × "))
                expanded.append(v.replace(" x ", " "))
            elif " × " in v:
                expanded.append(v.replace(" × ", " x "))
                expanded.append(v.replace(" × ", " "))
            # Strip var. / ssp. / subsp.
            no_var = re.sub(r"\s+(?:var\.|ssp\.|subsp\.)\s+.*$", "", v, flags=re.IGNORECASE).strip()
            if no_var and no_var != v:
                expanded.append(no_var)

    # Fallback to genus
    if genus:
        expanded.append(genus.strip())
    elif base:
        expanded.append(base.split()[0])

    return _dedupe(expanded)


def _request_with_retry(url: str, params: dict[str, Any] | None = None, max_retries: int = 3) -> requests.Response | None:
    session = get_session()
    for attempt in range(max_retries):
        try:
            resp = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 429 or resp.status_code >= 500:
                wait = (2 ** attempt) + 0.5
                time.sleep(wait)
                continue
            if resp.status_code == 200:
                return resp
            return None
        except requests.RequestException:
            if attempt < max_retries - 1:
                time.sleep(1.0 + attempt)
            else:
                return None
    return None


def _is_bad_image_url(url: str) -> bool:
    lower = url.lower()
    if lower.endswith(".svg") or ".svg/" in lower:
        return True
    filename = lower.rsplit("/", 1)[-1]
    return any(tok in filename for tok in BAD_FILENAME_TOKENS)


def _download_and_validate(url: str) -> tuple[bytes, int, int] | None:
    """Download image URL, verify with PIL, check dimensions >= MIN_WIDTH x MIN_HEIGHT."""
    if not url or _is_bad_image_url(url):
        return None
    resp = _request_with_retry(url, max_retries=2)
    if resp is None or not resp.content:
        return None
    data = resp.content
    try:
        with Image.open(BytesIO(data)) as im:
            im.verify()
        with Image.open(BytesIO(data)) as im2:
            im2 = ImageOps.exif_transpose(im2)
            w, h = im2.size
            if w < MIN_WIDTH or h < MIN_HEIGHT:
                return None
            # Convert to RGB JPEG cleanly
            if im2.mode in ("RGBA", "LA") or (im2.mode == "P" and "transparency" in im2.info):
                bg = Image.new("RGB", im2.size, (255, 255, 255))
                alpha = im2.convert("RGBA")
                bg.paste(alpha, mask=alpha.split()[3])
                rgb = bg
            elif im2.mode != "RGB":
                rgb = im2.convert("RGB")
            else:
                rgb = im2
            out = BytesIO()
            rgb.save(out, format="JPEG", quality=88, optimize=True)
            return out.getvalue(), w, h
    except Exception:
        return None


def lookup_wikipedia(name: str) -> tuple[str, str, str] | None:
    """Tier 1: Wikipedia API pageimages lookup. Returns (image_url, source_url, matched_title) or None."""
    api = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "titles": name,
        "redirects": 1,
        "prop": "pageimages|info",
        "piprop": "original|thumbnail",
        "pithumbsize": 1600,
        "inprop": "url",
        "format": "json",
    }
    resp = _request_with_retry(api, params=params)
    if resp is None:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    pages = data.get("query", {}).get("pages", {})
    for page_id, page in pages.items():
        if str(page_id) == "-1" or "missing" in page:
            continue
        thumb = page.get("thumbnail", {})
        orig = page.get("original", {})
        img_url = None
        if thumb.get("source") and (thumb.get("width", 0) >= MIN_WIDTH and thumb.get("height", 0) >= MIN_HEIGHT):
            img_url = thumb["source"]
        elif orig.get("source"):
            img_url = orig["source"]
        elif thumb.get("source"):
            img_url = thumb["source"]
        if not img_url or _is_bad_image_url(img_url):
            continue
        title = page.get("title", name)
        source_url = page.get("fullurl") or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
        return img_url, source_url, title
    return None


def _clean_html(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(re.sub(r"<[^>]+>", " ", text).split()).strip()


def lookup_inaturalist(name: str) -> list[tuple[str, str, str, str, str]]:
    """Tier 2: iNaturalist taxa lookup. Returns list of (image_url, source_url, matched_taxon, attribution, license)."""
    api = "https://api.inaturalist.org/v1/taxa"
    params = {
        "q": name,
        "rank": "species,genus,subspecies,variety,hybrid",
        "per_page": 5,
    }
    resp = _request_with_retry(api, params=params)
    if resp is None:
        return []
    try:
        data = resp.json()
    except ValueError:
        return []
    results = data.get("results", [])
    queried_genus = name.split()[0].lower() if name.split() else ""
    candidates: list[tuple[str, str, str, str, str]] = []
    for taxon in results:
        if taxon.get("iconic_taxon_name") != "Plantae":
            continue
        matched = taxon.get("name", "")
        matched_genus = matched.split()[0].lower() if matched.split() else ""
        if not queried_genus or matched_genus != queried_genus:
            continue
        photo = taxon.get("default_photo")
        if not photo:
            continue
        url = photo.get("original_url") or photo.get("medium_url") or photo.get("url")
        if not url:
            continue
        if "/medium." in url:
            url = url.replace("/medium.", "/large.")
        elif "/square." in url:
            url = url.replace("/square.", "/large.")
        taxon_id = taxon.get("id")
        source_url = f"https://www.inaturalist.org/taxa/{taxon_id}" if taxon_id else "https://www.inaturalist.org"
        attribution = photo.get("attribution") or ""
        license_code = photo.get("license_code") or ""
        candidates.append((url, source_url, matched, attribution, license_code))
    return candidates


def lookup_wikimedia_commons(name: str) -> list[tuple[str, str, str, str, str]]:
    """Tier 3: Wikimedia Commons search. Returns list of (image_url, source_url, matched_name, attribution, license)."""
    api = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": 6,
        "gsrsearch": f"{name} plant OR flower",
        "gsrlimit": 5,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": 1600,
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
    candidates: list[tuple[str, str, str, str, str]] = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
        infos = page.get("imageinfo", [])
        if not infos:
            continue
        info = infos[0]
        mime = info.get("mime", "")
        if mime not in ("image/jpeg", "image/png"):
            continue
        orig_w = info.get("width", 0)
        if orig_w < 800:
            continue
        url = info.get("thumburl") or info.get("url")
        if not url or _is_bad_image_url(url):
            continue
        desc_url = info.get("descriptionurl") or url
        em = info.get("extmetadata") or {}
        artist = _clean_html((em.get("Artist") or {}).get("value"))
        license_name = _clean_html((em.get("LicenseShortName") or {}).get("value"))
        attribution = f"{artist} ({license_name})" if artist and license_name else (artist or license_name)
        candidates.append((url, desc_url, name, attribution, license_name))
    return candidates


def fetch_one(botanical: str, genus: str | None, force: bool = False) -> tuple[str, dict[str, Any] | None]:
    """Fetch and verify a photo for a single botanical name across Tiers 1-3."""
    slug = slugify(botanical)
    rel_path = f"images/plants/{slug}.jpg"
    out_path = ROOT / rel_path

    candidates = build_candidates(botanical, genus)

    # Tier 1: Wikipedia
    for cand in candidates:
        hit = lookup_wikipedia(cand)
        if hit:
            img_url, source_url, matched = hit
            res = _download_and_validate(img_url)
            if res:
                jpeg_bytes, w, h = res
                out_path.write_bytes(jpeg_bytes)
                return botanical, {
                    "path": rel_path,
                    "width": w,
                    "height": h,
                    "source": "Wikipedia",
                    "sourceUrl": source_url,
                    "matchedTaxon": matched,
                }

    # Tier 2: iNaturalist
    for cand in candidates:
        hits = lookup_inaturalist(cand)
        for img_url, source_url, matched, attribution, license_code in hits:
            res = _download_and_validate(img_url)
            if res:
                jpeg_bytes, w, h = res
                out_path.write_bytes(jpeg_bytes)
                entry: dict[str, Any] = {
                    "path": rel_path,
                    "width": w,
                    "height": h,
                    "source": "iNaturalist",
                    "sourceUrl": source_url,
                    "matchedTaxon": matched,
                }
                if attribution:
                    entry["attribution"] = attribution
                if license_code:
                    entry["license"] = license_code
                return botanical, entry

    # Tier 3: Wikimedia Commons
    for cand in candidates:
        hits = lookup_wikimedia_commons(cand)
        for img_url, source_url, matched, attribution, license_name in hits:
            res = _download_and_validate(img_url)
            if res:
                jpeg_bytes, w, h = res
                out_path.write_bytes(jpeg_bytes)
                entry = {
                    "path": rel_path,
                    "width": w,
                    "height": h,
                    "source": "Wikimedia Commons",
                    "sourceUrl": source_url,
                    "matchedTaxon": matched,
                }
                if attribution:
                    entry["attribution"] = attribution
                if license_name:
                    entry["license"] = license_name
                return botanical, entry

    return botanical, None


def verify_saved_image(path: Path) -> tuple[int, int] | None:
    """Verify an image file on disk using PIL verify() and return (width, height)."""
    if not path.exists():
        return None
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im2:
            w, h = im2.size
        if w >= MIN_WIDTH and h >= MIN_HEIGHT:
            return w, h
    except Exception:
        return None
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch high-resolution plant photos for data/plants.json")
    parser.add_argument("--workers", type=int, default=8, help="Number of concurrent workers (default: 8)")
    parser.add_argument("--force", action="store_true", help="Re-download even if already present in photos.json")
    args = parser.parse_args()

    IMAGES_DIR.mkdir(parents=True, exist_ok=True)

    with PLANTS_JSON.open("r", encoding="utf-8") as f:
        plants_data = json.load(f)
    plants = plants_data["plants"]

    # Map unique botanical names to their genus
    taxa: dict[str, str | None] = {}
    for p in plants:
        bot = p["botanical"]
        if bot not in taxa:
            taxa[bot] = p.get("genus")

    # Check slug uniqueness
    slugs: dict[str, str] = {}
    for bot in taxa:
        s = slugify(bot)
        if s in slugs:
            print(f"ERROR: slug collision {s!r} between {slugs[s]!r} and {bot!r}", file=sys.stderr)
            return 1
        slugs[s] = bot

    existing: dict[str, dict[str, Any]] = {}
    if PHOTOS_JSON.exists() and not args.force:
        try:
            existing = json.loads(PHOTOS_JSON.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    results: dict[str, dict[str, Any]] = {}
    todo: list[tuple[str, str | None]] = []

    for bot, genus in taxa.items():
        if not args.force and bot in existing:
            entry = existing[bot]
            dims = verify_saved_image(ROOT / entry["path"])
            if dims is not None:
                entry["width"], entry["height"] = dims
                results[bot] = entry
                continue
        todo.append((bot, genus))

    print(f"Total unique botanical names: {len(taxa)}")
    print(f"Already valid: {len(results)}, To fetch: {len(todo)}")

    failures: list[str] = []
    if todo:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            future_map = {pool.submit(fetch_one, bot, genus, args.force): bot for bot, genus in todo}
            completed = 0
            for fut in as_completed(future_map):
                bot = future_map[fut]
                completed += 1
                try:
                    _, entry = fut.result()
                except Exception as exc:
                    print(f"[{completed}/{len(todo)}] ERROR {bot}: {exc}")
                    failures.append(bot)
                    continue
                if entry is None:
                    print(f"[{completed}/{len(todo)}] FAIL {bot}")
                    failures.append(bot)
                else:
                    # Verify saved file on disk
                    dims = verify_saved_image(ROOT / entry["path"])
                    if dims is None:
                        print(f"[{completed}/{len(todo)}] VERIFY_FAIL {bot}")
                        failures.append(bot)
                    else:
                        entry["width"], entry["height"] = dims
                        results[bot] = entry
                        if completed % 25 == 0 or completed == len(todo):
                            print(f"[{completed}/{len(todo)}] OK {bot} -> {entry['source']} ({dims[0]}x{dims[1]})")

    # Sort output deterministically by botanical name
    ordered_results = {k: results[k] for k in sorted(results)}
    PHOTOS_JSON.write_text(json.dumps(ordered_results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Final verification pass over all 422 taxa
    widths = [v["width"] for v in ordered_results.values()]
    heights = [v["height"] for v in ordered_results.values()]
    sources: dict[str, int] = {}
    for v in ordered_results.values():
        sources[v["source"]] = sources.get(v["source"], 0) + 1

    print("\n=== SUMMARY ===")
    print(f"Total unique taxa: {len(taxa)}")
    print(f"Downloaded & verified: {len(ordered_results)}/{len(taxa)}")
    print(f"Failures: {len(failures)}")
    if failures:
        print("Failed taxa:", ", ".join(failures))
    if widths:
        areas = sorted((w * h, w, h) for w, h in zip(widths, heights))
        min_res = areas[0]
        med_res = areas[len(areas) // 2]
        max_res = areas[-1]
        print(f"Min resolution: {min_res[1]}x{min_res[2]}")
        print(f"Median resolution: {med_res[1]}x{med_res[2]}")
        print(f"Max resolution: {max_res[1]}x{max_res[2]}")
        print(f"Min width: {min(widths)}, Median width: {int(statistics.median(widths))}, Max width: {max(widths)}")
        print(f"Min height: {min(heights)}, Median height: {int(statistics.median(heights))}, Max height: {max(heights)}")
    print("Sources:", sources)

    return 0 if len(ordered_results) == len(taxa) else 2


if __name__ == "__main__":
    raise SystemExit(main())

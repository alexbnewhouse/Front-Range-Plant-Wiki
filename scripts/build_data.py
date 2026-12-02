#!/usr/bin/env python3
"""Build data/plants.json from the Undaunted Garden Excel workbook."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

import openpyxl

ROOT_DIR = Path(__file__).resolve().parent.parent
WORKBOOK_PATH = ROOT_DIR / "The Undaunted Garden – Plants for Sunny, Dry Gardens.xlsx"
OUTPUT_PATH = ROOT_DIR / "data" / "plants.json"
SIZES_PATH = ROOT_DIR / "data" / "sizes.json"
PHOTOS_PATH = ROOT_DIR / "data" / "photos.json"
GALLERY_PATH = ROOT_DIR / "data" / "gallery.json"
SOME_SPP_PATH = ROOT_DIR / "data" / "some_spp.json"

EXPECTED_TOTAL = 429
EXPECTED_CATEGORIES = {
    "Perennial": 201,
    "Annual/Biennial": 94,
    "Shrub": 63,
    "Tree": 36,
    "Bulb": 27,
    "Vine": 8,
}


def clean_str(value: Any) -> str | None:
    """Normalize a cell value to a trimmed string, or None if empty/NaN."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    text = str(value).strip()
    return text if text else None


def extract_genus(botanical: str) -> str:
    """Extract the primary genus (first token before space, comma, or slash)."""
    return re.split(r"[\s,/]+", botanical)[0]


def slugify(text: str) -> str:
    """Create a deterministic lowercase alphanumeric + hyphen slug."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def is_genus_only(botanical: str) -> bool:
    """Return True if the botanical name is a genus-only entry (including slash pairs like Gilia/Ipomopsis)."""
    return " " not in botanical and "," not in botanical


def parse_key_sheet(ws: openpyxl.worksheet.worksheet.Worksheet) -> tuple[str, list[dict[str, str]]]:
    """Parse the Key sheet into (source, key_entries)."""
    key_entries: list[dict[str, str]] = []
    source = ""

    for row_idx in range(1, ws.max_row + 1):
        term = clean_str(ws.cell(row_idx, 1).value)
        description = clean_str(ws.cell(row_idx, 2).value)
        if term is None and description is None:
            continue
        if term is None or description is None:
            raise ValueError(f"Incomplete Key row {row_idx}: term={term!r}, description={description!r}")
        if term == "Source" and not source:
            source = description
        key_entries.append({"term": term, "description": description})

    if not source:
        raise ValueError("Could not find 'Source' entry in Key sheet.")

    return source, key_entries


def parse_plant_sheet(ws: openpyxl.worksheet.worksheet.Worksheet) -> list[dict[str, Any]]:
    """Parse the Plant list sheet into structured plant records."""
    headers = [clean_str(ws.cell(1, c).value) for c in range(1, ws.max_column + 1)]
    col_index = {name: idx for idx, name in enumerate(headers) if name is not None}

    required_headers = [
        "Botanical name",
        "Common name",
        "Category",
        "Very dry (D)",
        "Ground cover (GC)",
        "Biennial (B)",
        "Plant portrait (PP)",
        "CO native",
        "Evergreen / winter interest",
        "Invasive / aggressive",
        "Status notes",
        "Book notes",
        "Book page",
    ]
    missing = [h for h in required_headers if h not in col_index]
    if missing:
        raise ValueError(f"Missing expected columns in Plant list: {missing}")

    plants: list[dict[str, Any]] = []
    for row_idx in range(2, ws.max_row + 1):
        row_values = [ws.cell(row_idx, c).value for c in range(1, ws.max_column + 1)]
        if all(clean_str(v) is None for v in row_values):
            continue

        def get_str(col_name: str) -> str | None:
            return clean_str(row_values[col_index[col_name]])

        botanical = get_str("Botanical name")
        category = get_str("Category")
        co_native = get_str("CO native")
        book_page_raw = row_values[col_index["Book page"]]

        if not botanical:
            raise ValueError(f"Row {row_idx}: missing Botanical name")
        if not category:
            raise ValueError(f"Row {row_idx}: missing Category")
        if not co_native:
            raise ValueError(f"Row {row_idx}: missing CO native")
        if book_page_raw is None or (isinstance(book_page_raw, float) and math.isnan(book_page_raw)):
            raise ValueError(f"Row {row_idx}: missing Book page")

        book_page = int(book_page_raw)

        plants.append(
            {
                "id": "",
                "legacyId": len(plants) + 1,
                "row": row_idx,
                "botanical": botanical,
                "genus": extract_genus(botanical),
                "isGenusOnly": is_genus_only(botanical),
                "common": get_str("Common name"),
                "category": category,
                "veryDry": get_str("Very dry (D)"),
                "groundCover": get_str("Ground cover (GC)"),
                "biennial": get_str("Biennial (B)"),
                "plantPortrait": get_str("Plant portrait (PP)") == "Yes",
                "coNative": co_native,
                "winterInterest": get_str("Evergreen / winter interest"),
                "invasive": get_str("Invasive / aggressive"),
                "statusNotes": get_str("Status notes"),
                "bookNotes": get_str("Book notes"),
                "bookPage": book_page,
            }
        )

    bot_counts = Counter(p["botanical"] for p in plants)
    seen_ids: set[str] = set()
    for plant in plants:
        base_slug = slugify(plant["botanical"])
        if bot_counts[plant["botanical"]] > 1:
            slug_id = f"{base_slug}-{slugify(plant['category'])}"
        else:
            slug_id = base_slug
        if not slug_id or slug_id in seen_ids:
            raise ValueError(f"Slug ID collision or empty slug for {plant['botanical']!r}: {slug_id!r}")
        seen_ids.add(slug_id)
        plant["id"] = slug_id

    return plants


def validate_plants(plants: list[dict[str, Any]]) -> dict[str, int]:
    """Validate plant count, required fields, and category distribution."""
    if len(plants) != EXPECTED_TOTAL:
        raise AssertionError(f"Expected {EXPECTED_TOTAL} plants, got {len(plants)}")

    for plant in plants:
        for field in ("botanical", "category", "coNative", "bookPage"):
            val = plant.get(field)
            if val is None or (isinstance(val, float) and math.isnan(val)):
                raise AssertionError(f"Plant id={plant.get('id')} has invalid {field}: {val!r}")

    counts = dict(Counter(p["category"] for p in plants))
    if counts != EXPECTED_CATEGORIES:
        raise AssertionError(f"Category counts mismatch: expected {EXPECTED_CATEGORIES}, got {counts}")

    return counts


def enrich_plants(plants: list[dict[str, Any]]) -> None:
    """Attach mature sizes, primary photo, and gallery photos from auxiliary JSON files."""
    sizes = json.loads(SIZES_PATH.read_text(encoding="utf-8")) if SIZES_PATH.exists() else {}
    photos = json.loads(PHOTOS_PATH.read_text(encoding="utf-8")) if PHOTOS_PATH.exists() else {}
    gallery = json.loads(GALLERY_PATH.read_text(encoding="utf-8")) if GALLERY_PATH.exists() else {}
    some_spp = json.loads(SOME_SPP_PATH.read_text(encoding="utf-8")) if SOME_SPP_PATH.exists() else {}

    for plant in plants:
        bot = plant["botanical"]
        # "#<id>" or "#<legacyId>" keys override botanical-name keys for names listed twice
        sz = (
            sizes.get(f"#{plant['id']}")
            or sizes.get(f"#{plant['legacyId']}")
            or sizes.get(bot, {})
        )
        plant["matureHeight"] = sz.get("matureHeight")
        plant["matureWidth"] = sz.get("matureWidth")
        plant["heightMinIn"] = sz.get("heightMinIn")
        plant["heightMaxIn"] = sz.get("heightMaxIn")
        plant["widthMinIn"] = sz.get("widthMinIn")
        plant["widthMaxIn"] = sz.get("widthMaxIn")
        plant["sizeNote"] = sz.get("sizeNote")

        spp = some_spp.get(str(plant["id"])) or some_spp.get(str(plant["legacyId"]), {})
        plant["nativeSpp"] = spp.get("nativeSpp")
        plant["nonNativeSpp"] = spp.get("nonNativeSpp")

        ph = photos.get(bot)
        plant["photo"] = ph["path"] if ph else None
        plant["thumb"] = (ph.get("thumb") or ph["path"]) if ph else None
        gal = [dict(item) for item in gallery.get(bot, [])]
        if not gal and ph:
            primary = {
                "path": ph["path"],
                "width": ph["width"],
                "height": ph["height"],
                "source": ph["source"],
            }
            for meta_key in ("sourceUrl", "attribution", "license"):
                if ph.get(meta_key):
                    primary[meta_key] = ph[meta_key]
            gal = [primary]
        elif gal and ph:
            for meta_key in ("sourceUrl", "attribution", "license"):
                if not gal[0].get(meta_key) and ph.get(meta_key):
                    gal[0][meta_key] = ph[meta_key]
        plant["gallery"] = gal


def main() -> None:
    """Load the Excel workbook, build data/plants.json, and verify invariants."""
    wb = openpyxl.load_workbook(WORKBOOK_PATH, data_only=True)
    source, key_entries = parse_key_sheet(wb["Key"])
    plants = parse_plant_sheet(wb["Plant list"])
    category_counts = validate_plants(plants)
    enrich_plants(plants)

    payload = {
        "meta": {
            "source": source,
            "total": len(plants),
            "key": key_entries,
        },
        "plants": plants,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"Wrote {OUTPUT_PATH} ({len(plants)} plants, {len(key_entries)} key entries)")
    print(f"Category counts: {category_counts}")


if __name__ == "__main__":
    main()

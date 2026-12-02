#!/usr/bin/env python3
"""Validate data/plants.json schema invariants, WebP media integrity, and manifest hashes."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from sync_images import cmd_verify  # noqa: E402

ROOT = SCRIPTS_DIR.parent
PLANTS_JSON = ROOT / "data" / "plants.json"
IMAGES_DIR = ROOT / "images"


def check_webp(rel_path: str) -> None:
    if not rel_path.endswith(".webp"):
        raise AssertionError(f"Expected .webp path, got {rel_path!r}")
    p = ROOT / rel_path
    if not p.exists():
        raise AssertionError(f"Missing image file: {rel_path}")
    with Image.open(p) as im:
        im.verify()
    with Image.open(p) as im2:
        im2.load()


def main() -> int:
    payload = json.loads(PLANTS_JSON.read_text(encoding="utf-8"))
    plants = payload.get("plants", [])
    meta = payload.get("meta", {})

    assert len(plants) == 429, f"Expected 429 plants, got {len(plants)}"
    assert meta.get("total") == 429, f"Expected meta.total == 429, got {meta.get('total')}"

    ids = [p["id"] for p in plants]
    legacy_ids = [p.get("legacyId") for p in plants]
    assert all(isinstance(i, str) and i for i in ids), "All plant IDs must be non-empty strings"
    assert len(set(ids)) == 429, "Duplicate slug IDs found"
    assert len(set(legacy_ids)) == 429, "Duplicate legacyIds found"

    gilia = [p for p in plants if p["botanical"] == "Gilia/Ipomopsis"]
    assert len(gilia) == 1 and gilia[0]["isGenusOnly"] is True, "Gilia/Ipomopsis must have isGenusOnly=True"

    referenced_paths: set[str] = set()
    total_gallery_items = 0
    with_source_url = 0
    with_attribution = 0

    for p in plants:
        assert p.get("botanical") and p.get("category") and p.get("coNative") and p.get("bookPage") is not None
        assert p["heightMinIn"] is not None and p["heightMaxIn"] is not None
        assert p["widthMinIn"] is not None and p["widthMaxIn"] is not None
        assert p["heightMinIn"] <= p["heightMaxIn"], f"Inverted height for {p['id']}"
        assert p["widthMinIn"] <= p["widthMaxIn"], f"Inverted width for {p['id']}"

        if p["coNative"] == "Some spp.":
            assert p.get("nativeSpp") or p.get("nonNativeSpp"), f"Missing Some spp. split for {p['id']}"

        assert p.get("photo"), f"Missing photo for {p['id']}"
        assert p.get("thumb"), f"Missing thumb for {p['id']}"
        referenced_paths.add(p["photo"])
        referenced_paths.add(p["thumb"])

        gal = p.get("gallery") or []
        assert len(gal) >= 3, f"Expected >= 3 gallery photos for {p['id']}, got {len(gal)}"
        for it in gal:
            total_gallery_items += 1
            referenced_paths.add(it["path"])
            if it.get("sourceUrl"):
                with_source_url += 1
            if it.get("attribution"):
                with_attribution += 1

    for rel in sorted(referenced_paths):
        check_webp(rel)

    disk_files = {
        p.relative_to(ROOT).as_posix()
        for p in IMAGES_DIR.rglob("*")
        if p.is_file() and p.name != ".DS_Store" and not p.name.startswith("._")
    }
    orphans = sorted(disk_files - referenced_paths)
    assert not orphans, f"Orphaned image files found: {orphans[:10]}"

    verify_rc = cmd_verify()
    assert verify_rc == 0, "image_manifest.json verification failed"

    total_mb = sum((ROOT / r).stat().st_size for r in referenced_paths) / 1e6
    print(f"Validated 429 plants, {len(referenced_paths)} WebP files ({total_mb:.1f} MB), 0 orphans.")
    print(
        f"Gallery metadata: {total_gallery_items} items, "
        f"sourceUrl={with_source_url}/{total_gallery_items}, "
        f"attribution={with_attribution}/{total_gallery_items}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

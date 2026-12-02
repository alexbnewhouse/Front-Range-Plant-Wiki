#!/usr/bin/env python3
"""Backfill verified sourceUrl, attribution, and license metadata in data/photos.json and data/gallery.json."""

from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import quote

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_photos import _request_with_retry, build_candidates  # noqa: E402

ROOT = SCRIPTS_DIR.parent
PLANTS_JSON = ROOT / "data" / "plants.json"
PHOTOS_JSON = ROOT / "data" / "photos.json"
GALLERY_JSON = ROOT / "data" / "gallery.json"


def clean_html(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(re.sub(r"<[^>]+>", " ", text).split()).strip()


def batch_wikipedia_lookup(titles: list[str]) -> dict[str, dict[str, str]]:
    """Query Wikipedia in batches of 50 for fullurl and lead pageimage filename."""
    result: dict[str, dict[str, str]] = {}
    api = "https://en.wikipedia.org/w/api.php"
    for i in range(0, len(titles), 50):
        chunk = titles[i : i + 50]
        resp = _request_with_retry(
            api,
            params={
                "action": "query",
                "titles": "|".join(chunk),
                "redirects": 1,
                "prop": "info|pageimages",
                "inprop": "url",
                "piprop": "name",
                "format": "json",
            },
        )
        if resp is None:
            continue
        try:
            data = resp.json()
        except ValueError:
            continue
        query = data.get("query", {})
        norm_map = {n["from"]: n["to"] for n in query.get("normalized", [])}
        redir_map = {r["from"]: r["to"] for r in query.get("redirects", [])}
        pages_by_title: dict[str, dict[str, Any]] = {}
        for page in query.get("pages", {}).values():
            if "missing" in page:
                continue
            pages_by_title[page.get("title", "")] = page

        for raw_title in chunk:
            cur = norm_map.get(raw_title, raw_title)
            cur = redir_map.get(cur, cur)
            page = pages_by_title.get(cur)
            if not page:
                continue
            fullurl = page.get("fullurl") or f"https://en.wikipedia.org/wiki/{quote(cur.replace(' ', '_'))}"
            info: dict[str, str] = {"sourceUrl": fullurl}
            if page.get("pageimage"):
                info["pageimage"] = f"File:{page['pageimage']}"
            result[raw_title] = info
    return result


def batch_commons_file_metadata(file_titles: list[str]) -> dict[str, dict[str, str]]:
    """Query Wikimedia Commons in batches of 50 for File: extmetadata (Artist, LicenseShortName)."""
    result: dict[str, dict[str, str]] = {}
    api = "https://commons.wikimedia.org/w/api.php"
    unique_files = sorted(set(file_titles))
    for i in range(0, len(unique_files), 50):
        chunk = unique_files[i : i + 50]
        resp = _request_with_retry(
            api,
            params={
                "action": "query",
                "titles": "|".join(chunk),
                "prop": "imageinfo",
                "iiprop": "url|extmetadata",
                "format": "json",
            },
        )
        if resp is None:
            continue
        try:
            data = resp.json()
        except ValueError:
            continue
        query = data.get("query", {})
        norm_map = {n["from"]: n["to"] for n in query.get("normalized", [])}
        pages_by_title = {p.get("title", ""): p for p in query.get("pages", {}).values()}

        for raw_file in chunk:
            cur = norm_map.get(raw_file, raw_file)
            page = pages_by_title.get(cur)
            if not page:
                continue
            infos = page.get("imageinfo", [])
            if not infos:
                continue
            ii = infos[0]
            em = ii.get("extmetadata") or {}
            artist = clean_html((em.get("Artist") or {}).get("value"))
            lic = clean_html((em.get("LicenseShortName") or {}).get("value"))
            if len(artist) > 120:
                artist = artist[:117].rstrip() + "..."
            attr = f"{artist} ({lic})" if artist and lic else (artist or lic)
            meta: dict[str, str] = {}
            if attr:
                meta["attribution"] = attr
            if lic:
                meta["license"] = lic
            if ii.get("descriptionurl"):
                meta["commonsUrl"] = ii["descriptionurl"]
            if meta:
                result[raw_file] = meta
    return result


def lookup_inat_taxon_meta(query_name: str, genus: str | None) -> dict[str, Any] | None:
    """Query iNaturalist taxa API once for a botanical name or its candidates."""
    candidates = [query_name] if query_name else []
    for c in build_candidates(query_name, genus):
        if c not in candidates:
            candidates.append(c)

    api = "https://api.inaturalist.org/v1/taxa"
    for cand in candidates[:4]:
        resp = _request_with_retry(
            api,
            params={
                "q": cand,
                "rank": "species,genus,subspecies,variety,hybrid",
                "per_page": 5,
            },
        )
        if resp is None:
            continue
        try:
            data = resp.json()
        except ValueError:
            continue
        queried_genus = cand.split()[0].lower() if cand.split() else ""
        for taxon in data.get("results", []):
            if taxon.get("iconic_taxon_name") != "Plantae":
                continue
            matched = taxon.get("name", "")
            matched_genus = matched.split()[0].lower() if matched.split() else ""
            if not queried_genus or matched_genus != queried_genus:
                continue
            taxon_id = taxon.get("id")
            if not taxon_id:
                continue
            default_photo = taxon.get("default_photo") or {}
            tp_list = taxon.get("taxon_photos") or []
            return {
                "sourceUrl": f"https://www.inaturalist.org/taxa/{taxon_id}",
                "matchedTaxon": matched,
                "defaultAttribution": default_photo.get("attribution") or "",
                "defaultLicense": default_photo.get("license_code") or "",
                "taxonPhotos": [
                    {
                        "attribution": (tp.get("photo") or {}).get("attribution") or "",
                        "license": (tp.get("photo") or {}).get("license_code") or "",
                        "width": ((tp.get("photo") or {}).get("original_dimensions") or {}).get("width"),
                        "height": ((tp.get("photo") or {}).get("original_dimensions") or {}).get("height"),
                    }
                    for tp in tp_list
                    if isinstance(tp, dict) and isinstance(tp.get("photo"), dict)
                ],
            }
    return None


def main() -> int:
    plants_data = json.loads(PLANTS_JSON.read_text(encoding="utf-8"))
    photos: dict[str, dict[str, Any]] = json.loads(PHOTOS_JSON.read_text(encoding="utf-8"))
    gallery: dict[str, list[dict[str, Any]]] = json.loads(GALLERY_JSON.read_text(encoding="utf-8"))

    genus_by_bot = {p["botanical"]: p.get("genus") for p in plants_data["plants"]}

    def count_coverage() -> tuple[int, int, int]:
        total = sum(len(items) for items in gallery.values())
        urls = sum(1 for items in gallery.values() for it in items if it.get("sourceUrl"))
        attrs = sum(1 for items in gallery.values() for it in items if it.get("attribution"))
        return total, urls, attrs

    before = count_coverage()
    print(f"Before: total={before[0]}, sourceUrl={before[1]}, attribution={before[2]}")

    # Step 1: Sync existing photos.json metadata into gallery[0]
    for bot, ph in photos.items():
        items = gallery.get(bot)
        if not items:
            continue
        g0 = items[0]
        if g0.get("path") == ph.get("path"):
            for k in ("sourceUrl", "attribution", "license"):
                if not g0.get(k) and ph.get(k):
                    g0[k] = ph[k]

    # Step 2: Wikipedia batch lookup
    wiki_titles: dict[str, str] = {}
    for bot, ph in photos.items():
        if ph.get("source") == "Wikipedia" and (not ph.get("sourceUrl") or not ph.get("attribution")):
            title = ph.get("matchedTaxon") or bot
            wiki_titles[bot] = title

    if wiki_titles:
        wiki_res = batch_wikipedia_lookup(sorted(set(wiki_titles.values())))
        file_titles = [v["pageimage"] for v in wiki_res.values() if v.get("pageimage")]
        commons_meta = batch_commons_file_metadata(file_titles) if file_titles else {}

        for bot, title in wiki_titles.items():
            info = wiki_res.get(title)
            if not info:
                continue
            ph = photos[bot]
            if not ph.get("sourceUrl") and info.get("sourceUrl"):
                ph["sourceUrl"] = info["sourceUrl"]
            cm = commons_meta.get(info.get("pageimage", ""), {})
            if not ph.get("attribution") and cm.get("attribution"):
                ph["attribution"] = cm["attribution"]
            if not ph.get("license") and cm.get("license"):
                ph["license"] = cm["license"]

            items = gallery.get(bot)
            if items and items[0].get("path") == ph.get("path"):
                for k in ("sourceUrl", "attribution", "license"):
                    if not items[0].get(k) and ph.get(k):
                        items[0][k] = ph[k]

    # Step 3: iNaturalist taxon lookup for items missing sourceUrl or primary attribution
    inat_bots: list[tuple[str, str]] = []
    for bot, items in gallery.items():
        ph = photos.get(bot, {})
        needs_primary = ph.get("source") == "iNaturalist" and (not ph.get("sourceUrl") or not ph.get("attribution"))
        needs_gallery = any(it.get("source") == "iNaturalist" and not it.get("sourceUrl") for it in items)
        if needs_primary or needs_gallery:
            query = ph.get("matchedTaxon") or bot
            inat_bots.append((bot, query))

    print(f"Querying iNaturalist metadata for {len(inat_bots)} taxa...")
    inat_results: dict[str, dict[str, Any]] = {}
    if inat_bots:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {
                pool.submit(lookup_inat_taxon_meta, query, genus_by_bot.get(bot)): bot
                for bot, query in inat_bots
            }
            done = 0
            for fut in as_completed(futs):
                bot = futs[fut]
                done += 1
                try:
                    res = fut.result()
                    if res:
                        inat_results[bot] = res
                except Exception:
                    pass
                if done % 50 == 0 or done == len(inat_bots):
                    print(f"  iNaturalist progress: {done}/{len(inat_bots)}")
                time.sleep(0.02)

    for bot, meta in inat_results.items():
        ph = photos.get(bot)
        if ph and ph.get("source") == "iNaturalist":
            if not ph.get("sourceUrl"):
                ph["sourceUrl"] = meta["sourceUrl"]
            if not ph.get("attribution") and meta["defaultAttribution"]:
                ph["attribution"] = meta["defaultAttribution"]
            if not ph.get("license") and meta["defaultLicense"]:
                ph["license"] = meta["defaultLicense"]

        items = gallery.get(bot, [])
        for idx, it in enumerate(items):
            if it.get("source") != "iNaturalist":
                continue
            if not it.get("sourceUrl"):
                it["sourceUrl"] = meta["sourceUrl"]
            if idx == 0 and ph and it.get("path") == ph.get("path"):
                if not it.get("attribution") and ph.get("attribution"):
                    it["attribution"] = ph["attribution"]
                if not it.get("license") and ph.get("license"):
                    it["license"] = ph["license"]

    PHOTOS_JSON.write_text(
        json.dumps({k: photos[k] for k in sorted(photos)}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    GALLERY_JSON.write_text(
        json.dumps({k: gallery[k] for k in sorted(gallery)}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    after = count_coverage()
    print(f"After:  total={after[0]}, sourceUrl={after[1]}, attribution={after[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Front Range Plant Wiki

A zero-dependency field guide and searchable plant index for Colorado's Front Range, built on Lauren Springer's *The Undaunted Garden* ("Plants for Sunny, Dry Gardens", pp. 39, 42–43) as its core dataset, enriched with Colorado native status, mature size data, Colorado Department of Agriculture noxious weed flags, and multi-photo species galleries.

## Running Locally & Over Tailnet

Serve the repository root with any static HTTP server (required for ES modules and `fetch('data/plants.json')`):

```bash
python3 -m http.server 8000
```

Then open `http://localhost:8000` locally, or expose it over your Tailnet with `tailscale serve 8000`.

### Media Assets (Git-Free Storage)

Optimized WebP images (`images/plants/`, `images/gallery/`, and 400 px `images/thumbs/`) are excluded from Git (`.gitignore`) so the repository stays tiny (~1.5 MB) while local and Tailnet setups serve images from disk.

To download and verify the full ~245 MB WebP media bundle from GitHub Releases onto a new machine:

```bash
python3 scripts/sync_images.py pull --tag media-v1
```

To verify local images against `data/image_manifest.json`:

```bash
python3 scripts/sync_images.py verify
```

To update the published release after adding or optimizing images:

```bash
python3 scripts/sync_images.py publish --tag media-v1
```

#### Future Public Hosting (Optional)

If deploying publicly (e.g., Cloudflare Pages + Cloudflare R2):
1. Upload `images/` to your R2 bucket or object store.
2. Set `<meta name="media-base-url" content="https://media.example.com/">` in `index.html`.

## Data Pipeline

Install Python dependencies:

```bash
pip install -r requirements.txt
```

Scripts in `scripts/`:
- `scripts/build_data.py` — Parses `The Undaunted Garden – Plants for Sunny, Dry Gardens.xlsx` and merges `sizes.json`, `some_spp.json`, `photos.json`, and `gallery.json` into `data/plants.json` with deterministic slug IDs and backwards-compatible `legacyId`s.
- `scripts/fetch_photos.py` — Fetches and validates primary photos from Wikipedia, iNaturalist, and Wikimedia Commons.
- `scripts/fetch_gallery.py` — Fetches 2–3 additional deduplicated gallery photos per taxon.
- `scripts/backfill_attributions.py` — Backfills verified `sourceUrl`, `attribution`, and `license` metadata from Wikipedia, Wikimedia Commons, and iNaturalist.
- `scripts/optimize_images.py` — Converts photos to ≤1400 px WebP and generates 400 px WebP thumbnails.
- `scripts/sync_images.py` — Generates/verifies `data/image_manifest.json` and packs/publishes/pulls the image bundle via GitHub Releases.
- `scripts/validate_data.py` — Validates schema invariants, size bounds, `Some spp.` splits, WebP integrity, and manifest hashes.

## Verification & Tests

Run the Python dataset validator:

```bash
python3 scripts/validate_data.py
```

Run the Node.js unit tests (`node:test`, Node 20+):

```bash
node --test tests/*.test.js
```

## Photo Licensing & Attribution

Plant photos are sourced from Wikipedia, Wikimedia Commons, and iNaturalist under their respective Creative Commons / public domain licenses, with verified source URLs and attributions displayed below each gallery photo and inside the fullscreen lightbox.

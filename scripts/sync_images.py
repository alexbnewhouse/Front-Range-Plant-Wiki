#!/usr/bin/env python3
"""Manage Git-free plant image assets: manifest, verify, pack, publish to GitHub Release, and pull."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
IMAGES_DIR = ROOT / "images"
MANIFEST_PATH = ROOT / "data" / "image_manifest.json"
REPO_SLUG = "alexbnewhouse/Front-Range-Plant-Wiki"
ASSET_PREFIX = "front-range-plant-wiki-images"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_image_files() -> list[Path]:
    if not IMAGES_DIR.exists():
        return []
    files = [
        p
        for p in IMAGES_DIR.rglob("*")
        if p.is_file() and p.name != ".DS_Store" and not p.name.startswith("._")
    ]
    files.sort(key=lambda p: p.relative_to(ROOT).as_posix())
    return files


def cmd_manifest() -> int:
    files_map: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for p in iter_image_files():
        rel = p.relative_to(ROOT).as_posix()
        size = p.stat().st_size
        total_bytes += size
        files_map[rel] = {
            "bytes": size,
            "sha256": sha256_file(p),
        }

    payload = {
        "version": 1,
        "totalFiles": len(files_map),
        "totalBytes": total_bytes,
        "files": files_map,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {MANIFEST_PATH} ({len(files_map)} files, {total_bytes / 1e6:.1f} MB)")
    return 0


def cmd_verify() -> int:
    if not MANIFEST_PATH.exists():
        print(f"ERROR: {MANIFEST_PATH} not found. Run `manifest` first.", file=sys.stderr)
        return 1

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    expected: dict[str, dict[str, Any]] = manifest.get("files", {})
    missing: list[str] = []
    mismatched: list[str] = []

    for rel, info in expected.items():
        p = ROOT / rel
        if not p.exists():
            missing.append(rel)
            continue
        if p.stat().st_size != info["bytes"] or sha256_file(p) != info["sha256"]:
            mismatched.append(rel)

    actual_rels = {p.relative_to(ROOT).as_posix() for p in iter_image_files()}
    extra = sorted(actual_rels - set(expected.keys()))

    print(
        f"Manifest check: expected={len(expected)}, missing={len(missing)}, "
        f"mismatched={len(mismatched)}, extra={len(extra)}"
    )
    if missing:
        print("Missing sample:", missing[:10], file=sys.stderr)
    if mismatched:
        print("Mismatched sample:", mismatched[:10], file=sys.stderr)
    if extra:
        print("Extra sample:", extra[:10], file=sys.stderr)

    return 0 if not missing and not mismatched and not extra else 2


def pack_tarball(out_path: Path) -> None:
    files = iter_image_files()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out_path, "w:gz", compresslevel=1) as tf:
        for p in files:
            tf.add(p, arcname=p.relative_to(ROOT).as_posix(), recursive=False)
    print(f"Packed {len(files)} files into {out_path} ({out_path.stat().st_size / 1e6:.1f} MB)")


def cmd_pack(out: str) -> int:
    if cmd_verify() != 0:
        return 1
    pack_tarball(Path(out))
    return 0


def cmd_publish(tag: str) -> int:
    cmd_manifest()
    if cmd_verify() != 0:
        return 1

    asset_name = f"{ASSET_PREFIX}-{tag}.tar.gz"
    with tempfile.TemporaryDirectory() as tmpdir:
        tar_path = Path(tmpdir) / asset_name
        pack_tarball(tar_path)

        view = subprocess.run(
            ["gh", "release", "view", tag, "--repo", REPO_SLUG],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if view.returncode == 0:
            subprocess.run(
                ["gh", "release", "upload", tag, str(tar_path), "--repo", REPO_SLUG, "--clobber"],
                check=True,
            )
            print(f"Updated release asset {asset_name} on {tag}")
        else:
            subprocess.run(
                [
                    "gh",
                    "release",
                    "create",
                    tag,
                    str(tar_path),
                    "--repo",
                    REPO_SLUG,
                    "--title",
                    f"Plant Media ({tag})",
                    "--notes",
                    "Optimized WebP plant gallery and 400px thumbnails for Front Range Plant Wiki.",
                ],
                check=True,
            )
            print(f"Created release {tag} with asset {asset_name}")
    return 0


def safe_extract(tar_path: Path) -> None:
    root_resolved = ROOT.resolve()
    with tarfile.open(tar_path, "r:gz") as tf:
        members = tf.getmembers()
        for member in members:
            target = (ROOT / member.name).resolve()
            if not str(target).startswith(str(root_resolved) + "/") or not member.name.startswith("images/"):
                raise RuntimeError(f"Refusing unsafe archive path: {member.name}")
        tf.extractall(ROOT, members=members, filter="data")


def cmd_pull(tag: str) -> int:
    asset_name = f"{ASSET_PREFIX}-{tag}.tar.gz"
    with tempfile.TemporaryDirectory() as tmpdir:
        tar_path = Path(tmpdir) / asset_name
        gh_res = subprocess.run(
            ["gh", "release", "download", tag, "--repo", REPO_SLUG, "--pattern", asset_name, "--dir", tmpdir],
            capture_output=True,
            text=True,
            check=False,
        )
        if gh_res.returncode != 0 or not tar_path.exists():
            url = f"https://github.com/{REPO_SLUG}/releases/download/{tag}/{asset_name}"
            print(f"Downloading {url} ...")
            urllib.request.urlretrieve(url, tar_path)

        safe_extract(tar_path)
    return cmd_verify()


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage Front Range Plant Wiki image bundle.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("manifest", help="Generate data/image_manifest.json from local images/")
    sub.add_parser("verify", help="Verify local images/ against data/image_manifest.json")

    p_pack = sub.add_parser("pack", help="Pack images/ into a compressed tarball")
    p_pack.add_argument("--out", required=True, help="Output .tar.gz file path")

    p_pub = sub.add_parser("publish", help="Generate manifest, pack, and upload to GitHub Release")
    p_pub.add_argument("--tag", default="media-v1", help="Release tag (default: media-v1)")

    p_pull = sub.add_parser("pull", help="Download and extract image bundle from GitHub Release")
    p_pull.add_argument("--tag", default="media-v1", help="Release tag (default: media-v1)")

    args = parser.parse_args()
    if args.command == "manifest":
        return cmd_manifest()
    if args.command == "verify":
        return cmd_verify()
    if args.command == "pack":
        return cmd_pack(args.out)
    if args.command == "publish":
        return cmd_publish(args.tag)
    if args.command == "pull":
        return cmd_pull(args.tag)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

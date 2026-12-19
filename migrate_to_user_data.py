#!/usr/bin/env python3
"""Safely copy Frozen Cookies data to the user data directory.

Copies master.key, categorias.json and frozen_cookies/*.lzma files
from a source directory to a target directory (default:
%LOCALAPPDATA%/FrozenCookies). Originals are never deleted. Existing target
contents are backed up first, every file is verified with SHA-256, and the
copied DPAPI key/config are validated at the end.

Usage:
    python migrate_to_user_data.py [--source DIR] [--target DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def default_target() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "FrozenCookies"


def manifest(root: Path) -> dict[str, str]:
    result = {}
    if not root.exists():
        return result
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[path.relative_to(root).as_posix()] = sha256(path)
    return result


def backup_target(target: Path) -> Path | None:
    if not target.exists():
        return None
    files = [p for p in target.rglob("*") if p.is_file()]
    if not files:
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = target.parent / f"{target.name}_backup_{stamp}"
    if backup.exists():
        raise RuntimeError(f"backup directory already exists: {backup}")
    shutil.copytree(target, backup)
    before = {p.relative_to(target).as_posix(): sha256(p) for p in files}
    after = manifest(backup)
    if before != after:
        raise RuntimeError("backup verification failed; aborting before any write")
    return backup


def copy_verified(source: Path, destination: Path) -> None:
    source_hash = sha256(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(destination.name + ".migrating.tmp")
    try:
        shutil.copy2(source, temp)
        if sha256(temp) != source_hash:
            raise RuntimeError(f"hash mismatch while copying {source}")
        os.replace(temp, destination)
    finally:
        if temp.exists():
            temp.unlink(missing_ok=True)
    if sha256(destination) != source_hash:
        raise RuntimeError(f"post-copy hash mismatch for {destination}")


def collect_files(source: Path) -> list[tuple[Path, Path]]:
    pairs: list[tuple[Path, Path]] = []
    for name in ("master.key", "categorias.json"):
        path = source / name
        if path.is_file():
            pairs.append((path, Path(name)))
    frozen = source / "frozen_cookies"
    if frozen.is_dir():
        for path in sorted(frozen.rglob("*.lzma")):
            if path.is_file():
                pairs.append((path, Path("frozen_cookies") / path.relative_to(frozen)))
    return pairs


def validate_target(target: Path) -> None:
    config = target / "categorias.json"
    if config.exists():
        json.loads(config.read_text(encoding="utf-8"))

    key_path = target / "master.key"
    frozen = target / "frozen_cookies"
    lzma_files = sorted(frozen.glob("*.lzma")) if frozen.is_dir() else []
    if key_path.exists() and lzma_files:
        # Import after the copy so app_paths picks up the target directory.
        os.environ["FROZEN_COOKIES_DATA_DIR"] = str(target)
        import key_manager  # noqa: F401 - import validates/decrypts master.key

        for path in lzma_files:
            import lzma

            payload = key_manager.decrypt_data(lzma.decompress(path.read_bytes()))
            if not isinstance(payload, dict) or payload.get("domain") != path.stem:
                raise RuntimeError(f"cookie validation failed: {path.name}")
    elif key_path.exists():
        os.environ["FROZEN_COOKIES_DATA_DIR"] = str(target)
        import key_manager  # noqa: F401 - import validates/decrypts master.key


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(Path(__file__).resolve().parent))
    parser.add_argument("--target", default=str(default_target()))
    args = parser.parse_args(argv)

    source = Path(args.source).resolve()
    target = Path(args.target).resolve()
    if source == target:
        print("Source and target are the same; nothing to migrate.")
        return 0
    if not source.is_dir():
        print(f"Source directory not found: {source}")
        return 1

    pairs = collect_files(source)
    if not pairs:
        print("No data files found to migrate.")
        return 1

    backup = backup_target(target)
    if backup:
        print(f"Existing target backed up to: {backup}")

    target.mkdir(parents=True, exist_ok=True)
    for src, rel in pairs:
        copy_verified(src, target / rel)
    print(f"Copied and verified {len(pairs)} file(s) to {target}")
    print("Source files were left intact.")

    validate_target(target)
    print("Validation OK (config JSON, DPAPI master.key, encrypted cookies).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

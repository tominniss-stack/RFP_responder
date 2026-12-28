#!/usr/bin/env python3
"""WAL-safe online backup, verify, and restore tool for RFP Response Assistant.

Uses SQLite's online .backup() API so backups stay consistent even while the app
is serving traffic, then packages the DB snapshot + uploads/ + SHA-256 manifest.

Usage:
  python3 scripts/backup.py backup --out ./backups
  python3 scripts/backup.py verify --archive ./backups/rfp-backup-....tar.gz
  python3 scripts/backup.py restore --archive ./backups/rfp-backup-....tar.gz --data-dir /data
"""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_paths(data_dir_arg: str = ""):
    data_dir = data_dir_arg or os.environ.get("DATA_DIR", "").strip()
    if data_dir:
        base = Path(data_dir)
        return (
            Path(os.environ.get("DATABASE_PATH") or base / "rfp_assistant.db"),
            Path(os.environ.get("UPLOAD_DIR") or base / "uploads"),
        )
    return (
        Path(os.environ.get("DATABASE_PATH") or REPO_ROOT / "backend" / "data" / "rfp_assistant.db"),
        Path(os.environ.get("UPLOAD_DIR") or REPO_ROOT / "backend" / "data" / "uploads"),
    )


def cmd_backup(args) -> int:
    db_path, upload_dir = _resolve_paths(args.data_dir)
    if not db_path.is_file():
        print(f"[FAIL] Database file not found: {db_path}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    archive_path = out_dir / f"rfp-backup-{stamp}.tar.gz"

    with tempfile.TemporaryDirectory(prefix="rfp_bak_") as td:
        snap_db = Path(td) / "rfp_assistant.db"
        src = sqlite3.connect(str(db_path), timeout=30.0)
        dst = sqlite3.connect(str(snap_db))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        # Quick integrity check on snapshot
        chk = sqlite3.connect(str(snap_db))
        ok = chk.execute("PRAGMA integrity_check;").fetchone()[0]
        chk.close()
        if ok != "ok":
            print(f"[FAIL] Snapshot integrity check failed: {ok}", file=sys.stderr)
            return 1

        files_meta = {"rfp_assistant.db": _sha256(snap_db)}
        upload_files = []
        if upload_dir.is_dir():
            for p in sorted(upload_dir.rglob("*")):
                if p.is_file():
                    rel = f"uploads/{p.relative_to(upload_dir).as_posix()}"
                    files_meta[rel] = _sha256(p)
                    upload_files.append((p, rel))

        manifest = {
            "created_utc": stamp,
            "db_bytes": snap_db.stat().st_size,
            "upload_count": len(upload_files),
            "sha256": files_meta,
        }
        manifest_path = Path(td) / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        with tarfile.open(archive_path, "w:gz") as tf:
            tf.add(snap_db, arcname="rfp_assistant.db")
            tf.add(manifest_path, arcname="manifest.json")
            for p, rel in upload_files:
                tf.add(p, arcname=rel)

    print(f"[OK] Backup created: {archive_path} ({archive_path.stat().st_size:,} bytes, {len(upload_files)} uploads)")
    return 0


def _safe_extract(tf: tarfile.TarFile, dest: Path) -> None:
    dest_resolved = dest.resolve()
    for member in tf.getmembers():
        if member.issym() or member.islnk():
            raise ValueError(f"Refusing symlink/hardlink in backup archive: {member.name}")
        target = (dest / member.name).resolve()
        if not target.is_relative_to(dest_resolved):
            raise ValueError(f"Refusing path-traversal member in backup archive: {member.name}")
    # Older Python versions have no extraction filters; the checks above cover them.
    tf.extractall(dest, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))


def cmd_verify(archive_path: Path) -> int:
    if not archive_path.is_file():
        print(f"[FAIL] Archive not found: {archive_path}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="rfp_ver_") as td:
        td_path = Path(td)
        with tarfile.open(archive_path, "r:gz") as tf:
            _safe_extract(tf, td_path)
        manifest = json.loads((td_path / "manifest.json").read_text(encoding="utf-8"))
        for rel, expected in manifest["sha256"].items():
            fp = td_path / rel
            if not fp.is_file() or _sha256(fp) != expected:
                print(f"[FAIL] Checksum mismatch for {rel}", file=sys.stderr)
                return 1
        conn = sqlite3.connect(str(td_path / "rfp_assistant.db"))
        ok = conn.execute("PRAGMA integrity_check;").fetchone()[0]
        conn.close()
        if ok != "ok":
            print(f"[FAIL] SQLite integrity check failed: {ok}", file=sys.stderr)
            return 1
    print(f"[OK] Backup verified: {len(manifest['sha256'])} file(s), SQLite integrity ok.")
    return 0


def cmd_restore(args) -> int:
    archive_path = Path(args.archive)
    if cmd_verify(archive_path) != 0:
        return 1
    db_path, upload_dir = _resolve_paths(args.data_dir)
    if db_path.exists() and not args.force:
        print(f"[FAIL] Target DB already exists: {db_path}. Stop the app and pass --force to overwrite.", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="rfp_res_") as td:
        td_path = Path(td)
        with tarfile.open(archive_path, "r:gz") as tf:
            _safe_extract(tf, td_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        for sidecar in (f"{db_path}-wal", f"{db_path}-shm"):
            if Path(sidecar).exists():
                Path(sidecar).unlink()
        db_path.write_bytes((td_path / "rfp_assistant.db").read_bytes())
        src_up = td_path / "uploads"
        if src_up.is_dir():
            upload_dir.mkdir(parents=True, exist_ok=True)
            for p in src_up.rglob("*"):
                if p.is_file():
                    dest = upload_dir / p.relative_to(src_up)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(p.read_bytes())
    print(f"[OK] Restored DB -> {db_path} and uploads -> {upload_dir}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="WAL-safe backup/verify/restore for RFP Response Assistant.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bak = sub.add_parser("backup", help="Create a verified backup archive")
    p_bak.add_argument("--out", default="./backups", help="Output directory")
    p_bak.add_argument("--data-dir", default="", help="Optional DATA_DIR override")

    p_ver = sub.add_parser("verify", help="Verify archive checksums and SQLite integrity")
    p_ver.add_argument("--archive", required=True)

    p_res = sub.add_parser("restore", help="Verify and restore a backup archive")
    p_res.add_argument("--archive", required=True)
    p_res.add_argument("--data-dir", default="", help="Target DATA_DIR")
    p_res.add_argument("--force", action="store_true", help="Overwrite existing DB file")

    args = parser.parse_args()
    # Backups hold every bid and the password hashes, so only the account running this may read them
    os.umask(0o077)
    if args.cmd == "backup":
        return cmd_backup(args)
    if args.cmd == "verify":
        return cmd_verify(Path(args.archive))
    return cmd_restore(args)


if __name__ == "__main__":
    raise SystemExit(main())

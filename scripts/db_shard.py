#!/usr/bin/env python3
"""Bidirectional DB shard CLI used by GitHub Actions workflows.

Usage:
    python scripts/db_shard.py shard      <db_path>    <output_dir> [--replace]
    python scripts/db_shard.py reassemble <input_dir>  <db_path>

Reads the storage password from DB_ENCRYPTION_KEY.  For compatibility with
older deployments, STUID + UISPSW is used only when the dedicated key is not
configured.  Both subcommands
operate on the layout produced by `src.sharder`:
    <dir>/icourse-index.enc
    <dir>/shards/shard-NNNN.db.gz.enc
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.data.crypto_box import derive_new_password
from src.data.sharder import (
    INDEX_FILENAME,
    SHARDS_DIR,
    load_index,
    reassemble_database,
    replace_shards,
    shard_database,
)


def _password() -> str:
    storage_key = os.environ.get("DB_ENCRYPTION_KEY", "").strip()
    if storage_key:
        if len(storage_key) < 32:
            print(
                "error: DB_ENCRYPTION_KEY must be at least 32 characters",
                file=sys.stderr,
            )
            sys.exit(2)
        return storage_key
    stuid = os.environ.get("STUID") or os.environ.get("StuId", "")
    uispsw = os.environ.get("UISPSW") or os.environ.get("UISPsw", "")
    if not stuid or not uispsw:
        print(
            "error: DB_ENCRYPTION_KEY or STUID + UISPSW env vars required",
            file=sys.stderr,
        )
        sys.exit(2)
    return derive_new_password(stuid, uispsw)


def _cmd_shard(db_path: str, output_dir: str, *, replace: bool):
    if not os.path.isfile(db_path):
        print(f"error: not a file: {db_path}", file=sys.stderr)
        sys.exit(1)
    password = _password()
    if replace:
        index = replace_shards(db_path, output_dir, password)
    else:
        index = shard_database(db_path, output_dir, password)
    n = len(index["shards"])
    print(f"sharded → {n} shard(s) under {output_dir}/")


def _cmd_reassemble(input_dir: str, db_path: str):
    index_path = os.path.join(input_dir, INDEX_FILENAME)
    if not os.path.isfile(index_path):
        print(f"error: index not found at {index_path}", file=sys.stderr)
        sys.exit(1)
    pw = _password()
    index = load_index(index_path, pw)
    shards_dir = os.path.join(input_dir, SHARDS_DIR)
    reassemble_database(index, shards_dir, db_path, pw)
    n = len(index["shards"])
    print(f"reassembled {n} shard(s) → {db_path}")


def main():
    args = sys.argv[1:]
    replace = args[-1:] == ["--replace"]
    if replace:
        args.pop()
    if len(args) != 3 or (replace and args[0] != "shard"):
        print(__doc__, file=sys.stderr)
        sys.exit(1)
    cmd, a, b = args
    if cmd == "shard":
        _cmd_shard(a, b, replace=replace)
    elif cmd == "reassemble":
        _cmd_reassemble(a, b)
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

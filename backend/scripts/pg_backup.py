"""PostgreSQL 备份/恢复命令行工具。

用法（在 backend 目录下，环境变量 DATABASE_URL 指向 PostgreSQL）：
    python scripts/pg_backup.py status
    python scripts/pg_backup.py create [--note "发布前备份"] [--no-uploads]
    python scripts/pg_backup.py list
    python scripts/pg_backup.py verify <备份名>
    python scripts/pg_backup.py restore <备份名> [--no-uploads]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from app.services import pg_backup  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="PostgreSQL 备份与恢复")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("list")
    create = sub.add_parser("create")
    create.add_argument("--note", default="")
    create.add_argument("--no-uploads", action="store_true")
    verify = sub.add_parser("verify")
    verify.add_argument("name")
    restore = sub.add_parser("restore")
    restore.add_argument("name")
    restore.add_argument("--no-uploads", action="store_true")
    args = parser.parse_args()

    try:
        if args.command == "status":
            result = pg_backup.pg_backup_status()
        elif args.command == "list":
            result = {"items": pg_backup.list_pg_backups()}
        elif args.command == "create":
            result = pg_backup.create_pg_backup(note=args.note, include_uploads=not args.no_uploads)
        elif args.command == "verify":
            result = pg_backup.verify_pg_backup(args.name)
        elif args.command == "restore":
            result = pg_backup.restore_pg_backup(args.name, with_uploads=not args.no_uploads)
        else:
            parser.error("未知命令")
            return 2
    except pg_backup.PgBackupError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

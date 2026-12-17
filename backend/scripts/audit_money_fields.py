"""生成金额字段审计清单。

用法（在 backend 目录下）：
    python scripts/audit_money_fields.py
    python scripts/audit_money_fields.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.services.finance_field_audit import (  # noqa: E402
    CATEGORIES,
    scan_float_columns,
    summarize,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    rows = scan_float_columns()
    summary = summarize(rows)
    if args.json:
        print(
            json.dumps(
                {
                    "total": summary["total"],
                    "counts": summary["counts"],
                    "rows": [row.__dict__ for row in rows],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    print(f"Float 列总数：{summary['total']}")
    for category in CATEGORIES:
        print(f"  {category}: {summary['counts'][category]}")
    for category in CATEGORIES:
        print(f"\n## {category}")
        for row in rows:
            if row.category == category:
                print(row.qualified)


if __name__ == "__main__":
    main()
